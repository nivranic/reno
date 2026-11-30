"""20 synthetic renovation cases: retrieval/material QA, NOT live-model quality."""
import json
from contextlib import closing
from pathlib import Path

import pytest

from reno import ask, config, db, storage_admin
from reno.dict import stage_for

FIXTURE = json.loads((Path(__file__).parent / "fixtures/product_questions.json").read_text(encoding="utf-8"))


@pytest.fixture()
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("RENO_DATA_DIR", str(tmp_path / "data"))
    for name, path in {"DATA": tmp_path / "data", "MEDIA": tmp_path / "media",
                       "ORIG": tmp_path / "media" / "originals", "AUDIO": tmp_path / "media" / "audio",
                       "FRAMES": tmp_path / "media" / "frames", "FRAME_CACHE": tmp_path / "frames_cache"}.items():
        monkeypatch.setattr(config, name, path)
    db.initialize()
    storage_admin.setup()
    con = db.connect()
    con.execute("INSERT INTO video_asset(video_id,title,files_json,content_sha256) VALUES('qa','人工样本','{}','qa')")
    for atom in FIXTURE["atoms"]:
        con.execute("INSERT INTO knowledge_atom(id,video_id,category,space,stage,subject,claim,polarity,status,dimension,"
                    "conditions_json,parameters_json,exceptions,prices_json,evidence_nature) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (atom["id"], "qa", atom["category"], atom["space"], stage_for(atom["category"]), atom["subject"], atom["claim"],
                     "recommend", "candidate", atom["dimension"], db.j(atom["conditions"]), "[]", db.j(atom["exceptions"]),
                     db.j(atom.get("prices", [])), atom["evidence_nature"]))
        con.execute("INSERT INTO evidence_ref(atom_id,video_id,modality,source_item_id,start_ms,end_ms,evidence_text) "
                    "VALUES(?,'qa','asr',?,0,1000,?)", (atom["id"], atom["id"], atom["claim"]))
    db.fts_sync_atoms(con, [a["id"] for a in FIXTURE["atoms"]])
    con.commit()
    con.close()
    ask._answer_cache.clear()
    yield
    ask._answer_cache.clear()


@pytest.mark.parametrize("case", FIXTURE["questions"], ids=lambda c: c["id"])
def test_expected_evidence_and_complete_qualification_material(library, monkeypatch, case):
    prompts = []
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: (prompts.extend(messages) or "受控回答 [1]", "qa"))
    response = ask.ask(case["question"], history=case.get("history"), k=8)
    ids = {r["atom_id"] for r in response["refs"]}
    assert set(case["expected_atom_ids"]) <= ids, {"question": case["id"], "missing": set(case["expected_atom_ids"]) - ids}
    assert prompts, "a non-empty material set must reach the controlled model"
    material = prompts[-1]["content"]
    for atom in FIXTURE["atoms"]:
        if atom["id"] in case["expected_atom_ids"]:
            for exception in atom["exceptions"]:
                assert exception in material
            assert atom["claim"] in material
    assert response["degraded"] is False
    assert "budget_wait" not in response


@pytest.mark.parametrize("case", FIXTURE["paraphrases"], ids=lambda c: c["id"])
def test_paraphrase_keeps_the_same_material(library, monkeypatch, case):
    prompts = []
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: (prompts.extend(messages) or "受控回答 [1]", "qa"))
    response = ask.ask(case["question"], k=8)
    ids = {r["atom_id"] for r in response["refs"]}
    assert set(case["expected_atom_ids"]) <= ids, {"question": case["id"], "missing": set(case["expected_atom_ids"]) - ids}
    assert prompts, "a matched paraphrase must reach the controlled model"
    assert response["degraded"] is False


@pytest.mark.parametrize("case", FIXTURE["short_queries"], ids=lambda c: c["id"])
def test_short_colloquial_query_still_finds_the_topic(library, monkeypatch, case):
    prompts = []
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: (prompts.extend(messages) or "受控回答 [1]", "qa"))
    response = ask.ask(case["question"], k=8)
    ids = {r["atom_id"] for r in response["refs"]}
    assert set(case["expected_atom_ids"]) <= ids, {"question": case["id"], "missing": set(case["expected_atom_ids"]) - ids}
    assert prompts
    assert response["degraded"] is False


@pytest.mark.parametrize("case", FIXTURE["unanswerable"], ids=lambda c: c["id"])
def test_unanswerable_question_keeps_the_model_out(library, monkeypatch, case):
    calls = []
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: (calls.append(messages) or "不应生成", "qa"))
    response = ask.ask(case["question"], k=8)
    assert response["refs"] == []
    assert "没有检索到" in response["answer"]
    assert calls == [], "an empty material set must not be sent to the model"
    assert response.get("degraded") is not True


def test_weak_material_is_flagged_but_not_dropped(library, monkeypatch):
    prompts = []
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: (prompts.extend(messages) or "受控回答 [1]", "qa"))
    response = ask.ask("瓷砖贷款怎么算？", k=8)
    assert response["material_relevance"] == "weak"
    assert response["refs"], "weak material is flagged, not dropped"
    assert "检索重合提示" in prompts[-1]["content"]


def test_normal_material_is_not_flagged(library, monkeypatch):
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: ("受控回答 [1]", "qa"))
    response = ask.ask("卫生间防水高度应该是多少？", k=8)
    assert response["material_relevance"] == "normal"


def test_weak_material_degraded_answer_carries_a_notice(library, monkeypatch):
    def unavailable(messages, **kwargs):
        raise RuntimeError("no model configured")
    monkeypatch.setattr(ask.llm, "chat", unavailable)
    response = ask.ask("瓷砖贷款怎么算？", k=8)
    assert response["degraded"] is True
    assert response["answer"].startswith("检索到的条目与问题只有个别字面重合")
    assert response["refs"]


def test_follow_up_uses_previous_user_object_not_assistant_assertions(library, monkeypatch):
    prompts = []
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: (prompts.extend(messages) or "受控回答 [1]", "qa"))
    response = ask.ask("那地暖呢？", history=[{"role": "user", "content": "我在比较卧室木地板和瓷砖。"},
                      {"role": "assistant", "content": "以前模型可能误述的其他事实"}], k=8)
    assert "qa_floor_heat" in {r["atom_id"] for r in response["refs"]}
    assert response["retrieval_scope"] == "follow_up_user_context"
    assert prompts
    assert response["degraded"] is False
    assert "budget_wait" not in response


def test_reference_prompt_distinguishes_unknown_time_from_video_start(library, monkeypatch):
    with closing(db.connect()) as con, con:
        con.execute("UPDATE evidence_ref SET start_ms=NULL, end_ms=NULL WHERE atom_id=?",
                    ("qa_waterproof_height_a",))
    prompts = []
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: (prompts.extend(messages) or "受控回答 [1]", "qa"))

    response = ask.ask("卫生间防水高度应该是多少？", k=8)

    refs = {ref["atom_id"]: ref for ref in response["refs"]}
    unknown = refs["qa_waterproof_height_a"]
    at_start = refs["qa_waterproof_height_b"]
    assert unknown["ms"] is None
    assert at_start["ms"] == 0
    material = prompts[-1]["content"].splitlines()
    unknown_line = next(line for line in material if line.startswith(f"[{unknown['n']}] "))
    at_start_line = next(line for line in material if line.startswith(f"[{at_start['n']}] "))
    assert "来源[qa] 时间点未知(asr)" in unknown_line
    assert "00:00" not in unknown_line
    assert "来源[qa]00:00(asr)" in at_start_line

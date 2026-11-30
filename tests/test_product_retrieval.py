"""Product retrieval contracts, independent of live models or private data."""
import json

import pytest
from fastapi.testclient import TestClient

from reno import ask, config, db, review, storage_admin


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("RENO_DATA_DIR", str(tmp_path / "data"))
    for name, path in {"DATA": tmp_path / "data", "MEDIA": tmp_path / "media",
                       "ORIG": tmp_path / "media" / "originals", "AUDIO": tmp_path / "media" / "audio",
                       "FRAMES": tmp_path / "media" / "frames", "FRAME_CACHE": tmp_path / "frames_cache"}.items():
        monkeypatch.setattr(config, name, path)
    db.initialize()
    storage_admin.setup()
    con = db.connect()
    con.execute("INSERT INTO video_asset(video_id,title,content_sha256,files_json,imported_at) "
                "VALUES ('v','测试来源','test-sha','{}','2000-01-01')")
    for i in range(160):
        atom_id = f"a{i:03}"
        con.execute(
            """INSERT INTO knowledge_atom(id,video_id,claim,polarity,status,category,space,stage,
               dimension,conditions_json,parameters_json,exceptions,prices_json,evidence_nature)
               VALUES (?, 'v', ?, 'recommend','candidate',?,'卫生间','防水施工',?,'{}','[]',?,?, 'author_opinion')""",
            (atom_id, f"防水材料 方案甲 第{i}项", "特殊工种" if i == 159 else "防水",
             "验收质检" if i == 159 else "施工工艺", json.dumps(["不适用于松散基层"], ensure_ascii=False),
             json.dumps([{"object": "防水材料", "amount": 88, "unit": "元/桶", "includes": ["材料"]}], ensure_ascii=False)))
        con.execute("INSERT INTO evidence_ref(atom_id,video_id,modality,source_item_id,start_ms,end_ms,evidence_text) "
                    "VALUES (?,'v','asr',?,0,500,'来源原话')", (atom_id, atom_id))
    con.execute("INSERT INTO knowledge_atom(id,video_id,claim,polarity,status,conditions_json,parameters_json) "
                "VALUES ('b','v','防水材料 方案乙','recommend','candidate','{}','[]')")
    db.fts_sync_atoms(con, [r[0] for r in con.execute("SELECT id FROM knowledge_atom")])
    con.commit()
    ask._answer_cache.clear()
    from app.main import create_app
    client = TestClient(create_app())
    yield con, client
    con.close()
    ask._answer_cache.clear()


def test_filter_applies_before_retrieval_cap_and_empty_query_browses(env):
    con, client = env
    literal = client.get("/api/search", params={"q": "防水", "category": "特殊工种"}).json()
    assert [atom["id"] for atom in literal["results"]] == ["a159"]
    with con:
        con.execute("UPDATE knowledge_atom SET subject='防水', claim='复查收口和阴角' WHERE id='a159'")
        db.fts_sync_atoms(con, ["a159"])

    params = {"q": "防水", "space": "卫生间", "page_size": 100}
    first_search = client.get("/api/search", params=params).json()
    second_search = client.get("/api/search", params={**params, "page": 2}).json()
    first_ids = [atom["id"] for atom in first_search["results"]]
    second_ids = [atom["id"] for atom in second_search["results"]]
    assert len(first_ids) == 100 and first_search["has_more"] is True
    assert len(second_ids) == 60 and second_search["has_more"] is False
    assert first_search["total"] == second_search["total"] == 160
    assert len(set(first_ids + second_ids)) == 160
    assert set(first_ids + second_ids) == {f"a{i:03}" for i in range(160)}
    assert "a159" in second_ids
    repeated = client.get("/api/search", params={**params, "page": 2}).json()
    assert [atom["id"] for atom in repeated["results"]] == second_ids

    filtered = client.get("/api/search", params={**params, "category": "特殊工种"}).json()
    assert [atom["id"] for atom in filtered["results"]] == ["a159"]

    first = client.get("/api/search", params={"space": "卫生间", "page_size": 100}).json()
    second = client.get("/api/search", params={"space": "卫生间", "page_size": 100, "page": 2}).json()
    assert first["total"] == 160 and first["has_more"] is True
    assert len(second["results"]) == 60 and not second["has_more"]
    assert not ({a["id"] for a in first["results"]} & {a["id"] for a in second["results"]})


def test_search_reports_weak_material_only_for_long_low_overlap_queries(env):
    con, client = env
    # browsing without a query and a short query stay normal
    assert client.get("/api/search", params={"space": "卫生间"}).json()["material_relevance"] == "normal"
    assert client.get("/api/search", params={"q": "防水"}).json()["material_relevance"] == "normal"

    # one shared bigram out of a longer question is the weak case
    with con:
        con.execute("UPDATE knowledge_atom SET subject=NULL, claim='利率上调', reason='' WHERE id='a159'")
        db.fts_sync_atoms(con, ["a159"])
    weak = client.get("/api/search", params={"q": "贷款利率是多少"}).json()
    assert [atom["id"] for atom in weak["results"]] == ["a159"]
    assert weak["material_relevance"] == "weak"


def test_subject_only_evidence_is_found_after_a_literal_claim_match(env):
    con, client = env
    with con:
        con.execute("UPDATE knowledge_atom SET subject=?, claim=? WHERE id='a000'",
                    ("玻璃门返水", "复查时发现外侧地面存有水印。"))
        con.execute("UPDATE knowledge_atom SET subject=?, claim=?, category='特殊工种' WHERE id='a001'",
                    ("现场观察", "玻璃门返水时外侧地面可见水印。"))
        db.fts_sync_atoms(con, ["a000", "a001"])

    search = client.get("/api/search", params={"q": "玻璃门返水", "page_size": 2})

    assert search.status_code == 200
    assert [row["id"] for row in search.json()["results"]] == ["a001", "a000"]
    for category, expected in (("防水", "a000"), ("特殊工种", "a001")):
        filtered = client.get("/api/search", params={"q": "玻璃门返水", "category": category})
        assert filtered.status_code == 200
        assert [row["id"] for row in filtered.json()["results"]] == [expected]
    rejected = client.post("/api/decision", json={"atom_id": "a000", "action": "reject"})
    assert rejected.status_code == 200
    active = client.get("/api/search", params={"q": "玻璃门返水"})
    assert [row["id"] for row in active.json()["results"]] == ["a001"]


def test_paraphrased_subject_can_add_a_missing_case_without_displacing_first_match(env):
    con, client = env
    atoms = (
        ("闭水首测", "先测时沉箱的水漏干。", "a000"),
        ("闭水次测", "回访观察楼下没有新增水印。", "a001"),
        ("复查方法", "复测时把观察记录整理归档。", "a002"),
        ("初期清理", "第一次施工前确认基层清洁。", "a003"),
    )
    with con:
        con.executemany("UPDATE knowledge_atom SET subject=?, claim=? WHERE id=?", atoms)
        db.fts_sync_atoms(con, [aid for _, _, aid in atoms])

    query = "这两条闭水案例第一次水漏干与随后复测的描述是什么？"
    search = client.get("/api/search", params={"q": query, "page_size": 3})
    assert search.status_code == 200
    search_ids = [row["id"] for row in search.json()["results"]]
    assert search_ids[:2] == ["a000", "a001"]
    assert len(search_ids) == len(set(search_ids)) == 3
    for k in (1, 2, 3):
        ask_ids = [atom["id"] for atom in ask.retrieve(con, query, k=k, require_evidence=True)]
        assert ask_ids == search_ids[:k]


def test_classic_search_opens_untimed_evidence_without_seeking(env, monkeypatch):
    con, _ = env
    with con:
        con.execute("UPDATE evidence_ref SET start_ms=NULL, end_ms=NULL WHERE atom_id='a159'")
    monkeypatch.setattr(config, "_cache", {**config.DEFAULTS, "auth_token": "", "web_ui": "classic"})
    from app.main import create_app

    with TestClient(create_app()) as client:
        response = client.get("/search", params={"q": "防水"})

    assert response.status_code == 200
    assert 'href="/videos/v"' in response.text
    assert "时间点未知" in response.text
    assert 'href="/videos/v?t=0"' in response.text


def test_compare_coverage_checks_all_filtered_atoms(env):
    con, client = env
    with con:
        con.execute("UPDATE evidence_ref SET start_ms=NULL, end_ms=NULL WHERE atom_id='a159'")
    response = client.get("/api/compare", params={"items": "方案甲,方案乙"})
    assert response.status_code == 200
    side, other_side = response.json()["sides"]
    assert side["coverage_scope"] == "full_filtered_set"
    assert side["total"] == 160 and side["truncated"]
    assert "验收质检" not in side["missing_dimensions"]
    process = next(g for g in side["groups"] if g["dimension"] == "施工工艺")
    assert process["total"] == 159 and len(process["atoms"]) == 5
    assert (process["atoms"][0]["video"], process["atoms"][0]["ms"]) == ("v", 0)
    inspection = next(g for g in side["groups"] if g["dimension"] == "验收质检")["atoms"][0]
    assert (inspection["id"], inspection["video"], inspection["ms"]) == ("a159", "v", None)
    without_evidence = other_side["groups"][0]["atoms"][0]
    assert (without_evidence["id"], without_evidence["video"], without_evidence["ms"]) == ("b", None, None)

    search = client.get("/api/search", params={"q": "方案乙"})
    assert search.status_code == 200
    result = next(atom for atom in search.json()["results"] if atom["id"] == "b")
    assert result["ms"] is None


def test_answer_material_carries_exceptions_prices_and_unknown_dates(env, monkeypatch):
    messages = []
    monkeypatch.setattr(ask.llm, "chat", lambda m, **_: (messages.extend(m) or "测试回答 [1]。", "stub"))
    result = ask.ask("防水", k=1, context_snapshot={"基层": "水泥", "未定义": "应忽略"})
    assert messages, "a non-empty material set must reach the controlled model"
    assert result["degraded"] is False
    assert "budget_wait" not in result
    material = messages[-1]["content"]
    assert "不适用于松散基层" in material and '"amount":88' in material
    assert "来源发布日期:未知" in material and "2000-01-01" not in material
    assert result["context_used"] == {"基层": "水泥"}
    assert result["context_unknown"] == ["未定义"]
    assert result["refs"][0]["exceptions"] and result["refs"][0]["target_fingerprint"]
    assert result["refs"][0]["condition_match"]["status"] == "unknown"


def test_comparison_conditions_in_body_are_assessed_without_hiding_counterevidence(env):
    _, client = env
    result = client.post("/api/compare", json={"items": "方案甲,方案乙", "context_snapshot": {"空间": "厨房"}})
    assert result.status_code == 200
    row = result.json()["sides"][0]["groups"][0]["atoms"][0]
    assert row["condition_match"]["status"] == "mismatch"
    assert result.json()["sides"][0]["total"] == 160


def test_context_and_in_place_changes_invalidate_cached_answers(env, monkeypatch):
    con, _ = env
    calls = []
    monkeypatch.setattr(ask.llm, "chat", lambda messages, **_: (calls.append(messages) or "答 [1]", "stub"))
    responses = [ask.ask("防水", k=1, context_snapshot={"基层": "水泥"}),
                 ask.ask("防水", k=1, context_snapshot={"基层": "水泥"})]
    assert len(calls) == 1
    responses.append(ask.ask("防水", k=1, context_snapshot={"基层": "木板"}))
    assert len(calls) == 2
    con.execute("UPDATE knowledge_atom SET exceptions='[\"新增例外\"]' WHERE id='a000'")
    con.commit()
    responses.append(ask.ask("防水", k=1, context_snapshot={"基层": "水泥"}))
    assert len(calls) == 3
    assert all(result["degraded"] is False and "budget_wait" not in result for result in responses)


@pytest.mark.parametrize("invalid_citation", ["[0]", "[2]", "[1000]"])
def test_ask_unavailable_citation_returns_live_retrieval_and_allows_retry(env, monkeypatch, invalid_citation):
    _, client = env
    reply = iter([f"这是所有现场都适用的标准 [1] {invalid_citation}", "现有材料不足以确定通用标准。"])
    monkeypatch.setattr(ask.llm, "chat", lambda *args, **kwargs: (next(reply), "stub"))
    params = {"question": "防水", "k": 1}

    response = client.post("/api/ask", json=params)
    assert response.status_code == 200
    first = response.json()
    assert first["degraded"] is True
    assert [ref["n"] for ref in first["refs"]] == [1]
    assert first["refs"][0]["claim"] in first["answer"]
    assert invalid_citation not in first["answer"]
    assert "所有现场都适用" not in first["answer"]
    assert not ask._answer_cache

    retry = client.post("/api/ask", json=params)
    assert retry.status_code == 200
    assert retry.json()["degraded"] is False
    assert retry.json()["answer"] == "现有材料不足以确定通用标准。"


def test_rejected_atoms_are_excluded_but_review_history_is_available(env):
    con, client = env
    result = client.post("/api/decision", json={"atom_id": "a159", "action": "reject"})
    assert result.status_code == 200
    assert not client.get("/api/search", params={"category": "特殊工种"}).json()["results"]
    excluded = client.get("/api/search", params={"status": "rejected"}).json()
    assert excluded["results"][0]["id"] == "a159"
    assert client.get("/api/reviews", params={"kind": "atom", "target_id": "a159"}).json()["reviews"]
    assert db.knowledge_version(con)["kb_revision"] > 0


def test_follow_up_uses_user_context_and_never_old_assistant_claims():
    q, scope = ask.retrieval_question("那地暖呢？", [
        {"role": "user", "content": "方案甲和方案乙的防水材料"},
        {"role": "assistant", "content": "不得把这段生成结论当成新事实"}], {})
    assert "方案甲" in q and "地暖" in q and "生成结论" not in q
    assert scope == "follow_up_user_context"


def test_unclear_pronoun_requests_clarification_without_model(env, monkeypatch):
    monkeypatch.setattr(ask.llm, "chat", lambda *a, **k: pytest.fail("must not call a model"))
    result = ask.ask("那个呢？")
    assert result["retrieval_scope"] == "needs_clarification" and result["refs"] == []


class _Subjects:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, _sql, _parameters):
        return iter(self.rows)


def test_subject_overlap_rank_keeps_the_first_hit_and_promoted_order():
    hits = ["a", "c", "b", "d"]
    subjects = _Subjects([("a", "无关主题"), ("b", "瓷砖空鼓判断"), ("c", "空鼓处理"), ("d", "层高")])
    # 首位是既有 FTS 第一名，重排不允许把它挤下去；b 与查询共享三个词组，c 两个。
    assert ask._rerank_by_subject(subjects, hits, 0, "瓷砖空鼓怎么处理？", set()) == ["a", "b", "c", "d"]
    # 已由精确主题推上来的原子保持在前，不被后续重叠挤到后面。
    assert ask._rerank_by_subject(subjects, hits, 0, "瓷砖空鼓怎么处理？", {"d"}) == ["a", "d", "b", "c"]
    # 短语命中区不参与重排，其后的原子仍按重叠度排。
    assert ask._rerank_by_subject(subjects, ["p", "a", "c", "b"], 1, "瓷砖空鼓怎么处理？", set()) == ["p", "b", "c", "a"]


def test_subject_overlap_rank_does_not_invent_a_subject_or_reorder_without_query():
    hits = ["a", "b", "c"]
    subjects = _Subjects([("a", None), ("b", "瓷砖空鼓判断"), ("c", "空鼓")])
    assert ask._rerank_by_subject(subjects, hits, 0, "", set()) == ["a", "b", "c"]
    assert ask._rerank_by_subject(subjects, ["a", "c", "b"], 0, "空鼓", set()) == ["a", "c", "b"]


def test_retrieve_routes_hits_through_the_subject_overlap_rank(env, monkeypatch):
    con, client = env
    seen = {}
    original = ask._rerank_by_subject

    def spy(connection, hits, phrase_count, question, promoted, atoms=None):
        seen["call"] = (list(hits), phrase_count, question, set(promoted), atoms)
        return original(connection, hits, phrase_count, question, promoted, atoms)

    monkeypatch.setattr(ask, "_rerank_by_subject", spy)
    assert ask.retrieve(con, "防水材料", k=5)
    hits, phrase_count, question, promoted, atoms = seen["call"]
    assert question == "防水材料" and hits
    assert type(phrase_count) is int and type(promoted) is set
    assert isinstance(atoms, dict) and hits[0] in atoms

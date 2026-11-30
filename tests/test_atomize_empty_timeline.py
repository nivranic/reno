"""An empty timeline must fail with a readable reason, not just a code."""
import json

import pytest

from reno import atomize, config, db, pipeline, storage_admin


def make_library(tmp_path, monkeypatch):
    root = tmp_path / "lib"
    db.initialize(root / "data" / "reno.db")
    storage_admin.initialize(storage_admin.profile(
        database=root / "data" / "reno.db", media=root / "media",
        reports=root / "generated", checkpoints=root / "sync-checkpoints"))
    monkeypatch.setattr(config, "DATA", root / "data")
    monkeypatch.setattr(config, "MEDIA", root / "media")
    monkeypatch.setattr(config, "_cache", {**config.DEFAULTS, "auth_token": ""})
    con = db.connect()
    con.execute("INSERT INTO video_asset(video_id,title,content_sha256,source_url,files_json,duration_ms) "
                "VALUES('BVsilent','纯音乐样本','silent-sha','https://www.bilibili.com/video/BVsilent','{}',212000)")
    # Pretend media/asr/ocr/vlm already finished so the pipeline goes straight
    # to atomize and never touches the network or a model.
    for step in ("media", "asr", "ocr", "vlm"):
        con.execute("INSERT INTO meta(key,value) VALUES(?,?)", (f"step:BVsilent:{step}", db.now()))
    con.commit()
    con.close()
    return root


def test_error_keeps_the_code_and_adds_a_reason():
    error = atomize.AtomizeError("ATOMIZE_EMPTY_TIMELINE")
    assert error.code == "ATOMIZE_EMPTY_TIMELINE"
    assert str(error).startswith("ATOMIZE_EMPTY_TIMELINE：")
    assert "文字素材" in str(error)
    assert str(atomize.AtomizeError("SOMETHING_NEW")) == "SOMETHING_NEW"


def test_pipeline_reports_the_empty_timeline_in_words(tmp_path, monkeypatch):
    make_library(tmp_path, monkeypatch)
    result = pipeline.run_video("BVsilent")
    assert result["atomize"].startswith("ERROR:")
    assert "ATOMIZE_EMPTY_TIMELINE" in result["atomize"]
    assert "文字素材" in result["atomize"]
    con = db.connect()
    try:
        assert con.execute("SELECT status FROM video_asset WHERE video_id='BVsilent'").fetchone()[0] == "error"
        detail = con.execute("SELECT detail FROM processing_run WHERE step='atomize'").fetchone()[0]
    finally:
        con.close()
    assert json.loads(json.dumps(detail, ensure_ascii=False)).startswith("ATOMIZE_EMPTY_TIMELINE")
    assert "文字素材" in detail

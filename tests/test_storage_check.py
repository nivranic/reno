"""storage-status --detail names each root's readiness without changing a file."""
import json
import os

import pytest

from reno import cli, db, storage_admin, storage_lifecycle as lifecycle


def arguments(root):
    return ["--db", str(root / "data/reno.db"), "--media", str(root / "media"),
            "--reports", str(root / "generated"), "--checkpoints", str(root / "sync-checkpoints")]


def make_library(root):
    db.initialize(root / "data" / "reno.db")
    storage_admin.initialize(storage_admin.profile(
        database=root / "data" / "reno.db", media=root / "media",
        reports=root / "generated", checkpoints=root / "sync-checkpoints"))


def test_detail_reports_every_root_and_changes_nothing(tmp_path, capsys):
    root = tmp_path / "lib"
    make_library(root)
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in root.rglob("*") if path.is_file()}
    assert cli.main(["storage-status", *arguments(root), "--detail"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == "ok"
    assert [item["root"] for item in report["roots"]] == [
        str(root / "data"), str(root / "generated"), str(root / "media"), str(root / "sync-checkpoints")]
    assert all(item["marker"] and item["content_ok"] for item in report["roots"])
    assert report["fix"] == []
    assert before == {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in root.rglob("*") if path.is_file()}


def test_default_output_stays_the_short_status(tmp_path, capsys):
    root = tmp_path / "lib"
    make_library(root)
    assert cli.main(["storage-status", *arguments(root)]) == 0
    assert json.loads(capsys.readouterr().out) == {"initialized": True}


def test_missing_marker_is_named_per_root(tmp_path, capsys):
    root = tmp_path / "lib"
    make_library(root)
    (root / "media" / lifecycle.LOCK_NAME).unlink()
    assert cli.main(["storage-status", *arguments(root), "--detail"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] != "ok"
    assert report["fix"] == []
    assert "storage-init" in report["advice"]
    media = [item for item in report["roots"] if item["root"] == str(root / "media")]
    assert media and media[0]["marker"] is False and media[0]["content_ok"] is None


@pytest.mark.skipif(os.name == "nt", reason="mode bits are what a cross-platform copy breaks")
def test_posix_wide_marker_mode_is_named_with_the_exact_command(tmp_path, capsys):
    root = tmp_path / "lib"
    make_library(root)
    marker = root / "data" / lifecycle.LOCK_NAME
    os.chmod(marker, 0o666)
    assert cli.main(["storage-status", *arguments(root), "--detail"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == "STORAGE_UNSAFE_PATH"
    data = [item for item in report["roots"] if item["root"] == str(root / "data")][0]
    assert data["mode"] == "0o666" and data["mode_ok"] is False and data["content_ok"] is True
    assert report["fix"] == ["chmod 600 " + str(marker)]
    os.chmod(marker, 0o600)
    assert cli.main(["storage-status", *arguments(root), "--detail"]) == 0
    assert json.loads(capsys.readouterr().out)["fix"] == []

@pytest.mark.skipif(os.name == "nt", reason="mode bits are what a cross-platform copy breaks")
def test_app_startup_names_the_repair_command_when_the_guard_rejects(tmp_path, monkeypatch, capsys):
    root = tmp_path / "lib"
    make_library(root)
    os.chmod(root / "data" / lifecycle.LOCK_NAME, 0o666)
    from reno import config
    monkeypatch.setattr(config, "DATA", root / "data")
    monkeypatch.setattr(config, "MEDIA", root / "media")
    from starlette.testclient import TestClient
    from app.main import create_app
    with pytest.raises(lifecycle.StorageLifecycleError):
        with TestClient(create_app()):
            pass
    assert "reno storage-status --detail" in capsys.readouterr().err

"""Local library backup and its verification."""
import json

import pytest

from reno import backup, cli, config, db


def make_library(tmp_path, monkeypatch):
    root = tmp_path / "lib"
    monkeypatch.setattr(config, "DATA", root / "data")
    monkeypatch.setattr(config, "MEDIA", root / "media")
    db.initialize()
    con = db.connect()
    con.execute("INSERT INTO video_asset(video_id,title,content_sha256,source_url,files_json) "
                "VALUES('BVbackup','备份样本','backup-sha','https://www.bilibili.com/video/BVbackup','{}')")
    con.execute("INSERT INTO knowledge_atom(id,video_id,claim,conditions_json,parameters_json,"
                "evidence_nature,exceptions) VALUES('backup-atom','BVbackup','先做闭水试验','{}','[]',"
                "'author_opinion','[]')")
    con.commit()
    con.close()
    return root


def test_backup_copies_a_consistent_database_and_verifies(tmp_path, monkeypatch):
    root = make_library(tmp_path, monkeypatch)
    monkeypatch.setenv("RENO_DATA_DIR", str(root / "data"))
    out = tmp_path / "backup"
    manifest = backup.create(out)
    assert manifest["integrity"] == "ok"
    assert manifest["counts"]["knowledge_atom"] == 1
    assert manifest["fts"] is True
    assert (out / backup.DATABASE).is_file()
    assert backup.verify(out)["ok"] is True
    # verifying must not leave SQLite sidecars in the backup directory
    assert sorted(path.name for path in out.iterdir()) == sorted([backup.DATABASE, backup.MANIFEST])


def test_backup_does_not_touch_the_source(tmp_path, monkeypatch):
    root = make_library(tmp_path, monkeypatch)
    source = root / "data" / "reno.db"
    before = (source.stat().st_size, source.stat().st_mtime_ns)
    files_before = {path.name for path in (root / "data").iterdir()}
    backup.create(tmp_path / "backup")
    assert (source.stat().st_size, source.stat().st_mtime_ns) == before
    # SQLite may leave empty -wal/-shm sidecars next to a WAL database; nothing else.
    assert {path.name for path in (root / "data").iterdir()} <= files_before | {"reno.db-wal", "reno.db-shm"}


def test_backup_refuses_a_non_empty_target_without_force(tmp_path, monkeypatch):
    make_library(tmp_path, monkeypatch)
    out = tmp_path / "backup"
    out.mkdir()
    (out / "something.txt").write_text("x", encoding="utf-8")
    with pytest.raises(FileExistsError):
        backup.create(out)
    backup.create(out, force=True)
    assert backup.verify(out)["ok"] is True


def test_verify_reports_a_tampered_copy(tmp_path, monkeypatch):
    make_library(tmp_path, monkeypatch)
    out = tmp_path / "backup"
    backup.create(out)
    target = out / backup.DATABASE
    raw = bytearray(target.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    target.write_bytes(bytes(raw))
    result = backup.verify(out)
    assert result["ok"] is False
    assert any("sha256" in problem for problem in result["problems"])


def test_verify_rejects_a_directory_without_a_manifest(tmp_path):
    with pytest.raises(FileNotFoundError):
        backup.verify(tmp_path / "nope")


def test_backup_can_include_media(tmp_path, monkeypatch):
    root = make_library(tmp_path, monkeypatch)
    media = root / "media"
    (media / "audio").mkdir(parents=True)
    (media / "audio" / "a.m4a").write_bytes(b"audio-bytes")
    out = tmp_path / "backup"
    manifest = backup.create(out, include_media=True)
    assert manifest["media"]["files"] == 1 and manifest["media"]["bytes"] == 11
    assert backup.verify(out)["ok"] is True


def test_cli_backup_and_verify(tmp_path, monkeypatch, capsys):
    root = make_library(tmp_path, monkeypatch)
    monkeypatch.setenv("RENO_DATA_DIR", str(root / "data"))
    out = tmp_path / "backup"
    assert cli.main(["backup", "--out", str(out), "--db", str(root / "data" / "reno.db")]) == 0
    assert json.loads(capsys.readouterr().out)["integrity"] == "ok"
    assert cli.main(["backup-verify", "--out", str(out)]) == 0
    assert cli.main(["backup-verify", "--out", str(tmp_path / "missing")]) == 1




def test_restore_into_an_empty_directory(tmp_path, monkeypatch):
    make_library(tmp_path, monkeypatch)
    out = tmp_path / "backup"
    manifest = backup.create(out)
    target = tmp_path / "restored"
    result = backup.restore(out, target)
    assert result["counts"] == manifest["counts"]
    assert result["meta"]["library_id"] == manifest["meta"]["library_id"]
    assert result["replaced"] is None
    assert sorted(path.name for path in target.iterdir()) == [backup.DATABASE]


def test_restore_refuses_to_overwrite_without_force(tmp_path, monkeypatch):
    make_library(tmp_path, monkeypatch)
    out = tmp_path / "backup"
    backup.create(out)
    target = tmp_path / "restored"
    target.mkdir()
    (target / backup.DATABASE).write_bytes(b"old-database")
    with pytest.raises(FileExistsError):
        backup.restore(out, target)
    assert (target / backup.DATABASE).read_bytes() == b"old-database"
    result = backup.restore(out, target, force=True)
    assert result["replaced"] and "before-restore" in result["replaced"]
    assert backup.read_meta(target / backup.DATABASE)["integrity"] == "ok"


def test_restore_rejects_a_tampered_backup(tmp_path, monkeypatch):
    make_library(tmp_path, monkeypatch)
    out = tmp_path / "backup"
    backup.create(out)
    target_file = out / backup.DATABASE
    raw = bytearray(target_file.read_bytes())
    raw[0] ^= 0xFF
    target_file.write_bytes(bytes(raw))
    with pytest.raises(RuntimeError, match="校验"):
        backup.restore(out, tmp_path / "restored")


def test_restore_copies_media_when_the_backup_has_it(tmp_path, monkeypatch):
    root = make_library(tmp_path, monkeypatch)
    (root / "media" / "audio").mkdir(parents=True)
    (root / "media" / "audio" / "a.m4a").write_bytes(b"audio-bytes")
    out = tmp_path / "backup"
    backup.create(out, include_media=True)
    target = tmp_path / "restored"
    result = backup.restore(out, target, media=tmp_path / "restored-media")
    assert result["media"]["files"] == 1 and result["media"]["bytes"] == 11
    assert (tmp_path / "restored-media" / "audio" / "a.m4a").read_bytes() == b"audio-bytes"


def test_cli_restore(tmp_path, monkeypatch, capsys):
    make_library(tmp_path, monkeypatch)
    out = tmp_path / "backup"
    assert cli.main(["backup", "--out", str(out)]) == 0
    capsys.readouterr()
    target = tmp_path / "restored"
    assert cli.main(["restore", "--from", str(out), "--out", str(target)]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["knowledge_atom"] == 1
    assert cli.main(["restore", "--from", str(out), "--out", str(target)]) == 1

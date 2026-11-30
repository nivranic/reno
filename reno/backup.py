"""Local library backup: one consistent SQLite snapshot plus an optional media copy.

A single-machine install has one irreplaceable file (`data/reno.db`) and an
expensive one (`media/`). `create()` reads the database through SQLite's own
backup API so a running server never yields a torn copy, and records enough
facts for `verify()` to prove the copy is usable before anyone deletes anything.

Opening a WAL database read-only may leave empty `-wal`/`-shm` sidecars next to
it; the database file itself is never modified.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config

MANIFEST = "backup-manifest.json"
DATABASE = "reno.db"
TABLES = ("video_asset", "knowledge_atom", "evidence_ref")
MEDIA_MARKER = "media"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _readonly(path: Path) -> sqlite3.Connection:
    # A finished backup has no pending WAL, so `immutable` keeps SQLite from
    # leaving -wal/-shm sidecars in the directory the user just created.
    wal = path.with_name(path.name + "-wal")
    pending = wal.exists() and wal.stat().st_size > 0
    uri = "file:%s?mode=ro" % path.as_posix() + ("" if pending else "&immutable=1")
    return sqlite3.connect(uri, uri=True)


def read_meta(path: Path) -> dict:
    with _readonly(path) as con:
        values = dict(con.execute(
            "SELECT key,value FROM meta WHERE key IN ('library_id','library_epoch','kb_revision',"
            "'migration_version')"))
        counts = {table: con.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0]
                  for table in TABLES}
        fts = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='atom_fts'").fetchone()[0] == 1
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        foreign = len(con.execute("PRAGMA foreign_key_check").fetchall())
    return {"meta": values, "counts": counts, "fts": fts, "integrity": integrity,
            "foreign_key_violations": foreign}


def create(out: Path, *, database: Path | None = None, media: Path | None = None,
           include_media: bool = False, force: bool = False) -> dict:
    source = Path(database or config.db_path())
    if not source.is_file():
        raise FileNotFoundError(f"没有可备份的数据库：{source}（先运行 reno init-db 或指定 --db）")
    out = Path(out)
    if out.exists() and any(out.iterdir()) and not force:
        raise FileExistsError(f"备份目标不是空目录：{out}（换一个目录或加 --force）")
    out.mkdir(parents=True, exist_ok=True)
    target = out / DATABASE
    with sqlite3.connect("file:%s?mode=ro" % source.as_posix(), uri=True) as source_con:
        with sqlite3.connect(target) as target_con:
            source_con.backup(target_con)
    receipt = read_meta(target)
    if receipt["integrity"] != "ok" or receipt["foreign_key_violations"]:
        raise RuntimeError(f"备份副本未通过完整性检查：{receipt['integrity']}，"
                           f"外键问题 {receipt['foreign_key_violations']} 条")
    manifest = {
        "format": 1,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": str(source),
        "database": {"name": DATABASE, "bytes": target.stat().st_size, "sha256": sha256(target)},
        **receipt,
        "media": None,
    }
    if include_media:
        origin = Path(media or config.MEDIA)
        copied = {"files": 0, "bytes": 0}
        if origin.is_dir():
            destination = out / MEDIA_MARKER
            shutil.copytree(origin, destination, dirs_exist_ok=True)
            for path in destination.rglob("*"):
                if path.is_file():
                    copied["files"] += 1
                    copied["bytes"] += path.stat().st_size
        manifest["media"] = {"name": MEDIA_MARKER, "source": str(origin), **copied}
    (out / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def verify(out: Path) -> dict:
    out = Path(out)
    manifest_path = out / MANIFEST
    if not manifest_path.is_file():
        raise FileNotFoundError(f"不是 reno 备份目录（缺少 {MANIFEST}）：{out}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    target = out / manifest["database"]["name"]
    problems = []
    if not target.is_file():
        problems.append("数据库文件缺失")
    else:
        if target.stat().st_size != manifest["database"]["bytes"]:
            problems.append("数据库大小与清单不符")
        if sha256(target) != manifest["database"]["sha256"]:
            problems.append("数据库 sha256 与清单不符")
        if not problems:
            receipt = read_meta(target)
            if receipt["integrity"] != "ok":
                problems.append(f"integrity_check={receipt['integrity']}")
            if receipt["foreign_key_violations"]:
                problems.append(f"外键问题 {receipt['foreign_key_violations']} 条")
            if [receipt["counts"][name] for name in TABLES] != [manifest["counts"][name] for name in TABLES]:
                problems.append("表行数与清单不符")
            if receipt["fts"] is not manifest["fts"]:
                problems.append("全文索引缺失或与清单不符")
            if receipt["meta"].get("library_id") != manifest["meta"].get("library_id"):
                problems.append("library_id 与清单不符")
    media = manifest.get("media")
    if media:
        folder = out / media["name"]
        files = [path for path in folder.rglob("*") if path.is_file()] if folder.is_dir() else []
        if len(files) != media["files"] or sum(path.stat().st_size for path in files) != media["bytes"]:
            problems.append("媒体文件数量或字节数与清单不符")
    return {"ok": not problems, "problems": problems, "manifest": manifest}


def restore(source: Path, out: Path, *, media: Path | None = None, force: bool = False) -> dict:
    """Copy a verified backup into a data directory, never overwriting silently."""
    source = Path(source)
    receipt = verify(source)
    if not receipt["ok"]:
        raise RuntimeError("备份未通过校验：" + "；".join(receipt["problems"]))
    manifest = receipt["manifest"]
    out = Path(out)
    target = out / manifest["database"]["name"]
    replaced = None
    if target.exists():
        if not force:
            raise FileExistsError(f"目标已有数据库：{target}（换一个目录、先移走它，或加 --force 保留旧库副本）")
        replaced = target.with_name(f"{target.name}.before-restore-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}")
        target.replace(replaced)
    out.mkdir(parents=True, exist_ok=True)
    staging = out / (manifest["database"]["name"] + ".restoring")
    shutil.copyfile(source / manifest["database"]["name"], staging)
    if sha256(staging) != manifest["database"]["sha256"]:
        staging.unlink(missing_ok=True)
        raise RuntimeError("复制后的数据库与清单 sha256 不符，已中止")
    staging.replace(target)
    settled = read_meta(target)
    if settled["integrity"] != "ok" or [settled["counts"][name] for name in TABLES] != \
            [manifest["counts"][name] for name in TABLES]:
        raise RuntimeError("恢复后的数据库未通过校验")
    media_result = None
    if manifest.get("media"):
        destination = Path(media or config.MEDIA)
        shutil.copytree(source / manifest["media"]["name"], destination, dirs_exist_ok=True)
        files = [path for path in destination.rglob("*") if path.is_file()]
        media_result = {"path": str(destination), "files": len(files),
                        "bytes": sum(path.stat().st_size for path in files),
                        "expected_files": manifest["media"]["files"],
                        "expected_bytes": manifest["media"]["bytes"]}
    return {"format": 1, "source": str(source), "out": str(out),
            "database": {"path": str(target), **manifest["database"]},
            "meta": settled["meta"], "counts": settled["counts"], "fts": settled["fts"],
            "replaced": None if replaced is None else str(replaced), "media": media_result}

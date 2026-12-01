"""Smoke-test the built delivery candidate in an isolated Home library.

Runs the candidate's own `reno init-db`, then serves the candidate app with
uvicorn on a loopback port, checks every dist member over real HTTP, checks the
token gate/search, stops the server, and reads SQLite integrity/foreign keys.

Usage: python scripts/smoke_candidate.py <candidate-dir>
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time

import httpx

HERE = Path(__file__).resolve().parent
if len(sys.argv) < 2:
    raise SystemExit(f"usage: python {Path(__file__).name} <candidate-dir>")
CANDIDATE = Path(sys.argv[1]).resolve()
TOKEN = "candidate-smoke-token"
ROOT = Path(os.environ.get("TEMP", r"C:\rt")) / ("reno-cand-smoke-" + str(os.getpid()))
SOURCE, HOME = ROOT / "source", ROOT / "home"


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def extract_and_verify(archive: Path, destination: Path, manifest: dict) -> dict:
    with tarfile.open(archive) as tar:
        members = {member.name: member for member in tar.getmembers() if member.isfile()}
        if set(members) != set(manifest):
            raise SystemExit("member set mismatch for %s" % archive.name)
        destination.mkdir(parents=True, exist_ok=True)
        for name, member in members.items():
            raw = tar.extractfile(member).read()
            expected = manifest[name]
            expected_sha = expected["sha256"] if isinstance(expected, dict) else expected
            if sha256(raw) != expected_sha:
                raise SystemExit("content mismatch for %s" % name)
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
    return {"members": len(members), "archive_sha256": sha256(archive.read_bytes())}


def main() -> int:
    shutil.rmtree(ROOT, ignore_errors=True)
    SOURCE.mkdir(parents=True)
    HOME.mkdir(parents=True)
    production_manifest = json.loads((CANDIDATE / "production-manifest.json").read_text())
    dist_manifest = json.loads((CANDIDATE / "dist-manifest.json").read_text())
    production = extract_and_verify(CANDIDATE / "production.tar.gz", SOURCE, production_manifest)
    frontend = extract_and_verify(CANDIDATE / "frontend-dist.tgz", SOURCE / "frontend/dist",
                                  dist_manifest)
    config_path = HOME / "config.json"
    config_path.write_text(json.dumps({"auth_token": TOKEN, "sync_token": ""}))
    environment = dict(os.environ)
    environment["RENO_DATA_DIR"] = str(HOME / "data")
    environment["RENO_CONFIG_FILE"] = str(config_path)
    environment.pop("RENO_QA_ROOT", None)
    os.environ.update(environment)

    initialized = subprocess.run([sys.executable, "-m", "reno", "init-db"], cwd=SOURCE,
                                 env=environment, capture_output=True, text=True, timeout=180)
    if initialized.returncode != 0:
        print(initialized.stdout[-2000:], initialized.stderr[-2000:])
        return 1
    database = HOME / "data" / "reno.db"
    # Every production module the CLI imports must be inside the archive; a
    # module added after the frozen input list is how 0d035dd shipped broken.
    inspected = subprocess.run([sys.executable, "-m", "reno", "storage-status", "--detail"],
                               cwd=SOURCE, env=environment, capture_output=True, text=True,
                               timeout=180)
    if "traceback" in (inspected.stderr or "").lower():
        print(inspected.stdout[-2000:], inspected.stderr[-2000:])
        return 1

    sys.path.insert(0, str(SOURCE))
    from app.main import create_app  # noqa: E402  (candidate copy, after env)
    import uvicorn  # noqa: E402

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port,
                                           log_level="warning", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = "http://127.0.0.1:%d" % port
    result = {
        "status": "failed",
        "release_commit": json.loads((CANDIDATE / "result.json").read_text())["release_commit"],
        "production": production,
        "frontend": frontend,
        "init_db_exit": initialized.returncode,
        "storage_status_detail_exit": inspected.returncode,
        "python": sys.version.split()[0],
    }
    try:
        with httpx.Client(base_url=base, trust_env=False, timeout=10.0) as client:
            deadline = time.monotonic() + 60
            while True:
                try:
                    anonymous = client.get("/api/health")
                    break
                except httpx.TransportError:
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.2)
            result["anonymous_http"] = anonymous.status_code
            authorized = client.get("/api/health", headers={"X-Reno-Token": TOKEN})
            result["health_http"] = authorized.status_code
            result["health_ok"] = bool(authorized.json().get("ok")) if authorized.status_code == 200 else False
            result["token_gate"] = anonymous.status_code == 401 and authorized.status_code == 200
            served, mismatched = 0, []
            for name in sorted(dist_manifest):
                path = "/" + name if name != "index.html" else "/"
                response = client.get(path)
                if response.status_code != 200:
                    mismatched.append((name, response.status_code))
                    continue
                if sha256(response.content) != dist_manifest[name]:
                    mismatched.append((name, "sha256"))
                    continue
                served += 1
            result["http_dist_members"] = served
            result["dist_mismatches"] = mismatched
            search = client.get("/api/search", params={"q": "test", "limit": 5},
                                headers={"X-Reno-Token": TOKEN})
            result["search_http"] = search.status_code
            reports = client.get("/api/reports", headers={"X-Reno-Token": TOKEN})
            result["reports_http"] = reports.status_code
        server.should_exit = True
        thread.join(20)
        # The lifespan created the roots, so the same packaged command must now
        # find a healthy library (exit 0) instead of only "not initialized".
        settled = subprocess.run([sys.executable, "-m", "reno", "storage-status", "--detail"],
                                 cwd=SOURCE, env=environment, capture_output=True, text=True,
                                 timeout=180)
        result["storage_status_after_start_exit"] = settled.returncode
        result["shutdown"] = {"graceful": not thread.is_alive(), "listener_closed": None}
        if thread.is_alive():
            result["status"] = "failed"
        else:
            with socket.socket() as probe:
                probe.settimeout(1.0)
                result["shutdown"]["listener_closed"] = probe.connect_ex(("127.0.0.1", port)) != 0
        with sqlite3.connect("file:%s?mode=ro" % database, uri=True) as connection:
            result["integrity"] = connection.execute("PRAGMA integrity_check").fetchone()[0]
            result["foreign_key_violations"] = len(
                connection.execute("PRAGMA foreign_key_check").fetchall())
            row = connection.execute(
                "SELECT value FROM meta WHERE key='migration_version'").fetchone()
            result["migration_version"] = None if row is None else row[0]
        result["database_bytes"] = database.stat().st_size
        result["status"] = "passed" if (
            result["anonymous_http"] == 401 and result["health_http"] == 200
            and result["health_ok"] and result["http_dist_members"] == len(dist_manifest)
            and not result["dist_mismatches"] and result["integrity"] == "ok"
            and result["foreign_key_violations"] == 0
            and result["storage_status_after_start_exit"] == 0
            and result["shutdown"]["graceful"] and result["shutdown"]["listener_closed"]
        ) else "failed"
    finally:
        if thread.is_alive():
            server.should_exit = True
            thread.join(10)
        (CANDIDATE / "smoke.json").write_text(json.dumps(result, indent=2, sort_keys=True))
        print(json.dumps(result, indent=2, sort_keys=True))
        shutil.rmtree(ROOT, ignore_errors=True)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())



"""Real import API + worker smoke for the built delivery candidate.

Extracts the candidate package into a short-path isolated root, creates a
candidate Home library with its own `reno init-db`, serves the candidate app
and runs the candidate worker in-process, then drives the real HTTP import
endpoint with a synthetic yt-dlp stand-in:

* two platform metadata failures must surface the fixed retry guidance
* the same request_id and link must replay the same task (no new row)
* the same request_id with another link must be rejected with 409
* an explicit retry of a failed task must be accepted with 202

It then reads the job/task_request rows, SQLite integrity and foreign keys,
stops the worker and server, and checks the lease and listener are released.

Usage: python scripts/smoke_import_worker.py <candidate-dir>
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
import uuid

import httpx

HERE = Path(__file__).resolve().parent
if len(sys.argv) < 2:
    raise SystemExit(f"usage: python {Path(__file__).name} <candidate-dir>")
CANDIDATE = Path(sys.argv[1]).resolve()
TOKEN = "candidate-import-token"
ROOT = Path(os.environ.get("TEMP", r"C:\rt")) / ("reno-cand-import-" + str(os.getpid()))
SOURCE, HOME = ROOT / "source", ROOT / "home"

DOUYIN = "https://www.douyin.com/video/7708980611465137444"
XHS = "https://www.xiaohongshu.com/explore/6aa7a3f600000000110335f8?xsec_token=SYNTHETIC&xsec_source=pc_share"
DOUYIN_HINT = "抖音未返回视频详情。请检查原链接和本机配置的抖音 Cookie 后重试。"
XHS_HINT = "小红书未返回可下载视频。请确认笔记含有视频，并使用平台生成的完整分享链接重试。"
SYNTHETIC = {
    "douyin": ("1", "ERROR: [Douyin] 7708980611465137444: Fresh cookies (not necessarily logged in) are needed\n",
               DOUYIN_HINT),
    "xiaohongshu": ("1", "ERROR: [XiaoHongShu] 6aa7a3f600000000110335f8: No video formats found\n", XHS_HINT),
}


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def cleanup_root() -> dict:
    """Retry the disposable Home removal; SQLite handles may need a few beats."""
    for attempt in range(10):
        shutil.rmtree(ROOT, ignore_errors=True)
        if not ROOT.exists():
            return {"removed": True, "attempts": attempt + 1, "leftover_bytes": 0}
        time.sleep(0.3)
    leftover = sum(path.stat().st_size for path in ROOT.rglob("*") if path.is_file())
    return {"removed": False, "attempts": 10, "leftover_bytes": leftover}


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


def install_synthetic_downloader() -> dict:
    """Replace the candidate's yt-dlp call with fixed platform metadata errors."""
    from types import SimpleNamespace
    from urllib.parse import urlsplit
    from reno import ingest as candidate_ingest

    calls = []

    def fake_ytdlp(*args):
        url = next((value for value in args
                    if isinstance(value, str) and value.startswith(("http://", "https://"))), "")
        host = (urlsplit(url).hostname or "").lower()
        for platform, (code, stderr, _hint) in SYNTHETIC.items():
            if platform in host:
                calls.append({"platform": platform, "argv": len(args), "url": url})
                return SimpleNamespace(returncode=int(code), stdout="", stderr=stderr)
        calls.append({"platform": "unexpected", "argv": len(args), "url": url})
        raise AssertionError("synthetic downloader received an unexpected URL: %r" % url)

    candidate_ingest._ytdlp = fake_ytdlp
    return {"calls": calls}


def wait_task(client: httpx.Client, task_id: int, timeout: float = 180.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        response = client.get("/api/tasks", params={"limit": 50}, headers={"X-Reno-Token": TOKEN})
        if response.status_code != 200:
            raise AssertionError("task listing failed: %s" % response.status_code)
        for task in response.json()["tasks"]:
            if task["task_id"] == task_id:
                last = task
                if task["status"] in ("failed", "done"):
                    return task
        time.sleep(0.2)
    raise AssertionError("task %s did not finish: %r" % (task_id, last))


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

    sys.path.insert(0, str(SOURCE))
    from app.main import create_app  # noqa: E402  (candidate copy, after env)
    from reno import worker as candidate_worker  # noqa: E402
    import uvicorn  # noqa: E402

    synthetic = install_synthetic_downloader()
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
        "python": sys.version.split()[0],
        "imports": [],
        "idempotency": {},
        "retry": {},
        "synthetic": synthetic,
    }
    headers = {"X-Reno-Token": TOKEN}
    try:
        with httpx.Client(base_url=base, trust_env=False, timeout=30.0) as client:
            deadline = time.monotonic() + 60
            while True:
                try:
                    client.get("/api/health")
                    break
                except httpx.TransportError:
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.2)

            def do_import(url: str, request_id: str) -> httpx.Response:
                return client.post("/api/import", headers=headers,
                                   json={"url": url, "request_id": request_id})

            for platform, url, hint in (("douyin", DOUYIN, DOUYIN_HINT),
                                        ("xiaohongshu", XHS, XHS_HINT)):
                request_id = str(uuid.uuid4())
                response = do_import(url, request_id)
                entry = {"platform": platform, "request_id": request_id,
                         "http": response.status_code, "body": response.json()}
                if response.status_code == 202:
                    task = wait_task(client, entry["body"]["task_id"])
                    entry.update({"task_status": task["status"], "error": task["error"],
                                  "can_retry": task["can_retry"]})
                    entry["hint_matches"] = task["error"] == hint
                result["imports"].append(entry)

            first = result["imports"][0]
            first_request = first["request_id"]
            first_task = first["body"]["task_id"]
            replay = do_import(DOUYIN, first_request)
            result["idempotency"]["replay_http"] = replay.status_code
            result["idempotency"]["replay_same_task"] = replay.json().get("task_id") == first_task
            conflict = do_import(XHS, first_request)
            result["idempotency"]["changed_params_http"] = conflict.status_code
            result["idempotency"]["changed_params_code"] = conflict.json().get("code")
            retry = client.post("/api/jobs/%d/retry" % first_task, headers=headers,
                                json={"request_id": str(uuid.uuid4())})
            result["retry"]["http"] = retry.status_code
            if retry.status_code == 202:
                retried = wait_task(client, retry.json()["task_id"])
                result["retry"].update({"task_id": retried["task_id"],
                                        "task_status": retried["status"],
                                        "error": retried["error"],
                                        "hint_matches": retried["error"] == DOUYIN_HINT})
        candidate_worker.stop_running(timeout=20)
        result["worker_stopped"] = True
        server.should_exit = True
        thread.join(30)
        result["shutdown"] = {"graceful": not thread.is_alive(), "listener_closed": None}
        if not thread.is_alive():
            with socket.socket() as probe:
                probe.settimeout(1.0)
                result["shutdown"]["listener_closed"] = probe.connect_ex(("127.0.0.1", port)) != 0
        with sqlite3.connect("file:%s?mode=ro" % database, uri=True) as connection:
            connection.row_factory = sqlite3.Row
            jobs = [dict(row) for row in connection.execute(
                "SELECT job_id,kind,status,error,attempts,scope_key FROM job ORDER BY job_id")]
            receipts = [dict(row) for row in connection.execute(
                "SELECT request_id,job_id FROM task_request ORDER BY job_id")]
            lease = [dict(row) for row in connection.execute(
                "SELECT scope,owner_id,lease_until FROM worker_lease")]
            result["database"] = {
                "jobs": jobs,
                "job_count": len(jobs),
                "receipt_count": len(receipts),
                "receipts": receipts,
                "worker_lease": lease,
                "integrity": connection.execute("PRAGMA integrity_check").fetchone()[0],
                "foreign_key_violations": len(connection.execute("PRAGMA foreign_key_check").fetchall()),
                "migration_version": (connection.execute(
                    "SELECT value FROM meta WHERE key='migration_version'").fetchone() or [None])[0],
            }
        result["status"] = "passed" if (
            result["init_db_exit"] == 0
            and len(result["imports"]) == 2
            and all(item.get("http") == 202 and item.get("hint_matches") for item in result["imports"])
            and result["idempotency"].get("replay_http") == 202
            and result["idempotency"].get("replay_same_task")
            and result["idempotency"].get("changed_params_http") == 409
            and result["idempotency"].get("changed_params_code") == "IDEMPOTENCY_KEY_REUSED"
            and result["retry"].get("http") == 202
            and result["retry"].get("hint_matches")
            and result["database"]["job_count"] == 3
            and result["database"]["receipt_count"] == 3
            and result["database"]["integrity"] == "ok"
            and result["database"]["foreign_key_violations"] == 0
            and all(row["owner_id"] is None for row in result["database"]["worker_lease"])
            and result["shutdown"]["graceful"] and result["shutdown"]["listener_closed"]
        ) else "failed"
    finally:
        if thread.is_alive():
            server.should_exit = True
            thread.join(10)
        try:
            from reno import worker as worker_module
            worker_module.stop_running(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        result["cleanup"] = cleanup_root()
        (CANDIDATE / "smoke-import.json").write_text(json.dumps(result, indent=2, sort_keys=True,
                                                                ensure_ascii=False))
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())



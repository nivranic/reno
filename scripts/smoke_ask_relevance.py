"""End-to-end check of the weak-material flag through the packaged app.

Extracts the candidate, creates an isolated Home with its own `reno init-db`,
inserts two synthetic atoms, serves the candidate app on loopback and calls the
real `/api/ask` endpoint for one normal and one weak question. No model is
configured, so both answers exercise the retrieval-only path.

Usage: python scripts/smoke_ask_relevance.py <candidate-dir>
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
TOKEN = "candidate-ask-token"
ROOT = Path(os.environ.get("TEMP", r"C:\rt")) / ("reno-cand-ask-" + str(os.getpid()))
SOURCE, HOME = ROOT / "source", ROOT / "home"

NORMAL_QUESTION = "卫生间防水高度应该是多少？"
WEAK_QUESTION = "瓷砖贷款怎么算？"
NOTICE = "检索到的条目与问题只有个别字面重合"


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


def seed_atoms() -> None:
    from reno import db
    from reno.dict import stage_for

    atoms = [
        {"id": "smoke_waterproof_height", "category": "防水", "space": "卫生间",
         "subject": "防水高度", "dimension": "施工工艺",
         "claim": "卫生间淋浴区墙面防水高度应达到1.8米，实际高度需核对设计。",
         "exceptions": ["木基层不能直接套用此建议。"], "evidence_nature": "author_opinion"},
        {"id": "smoke_tile_price", "category": "泥瓦", "space": "卫生间",
         "subject": "瓷砖价格", "dimension": "价格",
         "claim": "样本瓷砖报价为每平方米120元，仅含砖材，不含铺贴和运输。",
         "exceptions": [], "evidence_nature": "third_party"},
    ]
    con = db.connect()
    try:
        con.execute("INSERT INTO video_asset(video_id,title,files_json,content_sha256) "
                    "VALUES('qa-smoke','冒烟样本','{}','qa-smoke')")
        for atom in atoms:
            con.execute(
                "INSERT INTO knowledge_atom(id,video_id,category,space,stage,subject,claim,polarity,"
                "status,dimension,conditions_json,parameters_json,exceptions,prices_json,evidence_nature) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (atom["id"], "qa-smoke", atom["category"], atom["space"], stage_for(atom["category"]),
                 atom["subject"], atom["claim"], "recommend", "candidate", atom["dimension"],
                 db.j({}), "[]", db.j(atom["exceptions"]), db.j([]), atom["evidence_nature"]))
            con.execute("INSERT INTO evidence_ref(atom_id,video_id,modality,source_item_id,start_ms,"
                        "end_ms,evidence_text) VALUES(?,'qa-smoke','asr',?,0,1000,?)",
                        (atom["id"], atom["id"], atom["claim"]))
        db.fts_sync_atoms(con, [atom["id"] for atom in atoms])
        con.commit()
    finally:
        con.close()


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
    from reno import worker as candidate_worker  # noqa: E402
    seed_atoms()
    from app.main import create_app  # noqa: E402
    import uvicorn  # noqa: E402

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port,
                                           log_level="warning", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = "http://127.0.0.1:%d" % port
    headers = {"X-Reno-Token": TOKEN}
    result = {
        "status": "failed",
        "release_commit": json.loads((CANDIDATE / "result.json").read_text())["release_commit"],
        "production": production,
        "frontend": frontend,
        "init_db_exit": initialized.returncode,
        "python": sys.version.split()[0],
        "questions": {},
    }
    try:
        with httpx.Client(base_url=base, trust_env=False, timeout=60.0) as client:
            deadline = time.monotonic() + 60
            while True:
                try:
                    client.get("/api/health")
                    break
                except httpx.TransportError:
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.2)
            for name, question in (("normal", NORMAL_QUESTION), ("weak", WEAK_QUESTION)):
                response = client.post("/api/ask", headers=headers,
                                       json={"question": question, "k": 8})
                body = response.json()
                result["questions"][name] = {
                    "http": response.status_code,
                    "refs": [ref["atom_id"] for ref in body.get("refs", [])],
                    "material_relevance": body.get("material_relevance"),
                    "degraded": body.get("degraded"),
                    "answer_head": (body.get("answer") or "")[:40],
                }
        candidate_worker.stop_running(timeout=10)
        server.should_exit = True
        thread.join(30)
        result["shutdown"] = {"graceful": not thread.is_alive(), "listener_closed": None}
        if not thread.is_alive():
            with socket.socket() as probe:
                probe.settimeout(1.0)
                result["shutdown"]["listener_closed"] = probe.connect_ex(("127.0.0.1", port)) != 0
        with sqlite3.connect("file:%s?mode=ro" % database, uri=True) as connection:
            result["integrity"] = connection.execute("PRAGMA integrity_check").fetchone()[0]
        normal, weak = result["questions"]["normal"], result["questions"]["weak"]
        result["status"] = "passed" if (
            normal["http"] == 200 and normal["material_relevance"] == "normal"
            and "smoke_waterproof_height" in normal["refs"]
            and weak["http"] == 200 and weak["material_relevance"] == "weak"
            and weak["refs"] and (weak["answer_head"] or "").startswith(NOTICE)
            and result["integrity"] == "ok"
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
        (CANDIDATE / "smoke-ask-relevance.json").write_text(
            json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
        shutil.rmtree(ROOT, ignore_errors=True)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())



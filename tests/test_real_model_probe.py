"""The authorized real-model probe must stay inert, redacted and honest offline.

Only the provider is replaced by a loopback stub; the ask path, the config
resolution and the harness are the production ones.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = Path(__file__).resolve().parents[1]
SENTINEL = "stub-not-a-real-key"
ANSWER = "按检索到的材料核对现场条件后再施工。"


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size) or b"{}")
        self.server.requests.append({"path": self.path, "model": body.get("model"),
                                     "auth": self.headers.get("Authorization", "")})
        payload = json.dumps({"id": "stub-probe-1", "object": "chat.completion",
                              "choices": [{"index": 0, "finish_reason": "stop",
                                           "message": {"role": "assistant", "content": ANSWER}}],
                              "usage": {"prompt_tokens": 37, "completion_tokens": 11,
                                        "total_tokens": 48}}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def _base_env():
    env = {key: value for key, value in os.environ.items() if not key.startswith("RENO_")}
    # Child prints the Chinese answer; make the pipe encoding explicit instead of
    # relying on the Windows console code page.
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_probe(root, stub_port, receipt, authorized=True, config=None):
    env = _base_env()
    if authorized:
        env["RENO_LLM_PROBE_AUTHORIZED"] = "1"
    return subprocess.run(
        [sys.executable, str(REPO / "scripts/real_model_probe.py"),
         "--data-dir", str(root / "data"),
         "--config", str(config or (root / "config.stub.json")),
         "--qa-root", str(root), "--receipt", str(receipt)],
        cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180)


def _prepare_root(root):
    subprocess.run([sys.executable, str(REPO / "scripts/prepare_product_fixture.py"),
                    "--root", str(root), "--port", "18995"],
                   cwd=REPO, env=_base_env(), capture_output=True, text=True,
                   encoding="utf-8", timeout=180, check=True)
    config = json.loads((root / "config.test.json").read_text(encoding="utf-8"))
    config.update(zhipu_base_url="http://127.0.0.1:0", zhipu_api_key=SENTINEL,
                  ask_model="stub-ask-model", node_role="all")
    (root / "config.stub.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")
    return config


def test_probe_is_refused_without_authorization(tmp_path):
    root = tmp_path / "qa"
    _prepare_root(root)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    try:
        done = _run_probe(root, server.server_address[1], tmp_path / "receipt.json", authorized=False)
    finally:
        server.server_close()
    assert done.returncode == 2 and "RENO_LLM_PROBE_AUTHORIZED" in done.stderr
    assert not (tmp_path / "receipt.json").exists()


def test_probe_answers_through_the_product_path_and_keeps_the_key_out(tmp_path):
    root = tmp_path / "qa"
    _prepare_root(root)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    import threading
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        config = json.loads((root / "config.stub.json").read_text(encoding="utf-8"))
        config["zhipu_base_url"] = f"http://127.0.0.1:{server.server_address[1]}"
        (root / "config.stub.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
        receipt = tmp_path / "receipt.json"
        done = _run_probe(root, server.server_address[1], receipt)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
    assert done.returncode == 0, done.stderr
    value = json.loads(receipt.read_text(encoding="utf-8"))
    assert value["probe"] == "real_model_ask" and value["degraded"] is False
    assert value["model"] == "stub-ask-model" and value["answer_sha256"]
    assert value["provider_calls"] == 1 and value["usage"]["total_tokens"] == 48
    assert value["refs"] > 0 and value["material_relevance"] in {"normal", "weak"}
    assert len(server.requests) == 1 and server.requests[0]["path"] == "/chat/completions"
    assert server.requests[0]["model"] == "stub-ask-model"
    combined = done.stdout + done.stderr + receipt.read_text(encoding="utf-8")
    assert SENTINEL not in combined
    assert value["question_sha256"] and "卫生间" not in json.dumps(value, ensure_ascii=False)


def test_probe_refuses_a_config_without_a_credential(tmp_path):
    root = tmp_path / "qa"
    _prepare_root(root)
    config = json.loads((root / "config.stub.json").read_text(encoding="utf-8"))
    config["zhipu_api_key"] = ""
    (root / "config.empty.json").write_text(json.dumps(config, ensure_ascii=False) + "\n", encoding="utf-8")
    done = _run_probe(root, 0, tmp_path / "receipt.json", config=root / "config.empty.json")
    assert done.returncode == 3 and "no-credential" in done.stderr
    assert not (tmp_path / "receipt.json").exists()

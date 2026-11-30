"""The authorized real-model probes must stay inert, redacted and honest offline.

Only the provider is replaced by a loopback stub; the ask, vision and atomize
paths, the config resolution and the harness are the production ones.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = Path(__file__).resolve().parents[1]
SENTINEL = "stub-not-a-real-key"
ANSWER = "按检索到的材料核对现场条件后再施工。"
ATOM = {"claim": "防水施工前应核对基层并清理浮灰", "category": "防水", "space": "卫生间",
        "subject": "基层处理", "polarity": "recommend",
        "evidence": [{"source_item_id": "asr_0000", "weight": 0.8}]}
JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffd9")


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(size) or b"{}"
        body = json.loads(raw)
        model = body.get("model")
        if model == "stub-atomize-model":
            content = json.dumps({"atoms": [ATOM]}, ensure_ascii=False)
        elif model == "stub-vlm-model":
            content = json.dumps({"scene_description": "卫生间墙面的防水涂层",
                                  "materials": ["防水涂料"], "tools": ["滚筒"]}, ensure_ascii=False)
        else:
            content = ANSWER
        self.server.requests.append({"path": self.path, "model": model, "body": body,
                                     "auth": self.headers.get("Authorization", "")})
        payload = json.dumps({"id": "stub-probe-1", "object": "chat.completion",
                              "choices": [{"index": 0, "finish_reason": "stop",
                                           "message": {"role": "assistant", "content": content}}],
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
    # Child prints Chinese content; make the pipe encoding explicit instead of
    # relying on the Windows console code page.
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _serve_stub():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop_stub(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=10)


def _run_probe(root, receipt, *, authorized=True, config=None, probe="ask", extra=()):
    env = _base_env()
    if authorized:
        env["RENO_LLM_PROBE_AUTHORIZED"] = "1"
    return subprocess.run(
        [sys.executable, str(REPO / "scripts/real_model_probe.py"),
         "--probe", probe, "--data-dir", str(root / "data"),
         "--config", str(config or (root / "config.stub.json")),
         "--qa-root", str(root), "--receipt", str(receipt), *extra],
        cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180)


def _prepare_root(root):
    subprocess.run([sys.executable, str(REPO / "scripts/prepare_product_fixture.py"),
                    "--root", str(root), "--port", "18995"],
                   cwd=REPO, env=_base_env(), capture_output=True, text=True,
                   encoding="utf-8", timeout=180, check=True)
    config = json.loads((root / "config.test.json").read_text(encoding="utf-8"))
    config.update(zhipu_base_url="http://127.0.0.1:0", zhipu_api_key=SENTINEL,
                  ask_model="stub-ask-model", vlm_model="stub-vlm-model",
                  atomize_model="stub-atomize-model", node_role="all")
    (root / "config.stub.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")
    return config


def _configured(root, port):
    config = json.loads((root / "config.stub.json").read_text(encoding="utf-8"))
    config["zhipu_base_url"] = f"http://127.0.0.1:{port}"
    (root / "config.stub.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")


def _receipt_text(receipt):
    return receipt.read_text(encoding="utf-8")


def test_probe_is_refused_without_authorization(tmp_path):
    root = tmp_path / "qa"
    _prepare_root(root)
    server, thread = _serve_stub()
    try:
        done = _run_probe(root, tmp_path / "receipt.json", authorized=False)
    finally:
        _stop_stub(server, thread)
    assert done.returncode == 2 and "RENO_LLM_PROBE_AUTHORIZED" in done.stderr
    assert not (tmp_path / "receipt.json").exists() and server.requests == []


def test_ask_probe_answers_through_the_product_path_and_keeps_the_key_out(tmp_path):
    root = tmp_path / "qa"
    _prepare_root(root)
    server, thread = _serve_stub()
    try:
        _configured(root, server.server_address[1])
        receipt = tmp_path / "receipt.json"
        done = _run_probe(root, receipt, extra=("--question", "卫生间防水高度多少合适？"))
    finally:
        _stop_stub(server, thread)
    assert done.returncode == 0, done.stderr
    value = json.loads(receipt.read_text(encoding="utf-8"))
    assert value["probe"] == "ask" and value["degraded"] is False
    assert value["model"] == "stub-ask-model" and value["answer_sha256"]
    assert value["provider_calls"] == 1 and value["usage"]["total_tokens"] == 48
    assert value["refs"] > 0 and value["material_relevance"] in {"normal", "weak"}
    assert len(server.requests) == 1 and server.requests[0]["path"] == "/chat/completions"
    assert server.requests[0]["model"] == "stub-ask-model"
    combined = done.stdout + done.stderr + _receipt_text(receipt)
    assert SENTINEL not in combined


def test_vision_probe_sends_one_real_image_payload(tmp_path):
    root = tmp_path / "qa"
    _prepare_root(root)
    image = tmp_path / "frame.jpg"
    image.write_bytes(JPEG)
    server, thread = _serve_stub()
    try:
        _configured(root, server.server_address[1])
        receipt = tmp_path / "receipt.json"
        done = _run_probe(root, receipt, probe="vision", extra=("--image", str(image)))
    finally:
        _stop_stub(server, thread)
    assert done.returncode == 0, done.stderr
    value = json.loads(receipt.read_text(encoding="utf-8"))
    assert value["probe"] == "vision" and value["model"] == "stub-vlm-model"
    assert value["provider_calls"] == 1 and value["json_valid"] is True
    assert value["text_sha256"] and value["text_chars"] > 0
    assert len(server.requests) == 1
    content = server.requests[0]["body"]["messages"][0]["content"]
    assert content[0]["type"] == "image_url"
    assert content[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert content[1]["type"] == "text"
    assert SENTINEL not in done.stdout + done.stderr + _receipt_text(receipt)


def test_atomize_probe_uses_the_real_prompt_and_validates_the_result(tmp_path):
    root = tmp_path / "qa"
    _prepare_root(root)
    server, thread = _serve_stub()
    try:
        _configured(root, server.server_address[1])
        receipt = tmp_path / "receipt.json"
        done = _run_probe(root, receipt, probe="atomize", extra=("--video-id", "BVQA00000001"))
    finally:
        _stop_stub(server, thread)
    assert done.returncode == 0, done.stderr
    value = json.loads(receipt.read_text(encoding="utf-8"))
    assert value["probe"] == "atomize" and value["model"] == "stub-atomize-model"
    assert value["provider_calls"] == 1 and value["n_atoms"] == 1 and value["n_dropped"] == 0
    assert len(server.requests) == 1
    messages = server.requests[0]["body"]["messages"]
    assert messages[0]["role"] == "system" and "时间轴" in messages[1]["content"]
    assert SENTINEL not in done.stdout + done.stderr + _receipt_text(receipt)


def test_probe_refuses_a_config_without_a_credential(tmp_path):
    root = tmp_path / "qa"
    _prepare_root(root)
    config = json.loads((root / "config.stub.json").read_text(encoding="utf-8"))
    config["zhipu_api_key"] = ""
    (root / "config.empty.json").write_text(json.dumps(config, ensure_ascii=False) + "\n", encoding="utf-8")
    done = _run_probe(root, tmp_path / "receipt.json", config=root / "config.empty.json")
    assert done.returncode == 3 and "no-credential" in done.stderr
    assert not (tmp_path / "receipt.json").exists()

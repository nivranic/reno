"""One-shot authorized real-model probe through the product ask path.

This script is intentionally inert until the user authorizes exactly one call:
set ``RENO_LLM_PROBE_AUTHORIZED=1`` for this process only. It reads the ordinary
config file (``config.local.json`` by default) for the provider URL and key,
asks one question through ``reno.ask`` - the same path ``/api/ask`` uses - and
writes a small receipt of hashes, counts and timings.

It never prints, copies or persists the API key, never stores the prompt, and
never stores the raw provider payload. The data directory must be a copy or an
isolated home: ``ask()`` writes its LRU cache and one execution checkpoint.

Usage:
  $env:RENO_LLM_PROBE_AUTHORIZED = "1"
  .\\.venv\\Scripts\\python.exe scripts/real_model_probe.py `
      --data-dir <copy-of-data-dir> --receipt <receipt.json>

Exit codes: 0 answered, 1 provider/product failure or degraded answer,
2 unauthorized or bad arguments, 3 no usable credential.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]
DEFAULT_QUESTION = "卫生间防水高度多少合适？"
AUTHORIZATION_ENV = "RENO_LLM_PROBE_AUTHORIZED"


class ProbeError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _redact(text, secret):
    text = str(text)
    if secret:
        text = text.replace(secret, "***")
    return re.sub(r"(?i)(bearer|x-api-key)\s+\S+", r"\1 ***", text)


def _write_receipt(path, value):
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def _prepare(args):
    data_dir = Path(args.data_dir).expanduser().resolve()
    if not (data_dir / "reno.db").is_file():
        raise ProbeError("bad-data-dir", f"--data-dir must contain reno.db: {data_dir}")
    real = (REPO / "data").resolve()
    if data_dir == real or data_dir.is_relative_to(real) or real.is_relative_to(data_dir):
        raise ProbeError("real-data-refused", "Refusing the repository's real data directory; pass a copy")
    config_file = Path(args.config).expanduser().resolve()
    if not config_file.is_file():
        raise ProbeError("no-config", f"config file not found: {config_file}")
    os.environ["RENO_DATA_DIR"] = str(data_dir)
    os.environ["RENO_CONFIG_FILE"] = str(config_file)
    if args.qa_root:
        os.environ["RENO_QA_ROOT"] = str(Path(args.qa_root).expanduser().resolve())
    return data_dir, config_file


def _host_only(url):
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return None
    if not parts.hostname:
        return None
    return parts.hostname + (f":{parts.port}" if parts.port else "")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Authorized one-shot real-model probe")
    parser.add_argument("--data-dir", required=True, help="Writable copy of a reno data directory")
    parser.add_argument("--config", default=str(REPO / "config.local.json"),
                        help="Ordinary config file supplying the provider URL and key")
    parser.add_argument("--qa-root", default=None,
                        help="Optional QA root, only for an isolated prepared home")
    parser.add_argument("--question", default=DEFAULT_QUESTION)
    parser.add_argument("--receipt", default=None, help="Optional JSON receipt path")
    args = parser.parse_args(argv)
    if os.environ.get(AUTHORIZATION_ENV) != "1":
        print(f"Refusing to call a paid model: set {AUTHORIZATION_ENV}=1 only after the user authorizes one call",
              file=sys.stderr)
        return 2
    question = (args.question or "").strip()
    if not question:
        print("--question must not be empty", file=sys.stderr)
        return 2
    try:
        _prepare(args)
    except ProbeError as error:
        print(f"{error.code}: {error}", file=sys.stderr)
        return 2
    sys.path.insert(0, str(REPO))
    from reno import ask, config, llm, storage_admin, storage_lifecycle
    secret = config.get("zhipu_api_key")
    if not isinstance(secret, str) or not secret.strip():
        print("no-credential: the selected config has no zhipu_api_key", file=sys.stderr)
        return 3
    try:
        # A copied database arrives without the lifecycle roots; initialize only
        # writes them inside the copy (the real data directory is refused above).
        storage_admin.initialize(storage_admin.profile())
    except storage_lifecycle.StorageLifecycleError as error:
        print(f"storage-init-failed: {_redact(error, secret)[:300]}", file=sys.stderr)
        return 1
    model = config.get("ask_model") or config.get("atomize_model")
    calls = []
    original_post, original_anthropic = llm._post, llm._post_anthropic

    def counting_post(path, body, timeout=120):
        value = original_post(path, body, timeout=timeout)
        calls.append({"path": path, "usage": value.get("usage") if isinstance(value, dict) else None})
        return value

    def counting_anthropic(messages, model_name, temperature, max_tokens, timeout):
        value = original_anthropic(messages, model_name, temperature, max_tokens, timeout)
        calls.append({"path": "anthropic", "usage": None})
        return value

    llm._post, llm._post_anthropic = counting_post, counting_anthropic
    started, started_at = time.perf_counter(), _now()
    try:
        result = ask.ask(question)
    except Exception as error:  # noqa: BLE001 - report a bounded, redacted reason
        print(f"probe-failed: {type(error).__name__}: {_redact(error, secret)[:300]}", file=sys.stderr)
        return 1
    latency_ms = int((time.perf_counter() - started) * 1000)
    if not calls:
        print("no-provider-call: ask() answered without calling the model (no matching material, "
              "clarification reply, or a cached answer in this process); use a data copy with the "
              "target atoms and a direct question", file=sys.stderr)
        return 1
    usage = next((call["usage"] for call in calls if call["usage"]), None)
    answer = result.get("answer") or ""
    degraded = result.get("degraded") is True
    receipt = {"format_version": 1, "probe": "real_model_ask", "authorized_by": AUTHORIZATION_ENV,
               "started_at": started_at, "finished_at": _now(), "latency_ms": latency_ms,
               "question_chars": len(question), "question_sha256": hashlib.sha256(question.encode()).hexdigest(),
               "model": model, "provider_target": ("anthropic" if llm._is_anthropic(model)
                                                   else _host_only(config.get("zhipu_base_url"))),
               "provider_calls": len(calls), "usage": usage, "degraded": degraded,
               "answer_chars": len(answer), "answer_sha256": hashlib.sha256(answer.encode()).hexdigest(),
               "refs": len(result.get("refs") or []), "material_relevance": result.get("material_relevance"),
               "library_epoch": result.get("library_epoch"), "kb_revision": result.get("kb_revision")}
    if args.receipt:
        receipt["receipt"] = str(_write_receipt(args.receipt, receipt))
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    print("--- answer (truncated) ---")
    print(answer[:800])
    return 0 if not degraded else 1


if __name__ == "__main__":
    sys.exit(main())

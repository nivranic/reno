"""Replay the frozen cross-client contract against the real FastAPI app.

Normal mode asserts every recorded golden sample. Record mode
(``CONTRACT_RECORD=1``) rewrites the same files from the running app; the
resulting diff is the review artifact for client implementers.

Run:
    python -m pytest -q tests/contract
    CONTRACT_RECORD=1 python -m pytest -q tests/contract
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from pathlib import Path

import pytest

from reno import config

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "contracts" / "cases"
RECORD = os.environ.get("CONTRACT_RECORD") == "1"
HEADER_NAMES = ("content-type", "cache-control", "etag", "accept-ranges", "content-length", "content-range")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I)
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$", re.I)
FINGERPRINT_RE = re.compile(r"^v\d+:[0-9a-f]{64}$", re.I)
PLACEHOLDERS = ("project_id", "source_id", "source_operation_id", "checklist_id", "item_id",
                "item_criteria_hash", "attachment_id", "upload_operation_id", "check_operation_id",
                "checklist_operation_id", "epoch")


def case_paths() -> list[Path]:
    return sorted(CASES.glob("**/*.json"))


def resolve(value, env):
    if isinstance(value, str):
        if value.startswith("<") and value.endswith(">") and value[1:-1] in env:
            return env[value[1:-1]]
        return value
    if isinstance(value, list):
        return [resolve(item, env) for item in value]
    if isinstance(value, dict):
        return {key: resolve(item, env) for key, item in value.items()}
    return value


def normalize(value, env):
    if isinstance(value, dict):
        return {key: "<personal_read_version>" if key == "personal_read_version" else normalize(item, env)
                for key, item in value.items()}
    if isinstance(value, list):
        return [normalize(item, env) for item in value]
    if isinstance(value, str):
        for name in PLACEHOLDERS:
            token = str(env.get(name))
            if len(token) == 36 and token in value:
                value = value.replace(token, f"<{name}>")
        for name in PLACEHOLDERS:
            if value == str(env.get(name)):
                return f"<{name}>"
        if UUID_RE.fullmatch(value):
            return "<uuid>"
        if TIMESTAMP_RE.fullmatch(value):
            return "<timestamp>"
        if SHA_RE.fullmatch(value):
            return "<sha256>"
        if FINGERPRINT_RE.fullmatch(value):
            return "<fingerprint>"
        return value
    return value


def normalized_headers(response) -> dict:
    result = {}
    for name in HEADER_NAMES:
        value = response.headers.get(name)
        if value is None:
            continue
        if name == "etag":
            value = "<etag>"
        elif name == "content-length":
            value = "<length>"
        result[name] = value
    return result


def execute(env, spec, defaults):
    method = spec.get("method", defaults["method"])
    path = spec.get("path", defaults["path"])
    for name in PLACEHOLDERS:
        path = path.replace(f"<{name}>", str(env[name]))
    headers = {key: str(resolve(value, env)) for key, value in spec.get("headers", {}).items()}
    config_override = spec.get("config")
    config_before = {}
    identity = env["root"] / "data" / "node-identity.json"
    identity_backup = None
    if spec.get("remove_identity"):
        identity_backup = identity.read_bytes() if identity.exists() else b""
        identity.unlink(missing_ok=True)
    elif spec.get("replace_identity"):
        identity_backup = identity.read_bytes() if identity.exists() else b""
        identity.write_text(json.dumps({"instance_id": str(uuid.uuid4())}), encoding="utf-8")
    if config_override:
        config_before = {key: config.get(key) for key in config_override}
        config.set_local(config_override)
    try:
        if "file" in spec:
            file_spec = spec["file"]
            response = env["client"].request(
                method, path, headers=headers,
                files={"file": (file_spec["name"], env[file_spec["source"]], file_spec["media_type"])},
            )
        else:
            body = spec.get("body")
            response = env["client"].request(
                method, path, headers=headers,
                json=resolve(body, env) if body is not None else None,
            )
    finally:
        if config_override:
            config.set_local(config_before)
        if identity_backup is not None:
            if identity_backup:
                identity.write_bytes(identity_backup)
            else:
                identity.unlink(missing_ok=True)
    return response


def observe(env, response, binary=False):
    expected = {"status": response.status_code, "headers": normalized_headers(response)}
    if binary:
        expected["body_sha256"] = hashlib.sha256(response.content).hexdigest()
        expected["byte_size"] = len(response.content)
    elif response.content:
        expected["body"] = normalize(response.json(), env)
    else:
        expected["body"] = None
    return expected


def compare(actual, expected, main):
    if expected.get("same_as") == "main":
        assert actual["status"] == main["status"], (actual, main)
        assert actual["body"] == main["body"], (actual, main)
        return
    assert actual["status"] == expected["status"], (actual, expected)
    assert actual["headers"] == expected["headers"], (actual, expected)
    if expected.get("body_sha256") is not None:
        assert actual["body_sha256"] == expected["body_sha256"], (actual, expected)
        assert actual["byte_size"] == expected["byte_size"], (actual, expected)
        return
    assert actual["body"] == expected["body"], (actual, expected)


@pytest.mark.parametrize("path", case_paths(), ids=lambda path: path.relative_to(CASES).with_suffix("").as_posix())
def test_contract_case(contract_env, path):
    case = json.loads(path.read_text(encoding="utf-8"))
    defaults = {"method": case["method"], "path": case["path"]}
    binary = bool(case.get("expected", {}).get("binary"))

    response = execute(contract_env, case["request"], defaults)
    observed = observe(contract_env, response, binary)
    if RECORD:
        case["expected"] = {"binary": True, **observed} if binary else observed
    else:
        assert "expected" in case, f"未录制：{path}"
        expected = dict(case["expected"])
        expected.pop("binary", None)
        if not binary:
            expected.pop("body_sha256", None)
            expected.pop("byte_size", None)
        compare(observed, expected, observed)
    main = observed

    for variant in case.get("variants", []):
        request_spec = dict(variant.get("request", {}))
        if "config" in variant:
            request_spec["config"] = variant["config"]
        if variant.get("remove_identity"):
            request_spec["remove_identity"] = True
        if variant.get("replace_identity"):
            request_spec["replace_identity"] = True
        response = execute(contract_env, request_spec, defaults)
        actual = observe(contract_env, response, binary)
        expected = variant.get("expected", {})
        if RECORD and expected.get("same_as") != "main":
            if expected.get("same_as") == "main":
                pass
            else:
                variant["expected"] = actual
        if not RECORD:
            compare(actual, expected, main)
        elif expected.get("same_as") == "main":
            assert actual["status"] == main["status"], (actual, main)
            assert actual["body"] == main["body"], (actual, main)

    if RECORD:
        path.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

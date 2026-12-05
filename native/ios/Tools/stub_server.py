#!/usr/bin/env python3
"""reno 只读 stub —— 仅用于 iOS 切片本机联调。

- 只监听 127.0.0.1；默认端口 18765（避开 Windows `-R 8765` 反向隧道占用的 8765）
- 只实现 4 个读端点、1 个追加检查写端点、1 个附件上传端点 + 404，并支持 `X-Reno-Token: bad-token` → 401、
  `readonly-token` → 403 的端到端测试分支；带 `X-Reno-Test-Fail-Upload: <token>` 的附件上传按 token
  各失败一次，用于验证照片发件箱的“上传失败 → 重试/重启恢复”路径；
  带 `X-Reno-Test-Delay-Upload: <seconds>` 的附件上传先等待，用于验证上传途中强杀
- 不写数据库，不连 Windows，不是生产服务

    python3 Tools/stub_server.py
    RENO_STUB_PORT=18766 python3 Tools/stub_server.py
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HOST = "127.0.0.1"
# 8765 可能已被 Windows 的 `-R 8765` 反向隧道占用；测试默认用独立端口。
PORT = int(os.environ.get("RENO_STUB_PORT", "18765"))

PROJECT_ID = "11111111-1111-4111-8111-111111111111"
CHECKLIST_ID = "22222222-2222-4222-8222-222222222222"
ITEM_ID = "33333333-3333-4333-8333-333333333333"
CHECK_ID = "44444444-4444-4444-8444-444444444444"
LIBRARY_ID = "55555555-5555-4555-8555-555555555555"
INSTANCE_ID = "66666666-6666-4666-8666-666666666666"
PRIMARY_ID = "77777777-7777-4777-8777-777777777777"
OPERATION_ID = "88888888-8888-4888-8888-888888888888"

TS = "2026-12-01T10:00:00Z"

CAPABILITIES = {
    "node_role": "all",
    "processing": True,
    "model_write": True,
    "tasks": True,
    "task_reason": "",
    "library_id": LIBRARY_ID,
    "instance_id": INSTANCE_ID,
    "personal_primary_id": PRIMARY_ID,
    "primary_epoch": 1,
    "personal_read": True,
    "personal_write": True,
    "personal_upload": True,
    "personal_integrity_ok": True,
    "field_checks": True,
    "field_checks_read": True,
    "field_checks_write": True,
    "personal_cloud_read_enabled": False,
    "personal_read_version": None,
    "personal_mode": "local",
    "personal_reason": "",
    "library_epoch": 1,
    "kb_revision": 0,
}

PASS_ELIGIBILITY = {
    "allowed": False,
    "reasons": ["需要明确判据和检查方法"],
    "label": "待核实",
}

ITEM_SUMMARY = {
    "item_id": ITEM_ID,
    "instance_id": CHECKLIST_ID,
    "title": "现场拍照记录",
    "method_text": "目视并拍照记录",
    "basis_kind": "observation_only",
    "criteria_state": "needs_verification",
    "position": 0,
    "revision": 1,
    "created_at": TS,
    "updated_at": TS,
    "project_id": PROJECT_ID,
    "conditions": {},
    "criteria": {
        "conditions_confirmed": False,
        "product_model": "",
        "required_observations": [],
        "requirement_confirmed": False,
        "text": "",
        "unresolved_standard_conflict": False,
    },
    "refs": [],
    "checks": [],
    "current_result": "unable_to_verify",
    "current_check": None,
    "criteria_snapshot_hash": "hash",
    "pass_eligibility": PASS_ELIGIBILITY,
    "needs_recheck": False,
}

ITEM_DETAIL = {
    "item_id": ITEM_ID,
    "title": "现场拍照记录",
    "method_text": "目视并拍照记录",
    "criteria_state": "needs_verification",
    "position": 0,
    "revision": 1,
    "refs": [
        {"target_kind": "source",
         "target_id": "77777777-7777-4777-8777-777777777777",
         "binding_status": "active"},
    ],
    "current_result": "unable_to_verify",
    "current_check": {
        "check_id": CHECK_ID,
        "item_id": ITEM_ID,
        "item_revision": 1,
        "criteria_snapshot_hash": "hash",
        "operation_id": OPERATION_ID,
        "commit_seq": 1,
        "record_kind": "inspection",
        "result": "unable_to_verify",
        "note": "合同样例观察",
        "checked_at": TS,
        "created_at": TS,
        "supersedes_check_id": None,
        "measurements": [],
        "attachment_refs": [],
        "voided": False,
        "current_version": True,
        "attachment_issues": [],
    },
    "criteria_snapshot_hash": "hash",
    "pass_eligibility": PASS_ELIGIBILITY,
    "needs_recheck": False,
}

CHECKLIST_COMMON = {
    "instance_id": CHECKLIST_ID,
    "project_id": PROJECT_ID,
    "title": "合同样例清单",
    "space": "卫生间",
    "stage": "泥瓦",
    "basis_kb_revision": 0,
    "lifecycle_state": "active",
    "revision": 1,
    "created_at": TS,
    "updated_at": TS,
    "archived_at": None,
}

CHECKLIST_SUMMARY = dict(CHECKLIST_COMMON, items=[ITEM_SUMMARY])

CHECKLIST_DETAIL = dict(
    CHECKLIST_COMMON,
    items=[ITEM_DETAIL],
    state="active",
    progress={"total": 1, "complete": 0},
)

DEFAULT_PROJECT = {
    "enabled": True,
    "project": {
        "project_id": PROJECT_ID,
        "name": "我的装修",
        "revision": 1,
        "created_at": TS,
        "updated_at": TS,
        "archived_at": None,
        "profile": {},
    },
    "personal_read_version": None,
}

CHECKLIST_LIST = {
    "checklists": [CHECKLIST_SUMMARY],
    "total": 1,
    "offset": 0,
    "limit": 30,
    "personal_read_version": None,
}

CHECKLIST_DETAIL_RESPONSE = {
    "checklist": CHECKLIST_DETAIL,
    "personal_read_version": None,
}

# POST 追加记录后供 GET 详情回读的递增序号。
COMMIT_SEQ = 1
RECEIPTS: dict[str, dict] = {}
# 测试专用：带 X-Reno-Test-Fail-Upload 的附件上传按 token 各失败一次，重试走成功路径。
UPLOAD_FAILED_TOKENS: set[str] = set()


class Handler(BaseHTTPRequestHandler):
    server_version = "reno-stub/0.1"

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _reject_bad_token(self) -> bool:
        token = self.headers.get("X-Reno-Token", "")
        if token == "bad-token":
            self._send(401, {"detail": "unauthorized"})
            return True
        if token == "readonly-token":
            self._send(403, {"detail": "当前节点只读", "code": "PERSONAL_CLOUD_READ_ONLY"})
            return True
        return False

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"

        if self._reject_bad_token():
            return

        if path == "/api/capabilities":
            self._send(200, CAPABILITIES)
        elif path == "/api/projects/default":
            self._send(200, DEFAULT_PROJECT)
        elif path == f"/api/projects/{PROJECT_ID}/checklists":
            self._send(200, CHECKLIST_LIST)
        elif path == f"/api/checklists/{CHECKLIST_ID}":
            self._send(200, CHECKLIST_DETAIL_RESPONSE)
        elif path.startswith("/api/operations/"):
            operation_id = path.rsplit("/", 1)[-1].lower()
            if receipt := RECEIPTS.get(operation_id):
                self._send(200, receipt)
            else:
                self._send(404, {
                    "detail": "尚未查到已提交回执；请保留原操作编号",
                    "code": "NOT_FOUND",
                    "personal_read_version": None,
                })
        else:
            self._send(404, {"detail": f"no route: {path}"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"

        if self._reject_bad_token():
            return

        if path.startswith("/api/sources/") and path.endswith("/attachments"):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            self.rfile.read(max(length, 0))
            delay = self.headers.get("X-Reno-Test-Delay-Upload")
            if delay:
                try:
                    time.sleep(min(max(float(delay), 0.0), 15.0))
                except ValueError:
                    pass
            fail_token = self.headers.get("X-Reno-Test-Fail-Upload")
            if fail_token and fail_token not in UPLOAD_FAILED_TOKENS:
                UPLOAD_FAILED_TOKENS.add(fail_token)
                self._send(503, {"detail": "stub 测试：附件上传一次失败"})
                return
            self._send(201, {
                "attachment": {
                    "attachment_id": "66666666-6666-4666-8666-666666666666",
                    "media_type": "image/jpeg",
                    "original_name": "photo.jpg",
                    "byte_size": length,
                    "state": "ready",
                }
            })
            return

        if path != f"/api/checklist-items/{ITEM_ID}/checks":
            self._send(404, {"detail": f"no route: {path}"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            operation_id = str(body["operation_id"])
            changes = body["changes"]
            result = str(changes.get("result") or "unable_to_verify")
            note = str(changes.get("note") or "")
            criteria_hash = str(changes["criteria_snapshot_hash"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            self._send(400, {"detail": "invalid request", "code": "INVALID_REQUEST"})
            return

        if "base_revision" not in body:
            self._send(428, {"detail": "必须提供条目版本", "code": "REVISION_REQUIRED"})
            return
        try:
            base_revision = int(body["base_revision"])
        except (TypeError, ValueError):
            self._send(400, {"detail": "invalid request", "code": "INVALID_REQUEST"})
            return

        if base_revision != ITEM_DETAIL["revision"]:
            self._send(428, {"detail": "必须提供条目版本", "code": "REVISION_REQUIRED"})
            return
        if criteria_hash != ITEM_DETAIL["criteria_snapshot_hash"]:
            self._send(409, {
                "detail": "判据已变化，请保留观察并重新核对",
                "code": "EVIDENCE_CHANGED",
                "current_revision": ITEM_DETAIL["revision"],
                "personal_read_version": None,
            })
            return
        if note == "receipt-after-queue":
            # 模拟“服务端已写入但回执在网络上丢失”：客户端收到 503 入队，
            # 之后按同一个 operation_id 能查到 201 回执。
            RECEIPTS[operation_id.lower()] = {
                "operation_id": operation_id,
                "scope": "checklist-item:checks",
                "response_status": 201,
                "response": {},
            }
            self._send(503, {
                "detail": "暂时不可用",
                "code": "TEMPORARILY_UNAVAILABLE",
                "personal_read_version": None,
            })
            return
        if note == "queue":
            self._send(503, {
                "detail": "暂时不可用",
                "code": "TEMPORARILY_UNAVAILABLE",
                "personal_read_version": None,
            })
            return
        if note == "conflict":
            self._send(409, {
                "detail": "条目已修订，请保留观察并核对新版本",
                "code": "REVISION_CONFLICT",
                "current_revision": ITEM_DETAIL["revision"],
                "personal_read_version": None,
            })
            return
        if note == "idempotency-reuse":
            self._send(409, {
                "detail": "操作编号已用于不同请求",
                "code": "IDEMPOTENCY_KEY_REUSED",
                "personal_read_version": None,
            })
            return
        if note == "in-progress":
            self._send(409, {
                "detail": "操作仍在处理中",
                "code": "OPERATION_IN_PROGRESS",
                "personal_read_version": None,
            })
            return

        global COMMIT_SEQ
        COMMIT_SEQ += 1
        check_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        checked_at = "2026-12-02T10:05:00Z"
        check = {
            "check_id": check_id,
            "item_id": ITEM_ID,
            "item_revision": ITEM_DETAIL["revision"],
            "criteria_snapshot_hash": ITEM_DETAIL["criteria_snapshot_hash"],
            "operation_id": operation_id,
            "commit_seq": COMMIT_SEQ,
            "record_kind": "inspection",
            "result": result,
            "note": note,
            "checked_at": checked_at,
            "created_at": checked_at,
            "supersedes_check_id": None,
            "measurements": [],
            "attachment_refs": [],
            "voided": False,
            "current_version": True,
            "attachment_issues": [],
        }

        # 测试 stub 的 GET 详情会反映最后一次 POST；生产服务不在本文件。
        ITEM_DETAIL["current_check"] = dict(check)
        ITEM_DETAIL["current_result"] = result

        checklist = copy.deepcopy(CHECKLIST_DETAIL)
        checklist["items"] = [copy.deepcopy(ITEM_DETAIL)]
        item = copy.deepcopy(ITEM_DETAIL)
        response = {
            "check": copy.deepcopy(check),
            "item": item,
            "checklist": checklist,
            "operation_id": operation_id,
            "personal_read_version": None,
        }
        RECEIPTS[operation_id.lower()] = {
            "operation_id": operation_id,
            "scope": "checklist-item:checks",
            "response_status": 201,
            "response": copy.deepcopy(response),
        }
        self._send(201, response)

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"reno stub listening on http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopping", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

"""Isolated personal/field environment for the frozen cross-client contract.

Mirrors ``tests/test_personal_projects.py::personal_env`` on purpose: contract
playback must not depend on a product test module whose fixture may be refactored
for unrelated reasons. The scenario is deterministic and rebuilt per test.
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from reno import config, db, personal_schema

SOURCE_OPERATION = "11111111-1111-4111-8111-111111111111"
CHECKLIST_OPERATION = "22222222-2222-4222-8222-222222222222"
UPLOAD_OPERATION = "33333333-3333-4333-8333-333333333333"
CHECK_OPERATION = "44444444-4444-4444-8444-444444444444"


def _envelope(changes, *, base=None, epoch=1, op):
    value = {"operation_id": op, "primary_epoch": epoch, "changes": changes}
    if base is not None:
        value["base_revision"] = base
    return value


def _png() -> bytes:
    payload = io.BytesIO()
    Image.new("RGB", (4, 4), (220, 40, 40)).save(payload, "PNG")
    return payload.getvalue()


def _png_alt() -> bytes:
    payload = io.BytesIO()
    Image.new("RGB", (4, 4), (40, 120, 220)).save(payload, "PNG")
    return payload.getvalue()


GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!"
       b"\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00"
       b"\x00\x02\x02D\x01\x00;")


@pytest.fixture()
def contract_env(tmp_path, monkeypatch):
    root = tmp_path / "contract"
    for name, path in {"DATA": root / "data", "MEDIA": root / "media", "ORIG": root / "media/originals",
                       "FRAMES": root / "media/frames", "AUDIO": root / "media/audio",
                       "FRAME_CACHE": root / "frames_cache"}.items():
        monkeypatch.setattr(config, name, path)
    monkeypatch.setenv("RENO_DATA_DIR", str(root / "data"))
    config.set_local({"personal_features_enabled": True, "field_checks_enabled": True, "web_ui": "classic",
                      "node_role": "all", "auth_token": ""})
    db.initialize()
    from reno import storage_admin
    storage_admin.setup()
    con = db.connect()
    personal_schema.install(con)
    personal_schema.seed(con)
    con.commit()
    con.close()
    from app.main import create_app
    from app.personal_api import router
    app = create_app()
    if not any(getattr(route, "path", "") == "/api/projects/default" for route in app.routes):
        app.include_router(router)
    client = TestClient(app)

    capabilities = client.get("/api/capabilities").json()
    project = client.get("/api/projects/default").json()["project"]
    project_id = project["project_id"]
    epoch = capabilities["primary_epoch"]

    source_response = client.post(
        f"/api/projects/{project_id}/sources",
        json=_envelope({"title": "合同样例来源", "source_type": "site_photo"}, epoch=epoch, op=SOURCE_OPERATION),
    )
    assert source_response.status_code == 201, source_response.text
    source = source_response.json()["source"]

    checklist_response = client.post(
        f"/api/projects/{project_id}/checklists",
        json=_envelope({
            "title": "合同样例清单", "space": "卫生间", "stage": "泥瓦",
            "items": [{
                "title": "现场拍照记录", "method_text": "目视并拍照记录",
                "basis_kind": "observation_only", "criteria_state": "needs_verification",
            }],
        }, epoch=epoch, op=CHECKLIST_OPERATION),
    )
    assert checklist_response.status_code == 201, checklist_response.text
    checklist = checklist_response.json()["checklist"]
    item = checklist["items"][0]

    png = _png()
    upload_response = client.post(
        f"/api/sources/{source['source_id']}/attachments",
        headers={"X-Operation-Id": UPLOAD_OPERATION, "X-Primary-Epoch": str(epoch)},
        files={"file": ("contract.png", png, "image/png")},
    )
    assert upload_response.status_code == 201, upload_response.text
    attachment = upload_response.json()["attachment"]

    check_response = client.post(
        f"/api/checklist-items/{item['item_id']}/checks",
        json=_envelope({
            "record_kind": "inspection", "result": "unable_to_verify", "note": "合同样例观察",
            "criteria_snapshot_hash": item["criteria_snapshot_hash"],
        }, base=item["revision"], epoch=epoch, op=CHECK_OPERATION),
    )
    assert check_response.status_code == 201, check_response.text

    yield {
        "client": client, "root": root, "project": project, "project_id": project_id, "epoch": epoch,
        "source": source, "source_id": source["source_id"], "source_operation_id": SOURCE_OPERATION,
        "checklist": checklist, "checklist_id": checklist["instance_id"],
        "item": item, "item_id": item["item_id"], "item_criteria_hash": item["criteria_snapshot_hash"],
        "attachment": attachment, "attachment_id": attachment["attachment_id"], "png": png,
        "png_alt": _png_alt(), "gif": GIF,
        "upload_operation_id": UPLOAD_OPERATION, "check_operation_id": CHECK_OPERATION,
        "checklist_operation_id": CHECKLIST_OPERATION,
    }

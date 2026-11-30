"""Write endpoints answer malformed bodies with a 4xx, never a 5xx.

Reuses the personal fixture that installs the schema and the default project.
"""
import json
import uuid

import pytest
from tests.test_personal_projects import personal_env  # noqa: F401

JUNK_BODIES = [
    "{}",
    "[]",
    "null",
    "not json at all",
    json.dumps({"operation_id": "x"}),
    json.dumps({"operation_id": 5, "primary_epoch": 1, "changes": {}}),
    json.dumps({"operation_id": str(uuid.uuid4()), "primary_epoch": "1", "changes": {}}),
    json.dumps({"operation_id": str(uuid.uuid4()), "primary_epoch": 1, "changes": None}),
    json.dumps({"operation_id": str(uuid.uuid4()), "primary_epoch": 1, "changes": {"title": "x" * 5000}}),
    json.dumps({"operation_id": str(uuid.uuid4()), "primary_epoch": 1, "changes": {"title": 5}}),
    json.dumps({"selection": "not a list"}),
    json.dumps({"selection": [{"card_id": "../../etc/passwd", "revision": "x"}]}),
]


def write_cases(project_id, card_id, source_id):
    return [
        ("post", f"/api/projects/{project_id}/decision-cards"),
        ("patch", f"/api/projects/{project_id}"),
        ("patch", f"/api/decision-cards/{card_id}"),
        ("post", f"/api/decision-cards/{card_id}/evidence"),
        ("post", f"/api/projects/{project_id}/decision-cards/export"),
        ("post", f"/api/projects/{project_id}/decision-cards/share-preview"),
        ("post", f"/api/projects/{project_id}/sources"),
        ("patch", f"/api/sources/{source_id}"),
    ]


def send(client, method, path, body):
    return client.post(path, content=body, headers={"content-type": "application/json"}) if method == "post" \
        else client.patch(path, content=body, headers={"content-type": "application/json"})


@pytest.mark.parametrize("body", JUNK_BODIES)
def test_personal_writes_reject_junk_without_5xx(personal_env, body):
    env = personal_env
    project_id = env["project"]["project_id"]
    failures = []
    for method, path in write_cases(project_id, "not-a-card", "not-a-source"):
        response = send(env["client"], method, path, body)
        if not 400 <= response.status_code < 500:
            failures.append((method, path, response.status_code, response.text[:160]))
    assert not failures, failures


@pytest.mark.parametrize("path", ["/api/decision-cards/../../etc/passwd", "/api/decision-cards/..%2F..%2Fetc%2Fpasswd"])
def test_write_route_ids_are_not_paths(personal_env, path):
    response = personal_env["client"].patch(path, content="{}", headers={"content-type": "application/json"})
    assert 400 <= response.status_code < 500, response.text

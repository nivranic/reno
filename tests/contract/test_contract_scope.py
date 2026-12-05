"""The frozen scope is data, not a promise in prose: exactly ten endpoints."""
from __future__ import annotations

import json
from pathlib import Path

CASES = Path(__file__).resolve().parents[2] / "contracts" / "cases"
FROZEN = {
    ("GET", "/api/capabilities"),
    ("GET", "/api/projects/default"),
    ("GET", "/api/projects/<project_id>/checklists"),
    ("GET", "/api/checklists/<checklist_id>"),
    ("GET", "/api/projects/<project_id>/sources"),
    ("GET", "/api/attachments/<attachment_id>/file"),
    ("POST", "/api/projects/<project_id>/sources"),
    ("POST", "/api/sources/<source_id>/attachments"),
    ("POST", "/api/checklist-items/<item_id>/checks"),
    ("GET", "/api/operations/<source_operation_id>"),
}


def load() -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(CASES.glob("**/*.json"))]


def test_frozen_scope_is_exactly_ten_endpoints():
    cases = load()
    assert len(cases) == 10
    assert {(case["method"], case["path"]) for case in cases} == FROZEN
    assert len({case["id"] for case in cases}) == len(cases)


def test_every_case_has_a_recorded_main_response():
    for case in load():
        assert "expected" in case, case["id"]
        assert "status" in case["expected"], case["id"]

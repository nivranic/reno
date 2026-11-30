"""Seed the optional QA fixture for the budget waiting-task browser spec.

The spec needs a real pending job that is blocked on an indeterminate provider
attempt, so the panel can show 「等待条件允许」/「已手动暂停」 and the pause and
resume endpoints can be exercised without faking the API. This writer inserts
those rows through the same budget identity and snapshot helpers the ledger
uses, under the caller's existing lifetime guard.

Only synthetic QA data: no provider call, no real request id, no network.
"""
from __future__ import annotations

import hashlib
import uuid

from reno import budget, budget_contract as contract, tasks


def add_budget_task_fixture(con) -> dict:
    """Insert one blocked report job plus one indeterminate model attempt."""
    job_id = tasks.enqueue(con, kind="report")
    job = con.execute("SELECT * FROM job WHERE job_id=?", (job_id,)).fetchone()
    library = con.execute("SELECT value FROM meta WHERE key='library_id'").fetchone()[0]
    now = budget._now(None)
    stamp = budget._stamp(now)
    request = hashlib.sha256(f"qa-budget-task:{job_id}".encode()).hexdigest()
    spec = budget.OperationSpec(job["continuation_id"], job["execution_generation"], "model",
                                "qa-budget-task:1", request, job_id)
    _, identity_sha, operation_id = budget._identity(spec, library)
    con.execute("""INSERT INTO budget_operation(operation_id,library_id,identity_sha256,continuation_id,
        execution_generation,kind,suboperation_key,input_sha256,root_job_id,wait_details_json,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (operation_id, library, identity_sha, spec.continuation_id,
        spec.execution_generation, spec.kind, spec.suboperation_key, request, job_id, "{}", stamp, stamp))
    settings = budget._policy(None)
    window = contract.period_for(settings, now)
    window_public = {**window.public(), "start_utc": budget._stamp(window.start_utc),
                     "end_utc": budget._stamp(window.end_utc)}
    snapshot = {"format_version": 1, "policy": settings.public(), "window": window_public,
                "units": {"model_attempts": 1, "reserved_output_tokens": 100, "download_videos": 0},
                "result_bound": budget.MAX_RESULT_BYTES, "adapter": "paas_v4", "pacing_slot": None,
                "admitted_at": stamp}
    raw, sha, attempt_id = budget._json(snapshot), budget._digest(snapshot), str(uuid.uuid4())
    token = hashlib.sha256(str(uuid.uuid4()).encode()).hexdigest()
    first = {"format_version": 1, "reservation": snapshot, "attempt_id": attempt_id, "ordinal": 1,
             "request_sha256": request, "dispatch_token_sha256": token, "dispatched_at": stamp}
    con.execute("""INSERT INTO budget_attempt(attempt_id,operation_id,ordinal,request_sha256,state,
        initial_reservation_json,initial_reservation_sha256,current_reservation_json,current_reservation_sha256,
        current_policy_sha256,current_period_key,current_window_start_utc,current_window_end_utc,
        first_dispatch_json,first_dispatch_sha256,dispatch_token_sha256,dispatched_at,indeterminate_at,
        last_admitted_at,created_at,updated_at,reservation_held)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (attempt_id, operation_id, 1, request,
        "indeterminate", raw, sha, raw, sha, contract.policy_sha256(settings), window.period_key,
        window_public["start_utc"], window_public["end_utc"], budget._json(first), budget._digest(first), token,
        stamp, stamp, stamp, stamp, stamp, 1))
    con.execute("UPDATE job SET wait_mode='blocked',blocked_reason='indeterminate',not_before=NULL "
                "WHERE job_id=?", (job_id,))
    return {"job_id": job_id, "operation_id": operation_id, "attempt_id": attempt_id}

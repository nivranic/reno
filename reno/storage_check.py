"""Read-only readiness check for the four storage roots of a library.

A library moved between machines can keep its lock markers with the wrong
permissions (for example a copy made on NTFS and unpacked on Linux). Reads that
need the lifecycle guard then fail with STORAGE_UNSAFE_PATH while unrelated
reads still work, which is hard to diagnose from the UI. This module reports
the exact per-root state and the commands that repair it; it never changes a
file, creates a directory or takes an exclusive lock.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

from . import storage_admin, storage_lifecycle as lifecycle


def _root_report(root: Path) -> dict:
    marker = root / lifecycle.LOCK_NAME
    report = {"root": str(root), "exists": root.is_dir(), "marker": marker.exists(),
              "mode": None, "mode_ok": None, "owner_ok": None, "content_ok": None}
    if not marker.exists():
        return report
    try:
        report["content_ok"] = marker.read_bytes() == lifecycle._MARKER
    except OSError:
        report["content_ok"] = False
    if os.name != "nt":
        try:
            info = os.stat(marker)
        except OSError:
            return report
        mode = stat.S_IMODE(info.st_mode)
        report["mode"] = oct(mode)
        report["mode_ok"] = mode & 0o077 == 0
        report["owner_ok"] = info.st_uid == os.geteuid()
    return report


def inspect(profile=None) -> dict:
    """Report per-root readiness and the repair commands; never mutates."""
    value = storage_admin.profile() if profile is None else profile
    roots = [_root_report(Path(root)) for root in value.roots]
    verdict = "ok"
    try:
        with lifecycle.shared(value, timeout=0) as guard:
            guard.verify()
    except lifecycle.StorageLifecycleError as error:
        verdict = error.code
    fix = []
    for report in roots:
        if report["mode_ok"] is False:
            fix.append("chmod 600 " + str(Path(report["root"]) / lifecycle.LOCK_NAME))
    advice = None
    if verdict == "STORAGE_NOT_INITIALIZED":
        advice = "run: reno storage-init (creates the missing lock markers; needs an existing database)"
    elif verdict != "ok" and not fix:
        advice = ("a marker is missing, replaced, hard-linked or not owned by this user; "
                  "confirm nothing else is rewriting these files, then run: reno storage-init")
    return {"verdict": verdict, "platform": os.name, "roots": roots, "fix": fix,
            "advice": advice, "marker_bytes": len(lifecycle._MARKER)}

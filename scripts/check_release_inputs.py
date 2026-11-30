"""Verify a release manifest covers every tracked production file.

The delivery package only contains what its manifest lists, so a module added
after that manifest was frozen silently stays out of the archive. Running this
against a candidate manifest before shipping turns that into a failure.

Usage: python scripts/check_release_inputs.py <production-manifest.json> [--commit REF]
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Everything the package ships: the Python package and web app, deployment
# helpers, the worker entry point, and the two root dependency files.
PRODUCTION = re.compile(r"^(?:reno|app|deploy|worker)/|^(?:pyproject\.toml|requirements\.txt)$")


def production_files(commit: str = "HEAD") -> list[str]:
    listing = subprocess.check_output(
        ["git", "-C", str(REPO), "ls-tree", "-r", "--name-only", commit], text=True)
    return sorted(name for name in listing.splitlines() if PRODUCTION.match(name))


def check(manifest: dict, files: list[str]) -> dict:
    listed = set(manifest)
    tracked = set(files)
    missing = sorted(tracked - listed)
    stale = sorted(listed - tracked)
    return {"ok": not missing and not stale, "missing": missing, "stale": stale,
            "tracked": len(tracked), "listed": len(listed)}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    commit = "HEAD"
    if "--commit" in argv:
        index = argv.index("--commit")
        commit = argv[index + 1]
        del argv[index:index + 2]
    manifest = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    result = check(manifest, production_files(commit))
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""Guard the PR fast set list against silent rot."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "tests" / "pr_fast.txt"


def test_pr_fast_list_names_the_reviewed_28_files() -> None:
    entries = [
        line.strip()
        for line in LIST.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert len(entries) == 28
    assert len(set(entries)) == 28
    missing = [entry for entry in entries if not (ROOT / entry).is_file()]
    assert not missing, f"PR fast list points at missing files: {missing}"
    assert all(entry.endswith(".py") for entry in entries)

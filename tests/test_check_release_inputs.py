"""The release manifest must list exactly the tracked production files."""
import pytest

from scripts.check_release_inputs import PRODUCTION, check, main


@pytest.mark.parametrize(("name", "production"), [
    ("reno/storage_check.py", True), ("app/main.py", True), ("deploy/deploy.sh", True),
    ("worker/__init__.py", True), ("pyproject.toml", True), ("requirements.txt", True),
    ("tests/test_api.py", False), ("docs/deploy.md", False), ("frontend/src/app.tsx", False),
    ("scripts/check_release_inputs.py", False), ("reno", False),
])
def test_production_surface(name, production):
    assert bool(PRODUCTION.match(name)) is production


def test_a_listed_surface_is_ok():
    files = ["reno/a.py", "app/main.py", "requirements.txt"]
    assert check({name: {} for name in files}, files) == {
        "ok": True, "missing": [], "stale": [], "tracked": 3, "listed": 3}


def test_a_new_module_missing_from_the_manifest_is_reported():
    files = ["reno/a.py", "reno/b.py"]
    result = check({"reno/a.py": {}}, files)
    assert result["ok"] is False and result["missing"] == ["reno/b.py"] and result["stale"] == []


def test_a_manifest_entry_without_a_file_is_reported():
    result = check({"reno/a.py": {}, "reno/gone.py": {}}, ["reno/a.py"])
    assert result["ok"] is False and result["stale"] == ["reno/gone.py"] and result["missing"] == []


def test_cli_returns_one_for_a_gap(tmp_path, capsys):
    manifest = tmp_path / "production-manifest.json"
    manifest.write_text('{"reno/a.py": {}}', encoding="utf-8")
    assert main([str(manifest), "--commit", "HEAD"]) == 1
    assert '"missing"' in capsys.readouterr().out

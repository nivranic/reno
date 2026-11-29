"""Run the deploy driver with isolated filesystem and stubbed privileged commands."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEPLOY_TOOLS = ("deploy.sh", "deploy_support.py", "tls.sh", "nginx-reno.conf")
SOURCE_COMMIT = "a1" * 20
OTHER_COMMIT = "b2" * 20
SOURCE_REQUIREMENTS = b"example-app==1.2.3\n"


@pytest.fixture()
def driver(tmp_path):
    if os.name == "nt":
        pytest.skip("Full POSIX deploy driver is exercised in the isolated Linux harness")
    template, dest = tmp_path / "template", tmp_path / "app"
    launcher = tmp_path / "launcher"
    for checkout in (template, launcher):
        tools = checkout / "deploy"
        tools.mkdir(parents=True)
        for filename in DEPLOY_TOOLS:
            shutil.copy2(ROOT / "deploy" / filename, tools / filename)
    (template / "frontend").mkdir()
    (template / "requirements.txt").write_bytes(SOURCE_REQUIREMENTS)
    archive = tmp_path / "dist.tgz"
    for path, content in ((archive, b"index"), (tmp_path / "replacement-dist.tgz", b"changed")):
        with tarfile.open(path, "w:gz") as tar:
            item = tarfile.TarInfo("dist/index.html")
            item.size = len(content)
            tar.addfile(item, io.BytesIO(content))
    harness = tmp_path / "driver.sh"
    harness.write_text(r'''#!/usr/bin/env bash
set -euo pipefail
record() { printf '%s\n' "$*" >> "$RENO_DRIVER_ROOT/calls"; }
substitute_bundle() {
  local bundle="$1"
  mv -- "$bundle" "$bundle.moved"
  mkdir -m 700 -- "$bundle"
  printf 'substituted driver\n' > "$bundle/deploy.sh"
  printf 'unexpected entry\n' > "$bundle/unexpected"
}
git() {
  record "git $*"
  if [ "$1" = clone ]; then
    local target="${*: -1}"
    cp -R "$RENO_DRIVER_ROOT/template" "$target"
    mkdir "$target/.git"
    return
  fi
  case "$*" in
    *' status --porcelain')
      if [ "${DIRTY:-0}" != 0 ] || { [ -f "$RENO_DRIVER_ROOT/target-args" ] && [ "${DIRTY_AFTER_HANDOFF:-0}" != 0 ]; }; then
        printf ' M tracked.py\n'
      fi
      ;;
    *' branch --show-current')
      if [ -f "$RENO_DRIVER_ROOT/target-args" ]; then
        printf '%s\n' "${CHECKOUT_BRANCH_AFTER_HANDOFF:-main}"
      else
        printf '%s\n' "${CHECKOUT_BRANCH-main}"
      fi
      ;;
    *' rev-parse --verify FETCH_HEAD^{commit}') printf '%s\n' "$FETCHED_COMMIT";;
    *' rev-parse --verify HEAD^{commit}')
      if [ -f "$RENO_DRIVER_ROOT/target-args" ]; then
        printf '%s\n' "${CHECKED_OUT_COMMIT_AFTER_HANDOFF:-$CHECKED_OUT_COMMIT}"
      else
        printf '%s\n' "$CHECKED_OUT_COMMIT"
      fi
      ;;
    *' rev-list --count '*) printf '%s\n' "${LOCAL_COMMITS:-0}";;
    *' fetch --quiet origin '*)
      if [ "${REPLACE_DIST_ON_FETCH:-0}" = 1 ]; then
        cp "$RENO_DRIVER_ROOT/replacement-dist.tgz" "$RENO_DRIVER_ROOT/dist.tgz"
      fi
      ;;
    *' merge --quiet --ff-only '*)
      if [ -d "$RENO_DRIVER_ROOT/updated-tools" ]; then
        local file
        for file in "$RENO_DRIVER_ROOT"/updated-tools/*; do
          # Write into the same inode so the test also exercises a launcher
          # whose running script would otherwise still be read after Git.
          cat -- "$file" > "$RENO_DRIVER_ROOT/app/deploy/${file##*/}"
        done
      fi
      ;;
    *' ls-tree --full-tree '*" -- requirements.txt")
      printf '100644 blob aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\trequirements.txt\n'
      ;;
    *' cat-file blob '*:requirements.txt)
      cat -- "$RENO_DRIVER_ROOT/template/requirements.txt" || return $?
      ;;
    *' ls-tree --full-tree '*|*' cat-file blob '*)
      local release="$RENO_DRIVER_ROOT/template/deploy"
      [ ! -d "$RENO_DRIVER_ROOT/updated-tools" ] || release="$RENO_DRIVER_ROOT/updated-tools"
      local path="${*: -1}"
      local file="$release/${path##*/}"
      if [[ "$*" == *' ls-tree --full-tree '* ]]; then
        if [ -L "$file" ]; then
          printf '120000 blob aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\t%s\n' "$path"
        elif [ -f "$file" ]; then
          printf '100644 blob aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\t%s\n' "$path"
        fi
      else
        cat -- "$file" || return $?
      fi
      ;;
  esac
  return 0
}
make_stub_venv() {
  local target="$1"
  mkdir -p "$target/bin"
  cat > "$target/bin/python" <<'PYTHON'
#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == -c && "$2" == 'from reno '* ]]; then
  printf 'prepare-db\napplication python %s\n' "$0" >> "$RENO_DRIVER_ROOT/calls"
  if [ "${SUBSTITUTE_PARENT_BUNDLE:-0}" = 1 ]; then
    bundle="$(sed -n '/^bundle /{s/^bundle //;p;q;}' "$RENO_DRIVER_ROOT/calls")"
    substitute_bundle "$bundle"
  fi
  exit "${PREPARE_FAIL:-0}"
fi
if [ "${2:-}" = health ]; then
  printf 'health %s\n' "${*:4}" >> "$RENO_DRIVER_ROOT/calls"
  exec "$RENO_REAL_PYTHON" -c 'import json,sys; assert json.load(open(sys.argv[1]))["auth_token"] == "retained-secret"' "$3"
fi
exec "$RENO_REAL_PYTHON" "$@"
PYTHON
  printf '#!/bin/sh\nexit 0\n' > "$target/bin/pip"
  chmod +x "$target/bin/python" "$target/bin/pip"
}
python3() {
  record "python3 $1"
  if [ "$1" = - ] && [ "$2" = create ]; then
    local bundle bundle_record
    bundle_record="$(command "$RENO_REAL_PYTHON" "$@")"
    bundle="${bundle_record#*$'\n'}"
    if [ "${UNEXPECTED_BUNDLE_FILE:-0}" = 1 ] && ! grep -q '^bundle ' "$RENO_DRIVER_ROOT/calls"; then
      printf 'unknown\n' > "$bundle/unexpected"
    fi
    record "bundle $bundle"
    printf '%s\n' "$bundle_record"
    return
  fi
  if [ "$1" = - ] && [ "$2" = fingerprint ] && [ "$3" = "$RENO_DRIVER_ROOT/app/deploy" ] &&
      [ "${REPLACE_LIVE_DRIVER_AFTER_FINGERPRINT:-0}" = 1 ] && [ ! -f "$RENO_DRIVER_ROOT/replaced-live-driver" ]; then
    local fingerprint
    fingerprint="$(command "$RENO_REAL_PYTHON" "$@")" || return $?
    printf '%s\n' '#!/usr/bin/env bash' 'record "live driver executed"' 'exit 47' > "$3/deploy.sh"
    : > "$RENO_DRIVER_ROOT/replaced-live-driver"
    printf '%s\n' "$fingerprint"
    return
  fi
  if [[ "$1" == -c && "$2" == *serialize* && "${CHECKPOINT_RUNTIME_FAIL:-0}" == 1 ]]; then
    return 1
  fi
  if [ "${2:-}" = verify-python-lock ]; then
    record 'verify-python-lock'
    return "${PYTHON_LOCK_PREFLIGHT_STATUS:-0}"
  fi
  if [ "${2:-}" = install-python-lock ]; then
    record 'install-python-lock'
    shift 2
    local candidate="" requirements=""
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --venv-root) candidate="$2/checked-venv"; shift 2;;
        --requirements) requirements="$2"; shift 2;;
        *) shift;;
      esac
    done
    [ "$requirements" = - ] || return 17
    [ "$candidate" = "$RENO_DRIVER_ROOT/app.venvs/checked-venv" ] || return 18
    cat > "$RENO_DRIVER_ROOT/locked-source-requirements"
    if [ "${PYTHON_LOCK_INSTALL_STATUS:-0}" != 0 ]; then
      return "$PYTHON_LOCK_INSTALL_STATUS"
    fi
    make_stub_venv "$candidate"
    printf '%s\n' "$candidate/bin/python"
    return
  fi
  if [ "$1" = -m ] && [ "$2" = venv ]; then
    make_stub_venv "$3"
    return
  fi
  command "$RENO_REAL_PYTHON" "$@"
}
id() { printf '0\n'; }
apt-get() { record "apt-get $*"; }
useradd() { record "useradd $*"; }
chown() { record "chown $*"; }
runuser() { record 'runuser'; shift 3; "$@"; }
systemctl() { record "systemctl $*"; }
mktemp() {
  if [[ "${1:-}" == /etc/systemd/system/* ]]; then command mktemp "$RENO_DRIVER_ROOT/unit.XXXXXX";
  else command mktemp "$@"; fi
}
mv() {
  if [ "${*: -1}" = /etc/systemd/system/reno.service ]; then
    local source="${@: -2:1}"; command mv "$source" "$RENO_DRIVER_ROOT/reno.service"
  else command mv "$@"; fi
}
node() { record 'node version check'; return "${NODE_FAIL:-0}"; }
npm() { record "npm $*"; mkdir -p dist; printf index > dist/index.html; }
export -f record substitute_bundle git make_stub_venv python3 id apt-get useradd chown runuser systemctl mktemp mv node npm
if [[ -v TEST_HANDOFF_RECORD ]]; then
  exec {test_fd}<<<"$BASHPID:$TEST_HANDOFF_RECORD"
  export RENO_DEPLOY_SOURCE_HANDOFF_FD="$test_fd"
fi
exec /bin/bash ${TRACE_DRIVER:+-x} "$RENO_DRIVER_LAUNCH" "$@"
''', encoding="utf-8")
    def run(extra=(), *, env_changes=None, dist=True, clear_log=True, same_directory=False, skip_deps=True):
        if clear_log and (tmp_path / "calls").exists(): (tmp_path / "calls").unlink()
        env = {key: value for key, value in os.environ.items() if not key.startswith("RENO_DEPLOY_")}
        script = (dest if same_directory else launcher) / "deploy/deploy.sh"
        env.update(RENO_DRIVER_ROOT=str(tmp_path), RENO_DRIVER_LAUNCH=str(script), RENO_REAL_PYTHON=sys.executable,
                   RENO_DEPLOY_AUTH_TOKEN="retained-secret", FETCHED_COMMIT=SOURCE_COMMIT,
                   CHECKED_OUT_COMMIT=SOURCE_COMMIT)
        env.update(env_changes or {})
        args = ["--skip-deps"] if skip_deps else []
        args += ["--dest", str(dest)]
        if dist: args += ["--dist-tgz", str(archive)]
        result = subprocess.run(["/bin/bash", str(harness), *args, *extra], env=env, capture_output=True,
                                text=True, timeout=25)
        calls = (tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else ""
        return result, calls
    return run, tmp_path, dest


def staged_update(root, *, compatible=True):
    updated = root / "updated-tools"
    shutil.copytree(root / "launcher/deploy", updated)
    driver = updated / "deploy.sh"
    body = driver.read_text(encoding="utf-8")
    if not compatible:
        body = body.replace("# reno-deploy-source-protocol: 2", "# reno-deploy-source-protocol: 1", 1)
    body = body.replace(
        "set +x\n",
        '''set +x
record "target driver"
record "captured driver path $0"
printf '%s\\0' "$@" > "$RENO_DRIVER_ROOT/target-args"
''',
        1,
    )
    driver.write_text(body, encoding="utf-8")
    helper = updated / "deploy_support.py"
    body = helper.read_text(encoding="utf-8")
    entry = 'if __name__ == "__main__":\n'
    body = body.replace(entry, entry + '''    with open(os.environ["RENO_DRIVER_ROOT"] + "/target-helper-calls", "a") as calls:
        calls.write(sys.argv[1] + "\\n")
    if os.environ.get("CHANGE_TOOLS_IN_HANDOFF") and sys.argv[1] == "config-role":
        with open(os.environ["RENO_DRIVER_ROOT"] + "/app/deploy/nginx-reno.conf", "a") as changed:
            changed.write("\\n# another change\\n")
''', 1)
    helper.write_text(body, encoding="utf-8")
    return updated


def test_unsupported_python_sqlite_is_rejected_before_checkout_or_data_mutation(driver):
    run, root, dest = driver
    result, calls = run(["--no-service"], env_changes={"CHECKPOINT_RUNTIME_FAIL": "1"})
    assert result.returncode != 0
    assert "python3 >= 3.11 with SQLite serialize/deserialize required" in result.stderr
    assert not dest.exists()
    assert "git " not in calls and "prepare-db" not in calls
    assert "systemctl" not in calls and "chown" not in calls


def test_no_service_is_install_only_without_health_sleep_or_privileged_commands(driver):
    run, root, dest = driver
    result, calls = run(["--no-service", "--role", "cloud"])
    assert result.returncode == 0, result.stderr
    assert (dest / "frontend/dist/index.html").read_text() == "index"
    assert "prepare-db" in calls
    assert not any(value in calls for value in ("systemctl", "health", "chown", "node version"))
    assert not (root / "reno.service").exists()


@pytest.mark.parametrize("no_service", [False, True])
def test_new_nested_parents_match_service_access_requirements(driver, no_service):
    run, root, _ = driver
    existing = root / "existing"
    existing.mkdir(mode=0o750)
    existing.chmod(0o750)
    install = existing / "release" / "install" / "reno"
    data = existing / "libraries" / "active" / "data"
    args = ["--dest", str(install), "--data-dir", str(data)]
    if no_service:
        args.append("--no-service")
    result, _ = run(args)
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(existing.stat().st_mode) == 0o750
    parent_mode = 0o700 if no_service else 0o755
    for parent in (install.parent, install.parent.parent, data.parent, data.parent.parent):
        assert stat.S_IMODE(parent.stat().st_mode) == parent_mode
    assert stat.S_IMODE(data.stat().st_mode) == 0o700


@pytest.mark.parametrize(("digest", "dist", "error"), [
    ("", True, "--dist-sha256 cannot be empty"),
    ("x" * 64, True, "--dist-sha256 must be 64 hexadecimal characters"),
    ("0" * 64, False, "--dist-sha256 requires --dist-tgz"),
])
def test_invalid_dist_digest_options_fail_before_deployment(driver, digest, dist, error):
    run, _, dest = driver
    result, calls = run(["--no-service", "--dist-sha256", digest], dist=dist)
    assert result.returncode != 0
    assert error in result.stderr
    assert not calls
    assert not dest.exists()


def test_dist_digest_mismatch_fails_before_checkout_or_install(driver):
    run, _, dest = driver
    result, calls = run(["--no-service", "--dist-sha256", "0" * 64])
    assert result.returncode != 0
    assert "frontend archive SHA-256 verification failed" in result.stderr
    assert "git " not in calls and "prepare-db" not in calls
    assert not dest.exists()


def test_dist_digest_is_verified_again_before_replacing_dist(driver):
    run, root, dest = driver
    digest = hashlib.sha256((root / "dist.tgz").read_bytes()).hexdigest().upper()
    args = ["--no-service", "--dist-sha256", digest]
    result, calls = run(args)
    assert result.returncode == 0, result.stderr
    assert "prepare-db" in calls and "node version" not in calls
    index = dest / "frontend/dist/index.html"
    assert index.read_bytes() == b"index"

    result, calls = run(args, env_changes={"REPLACE_DIST_ON_FETCH": "1"})
    assert result.returncode != 0
    assert "fetch --quiet origin" in calls and "prepare-db" not in calls
    assert (root / "dist.tgz").read_bytes() == (root / "replacement-dist.tgz").read_bytes()
    assert index.read_bytes() == b"index"


@pytest.mark.parametrize("commit", ["", SOURCE_COMMIT[:12], "x" * 40])
def test_invalid_source_commit_fails_before_deployment(driver, commit):
    run, _, dest = driver
    result, calls = run(["--source-commit", commit])
    assert result.returncode != 0
    assert "--source-commit must be a full Git commit ID" in result.stderr
    assert not calls and not dest.exists()


@pytest.mark.parametrize("commit", [SOURCE_COMMIT, "a1" * 32])
def test_fresh_clone_accepts_expected_source_commit(driver, commit):
    run, _, dest = driver
    result, calls = run(["--no-service", "--source-commit", commit.upper()],
                        env_changes={"CHECKED_OUT_COMMIT": commit})
    assert result.returncode == 0, result.stderr
    assert calls.index("git clone") < calls.index("rev-parse --verify HEAD^{commit}") < calls.index("python3 -m")
    assert (dest / "frontend/dist/index.html").read_bytes() == b"index"


@pytest.mark.parametrize(("env_changes", "error"), [
    ({"CHECKED_OUT_COMMIT": OTHER_COMMIT}, "checked-out commit differs from --source-commit"),
    ({"CHECKOUT_BRANCH": ""}, "checkout branch differs"),
])
def test_fresh_clone_mismatch_cannot_install_application(driver, env_changes, error):
    run, _, dest = driver
    result, calls = run(["--source-commit", SOURCE_COMMIT], env_changes=env_changes)
    assert result.returncode != 0 and error in result.stderr
    assert "git clone" in calls and "python3 -m" not in calls and "systemctl" not in calls
    assert not (dest / "frontend/dist").exists()
    assert not (dest / "config.local.json").exists()


def test_advanced_branch_fails_before_merging_or_installing(driver):
    run, _, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    result, calls = run(["--source-commit", SOURCE_COMMIT], env_changes={"FETCHED_COMMIT": OTHER_COMMIT})
    assert result.returncode != 0
    assert "fetched branch commit differs from --source-commit" in result.stderr
    assert "fetch --quiet origin refs/heads/main" in calls
    assert "merge --quiet --ff-only" not in calls and "python3 -m" not in calls and "systemctl" not in calls


@pytest.mark.parametrize("final_commit", [SOURCE_COMMIT, OTHER_COMMIT])
def test_pinned_upgrade_merges_exact_fetched_commit_and_rechecks_head(driver, final_commit):
    run, _, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    result, calls = run(["--no-service", "--source-commit", SOURCE_COMMIT],
                        env_changes={"CHECKED_OUT_COMMIT": final_commit})
    fetched = calls.index("rev-parse --verify FETCH_HEAD^{commit}")
    ancestry = calls.index(f"rev-list --count {SOURCE_COMMIT}..HEAD")
    merge = calls.index(f"merge --quiet --ff-only {SOURCE_COMMIT}")
    checked_out = calls.index("rev-parse --verify HEAD^{commit}")
    assert fetched < ancestry < merge < checked_out
    if final_commit == SOURCE_COMMIT:
        assert result.returncode == 0, result.stderr
        assert checked_out < calls.index("python3 -m")
    else:
        assert result.returncode != 0
        assert "checked-out commit differs from --source-commit" in result.stderr
        assert "python3 -m" not in calls and "prepare-db" not in calls


def python_lock_args(root):
    lock = root / "python-lock.json"
    lock.write_bytes(b"{}\n")
    wheels = root / "wheels"
    wheels.mkdir()
    return ["--source-commit", SOURCE_COMMIT, "--python-lock", str(lock),
            "--python-lock-sha256", hashlib.sha256(lock.read_bytes()).hexdigest(),
            "--python-bin", sys.executable, "--python-wheelhouse", str(wheels)]


@pytest.mark.parametrize("existing", [False, True])
def test_locked_python_build_uses_selected_blob_and_keeps_stable_interpreter(driver, existing):
    run, root, dest = driver
    legacy_python = dest / ".venv/bin/python"
    legacy_contents = None
    if existing:
        assert run(["--no-service"])[0].returncode == 0
        legacy_contents = legacy_python.read_bytes()
        (dest / "requirements.txt").write_bytes(b"current checkout fixture\n")

    result, calls = run(["--no-service", *python_lock_args(root)])

    assert result.returncode == 0, result.stderr
    preflight = calls.index("verify-python-lock")
    blob = calls.index(f"cat-file blob {SOURCE_COMMIT}:requirements.txt")
    install = calls.index("install-python-lock")
    candidate = root / "app.venvs/checked-venv/bin/python"
    application = calls.index(f"application python {candidate}")
    assert preflight < blob < install < application
    assert f"ls-tree --full-tree {SOURCE_COMMIT} -- requirements.txt" in calls
    assert (root / "locked-source-requirements").read_bytes() == SOURCE_REQUIREMENTS
    assert candidate.is_file() and "python3 -m" not in calls
    if existing:
        fetch = calls.index("fetch --quiet origin refs/heads/main")
        merge = calls.index(f"merge --quiet --ff-only {SOURCE_COMMIT}")
        assert preflight < fetch < blob < install < merge < application
        assert legacy_python.read_bytes() == legacy_contents
    else:
        assert preflight < calls.index("git clone") < blob
        assert not legacy_python.exists()


@pytest.mark.parametrize("failed_phase", ["PREFLIGHT", "INSTALL"])
def test_locked_python_failure_preserves_legacy_environment_and_checkout(driver, failed_phase):
    run, root, dest = driver
    assert run(["--no-service"])[0].returncode == 0
    legacy_python = dest / ".venv/bin/python"
    original_python = legacy_python.read_bytes()
    original_frontend = (dest / "frontend/dist/index.html").read_bytes()

    result, calls = run(["--no-service", *python_lock_args(root)],
                        env_changes={f"PYTHON_LOCK_{failed_phase}_STATUS": "42"}, skip_deps=False)

    assert result.returncode != 0
    assert legacy_python.read_bytes() == original_python
    assert (dest / "frontend/dist/index.html").read_bytes() == original_frontend
    assert not (root / "app.venvs/checked-venv").exists()
    assert "verify-python-lock" in calls
    assert "merge --quiet --ff-only" not in calls and "prepare-db" not in calls and "python3 -m" not in calls
    if failed_phase == "PREFLIGHT":
        assert "git " not in calls and "apt-get" not in calls and "install-python-lock" not in calls
    else:
        assert calls.index(f"cat-file blob {SOURCE_COMMIT}:requirements.txt") < calls.index("install-python-lock")


def test_locked_python_refuses_tool_changes_before_install_or_fast_forward(driver):
    run, root, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    staged_update(root)

    result, calls = run(["--no-service", *python_lock_args(root)])

    assert result.returncode != 0
    assert "verify-python-lock" in calls and "fetch --quiet origin refs/heads/main" in calls
    assert "merge --quiet --ff-only" not in calls and "target driver" not in calls
    assert "install-python-lock" not in calls and "prepare-db" not in calls


@pytest.mark.parametrize("same_directory", [False, True])
def test_tool_handoff_keeps_one_checkout_and_passes_original_arguments(driver, same_directory):
    run, root, dest = driver
    assert run(["--no-service"])[0].returncode == 0
    staged_update(root)
    archive = root / "bundle with spaces.tgz"
    shutil.copyfile(root / "dist.tgz", archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    args = ["--no-service", "--source-commit", SOURCE_COMMIT.upper(), "--dist-tgz", str(archive),
            "--dist-sha256", digest]

    result, calls = run(args, dist=False, same_directory=same_directory)

    assert result.returncode == 0, result.stderr
    assert calls.count(" fetch --quiet origin refs/heads/main") == 1
    assert calls.count(f" merge --quiet --ff-only {SOURCE_COMMIT}") == 1
    assert calls.count(" rev-parse --verify HEAD^{commit}") == 3
    assert calls.count("target driver") == calls.count("prepare-db") == 1
    assert calls.count(f" cat-file blob {SOURCE_COMMIT}:deploy/") == 4
    assert calls.count(f" ls-tree --full-tree {SOURCE_COMMIT} -- deploy/") == 4
    assert calls.index("target driver") < calls.index("python3 -m") < calls.index("prepare-db")
    assert (root / "target-args").read_bytes().split(b"\0") == [
        os.fsencode(arg) for arg in ["--skip-deps", "--dest", str(dest), *args]
    ] + [b""]
    assert (root / "target-helper-calls").read_text().splitlines() == [
        "validate-root", "config-role", "verify-dist", "extract", "merge-config"
    ]
    assert (dest / "frontend/dist/index.html").read_bytes() == b"index"
    bundles = [Path(line.removeprefix("bundle ")) for line in calls.splitlines() if line.startswith("bundle ")]
    assert len(bundles) == 2 and all(not bundle.exists() for bundle in bundles)
    assert f"captured driver path {bundles[1]}/deploy.sh" in calls


@pytest.mark.parametrize("missing", [False, True])
def test_incompatible_or_incomplete_target_tools_fail_before_application(driver, missing):
    run, root, dest = driver
    assert run(["--no-service"])[0].returncode == 0
    updated = staged_update(root, compatible=missing)
    if missing:
        (updated / "nginx-reno.conf").unlink()
        (dest / "deploy/nginx-reno.conf").unlink()

    result, calls = run(["--no-service"])

    assert result.returncode != 0
    expected = "selected commit needs its complete deployment tools" if missing else "do not support source handoff"
    assert expected in result.stderr
    assert "target driver" not in calls and "python3 -m" not in calls and "prepare-db" not in calls


@pytest.mark.parametrize(("env_changes", "error", "helper_allowed"), [
    ({"CHECKED_OUT_COMMIT_AFTER_HANDOFF": OTHER_COMMIT}, "commit changed during deployment source handoff", False),
    ({"CHECKOUT_BRANCH_AFTER_HANDOFF": "other"}, "checkout branch differs", False),
    ({"DIRTY_AFTER_HANDOFF": "1"}, "checkout has local changes", False),
    ({"CHANGE_TOOLS_IN_HANDOFF": "1"}, "checkout deployment tools differ from the selected commit", True),
])
def test_handoff_rejects_checkout_drift(driver, env_changes, error, helper_allowed):
    run, root, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    staged_update(root)

    result, calls = run(["--no-service"], env_changes=env_changes)

    assert result.returncode != 0 and error in result.stderr
    assert calls.count("target driver") == calls.count(" fetch --quiet origin main") == 1
    assert (root / "target-helper-calls").exists() is helper_allowed
    assert "python3 -m" not in calls and "prepare-db" not in calls
    bundles = [Path(line.removeprefix("bundle ")) for line in calls.splitlines() if line.startswith("bundle ")]
    assert len(bundles) == 2 and all(not bundle.exists() for bundle in bundles)


def test_handoff_never_executes_live_driver_replaced_after_comparison(driver):
    run, root, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    staged_update(root)

    result, calls = run(["--no-service"], env_changes={"REPLACE_LIVE_DRIVER_AFTER_FINGERPRINT": "1"})

    assert (root / "replaced-live-driver").is_file()
    assert result.returncode != 0 and "checkout deployment tools differ from the selected commit" in result.stderr
    assert calls.count("target driver") == 1 and "live driver executed" not in calls
    assert not (root / "target-helper-calls").exists()
    assert "python3 -m" not in calls and "prepare-db" not in calls
    bundles = [Path(line.removeprefix("bundle ")) for line in calls.splitlines() if line.startswith("bundle ")]
    assert len(bundles) == 2 and all(not bundle.exists() for bundle in bundles)


def test_live_deployment_tools_must_match_selected_commit_even_without_handoff(driver):
    run, _, dest = driver
    assert run(["--no-service"])[0].returncode == 0
    with (dest / "deploy/deploy_support.py").open("a") as helper:
        helper.write("\n# local drift\n")

    result, calls = run(["--no-service"])

    assert result.returncode != 0 and "checkout deployment tools differ from the selected commit" in result.stderr
    assert "target driver" not in calls and "python3 -m" not in calls and "prepare-db" not in calls


def test_handoff_rejects_matching_protocol_on_invalid_captured_shell(driver):
    run, root, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    updated = staged_update(root)
    with (updated / "deploy.sh").open("a") as script:
        script.write("\nif\n")

    result, calls = run(["--no-service"])

    assert result.returncode != 0 and "captured deployment driver has invalid Bash syntax" in result.stderr
    assert "target driver" not in calls and "python3 -m" not in calls


def test_handoff_cleans_private_capture_when_target_exits_before_adoption(driver):
    run, root, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    updated = staged_update(root)
    script = updated / "deploy.sh"
    script.write_text(script.read_text().replace("set +x\n", "set +x\nexit 37\n", 1))

    result, calls = run(["--no-service"])

    assert result.returncode == 37
    assert "target driver" not in calls and "python3 -m" not in calls
    bundles = [Path(line.removeprefix("bundle ")) for line in calls.splitlines() if line.startswith("bundle ")]
    assert len(bundles) == 2 and all(not bundle.exists() for bundle in bundles)


@pytest.mark.parametrize("early_handoff", [False, True])
def test_cleanup_preserves_substituted_bundle_entries(driver, early_handoff):
    run, root, _ = driver
    if early_handoff:
        assert run(["--no-service"])[0].returncode == 0
        script = staged_update(root) / "deploy.sh"
        script.write_text(script.read_text().replace(
            "set +x\n", 'set +x\nsubstitute_bundle "${0%/*}"\nexit 37\n', 1
        ))
    result, calls = run(["--no-service"], env_changes={"SUBSTITUTE_PARENT_BUNDLE": "1", "PREPARE_FAIL": "37"})

    bundles = [Path(line.removeprefix("bundle ")) for line in calls.splitlines() if line.startswith("bundle ")]
    bundle = bundles[int(early_handoff)]
    moved = bundle.with_name(bundle.name + ".moved")
    try:
        assert moved.is_dir()
        assert result.returncode == 37
        assert "temporary deployment tools could not be removed" in result.stderr
        assert (bundle / "deploy.sh").read_text() == "substituted driver\n"
        assert (bundle / "unexpected").read_text() == "unexpected entry\n"
        assert {path.name for path in moved.iterdir()} == {
            "deploy.sh", "deploy_support.py", "tls.sh", "nginx-reno.conf"
        }
        assert all(not path.exists() for path in bundles if path != bundle)
    finally:
        if moved.is_dir():
            for path in (bundle / "deploy.sh", bundle / "unexpected", moved / "deploy.sh",
                         moved / "deploy_support.py", moved / "tls.sh", moved / "nginx-reno.conf"):
                path.unlink(missing_ok=True)
            bundle.rmdir()
            moved.rmdir()


def test_tool_handoff_does_not_repeat_system_package_preparation(driver):
    run, root, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    staged_update(root)

    result, calls = run(["--no-service"], skip_deps=False)

    assert result.returncode == 0, result.stderr
    assert calls.count("apt-get update -qq") == 1
    assert calls.count("apt-get install -y -qq") == 1
    assert calls.index("apt-get update") < calls.index(" fetch --quiet origin") < calls.index("target driver")


@pytest.mark.parametrize(("env_changes", "error"), [
    ({"RENO_DEPLOY_SOURCE_HANDOFF_FD": "98"}, "invalid deployment source handoff descriptor"),
    ({"TEST_HANDOFF_RECORD": SOURCE_COMMIT}, "invalid deployment source handoff record"),
])
def test_invalid_reserved_handoff_state_stops_before_any_deployment(driver, env_changes, error):
    run, _, _ = driver
    result, calls = run(["--no-service"], env_changes=env_changes)
    assert result.returncode != 0 and error in result.stderr
    assert not calls


@pytest.mark.parametrize("prepare_status", [0, 37])
def test_private_cleanup_preserves_unknown_files_and_original_failure(driver, prepare_status):
    run, _, _ = driver
    result, calls = run(["--no-service"], env_changes={
        "UNEXPECTED_BUNDLE_FILE": "1", "PREPARE_FAIL": str(prepare_status),
    })
    bundle = next(Path(line.removeprefix("bundle ")) for line in calls.splitlines() if line.startswith("bundle "))
    unexpected = bundle / "unexpected"
    try:
        assert result.returncode == (prepare_status or 1)
        assert "temporary deployment tools could not be removed" in result.stderr
        assert list(bundle.iterdir()) == [unexpected]
        assert unexpected.read_text() == "unknown\n"
    finally:
        unexpected.unlink(missing_ok=True)
        bundle.rmdir()


def test_xtrace_is_disabled_before_legacy_credentials_are_processed(driver):
    run, _, _ = driver
    result, calls = run(["--api-key", "synthetic-cli-secret"], env_changes={"TRACE_DRIVER": "1"})
    assert result.returncode != 0 and "secret argv options are no longer supported" in result.stderr
    assert "synthetic-cli-secret" not in result.stdout + result.stderr
    assert not calls


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_upgrade_restarts_and_uses_final_preserved_token_and_role(driver, host):
    run, root, dest = driver
    first, _ = run(["--role", "cloud"])
    assert first.returncode == 0, first.stderr
    second, calls = run(["--host", host], env_changes={"RENO_DEPLOY_AUTH_TOKEN": ""})
    assert second.returncode == 0, second.stderr
    assert "systemctl enable reno" in calls and "systemctl restart reno" in calls
    assert "systemctl enable --now reno" not in calls
    assert f"health --host {host} --port 8765" in calls
    assert "retained-secret" not in calls + first.stdout + second.stdout + second.stderr
    config = json.loads((dest / "config.local.json").read_text())
    assert config["node_role"] == "cloud" and config["auth_token"] == "retained-secret"
    assert f"safe.directory={dest}" in calls
    assert "fetch --quiet origin main" in calls
    assert "merge --quiet --ff-only origin/main" in calls and "rev-parse --verify FETCH_HEAD" not in calls
    assert f"chown -R reno:reno {dest} {dest}/data {dest}/media {dest}/frames_cache" in calls
    assert f"--host {host} --port 8765" in (root / "reno.service").read_text()


def test_schema_failure_cannot_restart_or_health_probe(driver):
    run, _, _ = driver
    result, calls = run(env_changes={"PREPARE_FAIL": "1"})
    assert result.returncode != 0 and "prepare-db" in calls
    assert "systemctl restart" not in calls and "health" not in calls


@pytest.mark.parametrize("extra", [["--tls-domain", "bad;domain"], ["--dest", "/"], ["--data-dir", "/data"],
    ["--port", "22"], ["--port", "99999"], ["--tls-domain", "reno.example.com", "--no-service"],
    ["--auth-token", "do-not-echo-this"]])
def test_unsafe_arguments_fail_before_git_or_any_deployment_effect(driver, extra):
    run, _, _ = driver
    result, calls = run(extra)
    assert result.returncode != 0
    assert "git " not in calls and "systemctl" not in calls
    assert "do-not-echo-this" not in result.stdout + result.stderr


def test_old_node_is_rejected_and_prebuilt_bundle_bypasses_it(driver):
    run, _, _ = driver
    bad, calls = run(["--no-service"], dist=False, env_changes={"NODE_FAIL": "1"})
    assert bad.returncode != 0 and "node version check" in calls and "npm " not in calls
    good, calls = run(["--no-service"], env_changes={"NODE_FAIL": "1"})
    assert good.returncode == 0, good.stderr
    assert "node version" not in calls


@pytest.mark.parametrize("source_args", [[], ["--source-commit", SOURCE_COMMIT]])
@pytest.mark.parametrize("env_changes", [{"DIRTY": "1"}, {"LOCAL_COMMITS": "2"}])
def test_upgrade_preserves_dirty_work_or_unpublished_commits(driver, env_changes, source_args):
    run, _, _ = driver
    assert run(["--no-service"])[0].returncode == 0
    result, calls = run(["--no-service", *source_args], env_changes=env_changes)
    assert result.returncode != 0 and "merge --quiet --ff-only" not in calls


def test_cloud_never_imports_home_database_even_into_empty_install(driver):
    run, root, dest = driver
    result, calls = run(["--role", "cloud", "--import-data", str(root / "dist.tgz")])
    assert result.returncode != 0 and "git " not in calls
    assert not dest.exists()


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() != 0, reason="Needs a temporary Linux checkout with different owner")
def test_scoped_git_trust_works_for_service_owned_checkout(tmp_path):
    checkout = tmp_path / "checkout"
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    # Only this test's temporary empty repository changes ownership.
    for root, dirs, files in os.walk(checkout):
        for entry in dirs + files: os.chown(Path(root) / entry, 65534, 65534)
    os.chown(checkout, 65534, 65534)
    result = subprocess.run(["git", "-c", f"safe.directory={checkout}", "-C", str(checkout), "status", "--porcelain"],
                            capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout == ""

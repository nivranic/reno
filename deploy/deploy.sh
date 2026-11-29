#!/usr/bin/env bash
# reno-deploy-source-protocol: 2
# Parse the whole driver before it can update the checkout it ran from.
set +x
reno_deploy_main() {
# Ubuntu/Debian deployment. No certificate is requested without DNS + HTTP
# challenge preflight. Secrets are read from files/environment, never argv.
set -euo pipefail
umask 077

LAUNCH_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
original_args=("$@")
REPO_URL="${RENO_DEPLOY_REPO:-https://github.com/nivranic/reno.git}"
BRANCH=main DEST=/opt/reno DATA_DIR="" HOST=127.0.0.1 PORT=8765 ROLE=""
SOURCE_COMMIT=""
DIST_TGZ="" DIST_SHA256="" IMPORT_TGZ="" TLS_DOMAIN="" TLS_EMAIL="" NO_SERVICE=0 SKIP_DEPS=0
PYTHON_LOCK="" PYTHON_LOCK_SHA256="" PYTHON_BIN="" PYTHON_WHEELHOUSE=""
PYTHON=python3

say() { printf '[reno-deploy] %s\n' "$*"; }
warn() { printf '[reno-deploy] %s\n' "$*" >&2; }
die() { warn "$*"; exit 1; }
commit_id() { [[ "$1" =~ ^([0123456789abcdefABCDEF]{40}|[0123456789abcdefABCDEF]{64})$ ]]; }

# Only an exec from this driver supplies a populated descriptor in normal use.
# Process identity binds it across exec. The marker alone supplies no state.
handoff_head=""
if [[ -v RENO_DEPLOY_SOURCE_HANDOFF_FD ]]; then
  handoff_fd="$RENO_DEPLOY_SOURCE_HANDOFF_FD"
  unset RENO_DEPLOY_SOURCE_HANDOFF_FD
  if ! [[ "$handoff_fd" =~ ^[1-9][0-9]{1,3}$ ]] ||
      ! IFS= read -r -t 1 -u "$handoff_fd" handoff_record 2>/dev/null; then
    die "invalid deployment source handoff descriptor"
  fi
  exec {handoff_fd}<&-
  [[ "$handoff_record" =~ ^([0-9]+):([0123456789abcdef]+):([0123456789abcdef]{64}):([0-9]+:[0-9]+):([0-9]+:[0-9]+):(/[A-Za-z0-9/._-]+)$ ]] ||
    die "invalid deployment source handoff record"
  [ "${BASH_REMATCH[1]}" = "$BASHPID" ] || die "deployment source handoff process changed"
  handoff_head="${BASH_REMATCH[2]}" handoff_digest="${BASH_REMATCH[3]}"
  handoff_capture="${BASH_REMATCH[4]}" handoff_destination="${BASH_REMATCH[5]}" handoff_dest="${BASH_REMATCH[6]}"
  commit_id "$handoff_head" || die "invalid deployment source handoff commit"
fi
usage() {
  cat <<'EOF'
usage: deploy.sh [options]
  --repo URL           HTTPS/file git remote without embedded credentials
  --branch NAME        branch to track (default main; fast-forward only)
  --source-commit HEX  require this full Git commit ID at the selected branch tip
  --dest DIR           dedicated install directory (default /opt/reno)
  --data-dir DIR       dedicated data directory (default DEST/data)
  --host ADDRESS       bind address (default 127.0.0.1; TLS requires loopback)
  --port NUMBER        application port, 1024..65535 (default 8765)
  --role all|cloud|home preserve an existing role; new installs default to all
  --tls-domain DOMAIN  configure nginx + Certbot HTTP-01, then validated HTTPS
  --tls-email EMAIL    optional ACME renewal contact
  --auth-token-file F  ordinary API credential file (or RENO_DEPLOY_AUTH_TOKEN)
  --api-key-file F     provider credential file (or RENO_DEPLOY_API_KEY)
  --dist-tgz FILE      prebuilt dist/ or frontend/dist/; skips Node completely
  --dist-sha256 HEX    verify --dist-tgz against this SHA-256 before deployment and extraction
  --python-lock FILE   SHA-pinned manifest for offline Python dependencies
  --python-lock-sha256 HEX
  --python-bin FILE    absolute path to the prepared CPython interpreter
  --python-wheelhouse DIR
                       local directory containing the locked wheel files
  --import-data FILE   first-install data/reno.db + media/ only; forbidden on cloud
  --no-service         install/validate only; no service, TLS or health probing
  --skip-deps          prerequisites already installed
  --help
Legacy --auth-token / --api-key arguments are rejected. Never pass secrets on
the command line. Existing credential values are retained when none supplied.
EOF
}
need_value() { [ "$#" -ge 2 ] || die "option requires a value (see --help)"; }
parse_options() {
while [ "$#" -gt 0 ]; do
  case "$1" in
    --repo) need_value "$@"; REPO_URL="$2"; shift 2;;
    --branch) need_value "$@"; BRANCH="$2"; shift 2;;
    --source-commit)
      need_value "$@"
      commit_id "$2" || die "--source-commit must be a full Git commit ID (40 or 64 hexadecimal characters)"
      SOURCE_COMMIT="${2,,}"
      shift 2
      ;;
    --dest) need_value "$@"; DEST="$2"; shift 2;;
    --data-dir) need_value "$@"; DATA_DIR="$2"; shift 2;;
    --host) need_value "$@"; HOST="$2"; shift 2;;
    --port) need_value "$@"; PORT="$2"; shift 2;;
    --role) need_value "$@"; ROLE="$2"; shift 2;;
    --tls-domain) need_value "$@"; TLS_DOMAIN="$2"; shift 2;;
    --tls-email) need_value "$@"; TLS_EMAIL="$2"; shift 2;;
    --auth-token-file) need_value "$@"; export RENO_DEPLOY_AUTH_TOKEN_FILE="$2"; shift 2;;
    --api-key-file) need_value "$@"; export RENO_DEPLOY_API_KEY_FILE="$2"; shift 2;;
    --dist-tgz) need_value "$@"; DIST_TGZ="$2"; shift 2;;
    --dist-sha256)
      need_value "$@"
      [ -n "$2" ] || die "--dist-sha256 cannot be empty"
      [[ "$2" =~ ^[0123456789abcdefABCDEF]{64}$ ]] || die "--dist-sha256 must be 64 hexadecimal characters"
      DIST_SHA256="$2"
      shift 2
      ;;
    --python-lock) need_value "$@"; [ -n "$2" ] || die "--python-lock cannot be empty"; PYTHON_LOCK="$2"; shift 2;;
    --python-lock-sha256)
      need_value "$@"
      [[ "$2" =~ ^[0123456789abcdefABCDEF]{64}$ ]] || die "--python-lock-sha256 must be 64 hexadecimal characters"
      PYTHON_LOCK_SHA256="${2,,}"
      shift 2
      ;;
    --python-bin) need_value "$@"; [[ "$2" = /* ]] || die "--python-bin requires an absolute path"; PYTHON_BIN="$2"; shift 2;;
    --python-wheelhouse) need_value "$@"; [ -n "$2" ] || die "--python-wheelhouse cannot be empty"; PYTHON_WHEELHOUSE="$2"; shift 2;;
    --import-data) need_value "$@"; IMPORT_TGZ="$2"; shift 2;;
    --auth-token|--api-key) die "secret argv options are no longer supported; use environment or credential files";;
    --no-service) NO_SERVICE=1; shift;;
    --skip-deps) SKIP_DEPS=1; shift;;
    --help|-h) usage; exit 0;;
    *) die "unknown option (see --help)";;
  esac
done

[ -z "$DIST_SHA256" ] || [ -n "$DIST_TGZ" ] || die "--dist-sha256 requires --dist-tgz"
if [ -n "$PYTHON_LOCK$PYTHON_LOCK_SHA256$PYTHON_BIN$PYTHON_WHEELHOUSE" ]; then
  [ -n "$PYTHON_LOCK" ] && [ -n "$PYTHON_LOCK_SHA256" ] && [ -n "$PYTHON_BIN" ] &&
    [ -n "$PYTHON_WHEELHOUSE" ] && [ -n "$SOURCE_COMMIT" ] ||
    die "offline Python installation requires --python-lock, --python-lock-sha256, --python-bin, --python-wheelhouse and --source-commit"
fi
DATA_DIR="${DATA_DIR:-$DEST/data}"
[[ "$DEST" =~ ^/[A-Za-z0-9/._-]+$ && "$DATA_DIR" =~ ^/[A-Za-z0-9/._-]+$ ]] || die "install/data paths need plain absolute directory names"
[[ "$PORT" =~ ^[0-9]{1,5}$ ]] && ((10#$PORT >= 1024 && 10#$PORT <= 65535)) || die "port must be 1024..65535"
PORT="$((10#$PORT))"
[[ "$HOST" =~ ^[A-Za-z0-9.:-]+$ ]] || die "invalid bind address"
case "$ROLE" in ''|all|cloud|home) ;; *) die "role must be all, cloud or home";; esac
[[ "$BRANCH" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ && "$BRANCH" != *..* ]] || die "invalid branch name"
[[ "$REPO_URL" =~ ^(https://|file:///)[A-Za-z0-9./_=-]+$ ]] || die "repo must be HTTPS/file without embedded credentials"
[ -z "$TLS_EMAIL" ] || [[ "$TLS_EMAIL" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$ ]] || die "invalid ACME email"
command -v python3 >/dev/null || die "python3 >= 3.11 must be available to validate this deployment"
}
check_python() {
  "$1" -c 'import sys, sqlite3; sys.exit(1) if sys.version_info < (3,11) else None; c=sqlite3.connect(":memory:"); c.execute("CREATE TABLE runtime_probe(value)"); c.execute("INSERT INTO runtime_probe VALUES(1)"); c.commit(); c.deserialize(c.serialize()); assert c.execute("SELECT value FROM runtime_probe").fetchone()[0] == 1; c.close()' >/dev/null 2>&1 || die "python3 >= 3.11 with SQLite serialize/deserialize required"
}
prepare_parent() (
  # Storage admission opens the parent directory through the service account.
  if [ "$NO_SERVICE" -eq 0 ]; then umask 022; fi
  mkdir -p -- "$1"
)

# Keep helper and template reads independent of any checkout update below.
source_tools() {
  python3 - "$@" <<'RENO_DEPLOY_SOURCE_TOOLS'
from hashlib import sha256
from pathlib import Path
import os
import re
import stat
import sys
import tempfile

files = ("deploy.sh", "deploy_support.py", "tls.sh", "nginx-reno.conf")

def inside(path, parent):
    return path == parent or parent in path.parents

def observed_directory_identity(folder, info, private=False):
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("Expected a regular directory")
    if private and (folder.parent not in (Path("/tmp").resolve(), Path("/var/tmp").resolve())
                    or not re.fullmatch(r"reno-deploy-source-[0-4]\.[a-z0-9_]{8}", folder.name)
                    or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Expected an owned private deployment directory")
    return f"{info.st_dev}:{info.st_ino}"

def directory_identity(folder, private=False):
    return observed_directory_identity(folder, folder.lstat(), private)

def release(folder, expected):
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = observed_directory_identity(folder, os.fstat(descriptor), private=True)
        if opened != expected or directory_identity(folder, private=True) != expected:
            raise ValueError("Deployment directory changed before cleanup")
        for name in files:
            try:
                os.unlink(name, dir_fd=descriptor)
            except FileNotFoundError:
                pass
        if directory_identity(folder, private=True) != expected:
            raise ValueError("Deployment directory changed before removing it")
        folder.rmdir()
    finally:
        os.close(descriptor)

def file_identity(info):
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Deployment tool is not a regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

def fingerprint(directory):
    folder = Path(directory)
    bundle = sha256()
    protocol = b""
    directory_before = directory_identity(folder)
    for name in files:
        file = folder / name
        before = file_identity(file.lstat())
        digest = sha256()
        with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            if file_identity(os.fstat(stream.fileno())) != before:
                raise ValueError("Deployment tool changed before reading")
            if name == "deploy.sh":
                first = stream.readline(1024)
                second = stream.readline(1024)
                digest.update(first + second)
                if first == b"#!/usr/bin/env bash\n":
                    protocol = second.rstrip(b"\r\n")
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
            if file_identity(os.fstat(stream.fileno())) != before or file_identity(file.lstat()) != before:
                raise ValueError("Deployment tool changed while reading")
        bundle.update(name.encode() + b"\0" + digest.digest())
    if directory_identity(folder) != directory_before:
        raise ValueError("Deployment tool directory changed")
    return bundle.hexdigest(), protocol == b"# reno-deploy-source-protocol: 2"

def create(outside):
    for location in ("/tmp", "/var/tmp"):
        parent = Path(location).resolve()
        if not parent.is_dir() or any(inside(parent, target) for target in outside):
            continue
        parts = [target.relative_to(parent).parts[0] for target in outside if inside(target, parent)]
        for index in range(len(parts) + 1):
            prefix = f"reno-deploy-source-{index}."
            if any(part.startswith(prefix) for part in parts):
                continue
            return Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    raise ValueError("No temporary directory outside ownership roots")

try:
    action, *values = sys.argv[1:]
    if action == "fingerprint":
        digest, compatible = fingerprint(values[0])
        print(digest, int(compatible))
    elif action == "create":
        folder = create([Path(value).resolve() for value in values])
        print(directory_identity(folder, private=True), folder, sep="\n")
    elif action == "identity":
        print(directory_identity(Path(values[0]), len(values) == 2 and values[1] == "private"))
    elif action == "release":
        release(Path(values[0]), values[1])
    elif action == "guard":
        bundle, *roots = (Path(value).resolve() for value in values)
        if any(inside(bundle, target) or inside(target, bundle) for target in roots):
            sys.exit(1)
    else:
        sys.exit(1)
except (OSError, RuntimeError, ValueError):
    sys.exit(1)
RENO_DEPLOY_SOURCE_TOOLS
}
source_bundle="" source_bundle_id="" target_bundle="" target_bundle_id="" source_bundle_owner="$BASHPID"
release_source_bundle() {
  local directory="$1"
  if [ "$BASHPID" != "$source_bundle_owner" ] || [ -z "$directory" ]; then
    return 0
  fi
  source_tools release "$directory" "$2"
}
cleanup_source_bundle() {
  local status="$1" cleanup_status=0
  trap - EXIT INT TERM
  release_source_bundle "$source_bundle" "$source_bundle_id" || cleanup_status=1
  release_source_bundle "$target_bundle" "$target_bundle_id" || cleanup_status=1
  if [ "$cleanup_status" -ne 0 ]; then
    warn "temporary deployment tools could not be removed"
    [ "$status" -ne 0 ] || status=1
  fi
  exit "$status"
}
if [ -n "$handoff_head" ]; then
  adopted_id="$(source_tools identity "$LAUNCH_DIR" private)" ||
    die "deployment source handoff must run from its private capture"
  [ "$adopted_id" = "$handoff_capture" ] || die "deployment source handoff capture changed"
  source_bundle="$LAUNCH_DIR"
  source_bundle_id="$handoff_capture"
fi
trap 'cleanup_source_bundle "$?"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
parse_options "$@"
check_python python3
DATA_BASE="$(dirname "$DATA_DIR")"
managed_paths=("$DEST" "$DATA_DIR" "$DATA_BASE/media" "$DATA_BASE/frames_cache")
tool_files=(deploy.sh deploy_support.py tls.sh nginx-reno.conf)
if [ -z "$handoff_head" ]; then
  bundle_record="$(source_tools create "${managed_paths[@]}")" ||
    die "a private directory outside managed checkout/data paths is required"
  source_bundle_id="${bundle_record%%$'\n'*}" source_bundle="${bundle_record#*$'\n'}"
  for filename in "${tool_files[@]}"; do
    path="$LAUNCH_DIR/$filename"
    [ -f "$path" ] && [ ! -L "$path" ] || die "complete deployment tool directory required"
    cp -P -- "$path" "$source_bundle/$filename"
  done
fi
launch_fingerprint="$(source_tools fingerprint "$source_bundle")" ||
  die "cannot verify private deployment tools"
launch_digest="${launch_fingerprint% *}"
if [ -n "$handoff_head" ]; then
  [ "$launch_digest" = "$handoff_digest" ] ||
    die "deployment tools changed during handoff; rerun from the target release"
  if [ -n "$SOURCE_COMMIT" ] && [ "$handoff_head" != "$SOURCE_COMMIT" ]; then
    die "handoff commit differs from --source-commit"
  fi
fi

# Use the dedicated checkout without changing global Git policy. A commit ID
# selects its original object even when the repository has replacement refs.
checkout_git() {
  GIT_NO_REPLACE_OBJECTS=1 GIT_OPTIONAL_LOCKS=0 git -c "safe.directory=$DEST" -C "$DEST" "$@"
}
check_checkout_branch() {
  [ "$(checkout_git branch --show-current)" = "$BRANCH" ] || die "checkout branch differs; switch explicitly before deployment"
}
check_checkout_clean() {
  local changes
  changes="$(checkout_git status --porcelain)" || die "cannot inspect checkout status"
  [ -z "$changes" ] || die "checkout has local changes; review before deployment"
}
read_checkout_head() {
  checked_out="$(checkout_git rev-parse --verify 'HEAD^{commit}')" || die "cannot resolve checked-out commit"
  commit_id "$checked_out" || die "cannot identify checked-out commit"
  if [ -n "$SOURCE_COMMIT" ]; then
    [ "$checked_out" = "$SOURCE_COMMIT" ] || die "checked-out commit differs from --source-commit (expected $SOURCE_COMMIT, got $checked_out)"
  fi
  [ -z "$handoff_head" ] || [ "$checked_out" = "$handoff_head" ] ||
    die "checked-out commit changed during deployment source handoff"
}
check_checkout_tools() {
  local fingerprint
  fingerprint="$(source_tools fingerprint "$DEST/deploy")" ||
    die "target checkout needs its complete deployment tools; checkout changes were retained"
  [ "${fingerprint% *}" = "$1" ] || die "checkout deployment tools differ from the selected commit"
}
capture_target_tools() {
  local commit="$1" filename git_entry bundle_record target_fingerprint
  bundle_record="$(source_tools create "${managed_paths[@]}")" ||
    die "a private directory outside managed checkout/data paths is required"
  target_bundle_id="${bundle_record%%$'\n'*}" target_bundle="${bundle_record#*$'\n'}"
  for filename in "${tool_files[@]}"; do
    git_entry="$(checkout_git ls-tree --full-tree "$commit" -- "deploy/$filename")" ||
      die "cannot read deployment tools from selected commit"
    case "$git_entry" in
      '100644 blob '*|'100755 blob '*) ;;
      *) die "selected commit needs its complete deployment tools";;
    esac
    checkout_git cat-file blob "$commit:deploy/$filename" > "$target_bundle/$filename" ||
      die "cannot read deployment tools from selected commit"
  done
  target_fingerprint="$(source_tools fingerprint "$target_bundle")" ||
    die "cannot verify captured deployment tools"
  target_digest="${target_fingerprint% *}"
  target_protocol="${target_fingerprint##* }"
}
check_handoff_checkout() {
  [ "$DEST" = "$handoff_dest" ] && [ -d "$DEST/.git" ] &&
    [ "$(source_tools identity "$DEST")" = "$handoff_destination" ] ||
    die "deployment source handoff destination changed"
  source_tools guard "$source_bundle" "${managed_paths[@]}" ||
    die "deployment tools overlap a managed ownership path"
  check_checkout_branch
  check_checkout_clean
  read_checkout_head
  check_checkout_tools "$handoff_digest"
}
if [ -n "$handoff_head" ]; then
  check_handoff_checkout
fi
SCRIPT_DIR="$source_bundle"
SUPPORT="$SCRIPT_DIR/deploy_support.py"
python3 "$SUPPORT" validate-root "${managed_paths[@]}"
ROLE="${ROLE:-$(python3 "$SUPPORT" config-role "$DEST/config.local.json")}"
if [ -n "$TLS_DOMAIN" ]; then
  python3 "$SUPPORT" validate-domain "$TLS_DOMAIN"
  [ "$NO_SERVICE" -eq 0 ] || die "--tls-domain requires service management; cannot combine with --no-service"
  [ "$HOST" = "127.0.0.1" ] || die "TLS hosting requires --host 127.0.0.1"
fi
if [ -n "$IMPORT_TGZ" ]; then
  [ "$ROLE" != cloud ] || die "cloud nodes need an independent new library; seed via paired sync, not a home database copy"
  [ -f "$IMPORT_TGZ" ] || die "import archive is unavailable"
  [ ! -e "$DATA_DIR/reno.db" ] && [ ! -L "$DATA_DIR/reno.db" ] || die "database already exists; use explicit backed-up maintenance"
fi
[ -z "$DIST_TGZ" ] || [ -f "$DIST_TGZ" ] || die "frontend archive is unavailable"
dist_args=()
if [ -n "$DIST_SHA256" ]; then
  dist_args+=(--sha256 "$DIST_SHA256")
  python3 "$SUPPORT" verify-dist "$DIST_TGZ" "${dist_args[@]}" || die "frontend archive SHA-256 verification failed"
fi
python_lock_args=()
if [ -n "$PYTHON_LOCK" ]; then
  python_lock_args=("$PYTHON_LOCK" --sha256 "$PYTHON_LOCK_SHA256" --python "$PYTHON_BIN" --wheelhouse "$PYTHON_WHEELHOUSE")
  python3 "$SUPPORT" verify-python-lock "${python_lock_args[@]}" || die "offline Python preflight failed"
fi
prepare_locked_python() {
  local commit="$1" entry venv_root
  [ "$target_digest" = "$launch_digest" ] ||
    die "offline Python installation requires the deployment tools from the selected commit"
  entry="$(checkout_git ls-tree --full-tree "$commit" -- requirements.txt)" ||
    die "cannot locate requirements.txt in the selected commit"
  case "$entry" in
    '100644 blob '*|'100755 blob '*) ;;
    *) die "selected commit requires a regular requirements.txt";;
  esac
  venv_root="$(dirname -- "$DEST")/$(basename -- "$DEST").venvs"
  say "preparing offline Python dependencies"
  PYTHON="$(checkout_git cat-file blob "$commit:requirements.txt" |
    python3 "$SUPPORT" install-python-lock "${python_lock_args[@]}" --requirements - \
      --venv-root "$venv_root" --managed "${managed_paths[@]}")" || die "offline Python installation failed"
  check_python "$PYTHON"
  say "verified offline Python environment: $PYTHON"
}
if [ "$NO_SERVICE" -eq 0 ] || [ "$SKIP_DEPS" -eq 0 ]; then
  [ "$(id -u)" -eq 0 ] || die "system package/service changes require root"
fi

if [ "$SKIP_DEPS" -eq 0 ] && [ -z "$handoff_head" ]; then
  # Refuse an unknown distribution instead of assuming apt implies Ubuntu.
  . /etc/os-release
  case "$ID" in ubuntu|debian) ;; *) die "automatic packages support Debian/Ubuntu only; provision dependencies explicitly";; esac
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq python3 python3-venv git curl ca-certificates gnupg >/dev/null
  if [ -n "$TLS_DOMAIN" ]; then
    apt-get install -y -qq nginx certbot bind9-dnsutils iproute2 >/dev/null
  fi
fi

if [ -n "$handoff_head" ]; then
  # Repeat the read-only check after the preflight helpers.
  check_handoff_checkout
elif [ -d "$DEST/.git" ]; then
  check_checkout_clean
  fetch_ref="$BRANCH"
  merge_target="origin/$BRANCH"
  if [ -n "$SOURCE_COMMIT" ]; then
    fetch_ref="refs/heads/$BRANCH"
  fi
  checkout_git fetch --quiet origin "$fetch_ref"
  check_checkout_branch
  if [ -n "$SOURCE_COMMIT" ]; then
    merge_target="$(checkout_git rev-parse --verify 'FETCH_HEAD^{commit}')" || die "cannot resolve fetched branch commit"
    [ "$merge_target" = "$SOURCE_COMMIT" ] || die "fetched branch commit differs from --source-commit (expected $SOURCE_COMMIT, got $merge_target)"
  fi
  [ "$(checkout_git rev-list --count "$merge_target..HEAD")" = 0 ] || die "checkout has local commits; deployment will not discard them"
  if [ -n "$PYTHON_LOCK" ]; then
    capture_target_tools "$merge_target"
    prepare_locked_python "$merge_target"
    check_checkout_branch
    check_checkout_clean
  fi
  checkout_git merge --quiet --ff-only "$merge_target"
else
  prepare_parent "$(dirname -- "$DEST")"
  git clone --quiet --branch "$BRANCH" "$REPO_URL" "$DEST"
  check_checkout_branch
fi
if [ -z "$handoff_head" ]; then
  read_checkout_head
  if [ -z "$target_bundle" ]; then
    capture_target_tools "$checked_out"
  fi
  check_checkout_tools "$target_digest"
  if [ -n "$PYTHON_LOCK" ] && [ "$PYTHON" = python3 ]; then
    prepare_locked_python "$checked_out"
  fi
  if [ "$target_digest" != "$launch_digest" ]; then
    [ "$target_protocol" = 1 ] ||
      die "target deployment tools do not support source handoff; rerun from the target release"
    "$BASH" -n "$target_bundle/deploy.sh" ||
      die "captured deployment driver has invalid Bash syntax"
    capture_id="$(source_tools identity "$target_bundle" private)" ||
      die "cannot verify private deployment source capture"
    [ "$capture_id" = "$target_bundle_id" ] || die "deployment source handoff capture changed"
    destination_id="$(source_tools identity "$DEST")" ||
      die "cannot verify deployment destination"
    release_source_bundle "$source_bundle" "$source_bundle_id" || die "cannot release private deployment tools before handoff"
    source_bundle=""  # Parent still owns target_bundle until exec succeeds.
    exec {handoff_fd}<<<"$BASHPID:$checked_out:$target_digest:$capture_id:$destination_id:$DEST"
    # The new shell owns cleanup before the captured script adopts its directory.
    IFS= read -r -d '' target_entry <<'RENO_DEPLOY_TARGET_ENTRY' || :
set +x
handoff_cleanup_dir="${0%/*}"
handoff_cleanup_id="$1"
shift
cleanup_early_handoff() {
  local status="$1"
  trap - EXIT INT TERM
  if ! handoff_source_tools release "$handoff_cleanup_dir" "$handoff_cleanup_id"; then
    printf '%s\n' '[reno-deploy] temporary deployment tools could not be removed' >&2
    [ "$status" -ne 0 ] || status=1
  fi
  exit "$status"
}
trap 'cleanup_early_handoff "$?"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
. "$0" "$@"
RENO_DEPLOY_TARGET_ENTRY
    handoff_source_tools="$(declare -f source_tools)"
    target_entry="${handoff_source_tools/#source_tools /handoff_source_tools }"$'\n'"$target_entry"
    say "deployment tools changed; continuing with the target release"
    RENO_DEPLOY_SOURCE_HANDOFF_FD="$handoff_fd" exec "$BASH" -c "$target_entry" "$target_bundle/deploy.sh" "$target_bundle_id" "${original_args[@]}"
  fi
  release_source_bundle "$target_bundle" "$target_bundle_id" || die "cannot release matched deployment source capture"
  target_bundle=""
fi
if [ -z "$PYTHON_LOCK" ]; then
  say "installing application dependencies"
  python3 -m venv "$DEST/.venv"
  PYTHON="$DEST/.venv/bin/python"
  check_python "$PYTHON"
  "$DEST/.venv/bin/pip" install -q --upgrade pip
  "$DEST/.venv/bin/pip" install -q -r "$DEST/requirements.txt"
else
  [ "$PYTHON" != python3 ] || die "verified offline Python environment is missing"
fi
if [ -n "$DIST_TGZ" ]; then
  "$PYTHON" "$SUPPORT" extract "$DIST_TGZ" --kind dist --destination "$DEST" "${dist_args[@]}"
else
  node_ok() { command -v node >/dev/null && node -e 'const [a,b]=process.versions.node.split(".").map(Number);process.exit(a===20?+(b<19):a===22?+(b<12):+(a<24))'; }
  if ! node_ok && [ "$SKIP_DEPS" -eq 0 ]; then
    install -d -m 0755 /etc/apt/keyrings
    curl --fail --silent --show-error --connect-timeout 10 --max-time 60 https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
      | gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg
    chmod 644 /etc/apt/keyrings/nodesource.gpg
    printf '%s\n' 'deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_22.x nodistro main' > /etc/apt/sources.list.d/nodesource.list
    apt-get update -qq
    apt-get install -y -qq nodejs >/dev/null
  fi
  node_ok || die "build requires Node 20.19+, 22.12+ or supported newer LTS; use --dist-tgz otherwise"
  (cd "$DEST/frontend" && npm ci --silent && npm run build --silent)
fi
[ -f "$DEST/frontend/dist/index.html" ] || die "frontend output is missing"

export RENO_DEPLOY_AUTH_TOKEN RENO_DEPLOY_API_KEY
config_args=()
[ -z "$TLS_DOMAIN" ] || config_args+=(--tls)
ROLE="$("$PYTHON" "$SUPPORT" merge-config "$DEST/config.local.json" --role "$ROLE" "${config_args[@]}")"
prepare_parent "$DATA_BASE"
mkdir -p "$DATA_DIR" "$DATA_BASE/media" "$DATA_BASE/frames_cache"
if [ -n "$IMPORT_TGZ" ]; then
  "$PYTHON" "$SUPPORT" extract "$IMPORT_TGZ" --kind data --destination "$DEST" --data-dir "$DATA_DIR"
fi

prepare_db='from reno import config,db; db.initialize() if not config.db_path().exists() else None; db.connect().close()'
if [ "$NO_SERVICE" -eq 1 ]; then
  (cd "$DEST" && RENO_DATA_DIR="$DATA_DIR" RENO_CONFIG_FILE="$DEST/config.local.json" "$PYTHON" -c "$prepare_db")
  say "installed and database validated; --no-service skips service start, TLS and health requests"
  say "start from $DEST with RENO_DATA_DIR=$DATA_DIR and $PYTHON -m reno serve --host $HOST --port $PORT"
  exit 0
fi
# Never recurse into DATA_BASE: /srv or /home may contain unrelated applications.
source_tools guard "$source_bundle" "${managed_paths[@]}" ||
  die "deployment tools overlap a managed ownership path"
id -u reno >/dev/null 2>&1 || useradd --system --home "$DEST" --shell /usr/sbin/nologin reno
chown -R reno:reno "$DEST" "$DATA_DIR" "$DATA_BASE/media" "$DATA_BASE/frames_cache"
(cd "$DEST" && runuser -u reno -- env RENO_DATA_DIR="$DATA_DIR" RENO_CONFIG_FILE="$DEST/config.local.json" "$PYTHON" -c "$prepare_db") \
  || die "database validation failed; stop writers and run the explicit backed-up migrate-db workflow"
unit="$(mktemp /etc/systemd/system/.reno-service.XXXXXX)"
cat > "$unit" <<UNIT
[Unit]
Description=reno renovation knowledge base server
After=network.target

[Service]
User=reno
Group=reno
WorkingDirectory=$DEST
Environment=RENO_DATA_DIR=$DATA_DIR
Environment=RENO_CONFIG_FILE=$DEST/config.local.json
ExecStart=$PYTHON -m reno serve --host $HOST --port $PORT
Restart=on-failure
RestartSec=3
TimeoutStopSec=3700

[Install]
WantedBy=multi-user.target
UNIT
chmod 644 "$unit"
mv -f "$unit" /etc/systemd/system/reno.service
systemctl daemon-reload
systemctl enable reno >/dev/null
# enable --now is a no-op for an already-running unit: always actually restart.
systemctl restart reno
systemctl is-active --quiet reno || die "reno.service did not become active"
"$PYTHON" "$SUPPORT" health "$DEST/config.local.json" --host "$HOST" --port "$PORT"
if [ -n "$TLS_DOMAIN" ]; then
  . "$SCRIPT_DIR/tls.sh"
  reno_configure_tls
fi
say "done: role=$ROLE, application=$HOST:$PORT, install=$DEST, data=$DATA_DIR"
[ -z "$TLS_DOMAIN" ] || say "validated HTTPS endpoint: https://$TLS_DOMAIN/"
say "credentials preserved in private configuration; inspect service locally with journalctl -u reno"
}

{
  reno_deploy_main "$@"
  exit "$?"
}

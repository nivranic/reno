"""Pure rendering and bounded local deployment helpers; never invoke ACME.

CLI errors are deliberately sanitized: configuration and credentials must not
appear in argv, exception tracebacks or command output.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import gzip
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import tarfile
import time
import urllib.error
import urllib.request

MARKER = "# managed by reno-deploy v1"
ARCHIVE_MAX_ENTRIES = 100_000
ARCHIVE_MAX_CONTENT_BYTES = 64 * 1024**3


def domain_name(value):
    if not isinstance(value, str) or len(value) > 253 or value != value.lower() or "." not in value:
        raise ValueError("TLS domain must be a lowercase public DNS hostname")
    if any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in value.split(".")):
        raise ValueError("TLS domain is invalid")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return value
    raise ValueError("TLS domain cannot be an IP address")


def port_number(value):
    if not re.fullmatch(r"[0-9]{1,5}", str(value)) or not 1024 <= int(value) <= 65535:
        raise ValueError("Application port must be between 1024 and 65535")
    return int(value)


def safe_root(value):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or len(path.parts) < 3:
        raise ValueError("Deployment needs a dedicated absolute directory")
    protected = {"/usr/local", "/var/lib", "/var/www", "/var/log", "/etc/nginx", "/etc/systemd"}
    if path.as_posix().rstrip("/") in protected:
        raise ValueError("Deployment refuses a shared system directory")
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise ValueError("Deployment directories cannot contain symlinks")
    return path


def nginx_path(value):
    value = str(value).replace("\\", "/")
    if (not value or not (value.startswith("/") or re.match(r"[A-Za-z]:/", value))
            or any(ord(c) < 32 for c in value) or any(c in value for c in ('"', "$", "{", "}", ";"))):
        raise ValueError("Nginx paths must be absolute plain paths")
    return '"' + value + '"'


def render_nginx(*, domain, port, webroot, certificate=None, key=None, phase="redirect"):
    domain, port = domain_name(domain), port_number(port)
    if phase not in {"http", "https", "redirect"}:
        raise ValueError("Unknown TLS phase")
    template = Path(__file__).with_name("nginx-reno.conf").read_text(encoding="utf-8")
    if phase == "http":
        template = template.split("\nserver {\n    listen 443 ssl;", 1)[0]
    elif not certificate or not key:
        raise ValueError("TLS certificate paths are required")
    sync_proxy = f"""proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        limit_req zone=reno_sync burst=20 nodelay;
        proxy_request_buffering off;
        proxy_buffering off;
        proxy_next_upstream off;
        proxy_connect_timeout 5s;
        proxy_send_timeout 30s;
        proxy_read_timeout 3700s;"""
    replacements = {"DOMAIN": domain, "PORT": str(port), "WEBROOT": nginx_path(webroot),
                    "HTTP_FALLBACK": f"return 301 https://{domain}$request_uri;" if phase == "redirect" else "return 503;",
                    "SYNC_PROXY": sync_proxy}
    if phase != "http":
        replacements.update(CERTIFICATE=nginx_path(certificate), KEY=nginx_path(key))
    for name, value in replacements.items():
        template = template.replace(f"__RENO_{name}__", value)
    if "__RENO_" in template:
        raise ValueError("Incomplete nginx template")
    return template


def _plain_file(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Deployment refuses a symlink file")
    if path.exists() and not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Deployment requires a regular file")
    return path


def read_config(path):
    path = _plain_file(path)
    value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if type(value) is not dict:
        raise ValueError("Configuration must be a JSON object")
    return value


def atomic_write(path, content, mode=0o600):
    path = _plain_file(path)
    safe_root(path.parent)
    previous = path.stat() if path.exists() else None
    fd, temporary = tempfile.mkstemp(prefix=".reno-deploy-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode) if hasattr(os, "fchmod") else os.chmod(temporary, mode)
            if previous is not None and hasattr(os, "fchown"):
                # --no-service maintenance must retain the existing service owner.
                os.fchown(stream.fileno(), previous.st_uid, previous.st_gid)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        _plain_file(path)
        os.replace(temporary, path)
        if os.name != "nt":
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _secret(name, file_name):
    path = os.environ.get(file_name)
    value = (_plain_file(path).read_text(encoding="utf-8").rstrip("\r\n")
             if path else os.environ.get(name, ""))
    if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise ValueError("Deployment credential has an invalid format")
    return value


def merge_config(path, role, *, tls=False):
    cfg = read_config(path)
    token = _secret("RENO_DEPLOY_AUTH_TOKEN", "RENO_DEPLOY_AUTH_TOKEN_FILE")
    key = _secret("RENO_DEPLOY_API_KEY", "RENO_DEPLOY_API_KEY_FILE")
    if token:
        cfg["auth_token"] = token
    if key:
        cfg["zhipu_api_key"] = key
    role = role or cfg.get("node_role", "all")
    if role not in ("cloud", "home", "all"):
        raise ValueError("Node role is invalid")
    cfg["node_role"] = role
    if tls:
        if not isinstance(cfg.get("auth_token"), str) or not cfg["auth_token"]:
            raise ValueError("TLS public hosting requires an ordinary API access token")
        # Only the local nginx hop may assert the incoming HTTPS scheme.
        cfg["trusted_proxy_ips"] = ["127.0.0.1", "::1"]
    atomic_write(path, (json.dumps(cfg, ensure_ascii=False, indent=2) + "\n").encode())
    return role


def _archive_pathname(value):
    raw = value.replace("\\", "/")
    if raw.startswith("/") or any(part == ".." or ":" in part for part in raw.split("/")):
        raise ValueError("Archive contains an unsafe pathname")
    return "/".join(part for part in raw.split("/") if part not in ("", "."))


def _dist_entries(source):
    pending = [source]
    entries = []
    content_bytes = 0
    while pending:
        path = pending.pop()
        info = path.lstat()
        directory = stat.S_ISDIR(info.st_mode)
        if (not (directory or stat.S_ISREG(info.st_mode))
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Frontend output contains a link or special file")
        name = (Path("dist") / path.relative_to(source)).as_posix()
        if _archive_pathname(name) != name:
            raise ValueError("Frontend output contains an unsafe pathname")
        entries.append((name, path, info))
        if directory:
            pending.extend(path.iterdir())
        else:
            content_bytes += info.st_size
        if len(entries) + len(pending) > ARCHIVE_MAX_ENTRIES or content_bytes > ARCHIVE_MAX_CONTENT_BYTES:
            raise ValueError("Archive exceeds deployment limits")
    if not any(name == "dist/index.html" and stat.S_ISREG(info.st_mode) for name, _, info in entries):
        raise ValueError("Frontend output needs a regular index.html")
    return sorted(entries, key=lambda entry: entry[0])


def pack_dist(source, archive):
    """Publish a deterministic dist archive and return its SHA-256."""
    source = Path(source)
    archive = _plain_file(archive)
    archive = archive.parent.resolve(strict=True) / archive.name
    if archive.is_relative_to(source.resolve(strict=True)):
        raise ValueError("Frontend archive must be outside the input directory")
    entries = _dist_entries(source)
    read_flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)

    fd, temporary = tempfile.mkstemp(prefix=".reno-pack-dist-", dir=archive.parent)
    try:
        with os.fdopen(fd, "w+b") as output:
            with gzip.GzipFile(filename="", fileobj=output, mode="wb", mtime=0, compresslevel=9) as compressed:
                with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as tar:
                    for name, path, info in entries:
                        member = tarfile.TarInfo(name)
                        if stat.S_ISDIR(info.st_mode):
                            member.type = tarfile.DIRTYPE
                            member.mode = 0o755
                            tar.addfile(member)
                        else:
                            member.mode = 0o644
                            member.size = info.st_size
                            with os.fdopen(os.open(path, read_flags), "rb") as stream:
                                before = os.fstat(stream.fileno())
                                if (not stat.S_ISREG(before.st_mode) or not os.path.samestat(info, before)
                                        or (info.st_size, info.st_mtime_ns) != (before.st_size, before.st_mtime_ns)):
                                    raise ValueError("Frontend output changed during packaging")
                                tar.addfile(member, stream)
                                after = os.fstat(stream.fileno())
                                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                                    raise ValueError("Frontend output changed during packaging")
            output.flush()
            os.fsync(output.fileno())
            output.seek(0)
            digest = hashlib.file_digest(output, "sha256").hexdigest()
        _plain_file(archive)
        os.replace(temporary, archive)
        return digest
    finally:
        Path(temporary).unlink(missing_ok=True)


class ArchiveDigestError(ValueError):
    """A checksum failure safe to report without exposing archive details."""


def verify_dist(archive, expected_sha256, *, snapshot=None):
    if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ArchiveDigestError("Invalid SHA-256 digest: expected 64 hexadecimal characters.")
    digest = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(archive, flags), "rb", buffering=0) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ArchiveDigestError("Frontend archive must be a regular file.")
        remaining = info.st_size
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise ArchiveDigestError("Frontend archive shrank during SHA-256 verification.")
            remaining -= len(chunk)
            digest.update(chunk)
            if snapshot is not None:
                snapshot.write(chunk)
        if stream.read(1):
            raise ArchiveDigestError("Frontend archive grew during SHA-256 verification.")
    if digest.hexdigest() != expected_sha256.lower():
        raise ArchiveDigestError("Frontend archive SHA-256 mismatch.")


class PythonLockError(ValueError):
    """A lock failure safe to report without exposing inputs or pip output."""


_LOCK_TEXT_LIMIT = 4 * 1024 * 1024
_LOCK_VERSION = r"[0-9][A-Za-z0-9_.+!]*"
_LOCK_DIGEST = r"[0-9a-f]{64}"
_LOCK_PIP_FLAGS = ("--isolated", "--disable-pip-version-check", "--no-cache-dir", "--no-input")
_LOCK_RUNTIME = r"""
import ensurepip, json, platform, sqlite3, sys, sysconfig
from pathlib import Path

assert sys.platform == 'linux' and sys.implementation.name == 'cpython' and sys.version_info >= (3, 11)
source = sqlite3.connect(':memory:')
source.execute('CREATE TABLE deploy_probe(value)')
source.execute('INSERT INTO deploy_probe VALUES (1)')
source.commit()
source.deserialize(source.serialize())
assert source.execute('SELECT value FROM deploy_probe').fetchone() == (1,)
print(json.dumps(dict(version=platform.python_version(), platform=sysconfig.get_platform(),
                      pip_version=ensurepip.version(), bundled=str(Path(ensurepip.__file__).with_name('_bundled')))))
"""
_LOCK_RESOLUTION = r"""
import json, sys

sys.path.insert(0, sys.argv[1])
from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.tags import sys_tags
from pip._vendor.packaging.utils import canonicalize_name, parse_wheel_filename

lock, requirements = json.load(sys.stdin)
supported_tags = set(sys_tags())
for name, wheel in lock['wheels'].items():
    found_name, version, _, tags = parse_wheel_filename(wheel['filename'])
    assert name == found_name and wheel['version'] == str(version) and not supported_tags.isdisjoint(tags)
for line in requirements.splitlines():
    line = line.strip()
    if not line or line.startswith('#'):
        continue
    requirement = Requirement(line.split(' #', 1)[0])
    if requirement.marker is None or requirement.marker.evaluate():
        assert not requirement.url and not requirement.extras
        version = lock['wheels'][canonicalize_name(requirement.name)]['version']
        assert requirement.specifier.contains(version, prereleases=True)
"""
_LOCK_BOOTSTRAP = r"""
import runpy, sys

sys.path.insert(0, sys.argv.pop(1))
runpy.run_module('pip', run_name='__main__')
"""
_LOCK_INSTALLED = r"""
import json, sys
from importlib.metadata import distributions
from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.utils import canonicalize_name

expected = json.load(sys.stdin)
actual = {}
for package in distributions():
    name = canonicalize_name(package.metadata['Name'])
    assert name not in actual
    assert all(not Requirement(requirement).url for requirement in package.requires or ())
    actual[name] = package.version
assert actual == expected
"""


def _locked_input(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    stream = os.fdopen(os.open(path, flags), "rb")
    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        stream.close()
        raise PythonLockError("Offline Python inputs must be regular files.")
    return stream


def _read_locked_text(stream):
    content = stream.read(_LOCK_TEXT_LIMIT + 1)
    if len(content) > _LOCK_TEXT_LIMIT:
        raise PythonLockError("Offline Python lock or requirements exceeds the size limit.")
    return content


def _locked_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise PythonLockError("Offline Python lock contains duplicate fields.")
    return result


def _read_python_lock(path, digest):
    if sys.platform != "linux":
        raise PythonLockError("Offline Python deployment requires Linux.")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise PythonLockError("Invalid offline Python lock SHA-256.")
    with _locked_input(path) as stream:
        content = _read_locked_text(stream)
    if hashlib.sha256(content).hexdigest() != digest.lower():
        raise PythonLockError("Offline Python lock SHA-256 mismatch.")
    lock = json.loads(content, object_pairs_hook=_locked_object)
    malformed = PythonLockError("Offline Python lock format is invalid.")
    if (type(lock) is not dict or lock.keys() != {"schema", "requirements_sha256", "python", "wheels"}
            or type(lock["schema"]) is not int or lock["schema"] != 1):
        raise malformed
    runtime = lock["python"]
    if (type(runtime) is not dict or runtime.keys() != {"version", "platform", "pip_version", "pip_sha256"}
            or not re.fullmatch(r"3\.[0-9]+\.[0-9]+", runtime["version"])
            or not re.fullmatch(r"linux-[a-z0-9_]+", runtime["platform"])
            or not re.fullmatch(_LOCK_VERSION, runtime["pip_version"])
            or not re.fullmatch(_LOCK_DIGEST, runtime["pip_sha256"])
            or not re.fullmatch(_LOCK_DIGEST, lock["requirements_sha256"])):
        raise malformed
    wheels = lock["wheels"]
    if type(wheels) is not dict or not wheels or "pip" in wheels:
        raise malformed
    for name, wheel in wheels.items():
        if (not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
                or type(wheel) is not dict or wheel.keys() != {"filename", "version", "sha256"}
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+!-]*\.whl", wheel["filename"])
                or not re.fullmatch(_LOCK_VERSION, wheel["version"])
                or not re.fullmatch(_LOCK_DIGEST, wheel["sha256"])):
            raise malformed
    return lock


def _verify_locked_wheel(path, digest, snapshot=None):
    checksum = hashlib.sha256()
    try:
        with ExitStack() as resources:
            source = resources.enter_context(_locked_input(path))
            output = resources.enter_context(snapshot.open("xb")) if snapshot is not None else None
            remaining = os.fstat(source.fileno()).st_size
            while remaining:
                chunk = source.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise PythonLockError("Offline Python wheel changed during verification.")
                remaining -= len(chunk)
                checksum.update(chunk)
                if output is not None:
                    output.write(chunk)
            if source.read(1):
                raise PythonLockError("Offline Python wheel changed during verification.")
    except OSError:
        raise PythonLockError("Offline Python wheel is unavailable or could not be copied.") from None
    if checksum.hexdigest() != digest:
        raise PythonLockError("Offline Python wheel SHA-256 mismatch.")


def _locked_python(python, *args, data=b"", error):
    result = subprocess.run([str(python), "-I", *map(str, args)], input=data, capture_output=True,
                            env={"PATH": os.defpath, "PIP_CONFIG_FILE": os.devnull}, cwd="/", umask=0o022)
    if result.returncode:
        raise PythonLockError(error)
    return result.stdout


def _prepare_python_wheels(lock, python, wheelhouse, stage, *, requirements=None):
    expected = lock["python"]
    runtime = json.loads(_locked_python(python, "-c", _LOCK_RUNTIME,
                                       error="Offline Python interpreter or SQLite runtime probe failed."))
    if any(runtime[name] != expected[name] for name in ("version", "platform", "pip_version")):
        raise PythonLockError("Offline Python interpreter does not match the locked runtime.")
    pip_filename = f"pip-{expected['pip_version']}-py3-none-any.whl"
    pip_wheel = stage / pip_filename
    _verify_locked_wheel(Path(runtime["bundled"]) / pip_filename, expected["pip_sha256"], pip_wheel)
    wheelhouse = Path(wheelhouse)
    if wheelhouse.is_symlink() or not wheelhouse.is_dir():
        raise PythonLockError("Offline Python wheelhouse must be a directory.")
    _locked_python(python, "-c", _LOCK_RESOLUTION, pip_wheel,
                   data=json.dumps([lock, requirements or ""]).encode(),
                   error="Offline Python wheel tags or active requirements do not match the lock.")
    for wheel in lock["wheels"].values():
        filename = wheel["filename"]
        _verify_locked_wheel(wheelhouse / filename, wheel["sha256"], stage / filename if requirements is not None else None)
    return pip_wheel


def _locked_venv_root(path, managed):
    root = safe_root(path)
    others = [safe_root(value) for value in managed]
    if any(root == other or root in other.parents or other in root.parents for other in others):
        raise PythonLockError("Offline Python environment directory overlaps a managed deployment path.")
    for parent in root.parents:
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in {0, os.geteuid()}
                or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
            raise PythonLockError("Offline Python environment needs a parent directory protected from other writers.")
    # The service user must be able to traverse this directory. During installation
    # the new environment itself remains private even with a public parent.
    try:
        root.mkdir(mode=0o755)
    except FileExistsError:
        created = False
    else:
        created = True
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise PythonLockError("Offline Python environment directory must be owned by the deploying user and protected from other writers.")
        if created:
            os.fchmod(descriptor, 0o755)
        elif not info.st_mode & stat.S_IXOTH:
            raise PythonLockError("Offline Python environment directory must be traversable by the service user.")
    except BaseException:
        os.close(descriptor)
        raise
    return root, descriptor


def _install_locked_venv(lock, python, pip_wheel, root, managed):
    stage = pip_wheel.parent
    pinned = stage / "locked-requirements.txt"
    pip_version = lock["python"]["pip_version"]
    packages = {name: wheel["version"] for name, wheel in lock["wheels"].items()}
    digests = {name: wheel["sha256"] for name, wheel in lock["wheels"].items()}
    packages["pip"] = pip_version
    digests["pip"] = lock["python"]["pip_sha256"]
    pinned.write_text("".join(f"{name}=={version} --hash=sha256:{digests[name]}\n"
                              for name, version in sorted(packages.items())), encoding="ascii")
    root, root_fd = _locked_venv_root(root, managed)
    try:
        candidate = Path(tempfile.mkdtemp(prefix="python-", dir=root))
        identity = candidate.lstat()
        interpreter = candidate / "bin/python"
        try:
            _locked_python(python, "-m", "venv", "--without-pip", candidate,
                           error="Offline Python environment creation failed.")
            _locked_python(interpreter, "-c", _LOCK_BOOTSTRAP, pip_wheel, *_LOCK_PIP_FLAGS, "install",
                           "--no-index", "--find-links", stage, "--only-binary=:all:", "--no-deps",
                           "--require-hashes", "-r", pinned, error="Offline Python wheel installation failed.")
            _locked_python(interpreter, "-m", "pip", *_LOCK_PIP_FLAGS, "check",
                           error="Offline Python installed dependencies failed pip check.")
            _locked_python(interpreter, "-c", _LOCK_INSTALLED, data=json.dumps(packages).encode(),
                           error="Offline Python installed package inventory does not match the lock.")
            fd = os.open(candidate.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            try:
                if not os.path.samestat(identity, os.fstat(fd)) or not os.path.samestat(identity, candidate.lstat()):
                    raise PythonLockError("Offline Python environment directory changed during installation.")
                os.fchmod(fd, 0o755)
            finally:
                os.close(fd)
        except BaseException:
            try:
                current = os.stat(candidate.name, dir_fd=root_fd, follow_symlinks=False)
                if os.path.samestat(identity, current):
                    shutil.rmtree(candidate.name, dir_fd=root_fd)
                else:
                    print("Offline Python environment changed; cleanup left its replacement in place.", file=sys.stderr)
            except FileNotFoundError:
                pass
            except OSError:
                print("Offline Python environment cleanup failed; inspect the deployment directory locally.", file=sys.stderr)
            raise
    finally:
        os.close(root_fd)
    return interpreter


def prepare_locked_python(args):
    lock = _read_python_lock(args.lock, args.sha256)
    requested = Path(args.python)
    if not requested.is_absolute():
        raise PythonLockError("Offline Python interpreter needs an absolute path.")
    python = requested.resolve(strict=True)
    if not python.is_file():
        raise PythonLockError("Offline Python interpreter must be a regular file.")
    requirements = None
    if args.command == "install-python-lock":
        with ExitStack() as resources:
            stream = sys.stdin.buffer if args.requirements == "-" else resources.enter_context(_locked_input(args.requirements))
            content = _read_locked_text(stream)
        if hashlib.sha256(content).hexdigest() != lock["requirements_sha256"]:
            raise PythonLockError("Offline Python requirements SHA-256 mismatch.")
        requirements = content.decode("utf-8")
    with tempfile.TemporaryDirectory(prefix="reno-python-lock-", dir="/tmp") as directory:
        pip_wheel = _prepare_python_wheels(lock, python, args.wheelhouse, Path(directory), requirements=requirements)
        if requirements is not None:
            return _install_locked_venv(lock, python, pip_wheel, args.venv_root, args.managed)
    return None


def extract_archive(archive, *, kind, destination, data_dir=None, expected_sha256=None):
    """Extract only approved regular files; archive links/devices never run as root."""
    destination = safe_root(destination)
    data_dir = safe_root(data_dir) if data_dir else None
    with ExitStack() as resources:
        if expected_sha256 is None:
            tar = resources.enter_context(tarfile.open(archive, "r:gz"))
        else:
            if kind != "dist":
                raise ArchiveDigestError("SHA-256 verification is only supported for frontend archives.")
            # The input may be replaced or edited after hashing. Read only the verified private copy.
            snapshot = resources.enter_context(tempfile.TemporaryFile())
            verify_dist(archive, expected_sha256, snapshot=snapshot)
            snapshot.seek(0)
            tar = resources.enter_context(tarfile.open(fileobj=snapshot, mode="r:gz"))
        members = tar.getmembers()
        if len(members) > ARCHIVE_MAX_ENTRIES or sum(max(m.size, 0) for m in members) > ARCHIVE_MAX_CONTENT_BYTES:
            raise ValueError("Archive exceeds deployment limits")
        files = {}
        for member in members:
            name = _archive_pathname(member.name)
            if not name:
                continue
            if member.isdir():
                continue
            if not member.isfile() or name in files:
                raise ValueError("Archive contains a link, special file or repeated pathname")
            files[name] = member
        if kind == "dist":
            roots = [name[:-len("index.html")] for name in files if name in {"dist/index.html", "frontend/dist/index.html"}]
            if len(roots) != 1:
                raise ValueError("Frontend archive needs exactly one dist/index.html")
            prefix = roots[0]
            parent = destination / "frontend"
            parent.mkdir(parents=True, exist_ok=True)
            safe_root(parent)
            stage = Path(tempfile.mkdtemp(prefix=".reno-dist-", dir=parent))
            old = parent / (".reno-old-dist-" + stage.name.split("-")[-1])
            target = parent / "dist"
            safe_root(target)
            try:
                for name, member in files.items():
                    if not name.startswith(prefix):
                        continue
                    path = stage / name[len(prefix):]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as src, path.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                if target.exists():
                    os.replace(target, old)
                try:
                    os.replace(stage, target)
                except BaseException:
                    if old.exists():
                        os.replace(old, target)
                    raise
                if old.exists():
                    shutil.rmtree(old)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
        elif kind == "data" and data_dir is not None:
            if "data/reno.db" not in files:
                raise ValueError("Data archive contains no data/reno.db")
            target = _plain_file(data_dir / "reno.db")
            if target.exists():
                raise ValueError("Import cannot overwrite an existing database")
            data_dir.mkdir(parents=True, exist_ok=True)
            # Preserve the historical whitelist: no cookies, node IDs, private
            # state/outboxes, config files or database backups are imported.
            selected = [(target, files["data/reno.db"])]
            selected.extend((data_dir.parent / name, member) for name, member in files.items() if name.startswith("media/"))
            for path, _ in selected:
                safe_root(path.parent)
                if path.exists() or path.is_symlink():
                    raise ValueError("Import destination already contains media")
            created = []
            try:
                for path, member in selected:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as src, path.open("xb") as dst:
                        created.append(path)
                        shutil.copyfileobj(src, dst)
            except BaseException:
                for path in reversed(created):
                    path.unlink(missing_ok=True)
                raise
        else:
            raise ValueError("Unknown archive operation")


def dns_addresses(domain):
    domain_name(domain)
    addresses = []
    for record in ("A", "AAAA"):
        result = subprocess.run(["dig", "+time=3", "+tries=1", "+short", record, domain],
                                check=True, capture_output=True, text=True, timeout=8)
        for line in result.stdout.splitlines():
            try:
                address = ipaddress.ip_address(line.strip())
            except ValueError:
                continue # CNAME names are accompanied by their resolved addresses.
            if not address.is_global or address.is_multicast or address.is_reserved:
                raise ValueError("TLS DNS must resolve exclusively to public addresses")
            if str(address) not in addresses:
                addresses.append(str(address))
    if not addresses or len(addresses) > 32:
        raise ValueError("TLS DNS has no bounded public destination")
    return addresses


def check_sites(text, domain, managed):
    """nginx -T names each source file; do not shadow another site's exact name."""
    allowed = {str(Path(path)).replace("\\", "/") for path in managed}
    current = None
    for line in text.splitlines():
        if line.startswith("# configuration file ") and line.endswith(":"):
            current = line[len("# configuration file "):-1].replace("\\", "/")
        for match in re.finditer(r"\bserver_name\s+([^;]+);", line.split("#", 1)[0]):
            if domain in match[1].split() and current not in allowed:
                raise ValueError("Domain is already configured by another nginx site")


def _health_addresses(host, port):
    addresses = []
    for family, _, _, _, endpoint in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(endpoint[0])
        if ip.is_unspecified:
            addresses.append("[::1]" if ip.version == 6 else "127.0.0.1")
            continue

        mapped = ip.ipv4_mapped if ip.version == 6 else None
        if not (ip.is_loopback or (mapped is not None and mapped.is_loopback)):
            # Route a datagram socket without sending data. A remote hostname
            # must never receive the token, including when nonlocal binds are allowed.
            try:
                with socket.socket(family, socket.SOCK_DGRAM) as probe:
                    probe.connect(endpoint)
                    if ipaddress.ip_address(probe.getsockname()[0]) != ip:
                        continue
            except OSError:
                continue

        if ip.version == 6:
            scope = f"%25{endpoint[3]}" if endpoint[3] else ""
            addresses.append(f"[{ip}{scope}]")
        else:
            addresses.append(str(ip))
    return tuple(dict.fromkeys(addresses))


def health_check(config_path, port, *, host="127.0.0.1", attempts=30):
    token = read_config(config_path).get("auth_token", "")
    if not isinstance(token, str) or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ValueError("Effective API credential is invalid")
    port = port_number(port)
    addresses = _health_addresses(host, port)
    if not addresses:
        raise ValueError("Application health check has no local address")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    headers = {"X-Reno-Token": token} if token else {}
    requests = [urllib.request.Request(f"http://{address}:{port}/api/videos", headers=headers)
                for address in addresses]
    for index in range(attempts):
        for request in requests:
            try:
                with opener.open(request, timeout=2) as response:
                    if response.status == 200:
                        return
            except (OSError, urllib.error.URLError):
                pass
        if index + 1 < attempts:
            time.sleep(1)
    raise ValueError("Application health check failed; inspect the service locally")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    render = commands.add_parser("render-nginx")
    render.add_argument("--domain", required=True)
    render.add_argument("--port", required=True)
    render.add_argument("--webroot", required=True)
    render.add_argument("--certificate")
    render.add_argument("--key")
    render.add_argument("--phase", choices=("http", "https", "redirect"), default="redirect")
    merge = commands.add_parser("merge-config")
    merge.add_argument("path")
    merge.add_argument("--role", default="")
    merge.add_argument("--tls", action="store_true")
    health = commands.add_parser("health")
    health.add_argument("path")
    health.add_argument("--port", required=True)
    health.add_argument("--host", default="127.0.0.1")
    domain = commands.add_parser("validate-domain")
    domain.add_argument("value")
    roots = commands.add_parser("validate-root")
    roots.add_argument("value", nargs="+")
    dns = commands.add_parser("dns-addresses")
    dns.add_argument("domain")
    archive = commands.add_parser("extract")
    archive.add_argument("archive")
    archive.add_argument("--kind", choices=("dist", "data"), required=True)
    archive.add_argument("--destination", required=True)
    archive.add_argument("--data-dir")
    archive.add_argument("--sha256", help="expected SHA-256 for a frontend archive")
    verify = commands.add_parser("verify-dist", help="verify a frontend archive SHA-256 without extracting")
    verify.add_argument("archive")
    verify.add_argument("--sha256", required=True)
    pack = commands.add_parser("pack-dist", help="create a reproducible archive from a built frontend dist directory")
    pack.add_argument("source", help="built dist directory")
    pack.add_argument("archive", help="output tar.gz archive with an existing parent directory")
    verify_python = commands.add_parser("verify-python-lock", help="verify an offline Python lock and local wheels")
    install_python = commands.add_parser("install-python-lock", help="install an offline Python lock in a fresh environment")
    for command in (verify_python, install_python):
        command.add_argument("lock")
        command.add_argument("--sha256", required=True)
        command.add_argument("--python", required=True)
        command.add_argument("--wheelhouse", required=True)
    install_python.add_argument("--requirements", required=True)
    install_python.add_argument("--venv-root", required=True)
    install_python.add_argument("--managed", required=True, nargs="+")
    sites = commands.add_parser("check-sites")
    sites.add_argument("--domain", required=True)
    sites.add_argument("--managed", nargs="+", required=True)
    role = commands.add_parser("config-role")
    role.add_argument("path")
    args = parser.parse_args()
    try:
        if args.command == "render-nginx":
            print(render_nginx(domain=args.domain, port=args.port, webroot=args.webroot,
                               certificate=args.certificate, key=args.key, phase=args.phase), end="")
        elif args.command == "merge-config":
            print(merge_config(args.path, args.role, tls=args.tls))
        elif args.command == "health":
            health_check(args.path, args.port, host=args.host)
        elif args.command == "validate-domain":
            domain_name(args.value)
        elif args.command == "validate-root":
            for value in args.value:
                safe_root(value)
        elif args.command == "dns-addresses":
            print("\n".join(dns_addresses(args.domain)))
        elif args.command == "extract":
            extract_archive(args.archive, kind=args.kind, destination=args.destination, data_dir=args.data_dir,
                            expected_sha256=args.sha256)
        elif args.command == "verify-dist":
            verify_dist(args.archive, args.sha256)
        elif args.command == "pack-dist":
            print(pack_dist(args.source, args.archive))
        elif args.command in ("verify-python-lock", "install-python-lock"):
            interpreter = prepare_locked_python(args)
            if interpreter is not None:
                print(interpreter)
        elif args.command == "check-sites":
            domain_name(args.domain)
            check_sites(sys.stdin.read(8 * 1024 * 1024), args.domain, args.managed)
        elif args.command == "config-role":
            role = read_config(args.path).get("node_role", "all")
            if role not in ("cloud", "home", "all"):
                raise ValueError("Node role is invalid")
            print(role)
    except (ArchiveDigestError, PythonLockError) as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, tarfile.TarError, subprocess.SubprocessError):
        print("Deployment validation failed; check configuration, paths and service health locally.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Deployment helpers use temporary files and local HTTP only, never real ACME."""
import hashlib
import importlib.util
import io
import json
import os
import socket
import stat
import subprocess
import sys
from pathlib import Path
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("reno_deploy_support", ROOT / "deploy/deploy_support.py")
support = importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)


@pytest.mark.parametrize("domain", ["../x", "example.com;return", "Example.com", "example..com", "127.0.0.1",
    "*.example.com", "https://example.com", "example.com\n", "example.com."])
def test_domain_rejection_prevents_nginx_injection(domain):
    with pytest.raises(ValueError):
        support.render_nginx(domain=domain, port=8765, webroot="/var/lib/reno-acme", phase="http")


def test_render_phases_require_tls_before_redirect_and_keep_sync_contract(tmp_path):
    args = dict(domain="reno.example.com", port=18765, webroot=tmp_path / "web root",
                certificate=tmp_path / "cert.pem", key=tmp_path / "key.pem")
    bootstrap = support.render_nginx(**args, phase="http")
    tls = support.render_nginx(**args, phase="https")
    final = support.render_nginx(**args, phase="redirect")
    assert "listen 443" not in bootstrap and "proxy_pass" not in bootstrap and "return 503" in bootstrap
    assert "listen 443 ssl" in tls and "return 301" not in tls
    assert "return 301 https://reno.example.com$request_uri;" in final
    assert final.count("proxy_set_header X-Forwarded-Proto $scheme;") == 6
    assert "client_max_body_size 512m" in final and "client_max_body_size 65m" in final
    assert "location = /api/sync/uploads/prepare" in final and "client_max_body_size 4m" in final
    assert "large_client_header_buffers 4 16k" in final and '"code":"SYNC_BUSY"' in final
    assert "__RENO_" not in final and "access_log off;" in final
    assert "proxy_pass http://127.0.0.1:18765" in final


def test_merge_preserves_credentials_and_role_without_putting_them_in_output(tmp_path, monkeypatch):
    path = tmp_path / "config.local.json"
    path.write_text(json.dumps({"auth_token": "keep-private", "node_role": "cloud", "custom": 4}), encoding="utf-8")
    for name in ("RENO_DEPLOY_AUTH_TOKEN", "RENO_DEPLOY_AUTH_TOKEN_FILE", "RENO_DEPLOY_API_KEY", "RENO_DEPLOY_API_KEY_FILE"):
        monkeypatch.delenv(name, raising=False)
    assert support.merge_config(path, "", tls=True) == "cloud"
    value = json.loads(path.read_text(encoding="utf-8"))
    assert value["auth_token"] == "keep-private" and value["custom"] == 4
    assert value["trusted_proxy_ips"] == ["127.0.0.1", "::1"]
    assert not list(tmp_path.glob(".reno-deploy-*"))


def test_credentials_come_from_files_and_invalid_input_keeps_old_config(tmp_path, monkeypatch):
    path, secret = tmp_path / "config.local.json", tmp_path / "credential"
    path.write_text('{"auth_token":"old"}', encoding="utf-8")
    secret.write_text("replacement\n", encoding="utf-8")
    monkeypatch.setenv("RENO_DEPLOY_AUTH_TOKEN_FILE", str(secret))
    support.merge_config(path, "home")
    before = path.read_bytes()
    assert json.loads(before)["auth_token"] == "replacement"
    secret.write_text("invalid\nheader", encoding="utf-8")
    with pytest.raises(ValueError):
        support.merge_config(path, "cloud")
    assert path.read_bytes() == before


def test_symlink_config_is_never_followed(tmp_path):
    target, link = tmp_path / "target", tmp_path / "config.local.json"
    target.write_text("do not change", encoding="utf-8")
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Creating file symlinks requires permission on this platform")
    with pytest.raises(ValueError):
        support.merge_config(link, "cloud")
    assert target.read_text() == "do not change"


@pytest.mark.parametrize(("family", "bind", "host"), [
    (socket.AF_INET, "127.0.0.1", None),
    (socket.AF_INET, "127.0.0.1", "0.0.0.0"),
    (socket.AF_INET, "127.0.0.1", "localhost"),
    (socket.AF_INET6, "::1", "::1"),
    (socket.AF_INET6, "::1", "::"),
])
def test_health_uses_retained_token_and_refuses_redirect_exfiltration(tmp_path, family, bind, host):
    path = tmp_path / "config.local.json"
    path.write_text('{"auth_token":"kept-secret"}', encoding="utf-8")
    observed = []
    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            observed.append("leak")
            self.send_response(200); self.end_headers()
        def log_message(self, *args): pass
    class Source(BaseHTTPRequestHandler):
        redirect = False
        def do_GET(self):
            observed.append(self.headers.get("X-Reno-Token"))
            self.send_response(302 if self.redirect else 200)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/steal")
            self.end_headers()
        def log_message(self, *args): pass
    class LocalServer(ThreadingHTTPServer):
        address_family = family
    try:
        source = LocalServer((bind, 0), Source)
    except OSError:
        if family == socket.AF_INET6:
            pytest.skip("IPv6 loopback is unavailable")
        raise
    target = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in (source, target)]
    for thread in threads: thread.start()
    options = {} if host is None else {"host": host}
    try:
        support.health_check(path, source.server_port, attempts=1, **options)
        Source.redirect = True
        with pytest.raises(ValueError):
            support.health_check(path, source.server_port, attempts=1, **options)
        assert observed == ["kept-secret", "kept-secret"]
    finally:
        for server in (source, target): server.shutdown(); server.server_close()
        for thread in threads: thread.join(timeout=2)


def test_health_does_not_send_credentials_to_resolved_remote_address(tmp_path, monkeypatch):
    path = tmp_path / "config.local.json"
    path.write_text('{"auth_token":"kept-secret"}', encoding="utf-8")
    endpoint = ("192.0.2.1", 8765)

    class RouteProbe:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def connect(self, address):
            assert address == endpoint

        def getsockname(self):
            return "192.0.2.2", 49152

    monkeypatch.setattr(support.socket, "getaddrinfo", lambda *_, **__: [
        (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", endpoint),
    ])
    monkeypatch.setattr(support.socket, "socket", lambda *args: RouteProbe())
    monkeypatch.setattr(support.urllib.request, "build_opener", lambda *args: pytest.fail("HTTP attempted"))
    with pytest.raises(ValueError, match="no local address"):
        support.health_check(path, endpoint[1], host="example.invalid", attempts=1)


def archive(path, files, *, link=None):
    with tarfile.open(path, "w:gz") as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(name); info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
        if link:
            info = tarfile.TarInfo(link); info.type = tarfile.SYMTYPE; info.linkname = "../../private"
            tar.addfile(info)


@pytest.mark.parametrize("name,link", [("../escape", None), ("/absolute", None), ("dist/x", "dist/link")])
def test_archive_traversal_and_links_fail_before_install(tmp_path, name, link):
    tgz = tmp_path / "bad.tgz"
    archive(tgz, {"dist/index.html": b"new", name: b"bad"}, link=link)
    destination = tmp_path / "app"
    with pytest.raises(ValueError):
        support.extract_archive(tgz, kind="dist", destination=destination)
    assert not (destination / "frontend/dist/index.html").exists()


def test_pack_dist_cli_is_reproducible_and_round_trips(tmp_path, monkeypatch, capsys):
    files = {"index.html": b"<html>", "assets/app.js": b"code", "assets/app.css": b"body {}"}
    first, second = tmp_path / "first-dist", tmp_path / "second-dist"
    for source, names, epoch in ((first, files, 1_600_000_000), (second, reversed(files), 1_700_000_000)):
        for name in names:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(files[name])
            os.utime(path, (epoch, epoch))
    (second / "assets/app.js").chmod(0o700)

    first_archive, second_archive = tmp_path / "a.tgz", tmp_path / "b.tar.gz"
    for source, output in ((first, first_archive), (second, second_archive)):
        monkeypatch.setattr(sys, "argv", ["deploy_support.py", "pack-dist", str(source), str(output)])
        assert support.main() == 0
        assert capsys.readouterr().out == hashlib.sha256(output.read_bytes()).hexdigest() + "\n"
    assert first_archive.read_bytes() == second_archive.read_bytes()
    with tarfile.open(first_archive, "r:gz") as tar:
        members = tar.getmembers()
        assert [entry.name for entry in members] == ["dist", "dist/assets", *sorted(f"dist/{name}" for name in files)]
        for entry in members:
            assert (entry.mtime, entry.uid, entry.gid, entry.uname, entry.gname) == (0, 0, 0, "", "")
            assert entry.mode == (0o755 if entry.isdir() else 0o644)
    destination = tmp_path / "target"
    support.extract_archive(first_archive, kind="dist", destination=destination)
    assert {path.relative_to(destination / "frontend/dist").as_posix(): path.read_bytes()
            for path in (destination / "frontend/dist").rglob("*") if path.is_file()} == files


def test_pack_dist_rejects_missing_index_and_internal_output(tmp_path):
    source, output = tmp_path / "dist", tmp_path / "previous.tgz"
    source.mkdir()
    output.write_bytes(b"existing archive")
    with pytest.raises(ValueError, match="index.html"):
        support.pack_dist(source, output)
    assert output.read_bytes() == b"existing archive"
    (source / "index.html").write_bytes(b"<html>")
    with pytest.raises(ValueError, match="outside"):
        support.pack_dist(source, source / "nested.tgz")
    assert list(source.iterdir()) == [source / "index.html"]


def test_pack_dist_rejects_symlink(tmp_path):
    source = tmp_path / "dist"
    source.mkdir()
    (source / "index.html").write_bytes(b"<html>")
    external = tmp_path / "external"
    external.write_bytes(b"outside dist")
    try:
        (source / "link").symlink_to(external)
    except OSError:
        pytest.skip("Creating file symlinks requires permission on this platform")
    output = tmp_path / "archive.tgz"
    with pytest.raises(ValueError, match="link"):
        support.pack_dist(source, output)
    assert not output.exists()


def test_pack_dist_cleans_partial_output_and_keeps_previous_archive(tmp_path, monkeypatch):
    source, output = tmp_path / "dist", tmp_path / "previous.tgz"
    source.mkdir()
    (source / "index.html").write_bytes(b"<html>")
    output.write_bytes(b"existing archive")
    addfile = tarfile.TarFile.addfile

    def fail_on_file(tar, info, fileobj=None):
        if info.isfile():
            raise OSError("simulated partial archive")
        addfile(tar, info, fileobj)

    monkeypatch.setattr(tarfile.TarFile, "addfile", fail_on_file)
    with pytest.raises(OSError, match="simulated partial archive"):
        support.pack_dist(source, output)
    assert output.read_bytes() == b"existing archive"
    assert not list(tmp_path.glob(".reno-pack-dist-*"))


def test_verify_dist_cli_is_read_only_and_accepts_uppercase(tmp_path, monkeypatch, capsys):
    tgz = tmp_path / "dist.tgz"
    archive(tgz, {"dist/index.html": b"frontend"})
    digest = hashlib.sha256(tgz.read_bytes()).hexdigest()
    before = tgz.stat().st_mtime_ns

    def unexpected(*args, **kwargs):
        pytest.fail("Digest-only verification opened a tar reader or created a temporary file")

    monkeypatch.setattr(tarfile, "open", unexpected)
    monkeypatch.setattr(support.tempfile, "TemporaryFile", unexpected)
    monkeypatch.setattr(sys, "argv", ["deploy_support.py", "verify-dist", str(tgz), "--sha256", digest.upper()])
    assert support.main() == 0
    assert capsys.readouterr() == ("", "")
    assert tgz.stat().st_mtime_ns == before
    assert list(tmp_path.iterdir()) == [tgz]

    monkeypatch.setattr(sys, "argv", ["deploy_support.py", "verify-dist", str(tgz), "--sha256", "Ａ" * 64])
    assert support.main() == 1
    assert capsys.readouterr() == ("", "Invalid SHA-256 digest: expected 64 hexadecimal characters.\n")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Requires a POSIX FIFO")
def test_verify_dist_rejects_fifo_without_a_writer(tmp_path):
    pipe = tmp_path / "fifo"
    os.mkfifo(pipe)
    result = subprocess.run([sys.executable, "-B", spec.origin, "verify-dist", str(pipe), "--sha256", "0" * 64],
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 1
    assert result.stderr == "Frontend archive must be a regular file.\n"


def test_verify_dist_accepts_symlink_to_regular_file(tmp_path):
    tgz, link = tmp_path / "dist.tgz", tmp_path / "link.tgz"
    archive(tgz, {"dist/index.html": b"frontend"})
    try:
        link.symlink_to(tgz)
    except OSError:
        pytest.skip("Creating file symlinks requires permission on this platform")
    support.verify_dist(link, hashlib.sha256(tgz.read_bytes()).hexdigest())


@pytest.mark.parametrize("replacement,expected,error", [
    (b"abcde", b"abcd", "grew"),
    (b"abc", b"abc", "shrank"),
])
def test_verify_dist_rejects_changes_to_observed_size(tmp_path, monkeypatch, replacement, expected, error):
    tgz = tmp_path / "dist.tgz"
    tgz.write_bytes(b"abcd")
    fstat = os.fstat

    def resize_after_stat(fd):
        info = fstat(fd)
        tgz.write_bytes(replacement)
        return info

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", resize_after_stat)
        with pytest.raises(support.ArchiveDigestError, match=error):
            support.verify_dist(tgz, hashlib.sha256(expected).hexdigest())


def test_extract_dist_digest_mismatch_preserves_existing_dist(tmp_path, monkeypatch, capsys):
    tgz, destination = tmp_path / "dist.tgz", tmp_path / "app"
    installed = destination / "frontend" / "dist"
    installed.mkdir(parents=True)
    (installed / "index.html").write_bytes(b"existing frontend")
    archive(tgz, {"dist/index.html": b"new frontend"})
    monkeypatch.setattr(sys, "argv", ["deploy_support.py", "extract", str(tgz), "--kind", "dist",
                                     "--destination", str(destination), "--sha256", "0" * 64])
    assert support.main() == 1
    assert capsys.readouterr() == ("", "Frontend archive SHA-256 mismatch.\n")
    assert (installed / "index.html").read_bytes() == b"existing frontend"
    assert list(installed.parent.iterdir()) == [installed]


def test_extract_dist_uses_verified_copy_after_input_is_modified(tmp_path, monkeypatch):
    tgz, replacement = tmp_path / "dist.tgz", tmp_path / "replacement.tgz"
    archive(tgz, {"dist/index.html": b"verified frontend"})
    archive(replacement, {"dist/index.html": b"different frontend"})
    digest = hashlib.sha256(tgz.read_bytes()).hexdigest()
    updated_bytes = replacement.read_bytes()
    tar_open = tarfile.open

    def modify_original_then_open(*args, **kwargs):
        tgz.write_bytes(updated_bytes)
        return tar_open(*args, **kwargs)

    monkeypatch.setattr(tarfile, "open", modify_original_then_open)
    destination = tmp_path / "app"
    support.extract_archive(tgz, kind="dist", destination=destination, expected_sha256=digest)
    assert tgz.read_bytes() == updated_bytes
    assert (destination / "frontend/dist/index.html").read_bytes() == b"verified frontend"


def test_extract_rejects_digest_for_data(tmp_path):
    tgz, destination = tmp_path / "data.tgz", tmp_path / "app"
    archive(tgz, {"data/reno.db": b"fake database"})
    digest = hashlib.sha256(tgz.read_bytes()).hexdigest()
    with pytest.raises(support.ArchiveDigestError, match="only supported for frontend"):
        support.extract_archive(tgz, kind="data", destination=destination, data_dir=destination / "data",
                                expected_sha256=digest)
    assert not destination.exists()


def test_dist_replacement_and_data_whitelist_are_real_file_operations(tmp_path):
    tgz, destination = tmp_path / "dist.tgz", tmp_path / "app"
    (destination / "frontend/dist").mkdir(parents=True)
    (destination / "frontend/dist/index.html").write_text("old")
    archive(tgz, {"frontend/dist/index.html": b"new", "frontend/dist/assets/app.js": b"code"})
    support.extract_archive(tgz, kind="dist", destination=destination)
    assert (destination / "frontend/dist/index.html").read_bytes() == b"new"
    data = tmp_path / "state/data"
    archive(tgz, {"data/reno.db": b"fake-db", "data/dy_cookies.txt": b"never-copy",
                  "data/node-id": b"never-copy", "media/video.mp4": b"media"})
    support.extract_archive(tgz, kind="data", destination=destination, data_dir=data)
    assert (data / "reno.db").read_bytes() == b"fake-db"
    assert not (data / "dy_cookies.txt").exists() and not (data / "node-id").exists()
    with pytest.raises(ValueError):
        support.extract_archive(tgz, kind="data", destination=destination, data_dir=data)


def test_an_unrelated_nginx_domain_cannot_be_shadowed():
    with pytest.raises(ValueError):
        support.check_sites("# configuration file /etc/nginx/sites-enabled/other:\nserver_name reno.example.com;", "reno.example.com", ["/etc/nginx/sites-enabled/reno"])


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() != 0, reason="Requires isolated Linux root-owned fixture")
def test_atomic_upgrade_retains_existing_service_owner(tmp_path, monkeypatch):
    path = tmp_path / "config.local.json"
    path.write_text('{"auth_token":"keep"}')
    os.chown(path, 65534, 65534)
    for key in ("RENO_DEPLOY_AUTH_TOKEN_FILE", "RENO_DEPLOY_API_KEY_FILE"):
        monkeypatch.delenv(key, raising=False)
    support.merge_config(path, "cloud")
    info = path.stat()
    assert info.st_uid == 65534 and info.st_gid == 65534
    assert stat.S_IMODE(info.st_mode) == 0o600

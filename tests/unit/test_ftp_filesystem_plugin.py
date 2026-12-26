# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The bundled FTP plugin lists real directories over the local loopback.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import datetime
import ftplib
import importlib.util
import io
import ipaddress
import json
import os
import ssl
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509 import ocsp
from cryptography.x509.oid import (
    AuthorityInformationAccessOID,
    NameOID,
)
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler, TLS_FTPHandler
from pyftpdlib.servers import FTPServer

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteFileSystemError,
)
from app.remote import known_certificates
from tests.plugin_helpers import get_latest_plugin_path


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def plugin_dir():
    return get_latest_plugin_path("org.quickfile", "ftp_filesystem")


@pytest.fixture(scope="module")
def provider_module(plugin_dir):
    return _load_module(
        "quickfile_ftp_provider", os.path.join(plugin_dir, "ftp_provider.py")
    )


@pytest.fixture(scope="module")
def plugin_module(plugin_dir):
    sys.path.insert(0, plugin_dir)
    try:
        return _load_module("quickfile_ftp_plugin", os.path.join(plugin_dir, "plugin.py"))
    finally:
        sys.path.remove(plugin_dir)
        sys.modules.pop("ftp_provider", None)


@pytest.fixture
def ftp_server(tmp_path):
    (tmp_path / "hello.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "subdir").mkdir()
    (tmp_path / "subdir" / "nested.txt").write_text("nested", encoding="utf-8")
    (tmp_path / "zażółć.txt").write_text("utf-8", encoding="utf-8")

    authorizer = DummyAuthorizer()
    authorizer.add_user("user", "pass", str(tmp_path), perm="elradfmwMT")
    handler = FTPHandler
    handler.authorizer = authorizer
    handler.banner = "QuickFile test server"

    server = FTPServer(("127.0.0.1", 0), handler)

    def serve():
        try:
            server.serve_forever(timeout=0.05)
        except OSError:
            # The fixture may close the server before this thread reaches its
            # start-up log line; that is a teardown race, not a test failure.
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield {
            "host": "127.0.0.1",
            "port": server.socket.getsockname()[1],
            "root": str(tmp_path),
        }
    finally:
        server.close_all()
        thread.join(timeout=5)


def _profile(server, **overrides):
    profile = {
        "name": "Test",
        "protocol": "ftp",
        "host": server["host"],
        "port": server["port"],
        "username": "user",
        "start_path": "/",
    }
    profile.update(overrides)
    return profile


def _build_certificate(
    directory,
    name,
    *,
    common_name,
    san_ip=None,
    san_dns=None,
    issuer_certificate=None,
    issuer_key=None,
    ca=False,
    crl_urls=(),
    ocsp_urls=(),
    ca_issuers_urls=(),
):
    directory.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "QuickFile Test"),
        ]
    )
    issuer = (
        issuer_certificate.subject if issuer_certificate else subject
    )
    signing_key = issuer_key or key
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
    )
    names = []
    if san_ip:
        names.append(x509.IPAddress(ipaddress.ip_address(san_ip)))
    if san_dns:
        names.append(x509.DNSName(san_dns))
    if names:
        builder = builder.add_extension(
            x509.SubjectAlternativeName(names), critical=False
        )
    if ca:
        builder = builder.add_extension(
            x509.BasicConstraints(ca=True, path_length=None), critical=True
        )
    if crl_urls:
        builder = builder.add_extension(
            x509.CRLDistributionPoints(
                [
                    x509.DistributionPoint(
                        full_name=[
                            x509.UniformResourceIdentifier(url)
                        ],
                        relative_name=None,
                        reasons=None,
                        crl_issuer=None,
                    )
                    for url in crl_urls
                ]
            ),
            critical=False,
        )
    descriptions = [
        x509.AccessDescription(
            AuthorityInformationAccessOID.OCSP,
            x509.UniformResourceIdentifier(url),
        )
        for url in ocsp_urls
    ] + [
        x509.AccessDescription(
            AuthorityInformationAccessOID.CA_ISSUERS,
            x509.UniformResourceIdentifier(url),
        )
        for url in ca_issuers_urls
    ]
    if descriptions:
        builder = builder.add_extension(
            x509.AuthorityInformationAccess(descriptions),
            critical=False,
        )
    certificate = builder.sign(signing_key, hashes.SHA256())
    cert_path = directory / f"{name}.crt"
    key_path = directory / f"{name}.key"
    cert_path.write_bytes(
        certificate.public_bytes(serialization.Encoding.PEM)
    )
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return {
        "certificate": certificate,
        "key": key,
        "cert_path": str(cert_path),
        "key_path": str(key_path),
        "fingerprint": known_certificates.certificate_fingerprint(
            certificate.public_bytes(serialization.Encoding.DER)
        ),
    }


def _build_crl(
    issuer,
    revoked_serial=None,
    *,
    next_update=None,
    signing_key=None,
):
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(issuer["certificate"].subject)
        .last_update(now - datetime.timedelta(minutes=1))
        .next_update(
            next_update or now + datetime.timedelta(days=1)
        )
    )
    if revoked_serial is not None:
        builder = builder.add_revoked_certificate(
            x509.RevokedCertificateBuilder()
            .serial_number(revoked_serial)
            .revocation_date(now - datetime.timedelta(minutes=2))
            .build()
        )
    return builder.sign(
        signing_key or issuer["key"], hashes.SHA256()
    ).public_bytes(serialization.Encoding.DER)


def _build_ocsp_response(leaf, issuer, status):
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (
        ocsp.OCSPResponseBuilder()
        .add_response(
            leaf["certificate"],
            issuer["certificate"],
            hashes.SHA1(),
            status,
            now - datetime.timedelta(minutes=1),
            now + datetime.timedelta(hours=1),
            now - datetime.timedelta(minutes=2)
            if status == ocsp.OCSPCertStatus.REVOKED
            else None,
            x509.ReasonFlags.key_compromise
            if status == ocsp.OCSPCertStatus.REVOKED
            else None,
        )
        .responder_id(
            ocsp.OCSPResponderEncoding.HASH, issuer["certificate"]
        )
    )
    return builder.sign(
        issuer["key"], hashes.SHA256()
    ).public_bytes(serialization.Encoding.DER)


@pytest.fixture
def revocation_server():
    responses = {}
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._respond(None)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self._respond(self.rfile.read(length))

        def _respond(self, body):
            requests.append((self.command, self.path, body))
            entry = responses.get(self.path)
            if entry is None:
                self.send_response(404)
                self.end_headers()
                return
            content_type, payload = entry
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True

    def serve():
        try:
            server.serve_forever(poll_interval=0.05)
        except OSError:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield {
            "base": f"http://127.0.0.1:{server.socket.getsockname()[1]}",
            "responses": responses,
            "requests": requests,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def ftps_server_factory(tmp_path):
    servers = []

    def start(certificate):
        root = tmp_path / "ftps-root"
        root.mkdir(exist_ok=True)
        (root / "hello.txt").write_text("hello", encoding="utf-8")
        commands = []

        authorizer = DummyAuthorizer()
        authorizer.add_user(
            "user", "pass", str(root), perm="elradfmwMT"
        )

        class Handler(TLS_FTPHandler):
            def ftp_USER(self, line):
                commands.append("USER")
                return super().ftp_USER(line)

            def ftp_PASS(self, line):
                commands.append("PASS")
                return super().ftp_PASS(line)

        Handler.authorizer = authorizer
        Handler.banner = "QuickFile test FTPS server"
        Handler.certfile = certificate["cert_path"]
        Handler.keyfile = certificate["key_path"]
        Handler.ssl_context = None
        Handler.tls_control_required = True
        Handler.tls_data_required = True

        server = FTPServer(("127.0.0.1", 0), Handler)

        def serve():
            try:
                server.serve_forever(timeout=0.05)
            except OSError:
                pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        servers.append((server, thread))
        return {
            "host": "127.0.0.1",
            "port": server.socket.getsockname()[1],
            "root": str(root),
            "commands": commands,
        }

    try:
        yield start
    finally:
        for server, thread in servers:
            server.close_all()
            thread.join(timeout=5)


def test_plugin_metadata_declares_the_schemes_it_handles(plugin_dir):
    with open(os.path.join(plugin_dir, "metadata.json"), encoding="utf-8") as handle:
        metadata = json.load(handle)

    assert metadata["version"] == "1.16.0"
    assert metadata["type"] == "remote_filesystem"
    assert metadata["schemes"] == ["ftp", "ftps", "sftp"]
    assert metadata["sandboxed"] is False


def test_plugin_creates_a_provider_for_ftp(plugin_module, ftp_server):
    plugin = plugin_module.FtpFileSystemPlugin()

    assert plugin.get_schemes() == ["ftp", "ftps", "sftp"]
    filesystem = plugin.create_filesystem(_profile(ftp_server), "pass")
    try:
        names = {entry.name for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert {"hello.txt", "subdir", "zażółć.txt"} <= names


def test_ftps_uses_the_tls_client(provider_module):
    filesystem = provider_module.FtpFileSystem(
        {
            "protocol": "ftps",
            "host": "example.com",
            "port": 21,
            "username": "",
        }
    )
    client = filesystem._create_client()
    assert isinstance(client, ftplib.FTP_TLS)
    assert client.context.check_hostname is True
    assert client.context.verify_mode == ssl.CERT_REQUIRED


def test_ftps_untrusted_certificate_prompt_saves_pin_after_login(
    provider_module,
    ftps_server_factory,
    isolated_home,
    tmp_path,
):
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
    )
    server = ftps_server_factory(certificate)
    prompts = []
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    filesystem.set_certificate_prompt(
        lambda info: prompts.append(info) or True
    )
    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"
    try:
        entries = {
            entry.name: entry for entry in filesystem.listdir("/")
        }
        written = filesystem.download_file("/hello.txt", str(target))
        pinned = filesystem._client._expected_fingerprint
    finally:
        filesystem.close()

    assert entries["hello.txt"].size == 5
    assert written == 5
    assert target.read_text(encoding="utf-8") == "hello"
    assert pinned == certificate["fingerprint"]
    assert len(prompts) == 1
    info = prompts[0]
    trust_name = known_certificates.certificate_host_name(
        "127.0.0.1", server["port"]
    )
    assert info["host"] == trust_name
    assert info["hostname"] == "127.0.0.1"
    assert info["port"] == server["port"]
    assert info["issuer"] == (
        certificate["certificate"].issuer.rfc4514_string()
    )
    assert info["subject"] == (
        certificate["certificate"].subject.rfc4514_string()
    )
    assert info["fingerprint"] == certificate["fingerprint"]

    path = known_certificates.quickfile_known_certificates_path()
    assert os.path.isfile(path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert known_certificates.trusted_certificate(trust_name) == (
        certificate["fingerprint"]
    )


def test_ftps_cancelled_certificate_prompt_rejects_before_login(
    provider_module,
    ftps_server_factory,
    isolated_home,
    tmp_path,
):
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
    )
    server = ftps_server_factory(certificate)
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    filesystem.set_certificate_prompt(lambda info: False)

    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert server["commands"] == []
    assert not os.path.exists(
        known_certificates.quickfile_known_certificates_path()
    )


def test_ftps_untrusted_certificate_without_prompt_is_rejected(
    provider_module,
    ftps_server_factory,
    isolated_home,
    tmp_path,
):
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
    )
    server = ftps_server_factory(certificate)
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )

    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert server["commands"] == []
    assert not os.path.exists(
        known_certificates.quickfile_known_certificates_path()
    )


def test_ftps_trusted_certificate_is_not_saved_when_login_fails(
    provider_module,
    ftps_server_factory,
    isolated_home,
    tmp_path,
):
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
    )
    server = ftps_server_factory(certificate)
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "wrong"
    )
    filesystem.set_certificate_prompt(lambda info: True)

    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert server["commands"] == ["USER", "PASS"]
    assert known_certificates.list_trusted_certificates() == []
    assert not os.path.exists(
        known_certificates.quickfile_known_certificates_path()
    )


def test_ftps_uses_stored_certificate_without_prompt(
    provider_module,
    ftps_server_factory,
    isolated_home,
    tmp_path,
):
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
    )
    server = ftps_server_factory(certificate)
    trust_name = known_certificates.certificate_host_name(
        "127.0.0.1", server["port"]
    )
    known_certificates.save_trusted_certificate(
        trust_name, certificate["fingerprint"]
    )
    prompts = []
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    filesystem.set_certificate_prompt(
        lambda info: prompts.append(info) or False
    )
    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"
    try:
        entries = {
            entry.name: entry for entry in filesystem.listdir("/")
        }
        written = filesystem.download_file("/hello.txt", str(target))
        pinned = filesystem._client._expected_fingerprint
    finally:
        filesystem.close()

    assert entries["hello.txt"].size == 5
    assert written == 5
    assert target.read_text(encoding="utf-8") == "hello"
    assert prompts == []
    assert pinned == certificate["fingerprint"]


def test_ftps_changed_certificate_is_rejected_without_prompt_or_overwrite(
    provider_module,
    ftps_server_factory,
    isolated_home,
    tmp_path,
):
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
    )
    server = ftps_server_factory(certificate)
    trust_name = known_certificates.certificate_host_name(
        "127.0.0.1", server["port"]
    )
    old_fingerprint = known_certificates.certificate_fingerprint(
        b"previously trusted certificate"
    )
    path = known_certificates.quickfile_known_certificates_path()
    known_certificates.save_trusted_certificate(
        trust_name, old_fingerprint, path
    )
    with open(path, encoding="utf-8") as handle:
        original = handle.read()
    prompts = []
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    filesystem.set_certificate_prompt(
        lambda info: prompts.append(info) or True
    )

    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()

    assert prompts == []
    assert server["commands"] == []
    with open(path, encoding="utf-8") as handle:
        assert handle.read() == original
    assert known_certificates.trusted_certificate(trust_name) == (
        old_fingerprint
    )


def test_ftps_trusts_ca_signed_certificate_without_prompt(
    provider_module,
    ftps_server_factory,
    isolated_home,
    tmp_path,
    monkeypatch,
):
    ca = _build_certificate(
        tmp_path / "certs", "ca", common_name="QuickFile Test CA", ca=True
    )
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
        san_dns="localhost",
        issuer_certificate=ca["certificate"],
        issuer_key=ca["key"],
    )
    original_context = ssl.create_default_context
    monkeypatch.setattr(
        ssl,
        "create_default_context",
        lambda: original_context(cafile=ca["cert_path"]),
    )
    server = ftps_server_factory(certificate)
    prompts = []
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    filesystem.set_certificate_prompt(
        lambda info: prompts.append(info) or False
    )
    try:
        entries = {
            entry.name: entry for entry in filesystem.listdir("/")
        }
    finally:
        filesystem.close()

    assert entries["hello.txt"].size == 5
    assert prompts == []
    assert not os.path.exists(
        known_certificates.quickfile_known_certificates_path()
    )


def test_ftps_certificate_for_another_hostname_requires_prompt(
    provider_module,
    ftps_server_factory,
    isolated_home,
    tmp_path,
    monkeypatch,
):
    ca = _build_certificate(
        tmp_path / "certs", "ca", common_name="QuickFile Test CA", ca=True
    )
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="other.example",
        san_dns="other.example",
        issuer_certificate=ca["certificate"],
        issuer_key=ca["key"],
    )
    original_context = ssl.create_default_context
    monkeypatch.setattr(
        ssl,
        "create_default_context",
        lambda: original_context(cafile=ca["cert_path"]),
    )
    server = ftps_server_factory(certificate)
    prompts = []
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    filesystem.set_certificate_prompt(
        lambda info: prompts.append(info) or True
    )
    try:
        entries = {
            entry.name: entry for entry in filesystem.listdir("/")
        }
    finally:
        filesystem.close()

    assert entries["hello.txt"].size == 5
    assert len(prompts) == 1
    assert prompts[0]["fingerprint"] == certificate["fingerprint"]
    assert prompts[0]["host"] == known_certificates.certificate_host_name(
        "127.0.0.1", server["port"]
    )


def test_ftps_revoked_certificate_by_crl_is_rejected_before_login(
    provider_module,
    ftps_server_factory,
    revocation_server,
    isolated_home,
    tmp_path,
    monkeypatch,
):
    ca = _build_certificate(
        tmp_path / "certs",
        "ca",
        common_name="QuickFile Test CA",
        ca=True,
    )
    base = revocation_server["base"]
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
        issuer_certificate=ca["certificate"],
        issuer_key=ca["key"],
        crl_urls=[f"{base}/root.crl"],
        ca_issuers_urls=[f"{base}/ca.der"],
    )
    revocation_server["responses"]["/ca.der"] = (
        "application/pkix-cert",
        ca["certificate"].public_bytes(serialization.Encoding.DER),
    )
    revocation_server["responses"]["/root.crl"] = (
        "application/pkix-crl",
        _build_crl(
            ca,
            revoked_serial=certificate["certificate"].serial_number,
        ),
    )
    original_context = ssl.create_default_context
    monkeypatch.setattr(
        ssl,
        "create_default_context",
        lambda: original_context(cafile=ca["cert_path"]),
    )
    server = ftps_server_factory(certificate)
    prompts = []
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    filesystem.set_certificate_prompt(
        lambda info: prompts.append(info) or True
    )

    with pytest.raises(RemoteAuthenticationError, match="revoked"):
        filesystem.listdir("/")
    filesystem.close()

    assert prompts == []
    assert server["commands"] == []
    assert not os.path.exists(
        known_certificates.quickfile_known_certificates_path()
    )


def test_ftps_revoked_certificate_by_ocsp_is_rejected_before_login(
    provider_module,
    ftps_server_factory,
    revocation_server,
    isolated_home,
    tmp_path,
    monkeypatch,
):
    ca = _build_certificate(
        tmp_path / "certs",
        "ca",
        common_name="QuickFile Test CA",
        ca=True,
    )
    base = revocation_server["base"]
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
        issuer_certificate=ca["certificate"],
        issuer_key=ca["key"],
        ocsp_urls=[f"{base}/ocsp"],
        ca_issuers_urls=[f"{base}/ca.der"],
    )
    revocation_server["responses"]["/ca.der"] = (
        "application/pkix-cert",
        ca["certificate"].public_bytes(serialization.Encoding.DER),
    )
    revocation_server["responses"]["/ocsp"] = (
        "application/ocsp-response",
        _build_ocsp_response(
            certificate, ca, ocsp.OCSPCertStatus.REVOKED
        ),
    )
    original_context = ssl.create_default_context
    monkeypatch.setattr(
        ssl,
        "create_default_context",
        lambda: original_context(cafile=ca["cert_path"]),
    )
    server = ftps_server_factory(certificate)
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )

    with pytest.raises(RemoteAuthenticationError, match="revoked"):
        filesystem.listdir("/")
    filesystem.close()

    assert server["commands"] == []
    ocsp_requests = [
        request
        for request in revocation_server["requests"]
        if request[1] == "/ocsp"
    ]
    assert len(ocsp_requests) == 1
    assert ocsp_requests[0][0] == "POST"
    assert ocsp_requests[0][2]


def test_ftps_certificate_with_clean_crl_is_accepted(
    provider_module,
    ftps_server_factory,
    revocation_server,
    isolated_home,
    tmp_path,
    monkeypatch,
):
    ca = _build_certificate(
        tmp_path / "certs",
        "ca",
        common_name="QuickFile Test CA",
        ca=True,
    )
    base = revocation_server["base"]
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
        issuer_certificate=ca["certificate"],
        issuer_key=ca["key"],
        crl_urls=[f"{base}/root.crl"],
        ca_issuers_urls=[f"{base}/ca.der"],
    )
    revocation_server["responses"]["/ca.der"] = (
        "application/pkix-cert",
        ca["certificate"].public_bytes(serialization.Encoding.DER),
    )
    revocation_server["responses"]["/root.crl"] = (
        "application/pkix-crl",
        _build_crl(ca),
    )
    original_context = ssl.create_default_context
    monkeypatch.setattr(
        ssl,
        "create_default_context",
        lambda: original_context(cafile=ca["cert_path"]),
    )
    server = ftps_server_factory(certificate)
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    try:
        entries = {
            entry.name: entry for entry in filesystem.listdir("/")
        }
    finally:
        filesystem.close()

    assert entries["hello.txt"].size == 5
    assert not os.path.exists(
        known_certificates.quickfile_known_certificates_path()
    )


def test_ftps_unreachable_revocation_data_does_not_block_connection(
    provider_module,
    ftps_server_factory,
    revocation_server,
    isolated_home,
    tmp_path,
    monkeypatch,
    caplog,
):
    ca = _build_certificate(
        tmp_path / "certs",
        "ca",
        common_name="QuickFile Test CA",
        ca=True,
    )
    base = revocation_server["base"]
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
        issuer_certificate=ca["certificate"],
        issuer_key=ca["key"],
        crl_urls=[f"{base}/missing.crl"],
        ca_issuers_urls=[f"{base}/ca.der"],
    )
    revocation_server["responses"]["/ca.der"] = (
        "application/pkix-cert",
        ca["certificate"].public_bytes(serialization.Encoding.DER),
    )
    original_context = ssl.create_default_context
    monkeypatch.setattr(
        ssl,
        "create_default_context",
        lambda: original_context(cafile=ca["cert_path"]),
    )
    server = ftps_server_factory(certificate)
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    with caplog.at_level("WARNING"):
        try:
            entries = {
                entry.name: entry for entry in filesystem.listdir("/")
            }
        finally:
            filesystem.close()

    assert entries["hello.txt"].size == 5
    assert "Could not check FTPS certificate revocation" in caplog.text


def test_ftps_pinned_certificate_revoked_by_crl_is_rejected_before_login(
    provider_module,
    ftps_server_factory,
    revocation_server,
    isolated_home,
    tmp_path,
):
    base = revocation_server["base"]
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
        crl_urls=[f"{base}/root.crl"],
    )
    revocation_server["responses"]["/root.crl"] = (
        "application/pkix-crl",
        _build_crl(
            certificate,
            revoked_serial=certificate["certificate"].serial_number,
        ),
    )
    server = ftps_server_factory(certificate)
    trust_name = known_certificates.certificate_host_name(
        "127.0.0.1", server["port"]
    )
    known_certificates.save_trusted_certificate(
        trust_name, certificate["fingerprint"]
    )
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )

    with pytest.raises(RemoteAuthenticationError, match="revoked"):
        filesystem.listdir("/")
    filesystem.close()

    assert server["commands"] == []


def test_ftps_prompt_trusted_revoked_certificate_is_not_saved(
    provider_module,
    ftps_server_factory,
    revocation_server,
    isolated_home,
    tmp_path,
):
    base = revocation_server["base"]
    certificate = _build_certificate(
        tmp_path / "certs",
        "server",
        common_name="127.0.0.1",
        san_ip="127.0.0.1",
        crl_urls=[f"{base}/root.crl"],
    )
    revocation_server["responses"]["/root.crl"] = (
        "application/pkix-crl",
        _build_crl(
            certificate,
            revoked_serial=certificate["certificate"].serial_number,
        ),
    )
    server = ftps_server_factory(certificate)
    prompts = []
    filesystem = provider_module.FtpFileSystem(
        _profile(server, protocol="ftps"), "pass"
    )
    filesystem.set_certificate_prompt(
        lambda info: prompts.append(info) or True
    )

    with pytest.raises(RemoteAuthenticationError, match="revoked"):
        filesystem.listdir("/")
    filesystem.close()

    assert len(prompts) == 1
    assert server["commands"] == []
    assert not os.path.exists(
        known_certificates.quickfile_known_certificates_path()
    )


def test_ftps_data_connection_rejects_a_changed_certificate(
    provider_module, monkeypatch
):
    client = provider_module._PinnedFTP_TLS(
        context=ssl.create_default_context(),
        expected_fingerprint="SHA256:expected",
    )

    class FakeConnection:
        def __init__(self):
            self.closed = False

        def getpeercert(self, binary_form=False):
            return b"changed certificate"

        def close(self):
            self.closed = True

    fake = FakeConnection()
    monkeypatch.setattr(
        ftplib.FTP_TLS,
        "ntransfercmd",
        lambda self, cmd, rest=None: (fake, 0),
    )

    with pytest.raises(RemoteAuthenticationError):
        client.ntransfercmd("RETR /hello.txt")

    assert fake.closed is True


def test_listing_returns_sizes_and_directory_flags(provider_module, ftp_server):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
        nested = filesystem.listdir("/subdir")
    finally:
        filesystem.close()

    assert entries["subdir"].is_dir is True
    assert entries["hello.txt"].is_dir is False
    assert entries["hello.txt"].size == 5
    assert entries["hello.txt"].path == "/hello.txt"
    assert [entry.name for entry in nested] == ["nested.txt"]
    local = os.stat(os.path.join(ftp_server["root"], "hello.txt"))
    assert entries["hello.txt"].owner == str(local.st_uid)
    assert entries["hello.txt"].group == str(local.st_gid)
    assert entries["hello.txt"].mode == stat.S_IMODE(local.st_mode)
    assert len(entries["hello.txt"].permissions) == 9


def test_mlsd_prefers_unix_metadata_and_falls_back_to_perm(
    provider_module, ftp_server
):
    class FakeClient:
        def mlsd(self, path, facts=None):
            assert "unix.mode" in facts
            assert "unix.uid" in facts
            assert "unix.gid" in facts
            yield (
                "script.sh",
                {
                    "type": "file",
                    "size": "12",
                    "modify": "20260102030405",
                    "perm": "adfr",
                    "unix.mode": "0o750",
                    "unix.owner": "alice",
                    "unix.group": "staff",
                    "unix.uid": "1000",
                    "unix.gid": "1001",
                },
            )
            yield (
                "plain.txt",
                {
                    "type": "file",
                    "size": "5",
                    "modify": "20260102030405",
                    "perm": "adfr",
                },
            )

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    script = entries["script.sh"]
    assert script.mode == 0o750
    assert script.permissions == "rwxr-x---"
    assert script.owner == "alice"
    assert script.group == "staff"

    plain = entries["plain.txt"]
    assert plain.mode == 0
    assert plain.permissions == "adfr"
    assert plain.owner == ""
    assert plain.group == ""


def test_wrong_password_is_an_authentication_error(provider_module, ftp_server):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "wrong")
    with pytest.raises(RemoteAuthenticationError):
        filesystem.listdir("/")
    filesystem.close()


def test_list_fallback_parses_unix_output(provider_module, ftp_server):
    class FakeClient:
        def mlsd(self, path, facts=None):
            import ftplib

            raise ftplib.error_perm("500 MLSD not understood")

        def retrlines(self, command, callback):
            callback("total 2")
            callback("-rw-r--r-- 1 user group 5 Jan 02 12:30 hello.txt")
            callback("drwxr-xr-x 2 user group 0 Jan 02 2025 subdir")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert entries["hello.txt"].size == 5
    assert entries["hello.txt"].is_dir is False
    assert entries["subdir"].is_dir is True
    assert entries["hello.txt"].owner == "user"
    assert entries["hello.txt"].group == "group"
    assert entries["hello.txt"].mode == 0o644
    assert entries["subdir"].mode == 0o755
    assert entries["subdir"].modified == "2025-01-02 00:00:00"


def test_list_and_mlsd_expose_symlink_metadata(provider_module, ftp_server):
    entry = provider_module.parse_list_line(
        "lrwxrwxrwx 1 user group 11 Jan 02 12:30 link.txt -> target.txt"
    )

    assert entry.name == "link.txt"
    assert entry.is_dir is False
    assert entry.is_symlink is True
    assert entry.link_target == "target.txt"

    class FakeClient:
        def mlsd(self, path, facts=None):
            yield (
                "dir_link",
                {
                    "type": "OS.unix=slink:subdir",
                    "size": "0",
                    "modify": "20260102030405",
                    "perm": "el",
                },
            )

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        entries = filesystem.listdir("/")
    finally:
        filesystem.close()

    assert len(entries) == 1
    assert entries[0].name == "dir_link"
    assert entries[0].is_symlink is True
    assert entries[0].is_dir is False
    assert entries[0].link_target == "subdir"


def test_broken_connection_is_dropped_for_the_next_refresh(provider_module):
    class BrokenClient:
        def __init__(self):
            self.closed = False

        def mlsd(self, path, facts=None):
            raise OSError("connection reset")

        def close(self):
            self.closed = True

    filesystem = provider_module.FtpFileSystem(
        {"protocol": "ftp", "host": "example.com", "port": 21, "username": ""}
    )
    client = BrokenClient()
    filesystem._client = client

    with pytest.raises(RemoteFileSystemError):
        filesystem.listdir("/")

    assert filesystem._client is None
    assert client.closed is True


def test_download_writes_the_file_and_reports_each_chunk(
    provider_module, ftp_server, tmp_path
):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"
    chunks = []
    try:
        written = filesystem.download_file(
            "/hello.txt", str(target), progress=chunks.append
        )
    finally:
        filesystem.close()

    assert target.read_text(encoding="utf-8") == "hello"
    assert written == 5
    assert sum(chunks) == 5


def test_upload_writes_the_file_on_the_server(provider_module, ftp_server, tmp_path):
    source_dir = tmp_path / "uploads"
    source_dir.mkdir()
    source = source_dir / "report.txt"
    source.write_text("uploaded", encoding="utf-8")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    chunks = []
    try:
        written = filesystem.upload_file(
            str(source), "/report.txt", progress=chunks.append
        )
    finally:
        filesystem.close()

    assert written == 8
    assert sum(chunks) == 8
    assert (tmp_path / "report.txt").read_text(encoding="utf-8") == "uploaded"


def test_mkdir_rename_and_remove_change_the_server(provider_module, ftp_server, tmp_path):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        filesystem.mkdir("/created")
        assert (tmp_path / "created").is_dir()

        filesystem.rename("/created", "/renamed")
        assert not (tmp_path / "created").exists()
        assert (tmp_path / "renamed").is_dir()

        filesystem.rename("/hello.txt", "/renamed/hello.txt")
        assert (tmp_path / "renamed" / "hello.txt").read_text(encoding="utf-8") == "hello"

        filesystem.remove("/renamed/hello.txt")
        filesystem.remove("/renamed", is_dir=True)
    finally:
        filesystem.close()

    assert not (tmp_path / "renamed").exists()


def test_create_file_creates_an_empty_file(provider_module, ftp_server):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        filesystem.create_file("/empty.txt")
    finally:
        filesystem.close()

    target = os.path.join(ftp_server["root"], "empty.txt")
    assert os.path.isfile(target)
    assert os.path.getsize(target) == 0


def test_create_file_rejects_invalid_paths_before_connecting(
    provider_module, ftp_server
):
    class FakeClient:
        def storbinary(self, command, reader, rest=None):
            pytest.fail(f"unexpected command: {command}")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        with pytest.raises(RemoteFileSystemError, match="without a path"):
            filesystem.create_file("")
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.create_file("/a\nDELE /hello.txt")
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.create_file("/a\r\nDELE /hello.txt")
    finally:
        filesystem.close()


def test_cancelling_a_download_drops_the_connection(
    provider_module, ftp_server, tmp_path
):
    from app.plugin_system.api import RemoteTransferCancelled

    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"

    def checkpoint():
        raise RemoteTransferCancelled("cancelled")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        with pytest.raises(RemoteTransferCancelled):
            filesystem.download_file("/hello.txt", str(target), checkpoint=checkpoint)

        # The interrupted command may leave a reply on the shared channel.
        assert filesystem._client is None
    finally:
        filesystem.close()


def test_a_listing_waits_for_a_running_transfer(provider_module):
    """Browsing and transferring share one control channel, so they serialise."""
    filesystem = provider_module.FtpFileSystem(
        {"protocol": "ftp", "host": "example.com", "port": 21, "username": ""}
    )
    started = threading.Event()
    release = threading.Event()

    class FakeClient:
        def delete(self, path):
            started.set()
            assert release.wait(2)

    filesystem._client = FakeClient()
    transfer = threading.Thread(target=filesystem.remove, args=("/anything.txt",))
    transfer.start()
    try:
        assert started.wait(2)

        acquired = []

        def probe():
            got = filesystem._lock.acquire(timeout=0.1)
            acquired.append(got)
            if got:
                filesystem._lock.release()

        waiter = threading.Thread(target=probe)
        waiter.start()
        waiter.join(timeout=2)

        assert acquired == [False]
    finally:
        release.set()
        transfer.join(timeout=2)

    assert transfer.is_alive() is False



def test_list_fallback_drops_names_that_could_leave_the_directory(provider_module):
    import ftplib

    class FakeClient:
        def mlsd(self, path, facts=None):
            raise ftplib.error_perm("500 MLSD not understood")

        def retrlines(self, command, callback):
            callback("total 2")
            callback("-rw-r--r-- 1 user group 5 Jan 02 12:30 ../escape.txt")
            callback("-rw-r--r-- 1 user group 5 Jan 02 12:30 safe.txt")

    filesystem = provider_module.FtpFileSystem(
        {"protocol": "ftp", "host": "example.com", "port": 21, "username": ""}
    )
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        names = [entry.name for entry in filesystem.listdir("/pub")]
    finally:
        filesystem.close()

    assert names == ["safe.txt"]


def test_cancelling_an_upload_drops_the_connection(
    provider_module, ftp_server, tmp_path
):
    from app.plugin_system.api import RemoteTransferCancelled

    source_dir = tmp_path / "uploads"
    source_dir.mkdir()
    source = source_dir / "large.txt"
    source.write_bytes(b"x" * 20000)

    def checkpoint():
        raise RemoteTransferCancelled("cancelled")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        with pytest.raises(RemoteTransferCancelled):
            filesystem.upload_file(str(source), "/large.txt", checkpoint=checkpoint)

        assert filesystem._client is None
    finally:
        filesystem.close()


def test_download_with_offset_resumes_an_interrupted_download(
    provider_module, ftp_server, tmp_path
):
    target_dir = tmp_path / "downloads"
    target_dir.mkdir()
    target = target_dir / "hello.txt"
    target.write_text("he", encoding="utf-8")
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    chunks = []
    try:
        written = filesystem.download_file(
            "/hello.txt", str(target), progress=chunks.append, offset=2
        )
    finally:
        filesystem.close()

    assert target.read_text(encoding="utf-8") == "hello"
    assert written == 3
    assert sum(chunks) == 3


def test_download_stream_and_upload_stream_move_bytes(
    provider_module, ftp_server
):
    class Sink:
        def __init__(self):
            self.data = bytearray()

        def write(self, chunk):
            self.data.extend(chunk)
            return len(chunk)

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    sink = Sink()
    downloaded = []
    uploaded = []
    try:
        written = filesystem.download_stream(
            "/hello.txt", sink, progress=downloaded.append
        )
        uploaded_bytes = filesystem.upload_stream(
            io.BytesIO(b"streamed"),
            "/streamed.txt",
            progress=uploaded.append,
        )
    finally:
        filesystem.close()

    assert bytes(sink.data) == b"hello"
    assert written == 5
    assert sum(downloaded) == 5
    assert uploaded_bytes == 8
    assert sum(uploaded) == 8
    with open(
        os.path.join(ftp_server["root"], "streamed.txt"), encoding="utf-8"
    ) as handle:
        assert handle.read() == "streamed"


def test_copy_file_within_one_provider_resumes_from_the_offset(
    provider_module, ftp_server
):
    payload = os.urandom(20000)
    root = ftp_server["root"]
    with open(os.path.join(root, "source.bin"), "wb") as handle:
        handle.write(payload)
    with open(os.path.join(root, "target.bin.qfpart"), "wb") as handle:
        handle.write(payload[:5000])
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    chunks = []
    try:
        written = filesystem.copy_file(
            "/source.bin",
            "/target.bin.qfpart",
            progress=chunks.append,
            offset=5000,
        )
    finally:
        filesystem.close()

    assert written == 15000
    assert sum(chunks) == 15000
    with open(os.path.join(root, "target.bin.qfpart"), "rb") as handle:
        assert handle.read() == payload


def test_create_symlink_sends_site_symlink_with_target_first(
    provider_module, ftp_server
):
    class FakeClient:
        def __init__(self):
            self.commands = []

        def sendcmd(self, command):
            self.commands.append(command)
            return "200 SITE SYMLINK successful"

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    client = FakeClient()
    filesystem._ensure_connected = lambda: client
    try:
        filesystem.create_symlink("/pub/link.txt", "../target.txt")
    finally:
        filesystem.close()

    assert client.commands == ["SITE SYMLINK ../target.txt /pub/link.txt"]


def test_create_symlink_reports_a_server_without_site_symlink_support(
    provider_module, ftp_server
):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        with pytest.raises(
            RemoteFileSystemError, match="does not support symbolic links"
        ):
            filesystem.create_symlink("/link.txt", "hello.txt")
    finally:
        filesystem.close()


def test_create_symlink_rejects_line_breaks_before_connecting(
    provider_module, ftp_server
):
    class FakeClient:
        def sendcmd(self, command):
            pytest.fail(f"unexpected command: {command}")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.create_symlink("/link", "hello.txt\nDELE /hello.txt")
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.create_symlink("/link\r\nDELE /hello.txt", "hello.txt")
    finally:
        filesystem.close()


def test_upload_with_offset_resumes_an_interrupted_upload(
    provider_module, ftp_server, tmp_path
):
    root = ftp_server["root"]
    with open(os.path.join(root, "resume.txt"), "w", encoding="utf-8") as handle:
        handle.write("he")
    source_dir = tmp_path / "uploads"
    source_dir.mkdir()
    source = source_dir / "resume.txt"
    source.write_text("hello", encoding="utf-8")
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    chunks = []
    try:
        written = filesystem.upload_file(
            str(source), "/resume.txt", progress=chunks.append, offset=2
        )
    finally:
        filesystem.close()

    assert written == 3
    assert sum(chunks) == 3
    with open(os.path.join(root, "resume.txt"), encoding="utf-8") as handle:
        assert handle.read() == "hello"


def test_set_modified_time_updates_the_remote_file(
    provider_module, ftp_server
):
    fixed = 1_700_000_000.0
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        filesystem.set_modified_time("/hello.txt", fixed)
    finally:
        filesystem.close()

    modified = os.stat(
        os.path.join(ftp_server["root"], "hello.txt")
    ).st_mtime
    assert abs(modified - fixed) < 1


def test_listing_exposes_the_modification_time_as_an_epoch(
    provider_module, ftp_server
):
    fixed = 1_700_000_000.0
    os.utime(
        os.path.join(ftp_server["root"], "hello.txt"), (fixed, fixed)
    )
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    assert abs(entries["hello.txt"].modified_epoch - fixed) < 1


def test_set_permissions_changes_the_remote_file(provider_module, ftp_server):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        filesystem.set_permissions("/hello.txt", 0o600)
        entries = {entry.name: entry for entry in filesystem.listdir("/")}
    finally:
        filesystem.close()

    local = os.stat(os.path.join(ftp_server["root"], "hello.txt"))
    assert stat.S_IMODE(local.st_mode) == 0o600
    assert entries["hello.txt"].mode == 0o600
    assert entries["hello.txt"].permissions == "rw-------"


def test_set_permissions_rejects_an_invalid_mode_before_connecting(
    provider_module, ftp_server
):
    class FakeClient:
        def sendcmd(self, command):
            pytest.fail(f"unexpected command: {command}")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        for mode in (True, -1, 0o10000, "bad", None):
            with pytest.raises(
                RemoteFileSystemError, match="Invalid permission mode"
            ):
                filesystem.set_permissions("/hello.txt", mode)
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.set_permissions("/hello\nDELE /x", 0o644)
    finally:
        filesystem.close()


def test_set_permissions_reports_a_server_without_site_chmod_support(
    provider_module, ftp_server
):
    class FakeClient:
        def sendcmd(self, command):
            raise ftplib.error_perm("502 SITE CHMOD not implemented")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        with pytest.raises(
            RemoteFileSystemError, match="does not support changing permissions"
        ):
            filesystem.set_permissions("/hello.txt", 0o644)
    finally:
        filesystem.close()


def test_set_ownership_sends_chown_and_chgrp_commands(
    provider_module, ftp_server
):
    class FakeClient:
        def __init__(self):
            self.commands = []

        def sendcmd(self, command):
            self.commands.append(command)
            return "200 OK"

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    client = FakeClient()
    filesystem._ensure_connected = lambda: client
    try:
        filesystem.set_ownership(
            "/pub/hello.txt", owner="alice", group="staff"
        )
    finally:
        filesystem.close()

    assert client.commands == [
        "SITE CHOWN alice /pub/hello.txt",
        "SITE CHGRP staff /pub/hello.txt",
    ]


@pytest.mark.parametrize(
    "owner, group, expected",
    [
        ("1001", "", ["SITE CHOWN 1001 /hello.txt"]),
        ("", "1002", ["SITE CHGRP 1002 /hello.txt"]),
        (" 1001 ", " ", ["SITE CHOWN 1001 /hello.txt"]),
    ],
)
def test_set_ownership_supports_changing_only_one_side(
    provider_module, ftp_server, owner, group, expected
):
    class FakeClient:
        def __init__(self):
            self.commands = []

        def sendcmd(self, command):
            self.commands.append(command)
            return "200 OK"

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    client = FakeClient()
    filesystem._ensure_connected = lambda: client
    try:
        filesystem.set_ownership("/hello.txt", owner=owner, group=group)
    finally:
        filesystem.close()

    assert client.commands == expected


def test_set_ownership_rejects_invalid_input_before_connecting(
    provider_module, ftp_server
):
    class FakeClient:
        def sendcmd(self, command):
            pytest.fail(f"unexpected command: {command}")

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        for owner, group in (
            ("", ""),
            (" ", None),
            ("alice smith", ""),
            ("", "staff\nDELE /x"),
            (True, ""),
            ("", 1000),
        ):
            with pytest.raises(RemoteFileSystemError):
                filesystem.set_ownership(
                    "/hello.txt", owner=owner, group=group
                )
        with pytest.raises(RemoteFileSystemError, match="line break"):
            filesystem.set_ownership(
                "/hello\nDELE /x", owner="alice", group=""
            )
        with pytest.raises(RemoteFileSystemError, match="without a path"):
            filesystem.set_ownership("", owner="alice", group="")
    finally:
        filesystem.close()


@pytest.mark.parametrize(
    "command_prefix, error_code, expected",
    [
        ("SITE CHOWN", "500", "SITE CHOWN"),
        ("SITE CHOWN", "502", "SITE CHOWN"),
        ("SITE CHOWN", "504", "SITE CHOWN"),
        ("SITE CHGRP", "500", "SITE CHGRP"),
        ("SITE CHGRP", "502", "SITE CHGRP"),
        ("SITE CHGRP", "504", "SITE CHGRP"),
    ],
)
def test_set_ownership_reports_servers_without_site_chown_or_chgrp(
    provider_module,
    ftp_server,
    command_prefix,
    error_code,
    expected,
):
    class FakeClient:
        def sendcmd(self, command):
            if command.startswith(command_prefix):
                raise ftplib.error_perm(
                    f"{error_code} {command_prefix} not implemented"
                )
            return "200 OK"

    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    filesystem._ensure_connected = lambda: FakeClient()
    try:
        with pytest.raises(
            RemoteFileSystemError, match=f"does not support changing ownership \\({expected}\\)"
        ):
            filesystem.set_ownership(
                "/hello.txt", owner="alice", group="staff"
            )
    finally:
        filesystem.close()


def test_set_ownership_reports_a_real_server_without_site_chown(
    provider_module, ftp_server
):
    filesystem = provider_module.FtpFileSystem(_profile(ftp_server), "pass")
    try:
        with pytest.raises(
            RemoteFileSystemError,
            match="does not support changing ownership",
        ):
            filesystem.set_ownership("/hello.txt", owner="1000", group="")
    finally:
        filesystem.close()

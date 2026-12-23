# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""FTPS certificate revocation checks using CRLs and OCSP.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import datetime

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509 import ocsp
from cryptography.x509.oid import (
    AuthorityInformationAccessOID,
    NameOID,
)

from app.remote import revocation


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _name(common_name):
    return x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, common_name)]
    )


def _certificate(
    common_name,
    key,
    issuer_name=None,
    issuer_key=None,
    *,
    ca=False,
    crl_urls=(),
    ocsp_urls=(),
    ca_issuers_urls=(),
):
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = _name(common_name)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer_name or subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.BasicConstraints(ca=ca, path_length=None),
            critical=True,
        )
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
    return builder.sign(issuer_key or key, hashes.SHA256())


def _der(certificate):
    return certificate.public_bytes(serialization.Encoding.DER)


def _crl(
    issuer_certificate,
    issuer_key,
    *,
    revoked_serial=None,
    last_update=None,
    next_update=None,
    signing_key=None,
):
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(issuer_certificate.subject)
        .last_update(last_update or now - datetime.timedelta(minutes=1))
        .next_update(next_update or now + datetime.timedelta(days=1))
    )
    if revoked_serial is not None:
        builder = builder.add_revoked_certificate(
            x509.RevokedCertificateBuilder()
            .serial_number(revoked_serial)
            .revocation_date(now - datetime.timedelta(minutes=2))
            .build()
        )
    return builder.sign(signing_key or issuer_key, hashes.SHA256())


def _ocsp_response(certificate, issuer_certificate, issuer_key, status):
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (
        ocsp.OCSPResponseBuilder()
        .add_response(
            certificate,
            issuer_certificate,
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
        .responder_id(ocsp.OCSPResponderEncoding.HASH, issuer_certificate)
    )
    return builder.sign(issuer_key, hashes.SHA256()).public_bytes(
        serialization.Encoding.DER
    )


def _use_responses(monkeypatch, responses, calls=None):
    def fake_fetch(url, *, data=None, timeout=None, max_bytes=None):
        if calls is not None:
            calls.append((url, data))
        value = responses.get(url, OSError("unreachable"))
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(revocation, "_fetch_url", fake_fetch)


def test_certificate_without_endpoints_is_not_checked(monkeypatch):
    def fail_fetch(*args, **kwargs):
        raise AssertionError("no revocation fetch expected")

    monkeypatch.setattr(revocation, "_fetch_url", fail_fetch)
    key = _key()
    certificate = _certificate("server", key)

    result = revocation.check_certificate_revocation(_der(certificate))

    assert result.status == "unknown"
    assert result.reason == "no revocation endpoints"


def test_revoked_serial_in_a_signed_crl_is_detected(monkeypatch):
    ca_key = _key()
    ca = _certificate("CA", ca_key, ca=True)
    leaf_key = _key()
    leaf = _certificate(
        "server",
        leaf_key,
        ca.subject,
        ca_key,
        crl_urls=["http://crl.example/root.crl"],
        ca_issuers_urls=["http://ca.example/ca.der"],
    )
    crl = _crl(ca, ca_key, revoked_serial=leaf.serial_number)
    _use_responses(
        monkeypatch,
        {
            "http://ca.example/ca.der": _der(ca),
            "http://crl.example/root.crl": crl.public_bytes(
                serialization.Encoding.DER
            ),
        },
    )

    result = revocation.check_certificate_revocation(_der(leaf))

    assert result.status == "revoked"
    assert result.source == "crl"


def test_clean_crl_marks_the_certificate_good(monkeypatch):
    ca_key = _key()
    ca = _certificate("CA", ca_key, ca=True)
    leaf_key = _key()
    leaf = _certificate(
        "server",
        leaf_key,
        ca.subject,
        ca_key,
        crl_urls=["http://crl.example/root.crl"],
        ca_issuers_urls=["http://ca.example/ca.der"],
    )
    crl = _crl(ca, ca_key)
    _use_responses(
        monkeypatch,
        {
            "http://ca.example/ca.der": ca.public_bytes(
                serialization.Encoding.PEM
            ),
            "http://crl.example/root.crl": crl.public_bytes(
                serialization.Encoding.PEM
            ),
        },
    )

    result = revocation.check_certificate_revocation(_der(leaf))

    assert result.status == "good"
    assert result.source == "crl"


def test_revoked_ocsp_response_is_posted_and_detected(monkeypatch):
    ca_key = _key()
    ca = _certificate("CA", ca_key, ca=True)
    leaf_key = _key()
    leaf = _certificate(
        "server",
        leaf_key,
        ca.subject,
        ca_key,
        ocsp_urls=["http://ocsp.example/"],
        ca_issuers_urls=["http://ca.example/ca.der"],
    )
    response = _ocsp_response(
        leaf, ca, ca_key, ocsp.OCSPCertStatus.REVOKED
    )
    calls = []
    _use_responses(
        monkeypatch,
        {
            "http://ca.example/ca.der": _der(ca),
            "http://ocsp.example/": response,
        },
        calls,
    )

    result = revocation.check_certificate_revocation(_der(leaf))

    assert result.status == "revoked"
    assert result.source == "ocsp"
    ocsp_calls = [data for url, data in calls if url == "http://ocsp.example/"]
    assert len(ocsp_calls) == 1
    assert ocsp_calls[0] is not None


def test_good_ocsp_response_short_circuits_crl_fetch(monkeypatch):
    ca_key = _key()
    ca = _certificate("CA", ca_key, ca=True)
    leaf_key = _key()
    leaf = _certificate(
        "server",
        leaf_key,
        ca.subject,
        ca_key,
        ocsp_urls=["http://ocsp.example/"],
        crl_urls=["http://crl.example/root.crl"],
        ca_issuers_urls=["http://ca.example/ca.der"],
    )
    response = _ocsp_response(leaf, ca, ca_key, ocsp.OCSPCertStatus.GOOD)
    calls = []
    _use_responses(
        monkeypatch,
        {
            "http://ca.example/ca.der": _der(ca),
            "http://ocsp.example/": response,
        },
        calls,
    )

    result = revocation.check_certificate_revocation(_der(leaf))

    assert result.status == "good"
    assert result.source == "ocsp"
    assert all(url != "http://crl.example/root.crl" for url, _ in calls)


def test_failed_ocsp_falls_back_to_crl(monkeypatch):
    ca_key = _key()
    ca = _certificate("CA", ca_key, ca=True)
    leaf_key = _key()
    leaf = _certificate(
        "server",
        leaf_key,
        ca.subject,
        ca_key,
        ocsp_urls=["http://ocsp.example/"],
        crl_urls=["http://crl.example/root.crl"],
        ca_issuers_urls=["http://ca.example/ca.der"],
    )
    crl = _crl(ca, ca_key, revoked_serial=leaf.serial_number)
    _use_responses(
        monkeypatch,
        {
            "http://ca.example/ca.der": _der(ca),
            "http://ocsp.example/": OSError("offline"),
            "http://crl.example/root.crl": crl.public_bytes(
                serialization.Encoding.DER
            ),
        },
    )

    result = revocation.check_certificate_revocation(_der(leaf))

    assert result.status == "revoked"
    assert result.source == "crl"


def test_invalid_and_stale_crls_are_ignored(monkeypatch):
    ca_key = _key()
    ca = _certificate("CA", ca_key, ca=True)
    leaf_key = _key()
    leaf = _certificate(
        "server",
        leaf_key,
        ca.subject,
        ca_key,
        crl_urls=[
            "http://crl.example/bad-signature.crl",
            "http://crl.example/stale.crl",
        ],
        ca_issuers_urls=["http://ca.example/ca.der"],
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    wrong_key_crl = _crl(
        ca,
        ca_key,
        revoked_serial=leaf.serial_number,
        signing_key=_key(),
    )
    stale_crl = _crl(
        ca,
        ca_key,
        revoked_serial=leaf.serial_number,
        last_update=now - datetime.timedelta(days=2),
        next_update=now - datetime.timedelta(days=1),
    )
    _use_responses(
        monkeypatch,
        {
            "http://ca.example/ca.der": _der(ca),
            "http://crl.example/bad-signature.crl": wrong_key_crl.public_bytes(
                serialization.Encoding.DER
            ),
            "http://crl.example/stale.crl": stale_crl.public_bytes(
                serialization.Encoding.DER
            ),
        },
    )

    result = revocation.check_certificate_revocation(_der(leaf))

    assert result.status == "unknown"
    assert "CRL signature is invalid" in result.reason
    assert "CRL is stale" in result.reason


def test_ocsp_response_for_another_certificate_is_ignored(monkeypatch):
    ca_key = _key()
    ca = _certificate("CA", ca_key, ca=True)
    leaf_key = _key()
    leaf = _certificate(
        "server",
        leaf_key,
        ca.subject,
        ca_key,
        ocsp_urls=["http://ocsp.example/"],
        ca_issuers_urls=["http://ca.example/ca.der"],
    )
    other = _certificate(
        "other", _key(), ca.subject, ca_key
    )
    response = _ocsp_response(
        other, ca, ca_key, ocsp.OCSPCertStatus.REVOKED
    )
    _use_responses(
        monkeypatch,
        {
            "http://ca.example/ca.der": _der(ca),
            "http://ocsp.example/": response,
        },
    )

    result = revocation.check_certificate_revocation(_der(leaf))

    assert result.status == "unknown"
    assert "another certificate" in result.reason


def test_unsafe_revocation_urls_are_never_fetched(monkeypatch):
    def fail_fetch(*args, **kwargs):
        raise AssertionError("unsafe URL must not be fetched")

    monkeypatch.setattr(revocation, "_fetch_url", fail_fetch)
    key = _key()
    certificate = _certificate(
        "server",
        key,
        crl_urls=["file:///etc/passwd", "ftp://crl.example/root.crl"],
        ocsp_urls=["http://user:secret@ocsp.example/"],
        ca_issuers_urls=["data:text/plain,issuer"],
    )

    result = revocation.check_certificate_revocation(_der(certificate))

    assert result.status == "unknown"
    assert result.reason == "no revocation endpoints"


def test_fetch_url_rejects_unsupported_urls_and_credentials():
    with pytest.raises(ValueError):
        revocation._fetch_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        revocation._fetch_url("http://user:password@example.com/")


def test_fetch_url_enforces_the_response_size_limit(monkeypatch):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            return b"x" * size

    class FakeOpener:
        def open(self, request, timeout):
            return FakeResponse()

    monkeypatch.setattr(
        revocation.urllib.request,
        "build_opener",
        lambda handler: FakeOpener(),
    )

    with pytest.raises(ValueError, match="too large"):
        revocation._fetch_url(
            "http://crl.example/root.crl", max_bytes=16
        )

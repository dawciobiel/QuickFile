# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Best-effort CRL and OCSP revocation checks for FTPS certificates.

The leaf certificate is examined for ``AuthorityInformationAccess`` (OCSP and
``caIssuers``) and ``CRLDistributionPoints`` extensions. Only ``http`` and
``https`` endpoints are fetched, with a timeout and a bounded response size.
A revoked status is returned only when a cryptographically valid CRL or OCSP
response proves it; unavailable, stale or malformed revocation data leaves
the result as ``unknown`` so the caller can apply its documented policy.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import datetime
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import (
    dsa,
    ec,
    ed448,
    ed25519,
    padding,
    rsa,
)
from cryptography.hazmat.primitives.serialization import pkcs7
from cryptography.x509 import ocsp
from cryptography.x509.oid import (
    AuthorityInformationAccessOID,
    ExtendedKeyUsageOID,
    SignatureAlgorithmOID,
)

DEFAULT_TIMEOUT = 5.0
TOTAL_TIMEOUT = 8.0
MAX_CERTIFICATE_BYTES = 256 * 1024
MAX_CRL_BYTES = 2 * 1024 * 1024
MAX_OCSP_BYTES = 256 * 1024
MAX_ENDPOINTS = 3
CLOCK_SKEW = datetime.timedelta(minutes=5)

_ALLOWED_SCHEMES = ("http", "https")
_USER_AGENT = "QuickFile"


@dataclass(frozen=True)
class RevocationCheck:
    """Result of checking one certificate for revocation."""

    status: str = "unknown"
    source: str = ""
    reason: str = ""


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Rejects redirects to anything other than HTTP or HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _safe_url(newurl) is None:
            raise urllib.error.URLError(
                "Refusing a redirect to an unsupported URL."
            )
        return super().redirect_request(
            req, fp, code, msg, headers, newurl
        )


def _safe_url(value) -> str | None:
    url = str(value or "").strip()
    if not url or any(ord(character) < 32 for character in url):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in _ALLOWED_SCHEMES or not parts.hostname:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    return url


def _fetch_url(
    url: str,
    *,
    data: bytes | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int = MAX_CRL_BYTES,
) -> bytes:
    """Fetches a revocation document with a timeout and a size limit."""
    safe = _safe_url(url)
    if safe is None:
        raise ValueError("Unsupported revocation URL scheme.")
    headers = {"User-Agent": _USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/ocsp-request"
        headers["Accept"] = "application/ocsp-response"
        method = "POST"
    else:
        headers["Accept"] = (
            "application/pkix-crl, application/x-pkix-crl, "
            "application/octet-stream"
        )
        method = "GET"
    request = urllib.request.Request(
        safe, data=data, headers=headers, method=method
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    with opener.open(request, timeout=timeout) as response:
        body = response.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise ValueError("Revocation document is too large.")
    return body


def _fetch_with_deadline(
    url: str,
    *,
    data: bytes | None,
    max_bytes: int,
    deadline: float,
) -> bytes:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("revocation check timed out")
    return _fetch_url(
        url,
        data=data,
        timeout=min(DEFAULT_TIMEOUT, remaining),
        max_bytes=max_bytes,
    )


def _aia_descriptions(certificate: x509.Certificate):
    try:
        extension = certificate.extensions.get_extension_for_class(
            x509.AuthorityInformationAccess
        )
    except x509.ExtensionNotFound:
        return []
    return list(extension.value)


def _ocsp_urls(certificate: x509.Certificate) -> list[str]:
    urls = []
    for description in _aia_descriptions(certificate):
        if description.access_method != AuthorityInformationAccessOID.OCSP:
            continue
        location = description.access_location
        if not isinstance(location, x509.UniformResourceIdentifier):
            continue
        url = _safe_url(location.value)
        if url and url not in urls:
            urls.append(url)
    return urls


def _ca_issuers_urls(certificate: x509.Certificate) -> list[str]:
    urls = []
    for description in _aia_descriptions(certificate):
        if (
            description.access_method
            != AuthorityInformationAccessOID.CA_ISSUERS
        ):
            continue
        location = description.access_location
        if not isinstance(location, x509.UniformResourceIdentifier):
            continue
        url = _safe_url(location.value)
        if url and url not in urls:
            urls.append(url)
    return urls


def _crl_urls(certificate: x509.Certificate) -> list[str]:
    try:
        extension = certificate.extensions.get_extension_for_class(
            x509.CRLDistributionPoints
        )
    except x509.ExtensionNotFound:
        return []
    urls = []
    for point in extension.value:
        if not point.full_name:
            continue
        for name in point.full_name:
            if not isinstance(name, x509.UniformResourceIdentifier):
                continue
            url = _safe_url(name.value)
            if url and url not in urls:
                urls.append(url)
    return urls


def _parse_certificates(data: bytes) -> list[x509.Certificate]:
    certificates = []
    if b"-----BEGIN CERTIFICATE-----" in data:
        try:
            certificates.extend(x509.load_pem_x509_certificates(data))
        except (ValueError, UnsupportedAlgorithm):
            pass
    if certificates:
        return certificates
    loaders = (
        lambda value: [x509.load_der_x509_certificate(value)],
        pkcs7.load_der_pkcs7_certificates,
        pkcs7.load_pem_pkcs7_certificates,
    )
    for loader in loaders:
        try:
            loaded = loader(data)
        except (ValueError, UnsupportedAlgorithm):
            continue
        if loaded:
            certificates.extend(loaded)
            break
    return certificates


def _issued_by(
    certificate: x509.Certificate, issuer: x509.Certificate
) -> bool:
    try:
        certificate.verify_directly_issued_by(issuer)
    except (ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm):
        return False
    return True


def _find_issuer(
    certificate: x509.Certificate, deadline: float
) -> tuple[x509.Certificate | None, str]:
    if (
        certificate.issuer == certificate.subject
        and _issued_by(certificate, certificate)
    ):
        return certificate, ""
    urls = _ca_issuers_urls(certificate)
    if not urls:
        return None, "issuer certificate is unavailable"
    errors = []
    for url in urls[:MAX_ENDPOINTS]:
        try:
            data = _fetch_with_deadline(
                url,
                data=None,
                max_bytes=MAX_CERTIFICATE_BYTES,
                deadline=deadline,
            )
        except Exception as error:
            errors.append(str(error))
            continue
        for candidate in _parse_certificates(data):
            if _issued_by(certificate, candidate):
                return candidate, ""
        errors.append("issuer certificate does not match")
    return None, "; ".join(errors) or "issuer certificate is unavailable"


def _verify_signature(
    public_key, signature: bytes, data: bytes, hash_algorithm, algorithm_oid
) -> bool:
    try:
        if isinstance(public_key, rsa.RSAPublicKey):
            if algorithm_oid == SignatureAlgorithmOID.RSASSA_PSS:
                return False
            public_key.verify(
                signature, data, padding.PKCS1v15(), hash_algorithm
            )
        elif isinstance(public_key, ec.EllipticCurvePublicKey):
            public_key.verify(
                signature, data, ec.ECDSA(hash_algorithm)
            )
        elif isinstance(public_key, dsa.DSAPublicKey):
            public_key.verify(signature, data, hash_algorithm)
        elif isinstance(
            public_key, (ed25519.Ed25519PublicKey, ed448.Ed448PublicKey)
        ):
            public_key.verify(signature, data)
        else:
            return False
    except (InvalidSignature, ValueError, TypeError, UnsupportedAlgorithm):
        return False
    return True


def _ocsp_signature_valid(
    response: ocsp.OCSPResponse, issuer: x509.Certificate
) -> bool:
    if _verify_signature(
        issuer.public_key(),
        response.signature,
        response.tbs_response_bytes,
        response.signature_hash_algorithm,
        response.signature_algorithm_oid,
    ):
        return True
    for certificate in response.certificates:
        if response.responder_name is not None and (
            certificate.subject != response.responder_name
        ):
            continue
        try:
            key_usage = certificate.extensions.get_extension_for_class(
                x509.ExtendedKeyUsage
            ).value
        except x509.ExtensionNotFound:
            continue
        if ExtendedKeyUsageOID.OCSP_SIGNING not in key_usage:
            continue
        if not _issued_by(certificate, issuer):
            continue
        if _verify_signature(
            certificate.public_key(),
            response.signature,
            response.tbs_response_bytes,
            response.signature_hash_algorithm,
            response.signature_algorithm_oid,
        ):
            return True
    return False


def _validate_ocsp_response(
    response: ocsp.OCSPResponse,
    certificate: x509.Certificate,
    issuer: x509.Certificate,
    now: datetime.datetime,
) -> tuple[str | None, str]:
    if response.response_status != ocsp.OCSPResponseStatus.SUCCESSFUL:
        return None, "OCSP responder returned an error"
    if response.serial_number != certificate.serial_number:
        return None, "OCSP response is for another certificate"
    this_update = getattr(response, "this_update_utc", None)
    next_update = getattr(response, "next_update_utc", None)
    if this_update is not None and this_update > now + CLOCK_SKEW:
        return None, "OCSP response is not yet valid"
    if next_update is not None and next_update < now - CLOCK_SKEW:
        return None, "OCSP response is stale"
    if not _ocsp_signature_valid(response, issuer):
        return None, "OCSP response signature is invalid"
    if response.certificate_status == ocsp.OCSPCertStatus.REVOKED:
        return "revoked", "ocsp"
    if response.certificate_status == ocsp.OCSPCertStatus.GOOD:
        return "good", "ocsp"
    return None, "OCSP responder does not know the certificate"


def _check_ocsp(
    certificate: x509.Certificate,
    issuer: x509.Certificate,
    urls: list[str],
    now: datetime.datetime,
    deadline: float,
) -> tuple[RevocationCheck | None, str]:
    try:
        request = (
            ocsp.OCSPRequestBuilder()
            .add_certificate(certificate, issuer, hashes.SHA1())
            .build()
            .public_bytes(serialization.Encoding.DER)
        )
    except (ValueError, TypeError, UnsupportedAlgorithm) as error:
        return None, f"could not build OCSP request: {error}"
    errors = []
    for url in urls[:MAX_ENDPOINTS]:
        try:
            data = _fetch_with_deadline(
                url,
                data=request,
                max_bytes=MAX_OCSP_BYTES,
                deadline=deadline,
            )
        except Exception as error:
            errors.append(str(error))
            continue
        try:
            response = ocsp.load_der_ocsp_response(data)
        except (ValueError, UnsupportedAlgorithm):
            errors.append("invalid OCSP response")
            continue
        status, reason = _validate_ocsp_response(
            response, certificate, issuer, now
        )
        if status is not None:
            return RevocationCheck(status, "ocsp", ""), ""
        errors.append(reason)
    return None, "; ".join(errors) or "no usable OCSP response"


def _load_crl(data: bytes) -> x509.CertificateRevocationList:
    try:
        return x509.load_der_x509_crl(data)
    except ValueError:
        return x509.load_pem_x509_crl(data)


def _check_crl(
    certificate: x509.Certificate,
    issuer: x509.Certificate,
    urls: list[str],
    now: datetime.datetime,
    deadline: float,
) -> tuple[RevocationCheck | None, str]:
    errors = []
    usable = False
    for url in urls[:MAX_ENDPOINTS]:
        try:
            data = _fetch_with_deadline(
                url,
                data=None,
                max_bytes=MAX_CRL_BYTES,
                deadline=deadline,
            )
        except Exception as error:
            errors.append(str(error))
            continue
        try:
            crl = _load_crl(data)
        except (ValueError, UnsupportedAlgorithm):
            errors.append("invalid CRL")
            continue
        if crl.issuer != issuer.subject:
            errors.append("CRL issuer does not match")
            continue
        try:
            valid_signature = crl.is_signature_valid(issuer.public_key())
        except (ValueError, TypeError, UnsupportedAlgorithm):
            valid_signature = False
        if not valid_signature:
            errors.append("CRL signature is invalid")
            continue
        if crl.next_update_utc is not None and (
            crl.next_update_utc < now - CLOCK_SKEW
        ):
            errors.append("CRL is stale")
            continue
        if crl.last_update_utc > now + CLOCK_SKEW:
            errors.append("CRL is not yet valid")
            continue
        usable = True
        if (
            crl.get_revoked_certificate_by_serial_number(
                certificate.serial_number
            )
            is not None
        ):
            return RevocationCheck("revoked", "crl", ""), ""
    if usable:
        return RevocationCheck("good", "crl", ""), ""
    return None, "; ".join(errors) or "no usable CRL"


def check_certificate_revocation(
    certificate_der: bytes,
    *,
    now: datetime.datetime | None = None,
) -> RevocationCheck:
    """Checks a DER certificate against its OCSP responder and CRLs.

    ``good`` means a valid OCSP response or CRL did not list the certificate
    as revoked. ``revoked`` means a valid response or CRL listed it. Any
    missing, unreachable, stale or invalid revocation data yields ``unknown``
    with a reason; this function never raises for malformed input.
    """
    if not certificate_der:
        return RevocationCheck(reason="empty certificate")
    try:
        certificate = x509.load_der_x509_certificate(certificate_der)
    except (ValueError, UnsupportedAlgorithm):
        return RevocationCheck(reason="invalid certificate")
    ocsp_urls = _ocsp_urls(certificate)
    crl_urls = _crl_urls(certificate)
    if not ocsp_urls and not crl_urls:
        return RevocationCheck(reason="no revocation endpoints")
    deadline = time.monotonic() + TOTAL_TIMEOUT
    issuer, issuer_reason = _find_issuer(certificate, deadline)
    if issuer is None:
        return RevocationCheck(reason=issuer_reason)

    current_time = now or datetime.datetime.now(datetime.timezone.utc)
    reasons = []
    if ocsp_urls:
        result, reason = _check_ocsp(
            certificate, issuer, ocsp_urls, current_time, deadline
        )
        if result is not None:
            return result
        reasons.append(reason)
    if crl_urls:
        result, reason = _check_crl(
            certificate, issuer, crl_urls, current_time, deadline
        )
        if result is not None:
            return result
        reasons.append(reason)
    return RevocationCheck(reason="; ".join(reasons) or "revocation check failed")

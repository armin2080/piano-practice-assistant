"""Alexa signature, timestamp, and certificate verification tests."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.alexa import verification
from app.alexa.verification import AlexaRequestVerifier, AlexaVerificationError, is_valid_skill_id
from app.core.config import Settings
from tests.conftest import TEST_SKILL_ID
from tests.helpers import alexa_event


def _settings(*, verify: bool = True) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        alexa_verify_signature=verify,
        alexa_skill_id=TEST_SKILL_ID,
        alexa_timestamp_tolerance_seconds=150,
        management_password="test-password-123",
        api_key="test-api-key-123456",
    )


def _certificate_and_key(san: str = "echo-api.amazon.com"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(UTC)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Test"),
            x509.NameAttribute(NameOID.COMMON_NAME, san),
        ]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(san)]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM)
    return cert, key, pem


def _signed_request(key, body: bytes) -> str:
    signature = key.sign(body, padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(signature).decode("ascii")


def _verifier(pem: bytes, now: datetime, *, validate_chain: bool = False):
    return AlexaRequestVerifier(
        _settings(),
        fetcher=lambda _url: pem,
        chain_validator=(lambda leaf, intermediates: None) if validate_chain else None,
        now_fn=lambda: now,
    )


def test_valid_signature_is_accepted():
    now = datetime.now(UTC)
    cert, key, pem = _certificate_and_key()
    event = alexa_event("LaunchRequest", timestamp=now)
    body = json.dumps(event).encode("utf-8")
    headers = {
        "SignatureCertChainUrl": "https://s3.amazonaws.com/echo.api/echo-api-cert.pem",
        "Signature-256": _signed_request(key, body),
    }

    verifier = _verifier(pem, now)
    # Bypass the public trust store for this self-signed test certificate.
    verifier._chain_validator = lambda leaf, intermediates: None
    verifier.verify(headers, body)


def test_tampered_body_is_rejected():
    now = datetime.now(UTC)
    _cert, key, pem = _certificate_and_key()
    event = alexa_event("LaunchRequest", timestamp=now)
    body = json.dumps(event).encode("utf-8")
    headers = {
        "SignatureCertChainUrl": "https://s3.amazonaws.com/echo.api/echo-api-cert.pem",
        "Signature-256": _signed_request(key, body),
    }
    verifier = _verifier(pem, now)
    verifier._chain_validator = lambda leaf, intermediates: None

    with pytest.raises(AlexaVerificationError, match="signature"):
        verifier.verify(headers, body + b" ")


def test_expired_timestamp_is_rejected():
    now = datetime.now(UTC)
    _cert, _key, pem = _certificate_and_key()
    event = alexa_event("LaunchRequest", timestamp=now - timedelta(minutes=10))
    body = json.dumps(event).encode("utf-8")
    verifier = _verifier(pem, now)
    with pytest.raises(AlexaVerificationError, match="timestamp"):
        verifier.verify(
            {
                "SignatureCertChainUrl": "https://s3.amazonaws.com/echo.api/echo-api-cert.pem",
                "Signature-256": "unused",
            },
            body,
        )


def test_missing_signature_headers_are_rejected():
    verifier = _verifier(b"unused", datetime.now(UTC))
    with pytest.raises(AlexaVerificationError, match="signature headers"):
        verifier.verify({}, b"{}")


@pytest.mark.parametrize(
    "url",
    [
        "http://s3.amazonaws.com/echo.api/cert.pem",
        "https://evil.example.com/echo.api/cert.pem",
        "https://s3.amazonaws.com/not-echo/cert.pem",
        "https://s3.amazonaws.com:8443/echo.api/cert.pem",
        "https://user:pass@s3.amazonaws.com/echo.api/cert.pem",
    ],
)
def test_invalid_certificate_urls_are_rejected(url):
    with pytest.raises(AlexaVerificationError):
        AlexaRequestVerifier._validate_cert_url(url)


def _trusted_ca_and_leaf() -> tuple[x509.Certificate, x509.Certificate]:
    now = datetime.now(UTC)
    root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    root_name = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Test Root"),
            x509.NameAttribute(NameOID.COMMON_NAME, "Test Root CA"),
        ]
    )
    root = (
        x509.CertificateBuilder()
        .subject_name(root_name)
        .issuer_name(root_name)
        .public_key(root_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()),
            critical=False,
        )
        .sign(root_key, hashes.SHA256())
    )

    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "echo-api.amazon.com")])
    leaf = (
        x509.CertificateBuilder()
        .subject_name(leaf_name)
        .issuer_name(root_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("echo-api.amazon.com")]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()),
            critical=False,
        )
        .sign(root_key, hashes.SHA256())
    )
    return root, leaf


def test_certificate_signed_by_a_trusted_root_is_accepted(monkeypatch):
    root, leaf = _trusted_ca_and_leaf()
    monkeypatch.setattr(verification, "_trusted_roots", lambda: (root,))
    AlexaRequestVerifier._validate_certificate_chain(leaf, [])


def test_self_signed_certificate_is_not_trusted():
    cert, _key, _pem = _certificate_and_key()
    with pytest.raises(AlexaVerificationError, match="not trusted"):
        AlexaRequestVerifier._validate_certificate_chain(cert, [])


def test_certificate_with_wrong_san_is_rejected():
    cert, _key, _pem = _certificate_and_key(san="example.com")
    with pytest.raises(AlexaVerificationError, match="echo-api"):
        AlexaRequestVerifier._validate_certificate(cert)


def test_verification_can_be_disabled_for_local_development():
    verifier = AlexaRequestVerifier(_settings(verify=False))
    verifier.verify({}, b"anything")


def test_skill_id_validation():
    event = alexa_event("LaunchRequest")
    assert is_valid_skill_id(event, TEST_SKILL_ID) is True
    assert is_valid_skill_id(event, "amzn1.ask.skill.other") is False
    assert is_valid_skill_id({}, TEST_SKILL_ID) is False

    inconsistent = alexa_event("LaunchRequest")
    inconsistent["session"]["application"]["applicationId"] = "amzn1.ask.skill.other"
    assert is_valid_skill_id(inconsistent, TEST_SKILL_ID) is False


def test_skill_id_validation_accepts_a_list_of_ids():
    event = alexa_event("LaunchRequest")
    allowed = ("amzn1.ask.skill.other", TEST_SKILL_ID)
    assert is_valid_skill_id(event, allowed) is True
    assert is_valid_skill_id(event, ("amzn1.ask.skill.other",)) is False
    assert is_valid_skill_id(event, ()) is False

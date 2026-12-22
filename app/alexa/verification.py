"""Verification of incoming Alexa requests.

Alexa signs every request with a private key whose certificate chain is served
from an Amazon S3 URL. A public HTTP endpoint must not trust arbitrary POSTs, so
we verify:

* the certificate chain URL (HTTPS, ``s3.amazonaws.com``, ``/echo.api/`` path),
* the request timestamp (within the configured tolerance),
* the certificate chain against the public trust store,
* the certificate is valid for ``echo-api.amazon.com``, and
* the RSA/ECDSA signature over the exact request body.

The skill/application ID is verified separately by the skill dispatcher.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

import certifi
import httpx
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.utils import CryptographyDeprecationWarning
from cryptography.x509.oid import ExtensionOID
from cryptography.x509.verification import PolicyBuilder, Store

from app.core.config import Settings
from app.core.database import utcnow

logger = logging.getLogger(__name__)

ALEXA_CERT_HOST = "s3.amazonaws.com"
ALEXA_CERT_PATH_PREFIX = "/echo.api/"
ALEXA_CERT_SAN = "echo-api.amazon.com"
_MAX_CERT_BYTES = 128 * 1024
_CERT_CACHE_SECONDS = 60 * 60
_MAX_CACHE_ENTRIES = 16


class AlexaVerificationError(Exception):
    """Raised when an incoming request is not a valid Alexa request."""


@dataclass(slots=True)
class _CachedChain:
    leaf: x509.Certificate
    intermediates: list[x509.Certificate]
    fetched_at: float


class AlexaRequestVerifier:
    def __init__(
        self,
        settings: Settings,
        *,
        fetcher: Callable[[str], bytes] | None = None,
        chain_validator: Callable[[x509.Certificate, list[x509.Certificate]], None] | None = None,
        now_fn: Callable[[], datetime] = utcnow,
    ) -> None:
        self.settings = settings
        self._fetcher = fetcher or self._fetch_certificate_chain
        self._chain_validator = chain_validator or self._validate_certificate_chain
        self._now = now_fn
        self._cache: dict[str, _CachedChain] = {}
        self._cache_lock = threading.Lock()

    def verify(self, headers: Any, body: bytes) -> None:
        if not self.settings.alexa_verify_signature:
            return

        cert_url = headers.get("SignatureCertChainUrl")
        signature_b64 = headers.get("Signature-256")
        if not cert_url or not signature_b64:
            raise AlexaVerificationError("Missing Alexa signature headers")

        self._validate_cert_url(cert_url)
        timestamp = self._extract_timestamp(body)
        self._validate_timestamp(timestamp)

        chain = self._get_chain(cert_url)
        self._validate_certificate(chain.leaf)
        self._chain_validator(chain.leaf, chain.intermediates)
        self._verify_signature(chain.leaf, signature_b64, body)

    # -- checks ------------------------------------------------------------
    @staticmethod
    def _validate_cert_url(url: str) -> None:
        try:
            parsed = urlparse(url)
            port = parsed.port
        except ValueError as exc:
            raise AlexaVerificationError("Malformed certificate chain URL") from exc

        if parsed.scheme.lower() != "https":
            raise AlexaVerificationError("Certificate chain URL must use HTTPS")
        if parsed.hostname != ALEXA_CERT_HOST:
            raise AlexaVerificationError("Unexpected certificate chain host")
        if port not in (None, 443):
            raise AlexaVerificationError("Unexpected certificate chain port")
        if not parsed.path.startswith(ALEXA_CERT_PATH_PREFIX):
            raise AlexaVerificationError("Unexpected certificate chain path")
        if parsed.username or parsed.password:
            raise AlexaVerificationError("Certificate chain URL must not contain credentials")

    def _extract_timestamp(self, body: bytes) -> datetime:
        try:
            payload = json.loads(body)
            raw = payload["request"]["timestamp"]
            if not isinstance(raw, str):
                raise TypeError("timestamp is not a string")
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AlexaVerificationError("Request timestamp is missing or invalid") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)

    def _validate_timestamp(self, timestamp: datetime) -> None:
        now = self._now().astimezone(UTC)
        delta = abs((now - timestamp).total_seconds())
        if delta > self.settings.alexa_timestamp_tolerance_seconds:
            raise AlexaVerificationError("Request timestamp is outside the allowed tolerance")

    @staticmethod
    def _validate_certificate(cert: x509.Certificate) -> None:
        now = datetime.now(UTC)
        if cert.not_valid_before_utc > now or cert.not_valid_after_utc < now:
            raise AlexaVerificationError("Alexa certificate is not currently valid")
        try:
            san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        except x509.ExtensionNotFound as exc:
            raise AlexaVerificationError(
                "Alexa certificate has no subject alternative name"
            ) from exc
        if ALEXA_CERT_SAN not in san.get_values_for_type(x509.DNSName):
            raise AlexaVerificationError("Alexa certificate is not valid for echo-api.amazon.com")

    @staticmethod
    def _validate_certificate_chain(
        leaf: x509.Certificate, intermediates: list[x509.Certificate]
    ) -> None:
        verifier = (
            PolicyBuilder()
            .store(Store(list(_trusted_roots())))
            .time(datetime.now(UTC))
            .build_server_verifier(x509.DNSName(ALEXA_CERT_SAN))
        )
        try:
            verifier.verify(leaf, intermediates)
        except Exception as exc:  # cryptography's VerificationError hierarchy
            raise AlexaVerificationError("Alexa certificate chain is not trusted") from exc

    @staticmethod
    def _verify_signature(cert: x509.Certificate, signature_b64: str, body: bytes) -> None:
        try:
            signature = base64.b64decode(signature_b64, validate=True)
        except (ValueError, TypeError) as exc:
            raise AlexaVerificationError("Malformed Alexa signature") from exc

        public_key = cert.public_key()
        try:
            if isinstance(public_key, rsa.RSAPublicKey):
                public_key.verify(signature, body, padding.PKCS1v15(), hashes.SHA256())
            elif isinstance(public_key, ec.EllipticCurvePublicKey):
                public_key.verify(signature, body, ec.ECDSA(hashes.SHA256()))
            else:
                raise AlexaVerificationError("Unsupported Alexa certificate key type")
        except InvalidSignature as exc:
            raise AlexaVerificationError("Invalid Alexa request signature") from exc

    # -- certificate retrieval ---------------------------------------------
    @staticmethod
    def _fetch_certificate_chain(url: str) -> bytes:
        try:
            response = httpx.get(
                url,
                timeout=httpx.Timeout(5.0),
                follow_redirects=False,
                headers={"Accept": "application/x-pem-file"},
            )
        except httpx.HTTPError as exc:
            raise AlexaVerificationError("Could not fetch the Alexa certificate chain") from exc
        if response.status_code != 200:
            raise AlexaVerificationError("Alexa certificate chain returned a non-200 response")
        content = response.content
        if len(content) > _MAX_CERT_BYTES:
            raise AlexaVerificationError("Alexa certificate chain is unexpectedly large")
        return content

    def _get_chain(self, url: str) -> _CachedChain:
        now = time.monotonic()
        with self._cache_lock:
            cached = self._cache.get(url)
            if cached is not None and now - cached.fetched_at < _CERT_CACHE_SECONDS:
                return cached

        pem = self._fetcher(url)
        if len(pem) > _MAX_CERT_BYTES:
            raise AlexaVerificationError("Alexa certificate chain is unexpectedly large")
        try:
            certificates = x509.load_pem_x509_certificates(pem)
        except ValueError as exc:
            raise AlexaVerificationError("Alexa certificate chain could not be parsed") from exc
        if not certificates:
            raise AlexaVerificationError("Alexa certificate chain is empty")

        chain = _CachedChain(
            leaf=certificates[0],
            intermediates=certificates[1:],
            fetched_at=now,
        )
        with self._cache_lock:
            if len(self._cache) >= _MAX_CACHE_ENTRIES:
                oldest = min(self._cache, key=lambda key: self._cache[key].fetched_at)
                self._cache.pop(oldest, None)
            self._cache[url] = chain
        return chain


@lru_cache(maxsize=1)
def _trusted_roots() -> tuple[x509.Certificate, ...]:
    with open(certifi.where(), "rb") as trust_file:
        # certifi occasionally ships a legacy root with a non-positive serial
        # number; parsing it is safe and cryptography still validates the chain.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", CryptographyDeprecationWarning)
            return tuple(x509.load_pem_x509_certificates(trust_file.read()))


def is_valid_skill_id(event: dict[str, Any], expected: str | Iterable[str]) -> bool:
    """Constant-time skill/application ID comparison.

    The context application ID is required. The session application ID is also
    checked when present, so a request signed for another skill cannot be
    replayed even if one of the two locations is inconsistent.

    ``expected`` may be a single ID or several (for example a development and a
    published skill); the request must match one of them.
    """

    import secrets

    allowed = (expected,) if isinstance(expected, str) else tuple(expected)

    def matches(value: Any) -> bool:
        return isinstance(value, str) and any(
            secrets.compare_digest(value.encode("utf-8"), candidate.encode("utf-8"))
            for candidate in allowed
        )

    session = event.get("session")
    if isinstance(session, dict):
        session_application = session.get("application")
        if isinstance(session_application, dict):
            session_id = session_application.get("applicationId") or session_application.get(
                "application_id"
            )
            if session_id is not None and not matches(session_id):
                return False

    context = event.get("context")
    if not isinstance(context, dict):
        return False
    system = context.get("System") or context.get("system")
    if not isinstance(system, dict):
        return False
    application = system.get("application") or system.get("Application")
    if not isinstance(application, dict):
        return False
    application_id = application.get("applicationId") or application.get("application_id")
    return matches(application_id)

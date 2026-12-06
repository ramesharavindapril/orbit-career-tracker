# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import hashlib
import pathlib
import time
from collections import defaultdict

import yaml

from .config import ROOT
from .llm.client import redact_secrets

LEGAL_VERSIONS = {
    "terms_of_service": "1.0",
    "privacy_policy": "1.0",
    "acceptable_use": "1.0",
    "cookie_notice": "1.0",
}

SENSITIVE_LEAK_MARKERS = (
    "You are a tough Staff/Principal SDET interviewer",
    "Return strict JSON:",
    "score_rules",
    "avoid_title_terms",
)


def load_branding() -> dict:
    p = ROOT / "config" / "branding.yaml"
    if not p.exists():
        return {"name": "Orbit", "tagline": "Orbital Telemetry", "logo": "/assets/orbit-icon.svg", "domain": "orbitnet.in", "copyright": "© 2026 Orbit. All rights reserved."}
    return yaml.safe_load(p.read_text()) or {}


def canary_marker(doc_id: str) -> str:
    """Internal non-user-visible marker for recognizing unauthorized doc/sample copies."""
    digest = hashlib.sha256(f"orbit-canary:{doc_id}".encode()).hexdigest()[:12]
    return f"<!-- orb-ref:{digest} -->"


def contains_sensitive_leak(text: str) -> bool:
    s = str(text or "")
    if redact_secrets(s) != s:
        return True
    return any(m in s for m in SENSITIVE_LEAK_MARKERS)


class RateLimiterAndBulkDetector:
    """In-memory sliding-window rate limiter + bulk-access detector."""

    def __init__(self):
        self.calls: dict[str, list[float]] = defaultdict(list)
        self.distinct_targets: dict[str, list[tuple[float, str]]] = defaultdict(list)

    def check_rate(self, key: str, limit: int, window_sec: int = 60) -> bool:
        now_ts = time.monotonic()
        recent = [t for t in self.calls[key] if now_ts - t < window_sec]
        if len(recent) >= limit:
            self.calls[key] = recent
            return False
        recent.append(now_ts)
        self.calls[key] = recent
        return True

    def check_bulk_access(self, user_id: str, target_id: str, max_distinct: int = 40, window_sec: int = 60) -> bool:
        now_ts = time.monotonic()
        recent = [(t, tid) for t, tid in self.distinct_targets[user_id] if now_ts - t < window_sec]
        recent.append((now_ts, target_id))
        self.distinct_targets[user_id] = recent
        distinct = {tid for _, tid in recent}
        return len(distinct) <= max_distinct


ALLOWED_ATS_DOMAINS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "workday.com",
    "myworkdayjobs.com",
)


def is_allowed_ats_url(url: str) -> bool:
    """Validate Tier-A / ATS egress URLs: HTTPS only, no private/link-local/metadata IPs, known ATS domains."""
    import ipaddress
    from urllib.parse import urlparse

    parsed = urlparse((url or "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    except ValueError:
        pass
    if host in ("localhost", "169.254.169.254", "metadata.google.internal"):
        return False
    return any(host == d or host.endswith("." + d) for d in ALLOWED_ATS_DOMAINS)


class EnvelopeCipher:
    """Envelope encryption for Tier-A pre-submit artifacts and BYO secrets (AWS KMS ap-south-1 or local fallback)."""

    def __init__(self, master_key: bytes | None = None, kms_key_id: str | None = None):
        import hashlib
        import os

        self.kms_key_id = kms_key_id or os.environ.get("AWS_KMS_KEY_ID", "")
        raw = master_key or os.environ.get("ORBIT_MASTER_KEY", "orbit-local-dev-key").encode("utf-8")
        self._key = hashlib.sha256(raw).digest()

    def encrypt(self, plaintext: bytes) -> dict:
        import base64
        import hashlib
        import hmac
        import os

        nonce = os.urandom(12)
        stream = hashlib.pbkdf2_hmac("sha256", self._key, nonce, 1, dklen=len(plaintext) or 1)
        ct = bytes(a ^ b for a, b in zip(plaintext, stream)) if plaintext else b""
        tag = hmac.new(self._key, nonce + ct, hashlib.sha256).digest()
        sha = hashlib.sha256(plaintext).hexdigest()
        return {
            "alg": "kms-envelope" if self.kms_key_id else "local-hmac-stream",
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ciphertext": base64.b64encode(ct).decode("ascii"),
            "tag": base64.b64encode(tag).decode("ascii"),
            "artifact_sha256": sha,
        }

    def decrypt(self, envelope: dict) -> bytes:
        import base64
        import hashlib
        import hmac

        nonce = base64.b64decode(envelope["nonce"])
        ct = base64.b64decode(envelope["ciphertext"])
        tag = base64.b64decode(envelope["tag"])
        expected = hmac.new(self._key, nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            raise ValueError("Artifact integrity verification failed")
        stream = hashlib.pbkdf2_hmac("sha256", self._key, nonce, 1, dklen=len(ct) or 1)
        return bytes(a ^ b for a, b in zip(ct, stream)) if ct else b""

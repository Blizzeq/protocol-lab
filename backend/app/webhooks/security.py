"""Webhook signing/verification per the Standard Webhooks spec.

Signature = HMAC-SHA256 over `{id}.{timestamp}.{body}`, base64-encoded, prefixed `v1,`.
Secrets are `whsec_`-prefixed base64; the HMAC key is the base64-DECODED part.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import re
import secrets
import socket
import time
from collections.abc import Sequence
from urllib.parse import urlparse

SECRET_PREFIX = "whsec_"
DEFAULT_TOLERANCE_SECONDS = 300
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_SELF_INBOX_PREFIX = "/api/v1/webhooks/inbox/"
_SELF_SINK_FAIL_PATH = "/api/v1/webhooks/sink/fail"
_INBOX_ID_RE = re.compile(r"[A-Za-z0-9_-]+")


def _normalized_origin(parsed_url) -> tuple[str, str, int] | None:
    scheme = parsed_url.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        return None
    if parsed_url.username is not None or parsed_url.password is not None:
        return None
    hostname = (parsed_url.hostname or "").rstrip(".").lower()
    if not hostname:
        return None
    try:
        port = parsed_url.port
    except ValueError:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, hostname, port


def is_allowed_self_webhook_target(
    url: str, *, allowed_origins: Sequence[str] | None = None
) -> bool:
    """Allow only the app's own built-in webhook inbox and /sink/fail demo target."""
    if not url or any(ch.isspace() or ord(ch) < 32 for ch in url) or "\\" in url:
        return False

    parsed = urlparse(url)
    target_origin = _normalized_origin(parsed)
    if target_origin is None:
        return False
    if parsed.params or parsed.query or parsed.fragment:
        return False

    path = parsed.path
    if ".." in path or "%" in path or "//" in path:
        return False

    if path == _SELF_SINK_FAIL_PATH:
        path_allowed = True
    elif path.startswith(_SELF_INBOX_PREFIX):
        endpoint_id = path.removeprefix(_SELF_INBOX_PREFIX)
        path_allowed = bool(_INBOX_ID_RE.fullmatch(endpoint_id))
    else:
        path_allowed = False

    if not path_allowed:
        return False

    if allowed_origins is None:
        from app.core.config import get_settings

        origins: Sequence[str] = get_settings().webhook_self_origins_list
    else:
        origins = allowed_origins

    for raw_origin in origins:
        parsed_origin = urlparse(raw_origin)
        if parsed_origin.path not in ("", "/") or parsed_origin.params or parsed_origin.query:
            continue
        if parsed_origin.fragment:
            continue
        if _normalized_origin(parsed_origin) == target_origin:
            return True
    return False


def _is_blocked_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_webhook_url(
    url: str,
    *,
    resolve_dns: bool = False,
    allow_self_targets: bool = False,
    allowed_origins: Sequence[str] | None = None,
) -> str:
    """Validate that a webhook target URL uses http/https and is not internal/reserved."""
    if allow_self_targets and is_allowed_self_webhook_target(
        url, allowed_origins=allowed_origins
    ):
        return url

    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise ValueError("Webhook URL must use http or https scheme.")

    hostname = (parsed.hostname or "").rstrip(".").lower()
    if not hostname:
        raise ValueError("Webhook URL must include a hostname.")

    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise ValueError("Webhook URL must not target localhost.")

    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None

    if ip is not None:
        if _is_blocked_ip(ip):
            raise ValueError("Webhook URL must not target a private, loopback, or reserved IP.")
        return url

    if resolve_dns:
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"Webhook hostname resolution failed: {exc}") from exc
        if not infos:
            raise ValueError("Webhook hostname did not resolve to any address.")
        for info in infos:
            resolved_ip = ipaddress.ip_address(info[4][0])
            if _is_blocked_ip(resolved_ip):
                raise ValueError(
                    "Webhook URL resolves to a private, loopback, or reserved IP."
                )

    return url


def generate_secret() -> str:
    return SECRET_PREFIX + base64.b64encode(secrets.token_bytes(24)).decode()


def _key_bytes(secret: str) -> bytes:
    raw = secret.removeprefix(SECRET_PREFIX)
    return base64.b64decode(raw)


def sign(secret: str, msg_id: str, timestamp: int, body: str) -> str:
    signed = f"{msg_id}.{timestamp}.{body}".encode()
    digest = hmac.new(_key_bytes(secret), signed, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


def verify(
    secret: str,
    msg_id: str,
    timestamp: str,
    body: str,
    signature_header: str,
    tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS,
) -> bool:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(time.time() - ts) > tolerance_seconds:  # anti-replay
        return False
    expected = sign(secret, msg_id, ts, body).split(",", 1)[1]
    # The header may carry multiple space-delimited signatures (key rotation).
    for part in signature_header.split():
        candidate = part.split(",", 1)[1] if "," in part else part
        if hmac.compare_digest(candidate, expected):  # constant-time compare
            return True
    return False

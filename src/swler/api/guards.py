"""Same-origin + JSON guard for mutation endpoints.

The app serves plain HTTP on a trusted network with no auth, so mutations get
defense against cross-site requests: the body must be JSON, the ``Host`` header
must be a well-formed bare authority, and when a browser sends ``Origin`` its
scheme must equal the request scheme and its normalized authority must equal
the ``Host`` authority. Requests without ``Origin`` (curl et al.) are allowed.
"""

from __future__ import annotations

import re
from urllib.parse import SplitResult, urlsplit

from fastapi import HTTPException, Request

_DEFAULT_PORTS = {"http": 80, "https": 443}

# A Host header must be exactly one bare authority: a hostname (or bracketed
# IPv6 literal) with an optional decimal port. This rejects whitespace and
# control characters anywhere, trailing colons, empty ports, userinfo, paths,
# and multiple-authority forms before any URL parsing happens.
_HOST_RE = re.compile(
    r"^(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)"
    r"(?::\d{1,5})?$"
)


async def require_same_origin_json(request: Request) -> None:
    _require_json(request)
    scheme = request.url.scheme
    host_name, host_port = _parse_host(request, scheme)
    origin = request.headers.get("origin")
    if origin is None:
        return
    _check_origin(origin, scheme, host_name, host_port)


def _require_json(request: Request) -> None:
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(
            status_code=415, detail="mutations require application/json"
        )


def _parse_host(request: Request, scheme: str) -> tuple[str, int]:
    host = request.headers.get("host")
    if host is None:
        raise HTTPException(status_code=400, detail="missing Host header")
    if _HOST_RE.fullmatch(host) is None:
        raise HTTPException(status_code=400, detail="malformed Host header")
    parts = _split_authority("//" + host)
    if (
        parts is None
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(status_code=400, detail="malformed Host header")
    port = _port_of(parts)
    if port == -1:
        raise HTTPException(status_code=400, detail="malformed Host header")
    return parts.hostname.lower(), port if port else _DEFAULT_PORTS.get(scheme, 80)


def _check_origin(
    origin: str, request_scheme: str, host_name: str, host_port: int
) -> None:
    rejected = HTTPException(status_code=403, detail="cross-origin request rejected")
    if origin == "null":
        raise rejected
    parts = _split_authority(origin)
    if parts is None:
        raise rejected
    if parts.scheme not in ("http", "https") or parts.scheme != request_scheme:
        raise rejected
    if (
        not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise rejected
    port = _port_of(parts)
    if port == -1:
        raise rejected
    effective = port if port else _DEFAULT_PORTS[parts.scheme]
    if parts.hostname.lower() != host_name or effective != host_port:
        raise rejected


def _split_authority(value: str) -> SplitResult | None:
    try:
        return urlsplit(value)
    except ValueError:
        return None


def _port_of(parts: SplitResult) -> int:
    """Explicit port, 0 when absent, -1 when malformed."""
    try:
        port = parts.port
    except ValueError:
        return -1
    return port if port is not None else 0

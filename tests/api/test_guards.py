"""Unit matrix for the same-origin + JSON mutation guard."""

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from swler.api.guards import require_same_origin_json

pytestmark = pytest.mark.anyio


def _request(headers: dict[str, str], scheme: str = "http") -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    scope = {
        "type": "http",
        "method": "POST",
        "scheme": scheme,
        "path": "/api/tune",
        "headers": raw,
        "query_string": b"",
    }
    return Request(scope)


async def _status(headers: dict[str, str], scheme: str = "http") -> int:
    try:
        await require_same_origin_json(_request(headers, scheme))
    except HTTPException as exc:
        return exc.status_code
    return 200


_JSON = {"content-type": "application/json", "host": "radio.lan:8073"}


async def test_origin_absent_allowed():
    assert await _status(_JSON) == 200


async def test_json_with_parameters_accepted():
    headers = {
        "content-type": "application/json; charset=utf-8",
        "host": "radio.lan:8073",
    }
    assert await _status(headers) == 200


async def test_wrong_media_type_rejected():
    assert await _status({"content-type": "text/plain", "host": "x"}) == 415
    assert await _status({"host": "x"}) == 415  # missing content type


async def test_matching_origin_allowed():
    assert await _status({**_JSON, "origin": "http://radio.lan:8073"}) == 200


async def test_default_port_equivalence():
    headers = {"content-type": "application/json", "host": "radio.lan"}
    assert await _status({**headers, "origin": "http://radio.lan"}) == 200
    assert await _status({**headers, "origin": "http://radio.lan:80"}) == 200
    https = {"content-type": "application/json", "host": "radio.lan"}
    assert await _status({**https, "origin": "https://radio.lan:443"}, "https") == 200


async def test_scheme_must_match_request_scheme():
    assert await _status({**_JSON, "origin": "https://radio.lan:8073"}) == 403


async def test_host_and_port_mismatches_rejected():
    assert await _status({**_JSON, "origin": "http://evil.example:8073"}) == 403
    assert await _status({**_JSON, "origin": "http://radio.lan:9000"}) == 403
    assert await _status({**_JSON, "origin": "http://radio.lan"}) == 403  # 80 != 8073


async def test_null_and_malformed_origins_rejected():
    assert await _status({**_JSON, "origin": "null"}) == 403
    assert await _status({**_JSON, "origin": "http://["}) == 403
    assert await _status({**_JSON, "origin": "http://radio.lan:notaport"}) == 403


async def test_non_http_scheme_and_userinfo_rejected():
    assert await _status({**_JSON, "origin": "ftp://radio.lan:8073"}) == 403
    assert await _status({**_JSON, "origin": "http://user@radio.lan:8073"}) == 403


async def test_origin_path_query_fragment_rules():
    assert await _status({**_JSON, "origin": "http://radio.lan:8073/"}) == 200
    assert await _status({**_JSON, "origin": "http://radio.lan:8073/path"}) == 403
    assert await _status({**_JSON, "origin": "http://radio.lan:8073/?q=1"}) == 403
    assert await _status({**_JSON, "origin": "http://radio.lan:8073/#f"}) == 403


async def test_host_header_rules():
    assert await _status({"content-type": "application/json"}) == 400  # missing
    bad = {"content-type": "application/json", "host": "user@radio.lan:8073"}
    assert await _status(bad) == 400  # userinfo in Host
    assert (
        await _status({"content-type": "application/json", "host": "radio.lan/x"})
        == 400
    )
    assert (
        await _status({"content-type": "application/json", "host": "a:notaport"})
        == 400
    )


async def test_ipv6_authority():
    headers = {"content-type": "application/json", "host": "[::1]:8073"}
    assert await _status({**headers, "origin": "http://[::1]:8073"}) == 200
    assert await _status({**headers, "origin": "http://[::2]:8073"}) == 403


async def test_host_hardening_rejects_degenerate_authorities():
    base = {"content-type": "application/json"}
    for host in (
        "radio.lan:",  # trailing colon, empty port
        "radio.lan :8073",  # embedded whitespace
        " radio.lan:8073",  # leading whitespace
        "radio.lan:8073 ",  # trailing whitespace
        "radio.lan\t:8073",  # tab
        "a.com,b.com",  # multiple authorities (comma)
        "a.com b.com",  # multiple authorities (space)
        "radio.lan:80:80",  # double port
        "radio.lan:8073/x",  # path smuggled into Host
        "ra\x01dio.lan",  # control character
    ):
        assert await _status({**base, "host": host}) == 400, repr(host)

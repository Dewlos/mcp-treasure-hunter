"""Tests for RegistryClient HTTP behavior, retries, backoff, 429, timeouts, and JSON errors."""

from __future__ import annotations

import json
import pytest

from mcp_treasure_hunter.client import RawHttpResponse, RegistryClient, RegistryClientError


def _ok_page(names: list[str], next_cursor: str | None = None) -> RawHttpResponse:
    payload: dict = {
        "servers": [
            {
                "server": {
                    "name": name,
                    "version": "1.0.0",
                    "description": f"Server {name}",
                },
                "_meta": {
                    "io.modelcontextprotocol.registry/official": {
                        "status": "active",
                        "isLatest": True,
                    }
                },
            }
            for name in names
        ],
        "metadata": {"count": len(names)},
    }
    if next_cursor is not None:
        payload["metadata"]["nextCursor"] = next_cursor
    return RawHttpResponse(status_code=200, body=json.dumps(payload).encode("utf-8"), headers={})


def test_http_429_respects_retry_after_and_succeeds() -> None:
    calls: list[str] = []
    sleeps: list[float] = []
    responses = [
        RawHttpResponse(status_code=429, body=b"rate limited", headers={"Retry-After": "7"}),
        _ok_page(["io.example/one"]),
    ]

    def transport(url: str, timeout: float, headers: dict[str, str]) -> RawHttpResponse:
        calls.append(url)
        return responses.pop(0)

    client = RegistryClient(
        max_retries=2,
        transport=transport,
        sleep_fn=sleeps.append,
        jitter_fn=lambda a, b: 0.0,
    )
    page = client.fetch_servers_page(limit=10)
    assert len(page.records) == 1
    assert page.records[0].registry_id == "io.example/one"
    assert len(calls) == 2
    assert sleeps == [7.0]
    assert "version=latest" in calls[0]
    assert "limit=10" in calls[0]


def test_http_500_retries_with_backoff_then_succeeds() -> None:
    sleeps: list[float] = []
    responses = [
        RawHttpResponse(status_code=500, body=b"boom", headers={}),
        RawHttpResponse(status_code=500, body=b"boom again", headers={}),
        _ok_page(["io.example/recovered"]),
    ]

    def transport(url: str, timeout: float, headers: dict[str, str]) -> RawHttpResponse:
        return responses.pop(0)

    client = RegistryClient(
        max_retries=3,
        backoff_base=1.0,
        transport=transport,
        sleep_fn=sleeps.append,
        jitter_fn=lambda a, b: 0.1,
    )
    page = client.fetch_servers_page(limit=5)
    assert page.records[0].registry_id == "io.example/recovered"
    assert len(sleeps) == 2
    assert sleeps[0] == pytest.approx(1.1)
    assert sleeps[1] == pytest.approx(2.1)


def test_http_500_stops_after_max_retries() -> None:
    attempts = 0

    def transport(url: str, timeout: float, headers: dict[str, str]) -> RawHttpResponse:
        nonlocal attempts
        attempts += 1
        return RawHttpResponse(status_code=500, body=b"internal error", headers={})

    client = RegistryClient(
        max_retries=2,
        transport=transport,
        sleep_fn=lambda _: None,
        jitter_fn=lambda a, b: 0.0,
    )
    with pytest.raises(RegistryClientError, match="HTTP 500"):
        client.fetch_servers_page(limit=5)
    assert attempts == 3


def test_network_timeout_retries_and_raises() -> None:
    attempts = 0

    def transport(url: str, timeout: float, headers: dict[str, str]) -> RawHttpResponse:
        nonlocal attempts
        attempts += 1
        raise TimeoutError("timed out")

    client = RegistryClient(
        timeout=5.0,
        max_retries=2,
        transport=transport,
        sleep_fn=lambda _: None,
        jitter_fn=lambda a, b: 0.0,
    )
    with pytest.raises(RegistryClientError, match="Network/timeout"):
        client.fetch_servers_page(limit=5)
    assert attempts == 3


def test_malformed_json_raises_without_retry() -> None:
    attempts = 0

    def transport(url: str, timeout: float, headers: dict[str, str]) -> RawHttpResponse:
        nonlocal attempts
        attempts += 1
        return RawHttpResponse(status_code=200, body=b"{not valid json", headers={})

    client = RegistryClient(max_retries=3, transport=transport, sleep_fn=lambda _: None)
    with pytest.raises(RegistryClientError, match="Malformed JSON"):
        client.fetch_servers_page(limit=5)
    assert attempts == 1


def test_invalid_schema_raises_client_error() -> None:
    def transport(url: str, timeout: float, headers: dict[str, str]) -> RawHttpResponse:
        return RawHttpResponse(status_code=200, body=b'{"unexpected": []}', headers={})

    client = RegistryClient(max_retries=1, transport=transport, sleep_fn=lambda _: None)
    with pytest.raises(RegistryClientError, match="Invalid registry payload schema"):
        client.fetch_servers_page(limit=5)

"""Tests for v0.1 server envelope parsing, optional fields, statuses, and auth metadata."""

from __future__ import annotations

import json
import pytest

from mcp_treasure_hunter.models import RegistryParseError, parse_server_envelope, parse_servers_page


def test_missing_optional_fields_remain_none() -> None:
    envelope = {"server": {"name": "io.example/minimal"}}
    record = parse_server_envelope(envelope, api_version="v0.1")

    assert record.registry_id == "io.example/minimal"
    assert record.name == "io.example/minimal"
    assert record.title is None
    assert record.description is None
    assert record.latest_version is None
    assert record.published_at is None
    assert record.updated_at is None
    assert record.registry_status is None
    assert record.is_latest is None
    assert record.repository_url is None
    assert record.website_url is None
    assert record.remotes_json is None
    assert record.packages_json is None
    assert record.auth_metadata_json is None
    assert record.api_version == "v0.1"
    assert json.loads(record.raw_json) == envelope


@pytest.mark.parametrize("status", ["active", "deprecated", "deleted"])
def test_distinguishes_registry_statuses(status: str) -> None:
    envelope = {
        "server": {"name": f"io.example/{status}-srv", "version": "2.0.0"},
        "_meta": {
            "io.modelcontextprotocol.registry/official": {
                "status": status,
                "publishedAt": "2026-01-01T00:00:00Z",
                "updatedAt": "2026-02-01T00:00:00Z",
                "statusChangedAt": "2026-02-01T00:00:00Z",
                "isLatest": True,
            }
        },
    }
    record = parse_server_envelope(envelope, api_version="v0.1")
    assert record.registry_status == status
    assert record.is_latest is True
    assert record.published_at == "2026-01-01T00:00:00Z"


def test_preserves_multiple_remotes_packages_and_auth_metadata() -> None:
    envelope = {
        "server": {
            "name": "io.example/multi",
            "title": "Multi Server",
            "repository": {"url": "https://github.com/example/multi", "source": "github"},
            "websiteUrl": "https://example.com",
            "remotes": [
                {
                    "type": "streamable-http",
                    "url": "https://example.com/mcp",
                    "headers": [{"name": "Authorization", "isSecret": True}],
                },
                {
                    "type": "sse",
                    "url": "https://example.com/sse",
                },
            ],
            "packages": [
                {
                    "registryType": "npm",
                    "identifier": "@example/multi",
                    "version": "1.2.3",
                    "environmentVariables": [{"name": "API_KEY", "isSecret": True}],
                },
                {
                    "registryType": "pypi",
                    "identifier": "example-multi",
                    "version": "1.2.3",
                },
            ],
        }
    }
    record = parse_server_envelope(envelope, api_version="v0.1")
    assert len(json.loads(record.remotes_json or "[]")) == 2
    assert len(json.loads(record.packages_json or "[]")) == 2
    auth = json.loads(record.auth_metadata_json or "{}")
    assert len(auth["remotes"]) == 1
    assert auth["remotes"][0]["headers"][0]["name"] == "Authorization"
    assert len(auth["packages"]) == 1
    assert auth["packages"][0]["environmentVariables"][0]["name"] == "API_KEY"


def test_parse_empty_page_without_next_cursor() -> None:
    page = parse_servers_page({"servers": [], "metadata": {"count": 0}}, api_version="v0.1")
    assert page.records == ()
    assert page.next_cursor is None
    assert page.raw_count == 0


def test_parse_rejects_blank_name() -> None:
    with pytest.raises(RegistryParseError, match="server.name"):
        parse_server_envelope({"server": {"name": "   "}}, api_version="v0.1")

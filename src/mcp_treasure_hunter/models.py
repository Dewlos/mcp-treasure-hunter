"""Data models and pure parsing utilities for Official MCP Registry v0.1 responses."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


class RegistryParseError(ValueError):
    """Raised when an API payload cannot be parsed safely."""


@dataclass(frozen=True)
class ServerRecord:
    """Normalized representation of a single MCP Registry server entry.

    Missing optional fields remain None; values are never fabricated.
    """

    registry_id: str
    name: str
    title: str | None
    description: str | None
    latest_version: str | None
    published_at: str | None
    updated_at: str | None
    status_changed_at: str | None
    registry_status: str | None
    is_latest: bool | None
    repository_url: str | None
    repository_json: str | None
    website_url: str | None
    remotes_json: str | None
    packages_json: str | None
    auth_metadata_json: str | None
    schema_url: str | None
    api_version: str
    raw_json: str


@dataclass(frozen=True)
class RegistryPage:
    """One decoded page returned by GET /v0.1/servers."""

    records: tuple[ServerRecord, ...]
    next_cursor: str | None
    raw_count: int


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _opt_json(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _extract_auth_metadata(server: dict[str, Any]) -> str | None:
    """Extract authentication-relevant declarations without fabricating values.

    Inspects remote headers/variables and package environmentVariables/headers
    (when supplied) as well as any explicit `auth` field.
    """
    auth_info: dict[str, Any] = {}

    if "auth" in server and server["auth"] is not None:
        auth_info["server_auth"] = server["auth"]

    remote_auth: list[dict[str, Any]] = []
    remotes = server.get("remotes")
    if isinstance(remotes, list):
        for idx, remote in enumerate(remotes):
            if not isinstance(remote, dict):
                continue
            entry: dict[str, Any] = {}
            if remote.get("headers"):
                entry["headers"] = remote["headers"]
            if remote.get("variables"):
                entry["variables"] = remote["variables"]
            if remote.get("auth"):
                entry["auth"] = remote["auth"]
            if entry:
                entry["index"] = idx
                if "url" in remote:
                    entry["url"] = remote["url"]
                remote_auth.append(entry)
    if remote_auth:
        auth_info["remotes"] = remote_auth

    package_auth: list[dict[str, Any]] = []
    packages = server.get("packages")
    if isinstance(packages, list):
        for idx, pkg in enumerate(packages):
            if not isinstance(pkg, dict):
                continue
            entry = {}
            if pkg.get("environmentVariables"):
                entry["environmentVariables"] = pkg["environmentVariables"]
            if pkg.get("headers"):
                entry["headers"] = pkg["headers"]
            if pkg.get("auth"):
                entry["auth"] = pkg["auth"]
            if entry:
                entry["index"] = idx
                if "identifier" in pkg:
                    entry["identifier"] = pkg["identifier"]
                package_auth.append(entry)
    if package_auth:
        auth_info["packages"] = package_auth

    if not auth_info:
        return None
    return json.dumps(auth_info, ensure_ascii=False, sort_keys=True)


def parse_server_envelope(envelope: Any, api_version: str) -> ServerRecord:
    """Parse one element from `servers` array in a v0.1 response.

    Supports the official v0.1 envelope shape:
        {"server": {...}, "_meta": {"io.modelcontextprotocol.registry/official": {...}}}
    """
    if not isinstance(envelope, dict):
        raise RegistryParseError("Server entry must be a JSON object")

    server = envelope.get("server")
    if not isinstance(server, dict):
        raise RegistryParseError("Server entry is missing object field 'server'")

    raw_name = server.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise RegistryParseError("Server entry is missing non-empty string 'server.name'")

    meta = envelope.get("_meta")
    official_meta: dict[str, Any] = {}
    if isinstance(meta, dict):
        candidate = meta.get("io.modelcontextprotocol.registry/official")
        if isinstance(candidate, dict):
            official_meta = candidate

    repository = server.get("repository")
    repository_url: str | None = None
    repository_json: str | None = None
    if isinstance(repository, dict):
        repository_url = _opt_str(repository.get("url"))
        repository_json = _opt_json(repository)
    elif repository is not None:
        repository_json = _opt_json(repository)

    is_latest_raw = official_meta.get("isLatest")
    is_latest: bool | None = is_latest_raw if isinstance(is_latest_raw, bool) else None

    return ServerRecord(
        registry_id=raw_name,
        name=raw_name,
        title=_opt_str(server.get("title")),
        description=_opt_str(server.get("description")),
        latest_version=_opt_str(server.get("version")),
        published_at=_opt_str(official_meta.get("publishedAt")),
        updated_at=_opt_str(official_meta.get("updatedAt")),
        status_changed_at=_opt_str(official_meta.get("statusChangedAt")),
        registry_status=_opt_str(official_meta.get("status")),
        is_latest=is_latest,
        repository_url=repository_url,
        repository_json=repository_json,
        website_url=_opt_str(server.get("websiteUrl")),
        remotes_json=_opt_json(server.get("remotes")),
        packages_json=_opt_json(server.get("packages")),
        auth_metadata_json=_extract_auth_metadata(server),
        schema_url=_opt_str(server.get("$schema")),
        api_version=api_version,
        raw_json=json.dumps(envelope, ensure_ascii=False, sort_keys=True),
    )


def parse_servers_page(payload: Any, api_version: str) -> RegistryPage:
    """Parse a full `GET /v0.1/servers` JSON response payload."""
    if not isinstance(payload, dict):
        raise RegistryParseError("API response root must be a JSON object")

    servers = payload.get("servers")
    if servers is None:
        raise RegistryParseError("API response is missing 'servers' array")
    if not isinstance(servers, list):
        raise RegistryParseError("API response field 'servers' must be a list")

    metadata = payload.get("metadata")
    if metadata is not None and not isinstance(metadata, dict):
        raise RegistryParseError("API response field 'metadata' must be an object when present")

    next_cursor: str | None = None
    if isinstance(metadata, dict):
        raw_cursor = metadata.get("nextCursor")
        if raw_cursor is not None:
            if not isinstance(raw_cursor, str):
                raise RegistryParseError("API response field 'metadata.nextCursor' must be a string")
            next_cursor = raw_cursor if raw_cursor != "" else None

    records = tuple(parse_server_envelope(item, api_version=api_version) for item in servers)
    return RegistryPage(records=records, next_cursor=next_cursor, raw_count=len(servers))

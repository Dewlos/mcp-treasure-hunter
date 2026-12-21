"""Offline tests for Milestone 3B community statistics and historical observations."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping

from mcp_treasure_hunter.community import CommunityStore, HttpResult
from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.models import parse_server_envelope


def _resp(obj: dict, status: int = 200, headers: dict[str, str] | None = None) -> HttpResult:
    return HttpResult(status_code=status, body=json.dumps(obj).encode("utf-8"), headers=headers or {})


def _seed(db: InventoryDatabase, name: str, repo: str | None = None, packages: list | None = None) -> None:
    db.create_run("run-cm", api_version="v0.1", base_url="https://example.test", page_limit=10)
    srv: dict = {"name": name, "version": "1.0.0"}
    if repo:
        srv["repository"] = {"url": repo}
    if packages:
        srv["packages"] = packages
    rec = parse_server_envelope(
        {"server": srv, "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}}},
        api_version="v0.1",
    )
    db.commit_page("run-cm", 1, None, None, [rec], [])


def test_github_and_npm_snapshots_and_history(tmp_path: Path) -> None:
    recent_ts = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat().replace("+00:00", "Z")

    def http_get(url: str, headers: Mapping[str, str], timeout: float) -> HttpResult:
        if url.endswith("/releases/latest"):
            return _resp({"tag_name": "v1.2.0", "published_at": recent_ts})
        if "api.github.com/repos/" in url:
            return _resp(
                {
                    "stargazers_count": 120,
                    "forks_count": 15,
                    "subscribers_count": 8,
                    "open_issues_count": 3,
                    "has_discussions": True,
                    "pushed_at": recent_ts,
                    "archived": False,
                    "license": {"spdx_id": "MIT"},
                }
            )
        if "registry.npmjs.org/" in url:
            return _resp({"dist-tags": {"latest": "1.2.0"}, "versions": {"1.0.0": {}, "1.2.0": {}}, "license": "MIT"})
        if "api.npmjs.org/downloads/point/last-month/" in url:
            return _resp({"downloads": 4500})
        raise AssertionError(f"Unexpected URL: {url}")

    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed(
            db,
            "io.example/pop",
            repo="https://github.com/example/pop",
            packages=[{"registryType": "npm", "identifier": "@example/pop"}],
        )
        store = CommunityStore(db, http_get=http_get)
        res = store.fetch_all_for_server("io.example/pop")
        assert res["snapshots_recorded"] == 2

        gh = [s for s in res["snapshots"] if s["source_type"] == "github"][0]
        assert gh["stars"] == 120
        assert gh["forks"] == 15
        assert gh["has_discussions"] == 1
        assert gh["latest_release_tag"] == "v1.2.0"
        assert gh["verification_status"] == "verified_recent_activity"
        assert "not proof of safety" in gh["notes"]

        npm = [s for s in res["snapshots"] if s["source_type"] == "npm"][0]
        assert npm["package_downloads_monthly"] == 4500
        assert npm["package_version_count"] == 2
        assert "not proof of safety" in npm["notes"]

        # Second fetch appends historical observations instead of overwriting
        store.fetch_all_for_server("io.example/pop", include_release=False, include_downloads=False)
        hist = store.get_history("io.example/pop")
        assert len(hist) == 4


def test_old_commit_and_rate_limit_and_references(tmp_path: Path) -> None:
    old_ts = (datetime.now(timezone.utc) - timedelta(days=365)).isoformat().replace("+00:00", "Z")
    mode = {"rate_limit": False}

    def http_get(url: str, headers: Mapping[str, str], timeout: float) -> HttpResult:
        if mode["rate_limit"]:
            return _resp({}, status=429, headers={"retry-after": "60"})
        return _resp({"stargazers_count": 5, "forks_count": 1, "pushed_at": old_ts, "archived": False})

    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed(db, "io.example/quiet", repo="https://github.com/example/quiet")
        store = CommunityStore(db, http_get=http_get)

        s1 = store.fetch_all_for_server("io.example/quiet", include_release=False)["snapshots"][0]
        assert s1["verification_status"] == "not_necessarily_abandoned"

        mode["rate_limit"] = True
        s2 = store.fetch_all_for_server("io.example/quiet", include_release=False)["snapshots"][0]
        assert s2["verification_status"] == "rate_limited"

        ref = store.add_reference(
            "io.example/quiet",
            "https://example.test/discussion/42",
            "user_discussion",
            "Helpful thread comparing setup steps.",
        )
        assert ref["source_type"] == "user_discussion"
        assert len(store.list_references("io.example/quiet")) == 1


def test_default_pacing_and_per_host_cooldown_and_github_403_ratelimit(tmp_path: Path) -> None:
    calls: list[str] = []
    sleeps: list[float] = []
    now_box = [100.0]

    def clock() -> float:
        return now_box[0]

    def sleep_fn(seconds: float) -> None:
        sleeps.append(seconds)
        now_box[0] += seconds

    def http_get(url: str, headers: Mapping[str, str], timeout: float) -> HttpResult:
        calls.append(url)
        if "api.github.com" in url:
            if len(calls) == 1:
                return _resp({"stargazers_count": 1, "forks_count": 0, "pushed_at": "2026-12-20T00:00:00Z"})
            # Second GitHub call hits GitHub's 403 x-ratelimit-remaining: 0
            return _resp(
                {},
                status=403,
                headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 120)},
            )
        if "registry.npmjs.org" in url:
            return _resp({"dist-tags": {"latest": "1.0.0"}, "versions": {"1.0.0": {}}})
        raise AssertionError(f"Unexpected URL: {url}")

    import time

    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed(
            db,
            "io.example/rl",
            repo="https://github.com/example/rl",
            packages=[{"registryType": "npm", "identifier": "@example/rl"}],
        )
        # Default min_request_interval is 0.5s
        store = CommunityStore(db, http_get=http_get, sleep_fn=sleep_fn, clock_fn=clock)
        assert store.min_request_interval == 0.5

        # First call succeeds (repo) and second call (/releases/latest) sleeps 0.5s then hits 403 rate limit
        s1 = store.fetch_github_snapshot(
            {"registry_id": "io.example/rl", "repository_url": "https://github.com/example/rl"},
            include_release=True,
        )
        assert s1["verification_status"] == "verified_recent_activity"
        assert sleeps == [0.5]
        assert len(calls) == 2

        # Next GitHub call is SHORT-CIRCUITED by local cooldown (no extra network call!)
        s2 = store.fetch_github_snapshot(
            {"registry_id": "io.example/rl", "repository_url": "https://github.com/example/rl"},
            include_release=False,
        )
        assert s2["verification_status"] == "rate_limited"
        assert "local cooldown active" in s2["notes"]
        assert len(calls) == 2  # still 2!

        # Different host (registry.npmjs.org) is NOT blocked by GitHub's cooldown
        npm_snaps = store.fetch_package_snapshots(
            {"registry_id": "io.example/rl", "packages_json": json.dumps([{"registryType": "npm", "identifier": "@example/rl"}])},
            include_downloads=False,
        )
        assert npm_snaps[0]["verification_status"] == "verified_package_metadata"
        assert len(calls) == 3


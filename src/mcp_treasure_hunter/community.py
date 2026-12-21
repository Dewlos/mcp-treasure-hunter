"""Milestone 3B: Read-only, rate-limited community statistics & historical observations.

Collects observable community signals without executing untrusted servers,
sending user secrets, or claiming popularity proves safety:
- GitHub stars, forks, watchers, open issues, discussions enabled, latest release, push date
- npm / PyPI package metadata and optional npm monthly downloads
- Community feedback references (links + source type + notes)
- Append-only historical snapshots with explicit source timestamps
"""

from __future__ import annotations

import email.utils
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from mcp_treasure_hunter import __version__
from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso

GITHUB_REPO_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:/.*)?$",
    re.IGNORECASE,
)

COMMUNITY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS community_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    source_type TEXT NOT NULL CHECK (source_type IN ('github', 'npm', 'pypi')),
    source_url TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    verification_status TEXT NOT NULL,
    stars INTEGER,
    forks INTEGER,
    watchers INTEGER,
    open_issues INTEGER,
    has_discussions INTEGER,
    latest_release_tag TEXT,
    latest_release_at TEXT,
    pushed_at TEXT,
    archived INTEGER,
    license_spdx TEXT,
    package_name TEXT,
    package_latest_version TEXT,
    package_version_count INTEGER,
    package_downloads_monthly INTEGER,
    notes TEXT,
    raw_json TEXT
);

CREATE TABLE IF NOT EXISTS community_references (
    reference_id TEXT PRIMARY KEY,
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    source_url TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN (
        'independent_review', 'maintainer_statement', 'user_discussion',
        'documentation', 'blog_post', 'other'
    )),
    summary TEXT NOT NULL,
    observed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_comm_snap_registry ON community_snapshots(registry_id, observed_at);
CREATE INDEX IF NOT EXISTS idx_comm_ref_registry ON community_references(registry_id, observed_at);
"""


@dataclass(frozen=True)
class HttpResult:
    status_code: int
    body: bytes
    headers: Mapping[str, str]


HttpGet = Callable[[str, Mapping[str, str], float], HttpResult]


def default_http_get(url: str, headers: Mapping[str, str], timeout: float) -> HttpResult:
    req = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return HttpResult(
                status_code=int(resp.getcode()),
                body=resp.read(),
                headers={k.lower(): v for k, v in resp.headers.items()},
            )
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp is not None else b""
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return HttpResult(status_code=int(exc.code), body=body, headers=hdrs)


def _parse_github_slug(url: str | None) -> tuple[str, str] | None:
    if not url:
        return None
    m = GITHUB_REPO_RE.match(url.strip())
    return (m.group(1), m.group(2)) if m else None


def _is_recent(ts: str | None, days: int = 180) -> bool | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).days <= days
    except ValueError:
        return None


def _extract_packages(server_row: Mapping[str, Any]) -> list[dict[str, str]]:
    raw = server_row.get("packages_json")
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    out: list[dict[str, str]] = []
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            rt = str(item.get("registryType") or "").strip().lower()
            ident = str(item.get("identifier") or "").strip()
            if rt in ("npm", "pypi") and ident:
                out.append({"registry_type": rt, "identifier": ident})
    return out


def _parse_retry_after_seconds(headers: Mapping[str, str], now_epoch: float | None = None) -> float | None:
    """Parse Retry-After, RateLimit-Reset, or GitHub x-ratelimit-reset headers."""
    lower = {k.lower(): v.strip() for k, v in headers.items()}
    now_ts = time.time() if now_epoch is None else now_epoch

    retry_after = lower.get("retry-after")
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            try:
                dt = email.utils.parsedate_to_datetime(retry_after)
                return max(0.0, dt.timestamp() - now_ts)
            except (TypeError, ValueError, OverflowError):
                pass

    # GitHub sends Unix epoch seconds in x-ratelimit-reset
    gh_reset = lower.get("x-ratelimit-reset")
    if gh_reset:
        try:
            return max(0.0, float(gh_reset) - now_ts)
        except ValueError:
            pass

    # IETF draft RateLimit-Reset is delta seconds
    rl_reset = lower.get("ratelimit-reset")
    if rl_reset:
        try:
            return max(0.0, float(rl_reset))
        except ValueError:
            pass

    return None


def _is_rate_limited(status_code: int, headers: Mapping[str, str]) -> bool:
    if status_code == 429:
        return True
    if status_code == 403:
        lower = {k.lower(): v.strip() for k, v in headers.items()}
        if lower.get("x-ratelimit-remaining") == "0" or lower.get("ratelimit-remaining") == "0":
            return True
    return False


class CommunityStore:
    """Append-only storage & read-only fetchers for community statistics."""

    DEFAULT_COOLDOWN_SECONDS = 60.0

    def __init__(
        self,
        db: InventoryDatabase,
        http_get: HttpGet | None = None,
        timeout: float = 15.0,
        min_request_interval: float = 0.5,
        max_cooldown_seconds: float = 300.0,
        sleep_fn: Callable[[float], None] | None = None,
        clock_fn: Callable[[], float] | None = None,
    ) -> None:
        self.db = db
        self.conn = db.conn
        self._get = http_get or default_http_get
        self.timeout = timeout
        self.min_request_interval = max(0.0, min_request_interval)
        self.max_cooldown_seconds = max(0.0, max_cooldown_seconds)
        self._sleep = sleep_fn or time.sleep
        self._clock = clock_fn or time.monotonic
        self._last_request_by_host: dict[str, float] = {}
        self._host_cooldowns: dict[str, float] = {}
        self.initialize()

    def initialize(self) -> None:
        self.conn.executescript(COMMUNITY_SCHEMA_SQL)
        self.conn.commit()

    def _rate_limited_get(self, url: str, headers: Mapping[str, str]) -> HttpResult:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        now = self._clock()

        # Fail fast without hitting the network if this host is currently rate-limited.
        cooldown_until = self._host_cooldowns.get(host, 0.0)
        if cooldown_until > now:
            remaining = max(0.0, cooldown_until - now)
            return HttpResult(
                status_code=429,
                body=b"",
                headers={"retry-after": f"{remaining:.1f}", "x-local-cooldown": "1"},
            )

        if self.min_request_interval > 0 and host in self._last_request_by_host:
            elapsed = now - self._last_request_by_host[host]
            if elapsed < self.min_request_interval:
                self._sleep(self.min_request_interval - elapsed)
                now = self._clock()

        self._last_request_by_host[host] = now
        resp = self._get(url, headers, self.timeout)

        if _is_rate_limited(resp.status_code, resp.headers):
            wait = _parse_retry_after_seconds(resp.headers)
            if wait is None:
                wait = self.DEFAULT_COOLDOWN_SECONDS
            capped_wait = min(max(wait, 0.0), self.max_cooldown_seconds)
            self._host_cooldowns[host] = self._clock() + capped_wait

        return resp

    def _insert_snapshot(self, row: dict[str, Any]) -> dict[str, Any]:
        sid = f"cs-{uuid.uuid4().hex[:12]}"
        obs = row.get("observed_at") or utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO community_snapshots (
                    snapshot_id, registry_id, source_type, source_url, observed_at,
                    verification_status, stars, forks, watchers, open_issues,
                    has_discussions, latest_release_tag, latest_release_at,
                    pushed_at, archived, license_spdx, package_name,
                    package_latest_version, package_version_count,
                    package_downloads_monthly, notes, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    row["registry_id"],
                    row["source_type"],
                    row["source_url"],
                    obs,
                    row["verification_status"],
                    row.get("stars"),
                    row.get("forks"),
                    row.get("watchers"),
                    row.get("open_issues"),
                    row.get("has_discussions"),
                    row.get("latest_release_tag"),
                    row.get("latest_release_at"),
                    row.get("pushed_at"),
                    row.get("archived"),
                    row.get("license_spdx"),
                    row.get("package_name"),
                    row.get("package_latest_version"),
                    row.get("package_version_count"),
                    row.get("package_downloads_monthly"),
                    row.get("notes"),
                    row.get("raw_json"),
                ),
            )
        out = dict(row)
        out["snapshot_id"] = sid
        out["observed_at"] = obs
        return out

    def fetch_github_snapshot(self, server_row: Mapping[str, Any], include_release: bool = True) -> dict[str, Any]:
        rid = str(server_row["registry_id"])
        repo_url = server_row.get("repository_url")
        slug = _parse_github_slug(repo_url)
        if slug is None:
            return self._insert_snapshot(
                {
                    "registry_id": rid,
                    "source_type": "github",
                    "source_url": repo_url or "urn:mcp-treasure-hunter:no-github-repo",
                    "verification_status": "not_verified",
                    "notes": "No parseable GitHub repository URL declared.",
                }
            )

        owner, repo = slug
        api_url = f"https://api.github.com/repos/{owner}/{repo}"
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"mcp-treasure-hunter/{__version__}",
        }
        try:
            resp = self._rate_limited_get(api_url, headers)
        except Exception as exc:
            return self._insert_snapshot(
                {
                    "registry_id": rid,
                    "source_type": "github",
                    "source_url": api_url,
                    "verification_status": "not_verified",
                    "notes": f"Network/timeout error while fetching GitHub stats: {exc}",
                }
            )

        if _is_rate_limited(resp.status_code, resp.headers):
            retry_after = _parse_retry_after_seconds(resp.headers)
            local_cd = " (local cooldown active)" if resp.headers.get("x-local-cooldown") else ""
            return self._insert_snapshot(
                {
                    "registry_id": rid,
                    "source_type": "github",
                    "source_url": api_url,
                    "verification_status": "rate_limited",
                    "notes": (
                        f"GitHub API rate-limited (HTTP {resp.status_code}, "
                        f"Retry-After={retry_after}){local_cd}."
                    ),
                }
            )

        if resp.status_code != 200:
            return self._insert_snapshot(
                {
                    "registry_id": rid,
                    "source_type": "github",
                    "source_url": api_url,
                    "verification_status": "not_verified",
                    "notes": f"GitHub API returned HTTP {resp.status_code}; stats could not be verified.",
                }
            )

        data = json.loads(resp.body.decode("utf-8"))
        archived = 1 if data.get("archived") else 0
        pushed_at = data.get("pushed_at")
        recent = _is_recent(pushed_at, days=180)
        if archived:
            ver_status = "verified_archived"
            activity_note = "Repository is archived on GitHub."
        elif recent is True:
            ver_status = "verified_recent_activity"
            activity_note = f"Evidence of recent repository activity (pushed_at={pushed_at})."
        elif recent is False:
            ver_status = "not_necessarily_abandoned"
            activity_note = f"No commits within 180 days (pushed_at={pushed_at}); not necessarily abandoned."
        else:
            ver_status = "verified_metadata"
            activity_note = "Push timestamp unavailable."

        release_tag: str | None = None
        release_at: str | None = None
        if include_release:
            rel_url = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
            try:
                rel_resp = self._rate_limited_get(rel_url, headers)
                if rel_resp.status_code == 200:
                    rel_data = json.loads(rel_resp.body.decode("utf-8"))
                    release_tag = rel_data.get("tag_name")
                    release_at = rel_data.get("published_at")
            except Exception:
                pass

        lic = data.get("license")
        license_spdx = lic.get("spdx_id") if isinstance(lic, dict) else None
        has_discussions = None if data.get("has_discussions") is None else (1 if data.get("has_discussions") else 0)

        return self._insert_snapshot(
            {
                "registry_id": rid,
                "source_type": "github",
                "source_url": api_url,
                "verification_status": ver_status,
                "stars": data.get("stargazers_count"),
                "forks": data.get("forks_count"),
                "watchers": data.get("subscribers_count") or data.get("watchers_count"),
                "open_issues": data.get("open_issues_count"),
                "has_discussions": has_discussions,
                "latest_release_tag": release_tag,
                "latest_release_at": release_at,
                "pushed_at": pushed_at,
                "archived": archived,
                "license_spdx": license_spdx,
                "notes": f"{activity_note} Stars/forks are popularity signals only, not proof of safety.",
                "raw_json": resp.body.decode("utf-8", errors="replace"),
            }
        )

    def fetch_package_snapshots(
        self,
        server_row: Mapping[str, Any],
        include_downloads: bool = True,
    ) -> list[dict[str, Any]]:
        rid = str(server_row["registry_id"])
        pkgs = _extract_packages(server_row)
        if not pkgs:
            return []

        snapshots: list[dict[str, Any]] = []
        headers = {"Accept": "application/json", "User-Agent": f"mcp-treasure-hunter/{__version__}"}
        for pkg in pkgs:
            rt = pkg["registry_type"]
            ident = pkg["identifier"]
            if rt == "npm":
                encoded = urllib.parse.quote(ident, safe="@/")
                meta_url = f"https://registry.npmjs.org/{encoded}"
            else:
                encoded = urllib.parse.quote(ident, safe="")
                meta_url = f"https://pypi.org/pypi/{encoded}/json"

            try:
                resp = self._rate_limited_get(meta_url, headers)
            except Exception as exc:
                snapshots.append(
                    self._insert_snapshot(
                        {
                            "registry_id": rid,
                            "source_type": rt,
                            "source_url": meta_url,
                            "verification_status": "not_verified",
                            "package_name": ident,
                            "notes": f"Network/timeout error while fetching {rt} metadata: {exc}",
                        }
                    )
                )
                continue

            if _is_rate_limited(resp.status_code, resp.headers):
                retry_after = _parse_retry_after_seconds(resp.headers)
                local_cd = " (local cooldown active)" if resp.headers.get("x-local-cooldown") else ""
                snapshots.append(
                    self._insert_snapshot(
                        {
                            "registry_id": rid,
                            "source_type": rt,
                            "source_url": meta_url,
                            "verification_status": "rate_limited",
                            "package_name": ident,
                            "notes": f"{rt} API rate-limited (HTTP {resp.status_code}, Retry-After={retry_after}){local_cd}.",
                        }
                    )
                )
                continue

            if resp.status_code != 200:
                snapshots.append(
                    self._insert_snapshot(
                        {
                            "registry_id": rid,
                            "source_type": rt,
                            "source_url": meta_url,
                            "verification_status": "not_verified",
                            "package_name": ident,
                            "notes": f"{rt} returned HTTP {resp.status_code}; package metadata not verified.",
                        }
                    )
                )
                continue

            data = json.loads(resp.body.decode("utf-8"))
            downloads_monthly: int | None = None
            if rt == "npm":
                latest_ver = (data.get("dist-tags") or {}).get("latest")
                ver_count = len(data.get("versions") or {})
                license_val = data.get("license")
                if include_downloads:
                    dl_url = f"https://api.npmjs.org/downloads/point/last-month/{encoded}"
                    try:
                        dl_resp = self._rate_limited_get(dl_url, headers)
                        if dl_resp.status_code == 200:
                            dl_data = json.loads(dl_resp.body.decode("utf-8"))
                            if isinstance(dl_data.get("downloads"), int):
                                downloads_monthly = dl_data["downloads"]
                    except Exception:
                        pass
            else:
                info = data.get("info") or {}
                latest_ver = info.get("version")
                ver_count = len(data.get("releases") or {})
                license_val = info.get("license")

            snapshots.append(
                self._insert_snapshot(
                    {
                        "registry_id": rid,
                        "source_type": rt,
                        "source_url": meta_url,
                        "verification_status": "verified_package_metadata",
                        "license_spdx": str(license_val) if license_val else None,
                        "package_name": ident,
                        "package_latest_version": str(latest_ver) if latest_ver else None,
                        "package_version_count": ver_count,
                        "package_downloads_monthly": downloads_monthly,
                        "notes": "Package availability and download counts are popularity signals only, not proof of safety.",
                        "raw_json": resp.body.decode("utf-8", errors="replace"),
                    }
                )
            )
        return snapshots

    def fetch_all_for_server(
        self,
        registry_id: str,
        include_release: bool = True,
        include_downloads: bool = True,
    ) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM servers WHERE registry_id = ?", (registry_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown registry_id: {registry_id}")
        server_dict = dict(row)
        snaps: list[dict[str, Any]] = []
        snaps.append(self.fetch_github_snapshot(server_dict, include_release=include_release))
        snaps.extend(self.fetch_package_snapshots(server_dict, include_downloads=include_downloads))
        return {
            "registry_id": registry_id,
            "snapshots_recorded": len(snaps),
            "snapshots": snaps,
        }

    def get_history(self, registry_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM community_snapshots
            WHERE registry_id = ?
            ORDER BY observed_at DESC, rowid DESC
            """,
            (registry_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_reference(
        self,
        registry_id: str,
        source_url: str,
        source_type: str,
        summary: str,
    ) -> dict[str, Any]:
        valid_types = (
            "independent_review",
            "maintainer_statement",
            "user_discussion",
            "documentation",
            "blog_post",
            "other",
        )
        if source_type not in valid_types:
            raise ValueError(f"Invalid source_type: {source_type}")
        ref_id = f"cref-{uuid.uuid4().hex[:12]}"
        obs = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO community_references (
                    reference_id, registry_id, source_url, source_type, summary, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (ref_id, registry_id, source_url, source_type, summary, obs),
            )
        return {
            "reference_id": ref_id,
            "registry_id": registry_id,
            "source_url": source_url,
            "source_type": source_type,
            "summary": summary,
            "observed_at": obs,
        }

    def list_references(self, registry_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM community_references
            WHERE registry_id = ?
            ORDER BY observed_at DESC, rowid DESC
            """,
            (registry_id,),
        ).fetchall()
        return [dict(r) for r in rows]

"""Milestone 04: Platform and Data Type classification.

Additive, deterministic, offline classification of where a server runs
(packaging/runtime, transport, integration platform) and what kinds of data
it handles. Independent of personal profiles, labels, tags, and notes.

Structured registry metadata (``packages_json`` / ``remotes_json``) is used
first (confidence 1.0). Text rules are lower-confidence and always record the
matched text as evidence. Servers with no match simply have no rows.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso

PLATFORM_RULE_VERSION = "platforms-v1.0"
DATATYPE_RULE_VERSION = "datatypes-v1.0"

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
PLATFORM_KINDS = ("runtime", "transport", "integration")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS platform_types (
    platform_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('runtime', 'transport', 'integration')),
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS server_platform_assignments (
    source_id TEXT NOT NULL DEFAULT 'official',
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    platform_id TEXT NOT NULL REFERENCES platform_types(platform_id),
    rule_version TEXT NOT NULL,
    confidence REAL,
    evidence TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    PRIMARY KEY (source_id, registry_id, platform_id, rule_version)
);
CREATE INDEX IF NOT EXISTS idx_plat_assign_type ON server_platform_assignments(platform_id);
CREATE INDEX IF NOT EXISTS idx_plat_assign_server ON server_platform_assignments(registry_id);

CREATE TABLE IF NOT EXISTS data_types (
    data_type_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS server_data_type_assignments (
    source_id TEXT NOT NULL DEFAULT 'official',
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    data_type_id TEXT NOT NULL REFERENCES data_types(data_type_id),
    rule_version TEXT NOT NULL,
    confidence REAL,
    evidence TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    PRIMARY KEY (source_id, registry_id, data_type_id, rule_version)
);
CREATE INDEX IF NOT EXISTS idx_dt_assign_type ON server_data_type_assignments(data_type_id);
CREATE INDEX IF NOT EXISTS idx_dt_assign_server ON server_data_type_assignments(registry_id);
"""

# (platform_id, kind, display_name, description)
DEFAULT_PLATFORMS: list[tuple[str, str, str, str]] = [
    ("npm", "runtime", "npm", "Distributed as an npm package."),
    ("pypi", "runtime", "PyPI", "Distributed as a Python (PyPI) package."),
    ("oci-docker", "runtime", "OCI / Docker", "Distributed as an OCI/Docker container image."),
    ("stdio", "transport", "stdio", "Local standard-input/output transport."),
    ("sse", "transport", "SSE", "Server-Sent Events transport."),
    ("streamable-http", "transport", "Streamable HTTP", "Streamable HTTP transport."),
    ("github", "integration", "GitHub", "References GitHub."),
    ("gitlab", "integration", "GitLab", "References GitLab."),
    ("slack", "integration", "Slack", "References Slack."),
    ("discord", "integration", "Discord", "References Discord."),
    ("telegram", "integration", "Telegram", "References Telegram."),
    ("notion", "integration", "Notion", "References Notion."),
    ("jira", "integration", "Jira / Atlassian", "References Jira, Confluence, or Atlassian."),
    ("linear", "integration", "Linear", "References Linear."),
    ("google-workspace", "integration", "Google Workspace", "References Gmail, Drive, Docs, Sheets, or Calendar."),
    ("google-cloud", "integration", "Google Cloud", "References Google Cloud, GCP, or BigQuery."),
    ("aws", "integration", "AWS", "References Amazon Web Services."),
    ("azure", "integration", "Microsoft Azure", "References Microsoft Azure."),
    ("cloudflare", "integration", "Cloudflare", "References Cloudflare."),
    ("supabase", "integration", "Supabase", "References Supabase."),
    ("firebase", "integration", "Firebase", "References Firebase."),
    ("stripe", "integration", "Stripe", "References Stripe."),
    ("shopify", "integration", "Shopify", "References Shopify."),
    ("salesforce", "integration", "Salesforce", "References Salesforce."),
    ("hubspot", "integration", "HubSpot", "References HubSpot."),
    ("airtable", "integration", "Airtable", "References Airtable."),
    ("figma", "integration", "Figma", "References Figma."),
    ("twilio", "integration", "Twilio", "References Twilio."),
    ("zendesk", "integration", "Zendesk", "References Zendesk."),
    ("windows", "integration", "Windows", "References the Windows operating system."),
    ("macos", "integration", "macOS", "References the macOS operating system."),
    ("linux", "integration", "Linux", "References the Linux operating system."),
    ("android", "integration", "Android", "References Android."),
    ("ios", "integration", "iOS", "References iOS or iPadOS."),
]

# (data_type_id, display_name, description)
DEFAULT_DATA_TYPES: list[tuple[str, str, str]] = [
    ("json", "JSON", "JSON documents and payloads."),
    ("markdown", "Markdown", "Markdown text."),
    ("sql", "SQL", "SQL databases and queries."),
    ("pdf", "PDF", "PDF documents."),
    ("csv", "CSV", "CSV / tabular text."),
    ("html", "HTML", "HTML pages."),
    ("audio", "Audio", "Audio, speech, and music."),
    ("video", "Video", "Video content."),
    ("images", "Images", "Images and photos."),
    ("3d-models", "3D Models", "3D models, meshes, and CAD."),
    ("geospatial", "Geospatial", "Maps, GIS, and geographic data."),
    ("time-series", "Time Series", "Time-series and market/metric series."),
]

_STRUCT_CONF = 1.0

# Text rules: (platform_id, regex, confidence). Matched against name/title/description only
# (never repository URLs, so every GitHub-hosted server is not tagged "github").
_P = lambda *words: r"\b(?:" + "|".join(words) + r")\b"  # noqa: E731
PLATFORM_TEXT_RULES: list[tuple[str, str, float]] = [
    ("github", _P("github"), 0.6),
    ("gitlab", _P("gitlab"), 0.6),
    ("slack", _P("slack"), 0.6),
    ("discord", _P("discord"), 0.6),
    ("telegram", _P("telegram"), 0.6),
    ("notion", _P("notion"), 0.6),
    ("jira", _P("jira", "confluence", "atlassian"), 0.6),
    ("linear", r"\blinear (?:app|issues?|api|workspace|mcp)\b|\blinear\.app\b", 0.6),
    ("google-workspace", _P("gmail", "google drive", "google docs", "google sheets", "google calendar", "google workspace"), 0.6),
    ("google-cloud", _P("google cloud", "gcp", "bigquery"), 0.6),
    ("aws", _P("aws", "amazon web services", "s3", "dynamodb", "lambda"), 0.6),
    ("azure", _P("azure"), 0.6),
    ("cloudflare", _P("cloudflare"), 0.6),
    ("supabase", _P("supabase"), 0.6),
    ("firebase", _P("firebase", "firestore"), 0.6),
    ("stripe", _P("stripe"), 0.6),
    ("shopify", _P("shopify"), 0.6),
    ("salesforce", _P("salesforce"), 0.6),
    ("hubspot", _P("hubspot"), 0.6),
    ("airtable", _P("airtable"), 0.6),
    ("figma", _P("figma"), 0.6),
    ("twilio", _P("twilio"), 0.6),
    ("zendesk", _P("zendesk"), 0.6),
    ("windows", r"\b(?:microsoft windows|windows (?:10|11|server|desktop|os)|win32|powershell)\b", 0.6),
    ("macos", r"\b(?:macos|mac os(?: x)?|osx|os x|applescript)\b", 0.6),
    ("linux", _P("linux", "ubuntu", "debian"), 0.6),
    ("android", _P("android", "adb"), 0.6),
    ("ios", r"(?-i:\b(?:iOS|iPadOS)\b)", 0.6),
]

# (data_type_id, regex, confidence, optional strip-regex applied before matching)
DATATYPE_TEXT_RULES: list[tuple[str, str, float, str | None]] = [
    ("json", r"\bjson\b(?!-rpc)", 0.5, None),
    ("markdown", r"\b(?:markdown|mdx)\b", 0.7, None),
    ("sql", r"\b(?:sql|sqlite|postgres(?:ql)?|mysql|mariadb|duckdb)\b", 0.7, None),
    ("pdf", r"\bpdfs?\b", 0.8, None),
    ("csv", r"\b(?:csv|tsv|spreadsheets?|xlsx)\b", 0.7, None),
    ("html", r"\bhtml\b", 0.6, None),
    ("audio", r"\b(?:audio|speech|text-to-speech|tts|podcasts?|music|mp3|wav|transcri\w+)\b", 0.7, None),
    ("video", r"\b(?:video|videos|youtube|mp4|footage)\b", 0.7, None),
    (
        "images",
        r"\b(?:images?|photos?|pictures?|png|jpe?g|screenshots?|ocr)\b",
        0.7,
        r"\b(?:docker|container|oci|vm|base|disk|iso|machine)\s+images?\b",
    ),
    ("3d-models", r"\b(?:3d (?:models?|assets?|meshes|mesh|printing|objects?)|stl|gltf|glb|cad|freecad|openscad|blender)\b", 0.7, None),
    ("geospatial", r"\b(?:geospatial|gis|geojson|geocod\w*|openstreetmap|shapefiles?|gps|satellite|mapbox|google maps|geographic)\b", 0.7, None),
    ("time-series", r"\b(?:time[- ]series|timeseries|influxdb|prometheus|timescale\w*|ohlc|candlesticks?)\b", 0.7, None),
]

_REGISTRY_TO_RUNTIME = {"npm": "npm", "pypi": "pypi", "oci": "oci-docker", "docker": "oci-docker"}
_TRANSPORT_ALIASES = {
    "stdio": "stdio",
    "sse": "sse",
    "streamable-http": "streamable-http",
    "streamable_http": "streamable-http",
}


@dataclass(frozen=True)
class RunSummary:
    servers_scanned: int
    assignments_written: int
    classified_servers: int
    unresolved_servers: int
    rule_version: str
    source_id: str


def _load_list(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return [x for x in obj if isinstance(x, dict)] if isinstance(obj, list) else []


def structured_platforms(packages_json: str | None, remotes_json: str | None) -> list[tuple[str, float, str]]:
    """Runtime + transport assignments from registry metadata (confidence 1.0)."""
    found: dict[str, str] = {}
    for pkg in _load_list(packages_json):
        reg = str(pkg.get("registryType") or pkg.get("registry_type") or "").lower()
        pid = _REGISTRY_TO_RUNTIME.get(reg)
        if pid:
            found.setdefault(pid, f"packages_json.registryType={reg}")
        tr = pkg.get("transport")
        ttype = str(tr.get("type", "")).lower() if isinstance(tr, dict) else ""
        tid = _TRANSPORT_ALIASES.get(ttype)
        if tid:
            found.setdefault(tid, f"packages_json.transport.type={ttype}")
    for rem in _load_list(remotes_json):
        ttype = str(rem.get("type", "")).lower()
        tid = _TRANSPORT_ALIASES.get(ttype)
        if tid:
            found.setdefault(tid, f"remotes_json.type={ttype}")
    return [(pid, _STRUCT_CONF, ev) for pid, ev in sorted(found.items())]


class PlatformDataTypeStore:
    """Seeds vocabularies, classifies servers, and answers read-only queries."""

    def __init__(self, db: InventoryDatabase, *, create_schema: bool = True) -> None:
        """``create_schema=False`` gives a strictly read-only store (used by GET handlers)."""
        self.db = db
        self.conn: sqlite3.Connection = db.conn
        if create_schema:
            self.conn.executescript(SCHEMA_SQL)
            self.conn.commit()

    # -- seeding -----------------------------------------------------------
    def seed_platforms(self) -> int:
        with self.conn:
            for pid, kind, name, desc in DEFAULT_PLATFORMS:
                self.conn.execute(
                    """
                    INSERT INTO platform_types (platform_id, kind, display_name, description)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(platform_id) DO UPDATE SET
                        kind = excluded.kind, display_name = excluded.display_name,
                        description = excluded.description
                    """,
                    (pid, kind, name, desc),
                )
        return len(DEFAULT_PLATFORMS)

    def seed_data_types(self) -> int:
        with self.conn:
            for did, name, desc in DEFAULT_DATA_TYPES:
                self.conn.execute(
                    """
                    INSERT INTO data_types (data_type_id, display_name, description)
                    VALUES (?, ?, ?)
                    ON CONFLICT(data_type_id) DO UPDATE SET
                        display_name = excluded.display_name, description = excluded.description
                    """,
                    (did, name, desc),
                )
        return len(DEFAULT_DATA_TYPES)

    # -- classification ----------------------------------------------------
    def _scan(
        self,
        *,
        table: str,
        id_col: str,
        compute,
        source_id: str,
        rule_version: str,
        limit: int | None,
    ) -> RunSummary:
        sql = (
            "SELECT registry_id, name, title, description, packages_json, remotes_json "
            "FROM servers ORDER BY registry_id ASC"
        )
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        servers = self.conn.execute(sql, params).fetchall()
        ts = utc_now_iso()
        written = classified = unresolved = 0
        with self.conn:
            for s in servers:
                # Replace only this source's rows for this scanned server, all rule versions.
                self.conn.execute(
                    f"DELETE FROM {table} WHERE source_id = ? AND registry_id = ?",
                    (source_id, s["registry_id"]),
                )
                matched = compute(s)
                if not matched:
                    unresolved += 1
                    continue
                classified += 1
                for type_id, conf, ev in matched:
                    self.conn.execute(
                        f"""
                        INSERT INTO {table} (source_id, registry_id, {id_col}, rule_version,
                                             confidence, evidence, assigned_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (source_id, s["registry_id"], type_id, rule_version, conf, ev, ts),
                    )
                    written += 1
        return RunSummary(len(servers), written, classified, unresolved, rule_version, source_id)

    @staticmethod
    def _text(s: sqlite3.Row) -> str:
        return " | ".join(p for p in (s["name"], s["title"], s["description"]) if p)

    def run_platforms(
        self,
        source_id: str = "official",
        rule_version: str = PLATFORM_RULE_VERSION,
        limit: int | None = None,
    ) -> RunSummary:
        self.seed_platforms()
        compiled = [(pid, re.compile(rx, re.IGNORECASE), conf) for pid, rx, conf in PLATFORM_TEXT_RULES]

        def compute(s: sqlite3.Row) -> list[tuple[str, float, str]]:
            out = {pid: (pid, conf, ev) for pid, conf, ev in structured_platforms(s["packages_json"], s["remotes_json"])}
            hay = self._text(s)
            for pid, rx, conf in compiled:
                m = rx.search(hay)
                if m and pid not in out:
                    out[pid] = (pid, conf, f"match:{m.group(0)}")
            return sorted(out.values())

        return self._scan(
            table="server_platform_assignments", id_col="platform_id", compute=compute,
            source_id=source_id, rule_version=rule_version, limit=limit,
        )

    def run_data_types(
        self,
        source_id: str = "official",
        rule_version: str = DATATYPE_RULE_VERSION,
        limit: int | None = None,
    ) -> RunSummary:
        self.seed_data_types()
        compiled = [
            (did, re.compile(rx, re.IGNORECASE), conf, re.compile(strip, re.IGNORECASE) if strip else None)
            for did, rx, conf, strip in DATATYPE_TEXT_RULES
        ]

        def compute(s: sqlite3.Row) -> list[tuple[str, float, str]]:
            hay = self._text(s)
            out: list[tuple[str, float, str]] = []
            for did, rx, conf, strip in compiled:
                text = strip.sub(" ", hay) if strip else hay
                m = rx.search(text)
                if m:
                    out.append((did, conf, f"match:{m.group(0)}"))
            return out

        return self._scan(
            table="server_data_type_assignments", id_col="data_type_id", compute=compute,
            source_id=source_id, rule_version=rule_version, limit=limit,
        )

    # -- read-only queries -------------------------------------------------
    def list_platforms(self, kind: str | None = None) -> list[dict[str, Any]]:
        where, params = ("WHERE p.kind = ?", (kind,)) if kind else ("", ())
        rows = self.conn.execute(
            f"""
            SELECT p.platform_id, p.kind, p.display_name, p.description,
                   COUNT(DISTINCT a.registry_id) AS server_count
            FROM platform_types p
            LEFT JOIN server_platform_assignments a ON a.platform_id = p.platform_id
            {where}
            GROUP BY p.platform_id, p.kind, p.display_name, p.description
            ORDER BY p.kind ASC, server_count DESC, p.platform_id ASC
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def list_data_types(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT d.data_type_id, d.display_name, d.description,
                   COUNT(DISTINCT a.registry_id) AS server_count
            FROM data_types d
            LEFT JOIN server_data_type_assignments a ON a.data_type_id = d.data_type_id
            GROUP BY d.data_type_id, d.display_name, d.description
            ORDER BY server_count DESC, d.data_type_id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def platforms_for_server(self, registry_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT a.source_id, a.platform_id, p.kind, p.display_name,
                   a.confidence, a.evidence, a.rule_version, a.assigned_at
            FROM server_platform_assignments a
            JOIN platform_types p ON p.platform_id = a.platform_id
            WHERE a.registry_id = ?
            ORDER BY p.kind ASC, a.platform_id ASC
            """,
            (registry_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def data_types_for_server(self, registry_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT a.source_id, a.data_type_id, d.display_name,
                   a.confidence, a.evidence, a.rule_version, a.assigned_at
            FROM server_data_type_assignments a
            JOIN data_types d ON d.data_type_id = a.data_type_id
            WHERE a.registry_id = ?
            ORDER BY a.data_type_id ASC
            """,
            (registry_id,),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Read-only helpers used by the web layer (no schema creation, tolerant of
# databases where Milestone 04 has never been run).
# ---------------------------------------------------------------------------
def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def library_query(
    conn: sqlite3.Connection,
    *,
    taxonomy_id: str | None = None,
    function_id: str | None = None,
    platform_ids: list[str] | None = None,
    data_type_ids: list[str] | None = None,
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any]:
    """AND across Topic/Function/Platform/DataType; OR within platform and data-type lists."""
    clauses: list[str] = []
    params: list[Any] = []

    def exists_clause(table: str, col: str, ids: list[str]) -> None:
        marks = ",".join("?" for _ in ids)
        clauses.append(
            f"EXISTS (SELECT 1 FROM {table} x WHERE x.registry_id = s.registry_id AND x.{col} IN ({marks}))"
        )
        params.extend(ids)

    if taxonomy_id:
        exists_clause("server_taxonomy_assignments", "taxonomy_id", [taxonomy_id])
    if function_id:
        exists_clause("server_function_assignments", "function_id", [function_id])
    if platform_ids:
        exists_clause("server_platform_assignments", "platform_id", platform_ids)
    if data_type_ids:
        exists_clause("server_data_type_assignments", "data_type_id", data_type_ids)

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    total = int(conn.execute(f"SELECT COUNT(*) FROM servers s {where}", params).fetchone()[0])
    rows = conn.execute(
        f"""
        SELECT s.registry_id, s.name, s.title, s.description, s.registry_status, s.repository_url
        FROM servers s {where}
        ORDER BY s.registry_id ASC
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()
    results = [dict(r) for r in rows]
    return {
        "limit": limit,
        "offset": offset,
        "total": total,
        "count": len(results),
        "has_more": offset + len(results) < total,
        "results": results,
    }

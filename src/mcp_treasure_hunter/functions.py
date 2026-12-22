"""Milestone 03: Universal Function Classification (what an MCP server does).

Orthogonal to Area/Domain/Subject/Topic taxonomy and completely independent
from personal profiles, interests, labels, and tags. Deterministic local
regex rules with explicit evidence, confidence, `source_id`, and stale cleanup.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso

FUNCTION_RULE_VERSION = "functions-v1.0"

FUNCTION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS function_types (
    function_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS server_function_assignments (
    source_id TEXT NOT NULL DEFAULT 'official',
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    function_id TEXT NOT NULL REFERENCES function_types(function_id),
    rule_version TEXT NOT NULL,
    confidence REAL,
    evidence TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    PRIMARY KEY (source_id, registry_id, function_id, rule_version)
);

CREATE INDEX IF NOT EXISTS idx_func_assign_type ON server_function_assignments(function_id);
CREATE INDEX IF NOT EXISTS idx_func_assign_server ON server_function_assignments(registry_id);
"""

# (function_id, display_name, description)
DEFAULT_FUNCTIONS: list[tuple[str, str, str]] = [
    ("search-and-retrieval", "Search and Retrieval", "Search indices, lookup, crawling, and discovery."),
    ("data-access-and-query", "Data Access and Query", "Read, query, and inspect structured datasets or databases."),
    ("file-and-document-processing", "File and Document Processing", "Convert, parse, OCR, read, or transform files and documents."),
    ("code-and-dev-tools", "Code and Dev Tools", "Edit code, inspect repos, debug, lint, or manage software projects."),
    ("automation-and-workflows", "Automation and Workflows", "Schedule, orchestrate, scrape, or automate multi-step tasks."),
    ("content-creation-and-media", "Content Creation and Media", "Generate or edit text, audio, video, images, or 3D assets."),
    ("communication-and-messaging", "Communication and Messaging", "Send or read email, chat, notifications, or social posts."),
    ("analytics-and-monitoring", "Analytics and Monitoring", "Track metrics, logs, prices, telemetry, or market signals."),
    ("calculation-and-simulation", "Calculation and Simulation", "Compute formulas, models, forecasts, or physics/CAD simulations."),
    ("memory-and-knowledge", "Memory and Knowledge", "Store, traverse, or link notes, graphs, and persistent context."),
    ("integration-and-api-bridge", "Integration and API Bridge", "Connect agents to third-party SaaS APIs and external services."),
    ("testing-and-qa", "Testing and QA", "Run automated tests, mocks, replays, or verification checks."),
    ("deployment-and-hosting", "Deployment and Hosting", "Deploy, host, publish, or operate apps and servers."),
    ("governance-and-security", "Governance and Security", "Audit, scan, validate, redact, or enforce permissions/approvals."),
]

# (function_id, regex_pattern, confidence)
DEFAULT_FUNCTION_RULES: list[tuple[str, str, float]] = [
    ("search-and-retrieval", r"\b(search|lookup|retrieve|retrieval|semantic search|web search|index|discover|catalog|catalogue|crawl)\b", 0.75),
    ("data-access-and-query", r"\b(sql|query|database|sqlite|postgres|mysql|dataset|open data|records|api data|read-only)\b", 0.75),
    ("file-and-document-processing", r"\b(pdf|ocr|markdown|convert|converter|parse|parser|ebook|epub|docx|xlsx|csv|docling|extract)\b", 0.8),
    ("code-and-dev-tools", r"\b(code|coding agent|pull request|git|github|ide|lint|debug|refactor|sdk|compiler|repo)\b", 0.75),
    ("automation-and-workflows", r"\b(automat|workflow|orchestrat|scrape|scraper|cron|schedule|scheduling|pipeline|playwright)\b", 0.75),
    ("content-creation-and-media", r"\b(generate|generation|image|video|audio|music|voice|tts|subtitle|3d asset|diagram|moodboard|design)\b", 0.75),
    ("communication-and-messaging", r"\b(email|gmail|outlook|slack|discord|telegram|whatsapp|sms|chat|message|messaging|post|publish social)\b", 0.75),
    ("analytics-and-monitoring", r"\b(analytics|metrics|monitor|monitoring|telemetry|track|tracking|price history|forecast|dashboard|report)\b", 0.75),
    ("calculation-and-simulation", r"\b(calculator|calculate|calculation|simulat|model|modelling|math|tax|mortgage|ephemeris|solver|fea)\b", 0.8),
    ("memory-and-knowledge", r"\b(memory|knowledge graph|vault|obsidian|note-taking|notes|zettelkasten|second brain|rag|wikilink)\b", 0.8),
    ("integration-and-api-bridge", r"\b(integrat|connector|api wrapper|bridge|oauth|webhook|proxy|1,000\+ apps)\b", 0.7),
    ("testing-and-qa", r"\b(test|testing|e2e|mock server|mockserver|replay|playtest|qa|benchmark|verify)\b", 0.75),
    ("deployment-and-hosting", r"\b(deploy|deployment|hosting|publish|cloud|kubernetes|docker|serverless|edge network)\b", 0.75),
    ("governance-and-security", r"\b(audit|governance|approval|permission|rbac|redaction|dlp|security|advisory|cve|vulnerability|compliance)\b", 0.8),
]


@dataclass(frozen=True)
class FunctionRunSummary:
    servers_scanned: int
    assignments_written: int
    classified_servers: int
    unresolved_servers: int
    rule_version: str
    source_id: str


def _json_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return ""
    parts: list[str] = []

    def walk(val: Any) -> None:
        if isinstance(val, dict):
            for v in val.values():
                walk(v)
        elif isinstance(val, list):
            for item in val:
                walk(item)
        elif isinstance(val, str):
            parts.append(val)

    walk(obj)
    return " ".join(parts)


class FunctionStore:
    """Manages universal MCP function types and deterministic assignments."""

    def __init__(self, db: InventoryDatabase) -> None:
        self.db = db
        self.conn: sqlite3.Connection = db.conn
        self.initialize()

    def initialize(self) -> None:
        self.conn.executescript(FUNCTION_SCHEMA_SQL)
        self.conn.commit()

    def seed_defaults(self) -> int:
        with self.conn:
            for fid, name, desc in DEFAULT_FUNCTIONS:
                self.conn.execute(
                    """
                    INSERT INTO function_types (function_id, display_name, description)
                    VALUES (?, ?, ?)
                    ON CONFLICT(function_id) DO UPDATE SET
                        display_name = excluded.display_name,
                        description = excluded.description
                    """,
                    (fid, name, desc),
                )
        return len(DEFAULT_FUNCTIONS)

    def run_classification(
        self,
        source_id: str = "official",
        rule_version: str = FUNCTION_RULE_VERSION,
        limit: int | None = None,
    ) -> FunctionRunSummary:
        self.seed_defaults()
        compiled = [
            (fid, re.compile(pattern, re.IGNORECASE), conf)
            for fid, pattern, conf in DEFAULT_FUNCTION_RULES
        ]
        sql = (
            "SELECT registry_id, name, title, description, repository_url, website_url, packages_json "
            "FROM servers ORDER BY registry_id ASC"
        )
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        servers = self.conn.execute(sql, params).fetchall()
        ts = utc_now_iso()
        assignments_written = 0
        classified_servers = 0
        unresolved_servers = 0

        with self.conn:
            for s in servers:
                haystack = " | ".join(
                    p
                    for p in (
                        s["name"] or "",
                        s["title"] or "",
                        s["description"] or "",
                        s["repository_url"] or "",
                        s["website_url"] or "",
                        _json_to_text(s["packages_json"]),
                    )
                    if p
                )
                # Purge prior assignments for this (source_id, registry_id, rule_version)
                self.conn.execute(
                    """
                    DELETE FROM server_function_assignments
                    WHERE source_id = ? AND registry_id = ? AND rule_version = ?
                    """,
                    (source_id, s["registry_id"], rule_version),
                )
                matched: list[tuple[str, float, str]] = []
                for fid, regex, conf in compiled:
                    m = regex.search(haystack)
                    if m:
                        matched.append((fid, conf, f"match:{m.group(0)}"))
                if matched:
                    classified_servers += 1
                    for fid, conf, ev in matched:
                        self.conn.execute(
                            """
                            INSERT INTO server_function_assignments (
                                source_id, registry_id, function_id, rule_version,
                                confidence, evidence, assigned_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (source_id, s["registry_id"], fid, rule_version, conf, ev, ts),
                        )
                        assignments_written += 1
                else:
                    unresolved_servers += 1

        return FunctionRunSummary(
            servers_scanned=len(servers),
            assignments_written=assignments_written,
            classified_servers=classified_servers,
            unresolved_servers=unresolved_servers,
            rule_version=rule_version,
            source_id=source_id,
        )

    def list_functions_with_counts(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT f.function_id, f.display_name, f.description,
                   COUNT(DISTINCT a.registry_id) AS server_count
            FROM function_types f
            LEFT JOIN server_function_assignments a ON a.function_id = f.function_id
            GROUP BY f.function_id, f.display_name, f.description
            ORDER BY server_count DESC, f.function_id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def for_server(self, registry_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT a.source_id, a.function_id, f.display_name,
                   a.confidence, a.evidence, a.rule_version, a.assigned_at
            FROM server_function_assignments a
            JOIN function_types f ON f.function_id = a.function_id
            WHERE a.registry_id = ?
            ORDER BY a.function_id ASC
            """,
            (registry_id,),
        ).fetchall()
        return [dict(r) for r in rows]

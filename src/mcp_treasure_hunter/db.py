"""SQLite storage layer with transactional batch commits and checkpointing."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from mcp_treasure_hunter.models import ServerRecord

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS servers (
    registry_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    title TEXT,
    description TEXT,
    latest_version TEXT,
    published_at TEXT,
    updated_at TEXT,
    status_changed_at TEXT,
    registry_status TEXT,
    is_latest INTEGER,
    repository_url TEXT,
    repository_json TEXT,
    website_url TEXT,
    remotes_json TEXT,
    packages_json TEXT,
    auth_metadata_json TEXT,
    schema_url TEXT,
    api_version TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    first_observed_at TEXT NOT NULL,
    last_observed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_runs (
    run_id TEXT PRIMARY KEY,
    api_version TEXT NOT NULL,
    base_url TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL,
    page_limit INTEGER NOT NULL,
    pages_retrieved INTEGER NOT NULL DEFAULT 0,
    records_processed INTEGER NOT NULL DEFAULT 0,
    unique_records_stored INTEGER NOT NULL DEFAULT 0,
    last_cursor TEXT,
    seen_cursors_json TEXT NOT NULL DEFAULT '[]',
    error_summary TEXT
);

CREATE TABLE IF NOT EXISTS collection_batches (
    batch_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES collection_runs(run_id),
    page_number INTEGER NOT NULL,
    request_cursor TEXT,
    next_cursor TEXT,
    records_in_page INTEGER NOT NULL,
    new_records INTEGER NOT NULL,
    updated_records INTEGER NOT NULL,
    committed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_servers_status ON servers(registry_status);
CREATE INDEX IF NOT EXISTS idx_servers_updated_at ON servers(updated_at);
CREATE INDEX IF NOT EXISTS idx_batches_run_id ON collection_batches(run_id);
"""


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO 8601 format with Z suffix."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class InventoryDatabase:
    """Persistent SQLite database for MCP server inventory and collection state."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.initialize()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> InventoryDatabase:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def initialize(self) -> None:
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def create_run(
        self,
        run_id: str,
        api_version: str,
        base_url: str,
        page_limit: int,
        started_at: str | None = None,
    ) -> dict[str, Any]:
        ts = started_at or utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO collection_runs (
                    run_id, api_version, base_url, started_at, status,
                    page_limit, pages_retrieved, records_processed,
                    unique_records_stored, last_cursor, seen_cursors_json
                ) VALUES (?, ?, ?, ?, 'running', ?, 0, 0, 0, NULL, '[]')
                """,
                (run_id, api_version, base_url, ts, page_limit),
            )
        run = self.get_run(run_id)
        assert run is not None
        return run

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM collection_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_latest_run(self, resumable_only: bool = False) -> dict[str, Any] | None:
        if resumable_only:
            row = self.conn.execute(
                """
                SELECT * FROM collection_runs
                WHERE status IN ('running', 'interrupted', 'failed')
                ORDER BY started_at DESC, rowid DESC
                LIMIT 1
                """
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT * FROM collection_runs ORDER BY started_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row is not None else None

    def list_runs(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM collection_runs ORDER BY started_at DESC, rowid DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_run_status(
        self,
        run_id: str,
        status: str,
        error_summary: str | None = None,
        ended_at: str | None = None,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                UPDATE collection_runs
                SET status = ?,
                    error_summary = ?,
                    ended_at = COALESCE(?, ended_at)
                WHERE run_id = ?
                """,
                (status, error_summary, ended_at, run_id),
            )

    def commit_page(
        self,
        run_id: str,
        page_number: int,
        request_cursor: str | None,
        next_cursor: str | None,
        records: Sequence[ServerRecord],
        seen_cursors: Sequence[str],
        observed_at: str | None = None,
    ) -> tuple[int, int]:
        """Atomically upsert server records, log the batch, and advance the run cursor.

        If any error occurs during the transaction, all changes are rolled back so
        the checkpoint cursor is never advanced for a failed batch.
        """
        ts = observed_at or utc_now_iso()
        new_count = 0
        updated_count = 0

        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for rec in records:
                existing = self.conn.execute(
                    "SELECT 1 FROM servers WHERE registry_id = ?",
                    (rec.registry_id,),
                ).fetchone()
                is_latest_int = None if rec.is_latest is None else (1 if rec.is_latest else 0)
                if existing is None:
                    new_count += 1
                    self.conn.execute(
                        """
                        INSERT INTO servers (
                            registry_id, name, title, description, latest_version,
                            published_at, updated_at, status_changed_at, registry_status,
                            is_latest, repository_url, repository_json, website_url,
                            remotes_json, packages_json, auth_metadata_json, schema_url,
                            api_version, raw_json, first_observed_at, last_observed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            rec.registry_id,
                            rec.name,
                            rec.title,
                            rec.description,
                            rec.latest_version,
                            rec.published_at,
                            rec.updated_at,
                            rec.status_changed_at,
                            rec.registry_status,
                            is_latest_int,
                            rec.repository_url,
                            rec.repository_json,
                            rec.website_url,
                            rec.remotes_json,
                            rec.packages_json,
                            rec.auth_metadata_json,
                            rec.schema_url,
                            rec.api_version,
                            rec.raw_json,
                            ts,
                            ts,
                        ),
                    )
                else:
                    updated_count += 1
                    self.conn.execute(
                        """
                        UPDATE servers
                        SET name = ?,
                            title = ?,
                            description = ?,
                            latest_version = ?,
                            published_at = ?,
                            updated_at = ?,
                            status_changed_at = ?,
                            registry_status = ?,
                            is_latest = ?,
                            repository_url = ?,
                            repository_json = ?,
                            website_url = ?,
                            remotes_json = ?,
                            packages_json = ?,
                            auth_metadata_json = ?,
                            schema_url = ?,
                            api_version = ?,
                            raw_json = ?,
                            last_observed_at = ?
                        WHERE registry_id = ?
                        """,
                        (
                            rec.name,
                            rec.title,
                            rec.description,
                            rec.latest_version,
                            rec.published_at,
                            rec.updated_at,
                            rec.status_changed_at,
                            rec.registry_status,
                            is_latest_int,
                            rec.repository_url,
                            rec.repository_json,
                            rec.website_url,
                            rec.remotes_json,
                            rec.packages_json,
                            rec.auth_metadata_json,
                            rec.schema_url,
                            rec.api_version,
                            rec.raw_json,
                            ts,
                            rec.registry_id,
                        ),
                    )

            self.conn.execute(
                """
                INSERT INTO collection_batches (
                    run_id, page_number, request_cursor, next_cursor,
                    records_in_page, new_records, updated_records, committed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    page_number,
                    request_cursor,
                    next_cursor,
                    len(records),
                    new_count,
                    updated_count,
                    ts,
                ),
            )

            total_unique = int(
                self.conn.execute("SELECT COUNT(*) FROM servers").fetchone()[0]
            )

            self.conn.execute(
                """
                UPDATE collection_runs
                SET pages_retrieved = pages_retrieved + 1,
                    records_processed = records_processed + ?,
                    unique_records_stored = ?,
                    last_cursor = ?,
                    seen_cursors_json = ?
                WHERE run_id = ?
                """,
                (
                    len(records),
                    total_unique,
                    next_cursor,
                    json.dumps(list(seen_cursors)),
                    run_id,
                ),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

        return new_count, updated_count

    def count_servers(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM servers").fetchone()[0])

    def status_breakdown(self) -> dict[str, int]:
        rows = self.conn.execute(
            """
            SELECT COALESCE(registry_status, '(unspecified)') AS status_key, COUNT(*) AS cnt
            FROM servers
            GROUP BY status_key
            ORDER BY cnt DESC, status_key ASC
            """
        ).fetchall()
        return {str(r["status_key"]): int(r["cnt"]) for r in rows}

    def fetch_all_servers(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM servers ORDER BY registry_id ASC"
        ).fetchall()
        return [dict(r) for r in rows]

    def validate(self) -> dict[str, Any]:
        """Run integrity and count checks against the SQLite inventory."""
        issues: list[str] = []

        total_rows = int(self.conn.execute("SELECT COUNT(*) FROM servers").fetchone()[0])
        distinct_ids = int(
            self.conn.execute("SELECT COUNT(DISTINCT registry_id) FROM servers").fetchone()[0]
        )
        if total_rows != distinct_ids:
            issues.append(
                f"Duplicate registry_id detected: total_rows={total_rows}, distinct_ids={distinct_ids}"
            )

        blank_ids = int(
            self.conn.execute(
                "SELECT COUNT(*) FROM servers WHERE TRIM(COALESCE(registry_id, '')) = ''"
            ).fetchone()[0]
        )
        if blank_ids:
            issues.append(f"Found {blank_ids} server records with blank registry_id")

        malformed_json = 0
        for row in self.conn.execute("SELECT registry_id, raw_json FROM servers"):
            try:
                json.loads(row["raw_json"])
            except Exception:
                malformed_json += 1
        if malformed_json:
            issues.append(f"Found {malformed_json} server records with invalid raw_json")

        runs = self.list_runs()
        for run in runs:
            batch_stats = self.conn.execute(
                """
                SELECT COUNT(*) AS pages, COALESCE(SUM(records_in_page), 0) AS recs
                FROM collection_batches
                WHERE run_id = ?
                """,
                (run["run_id"],),
            ).fetchone()
            if int(batch_stats["pages"]) != int(run["pages_retrieved"]):
                issues.append(
                    f"Run {run['run_id']}: pages_retrieved={run['pages_retrieved']} "
                    f"does not match collection_batches count={batch_stats['pages']}"
                )
            if int(batch_stats["recs"]) != int(run["records_processed"]):
                issues.append(
                    f"Run {run['run_id']}: records_processed={run['records_processed']} "
                    f"does not match sum of batch records={batch_stats['recs']}"
                )

        if runs:
            latest = runs[0]
            if int(latest["unique_records_stored"]) != total_rows and int(latest["pages_retrieved"]) > 0:
                issues.append(
                    f"Latest run {latest['run_id']}: unique_records_stored={latest['unique_records_stored']} "
                    f"does not match servers table count={total_rows}"
                )

        return {
            "ok": len(issues) == 0,
            "total_servers": total_rows,
            "distinct_registry_ids": distinct_ids,
            "status_breakdown": self.status_breakdown(),
            "run_count": len(runs),
            "issues": issues,
        }

"""MCP Treasure Hunter 2.0 platform store: profiles, persistent labels, notes, and research evidence.

Strictly separates:
1. Shared registry inventory (`servers`) — never mutated by personal annotations.
2. Personal profile state (`profiles`, `profile_interests`, `server_annotations`, `research_notes`).
3. Shared evidence & security assessments (`research_findings`, `security_assessments`).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso

VALID_ANNOTATION_SOURCES = ("user", "deterministic", "automated", "imported")
VALID_REVIEW_STATUSES = ("active", "pending", "superseded", "rejected")
VALID_SOURCE_TYPES = (
    "registry_metadata",
    "repository",
    "package_registry",
    "security_advisory",
    "documentation",
    "community_discussion",
    "independent_assessment",
)
VALID_CONFIDENCE = ("high", "medium", "low", "insufficient_evidence")
VALID_STANCES = ("supporting", "neutral", "concerning", "conflicting")

EXCLUSIVE_LABELS: tuple[str, ...] = ("gem", "favourite", "investigate", "curiosity", "caution")
EXCLUSIVE_TAGS: tuple[str, ...] = ("reviewed", "recheck", "not-interested")

LABEL_DISPLAY_META: dict[str, tuple[str, str, str]] = {
    # slug: (group, icon, display_label)
    "gem": ("label", "💎", "Gem"),
    "favourite": ("label", "⭐", "Favourite"),
    "investigate": ("label", "🔎", "Investigate"),
    "curiosity": ("label", "🧐", "Curiosity"),
    "caution": ("label", "⚠️", "Caution"),
    "reviewed": ("tag", "✅", "Reviewed"),
    "recheck": ("tag", "🔄", "Recheck"),
    "not-interested": ("tag", "🚫", "No Interest"),
}


def get_exclusive_group(label_id: str) -> str | None:
    """Return 'label', 'tag', or None if `label_id` is a custom/non-exclusive annotation."""
    meta = LABEL_DISPLAY_META.get(label_id)
    return meta[0] if meta is not None else None


DEFAULT_LABELS: list[tuple[str, str, str]] = [
    ("gem", "💎 Gem", "Particularly valuable discovery."),
    ("favourite", "⭐ Favourite", "Personally important bookmark."),
    ("investigate", "🔎 Investigate", "Needs additional research."),
    ("curiosity", "🧐 Curiosity", "Interesting, unusual, or entertaining."),
    ("caution", "⚠️ Caution", "Concerns requiring investigation."),
    ("reviewed", "✅ Reviewed", "Evaluation completed."),
    ("recheck", "🔄 Recheck", "Needs updated information or re-verification."),
    ("not-interested", "🚫 No Interest", "Reviewed and intentionally skipped."),
]

UNKNOWN_SECURITY_STATE = "unknown"

PLATFORM_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profiles (
    profile_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    excluded_subjects_json TEXT NOT NULL DEFAULT '[]',
    discovery_preferences_json TEXT NOT NULL DEFAULT '{}',
    report_preferences_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profile_interests (
    profile_id TEXT NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
    interest_slug TEXT NOT NULL,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    project_associations_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, interest_slug)
);

CREATE TABLE IF NOT EXISTS labels (
    label_id TEXT NOT NULL,
    profile_id TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (label_id, profile_id)
);

CREATE TABLE IF NOT EXISTS server_annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    profile_id TEXT NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
    label_id TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('user', 'deterministic', 'automated', 'imported')),
    explanation TEXT,
    review_status TEXT NOT NULL DEFAULT 'active' CHECK (review_status IN ('active', 'pending', 'superseded', 'rejected')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (registry_id, profile_id, label_id, source)
);

CREATE TABLE IF NOT EXISTS research_notes (
    note_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES profiles(profile_id) ON DELETE CASCADE,
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    content TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_note_history (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id TEXT NOT NULL REFERENCES research_notes(note_id) ON DELETE CASCADE,
    previous_content TEXT NOT NULL,
    previous_tags_json TEXT NOT NULL,
    changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_findings (
    finding_id TEXT PRIMARY KEY,
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    source_url TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN (
        'registry_metadata', 'repository', 'package_registry',
        'security_advisory', 'documentation', 'community_discussion',
        'independent_assessment'
    )),
    retrieved_at TEXT NOT NULL,
    evidence TEXT NOT NULL,
    assessment_method TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK (confidence IN ('high', 'medium', 'low', 'insufficient_evidence')),
    stance TEXT NOT NULL DEFAULT 'neutral' CHECK (stance IN ('supporting', 'neutral', 'concerning', 'conflicting')),
    affected_versions TEXT,
    expires_at TEXT,
    recheck_policy TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS security_assessments (
    assessment_id TEXT PRIMARY KEY,
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    registry_status TEXT NOT NULL DEFAULT 'unknown',
    operational_availability TEXT NOT NULL DEFAULT 'unknown',
    maintenance_activity TEXT NOT NULL DEFAULT 'unknown',
    known_vulnerabilities TEXT NOT NULL DEFAULT 'unknown',
    supply_chain_evidence TEXT NOT NULL DEFAULT 'unknown',
    permission_exposure TEXT NOT NULL DEFAULT 'unknown',
    community_reputation TEXT NOT NULL DEFAULT 'insufficient_evidence',
    research_confidence TEXT NOT NULL DEFAULT 'insufficient_evidence',
    affected_versions TEXT,
    summary TEXT,
    assessed_at TEXT NOT NULL,
    expires_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_annotations_profile_server ON server_annotations(profile_id, registry_id);
CREATE INDEX IF NOT EXISTS idx_annotations_profile_label ON server_annotations(profile_id, label_id);
CREATE INDEX IF NOT EXISTS idx_notes_profile_server ON research_notes(profile_id, registry_id);
CREATE INDEX IF NOT EXISTS idx_findings_server ON research_findings(registry_id);
CREATE INDEX IF NOT EXISTS idx_security_server ON security_assessments(registry_id);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def migrate_v2(db: InventoryDatabase) -> None:
    """Apply idempotent v2 schema migrations without modifying or deleting existing data."""
    conn = db.conn
    conn.executescript(PLATFORM_SCHEMA_SQL)
    _ensure_column(conn, "servers", "observation_state", "TEXT NOT NULL DEFAULT 'observed'")
    _ensure_column(conn, "servers", "last_seen_run_id", "TEXT")

    ts = utc_now_iso()
    with conn:
        for label_id, display_name, desc in DEFAULT_LABELS:
            conn.execute(
                """
                INSERT INTO labels (label_id, profile_id, display_name, description, is_default, created_at)
                VALUES (?, '', ?, ?, 1, ?)
                ON CONFLICT(label_id, profile_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    description = excluded.description
                """,
                (label_id, display_name, desc, ts),
            )
        conn.execute(
            """
            INSERT OR IGNORE INTO schema_migrations (version, applied_at)
            VALUES ('v2.0-platform', ?)
            """,
            (ts,),
        )


def mark_unobserved_servers(db: InventoryDatabase, run_id: str) -> int:
    """Flag servers not observed in `run_id` as `unobserved` without deleting them.

    Preserves all user profiles, labels, notes, and research history.
    """
    seen_ids = {
        row[0]
        for row in db.conn.execute(
            """
            SELECT DISTINCT registry_id FROM servers
            WHERE last_seen_run_id = ?
            """,
            (run_id,),
        ).fetchall()
    }
    if not seen_ids:
        return 0
    with db.conn:
        cur = db.conn.execute(
            """
            UPDATE servers
            SET observation_state = 'unobserved'
            WHERE COALESCE(last_seen_run_id, '') != ?
              AND observation_state != 'unobserved'
            """,
            (run_id,),
        )
    return int(cur.rowcount)


class PlatformStore:
    """High-level API for profiles, custom interests, labels, notes, and evidence."""

    def __init__(self, db: InventoryDatabase) -> None:
        self.db = db
        self.conn = db.conn
        migrate_v2(db)

    # --- Profiles ---

    def create_profile(
        self,
        profile_id: str,
        display_name: str,
        excluded_subjects: list[str] | None = None,
        discovery_preferences: dict[str, Any] | None = None,
        report_preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not profile_id.strip():
            raise ValueError("profile_id must not be blank")
        ts = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO profiles (
                    profile_id, display_name, excluded_subjects_json,
                    discovery_preferences_json, report_preferences_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    profile_id.strip(),
                    display_name.strip(),
                    json.dumps(excluded_subjects or []),
                    json.dumps(discovery_preferences or {}),
                    json.dumps(report_preferences or {}),
                    ts,
                    ts,
                ),
            )
        profile = self.get_profile(profile_id.strip())
        assert profile is not None
        return profile

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM profiles WHERE profile_id = ?", (profile_id,)
        ).fetchone()
        if row is None:
            return None
        interests = [
            {
                "interest_slug": r["interest_slug"],
                "display_name": r["display_name"],
                "description": r["description"],
                "project_associations": json.loads(r["project_associations_json"]),
                "created_at": r["created_at"],
            }
            for r in self.conn.execute(
                "SELECT * FROM profile_interests WHERE profile_id = ? ORDER BY interest_slug ASC",
                (profile_id,),
            ).fetchall()
        ]
        return {
            "profile_id": row["profile_id"],
            "display_name": row["display_name"],
            "excluded_subjects": json.loads(row["excluded_subjects_json"]),
            "discovery_preferences": json.loads(row["discovery_preferences_json"]),
            "report_preferences": json.loads(row["report_preferences_json"]),
            "interests": interests,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_profiles(self) -> list[dict[str, Any]]:
        ids = [
            r["profile_id"]
            for r in self.conn.execute("SELECT profile_id FROM profiles ORDER BY profile_id ASC").fetchall()
        ]
        return [p for pid in ids if (p := self.get_profile(pid)) is not None]

    def update_profile(
        self,
        profile_id: str,
        display_name: str | None = None,
        excluded_subjects: list[str] | None = None,
        discovery_preferences: dict[str, Any] | None = None,
        report_preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        existing = self.get_profile(profile_id)
        if existing is None:
            raise ValueError(f"Unknown profile_id: {profile_id}")
        ts = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                UPDATE profiles
                SET display_name = ?,
                    excluded_subjects_json = ?,
                    discovery_preferences_json = ?,
                    report_preferences_json = ?,
                    updated_at = ?
                WHERE profile_id = ?
                """,
                (
                    display_name if display_name is not None else existing["display_name"],
                    json.dumps(excluded_subjects if excluded_subjects is not None else existing["excluded_subjects"]),
                    json.dumps(discovery_preferences if discovery_preferences is not None else existing["discovery_preferences"]),
                    json.dumps(report_preferences if report_preferences is not None else existing["report_preferences"]),
                    ts,
                    profile_id,
                ),
            )
        updated = self.get_profile(profile_id)
        assert updated is not None
        return updated

    def delete_profile(self, profile_id: str) -> bool:
        with self.conn:
            cur = self.conn.execute("DELETE FROM profiles WHERE profile_id = ?", (profile_id,))
        return cur.rowcount > 0

    def add_interest(
        self,
        profile_id: str,
        interest_slug: str,
        display_name: str,
        description: str = "",
        project_associations: list[str] | None = None,
    ) -> dict[str, Any]:
        ts = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO profile_interests (
                    profile_id, interest_slug, display_name, description, project_associations_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, interest_slug) DO UPDATE SET
                    display_name = excluded.display_name,
                    description = excluded.description,
                    project_associations_json = excluded.project_associations_json
                """,
                (
                    profile_id,
                    interest_slug.strip(),
                    display_name.strip(),
                    description,
                    json.dumps(project_associations or []),
                    ts,
                ),
            )
        return {
            "profile_id": profile_id,
            "interest_slug": interest_slug.strip(),
            "display_name": display_name.strip(),
            "description": description,
            "project_associations": project_associations or [],
            "created_at": ts,
        }

    # --- Labels & Annotations ---

    def create_label(
        self,
        label_id: str,
        display_name: str,
        profile_id: str = "",
        description: str = "",
    ) -> dict[str, Any]:
        ts = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO labels (label_id, profile_id, display_name, description, is_default, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                ON CONFLICT(label_id, profile_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    description = excluded.description
                """,
                (label_id.strip(), profile_id.strip(), display_name.strip(), description, ts),
            )
        return {
            "label_id": label_id.strip(),
            "profile_id": profile_id.strip(),
            "display_name": display_name.strip(),
            "description": description,
            "is_default": False,
        }

    def list_labels(self, profile_id: str = "") -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT label_id, profile_id, display_name, description, is_default, created_at
            FROM labels
            WHERE profile_id = '' OR profile_id = ?
            ORDER BY is_default DESC, label_id ASC
            """,
            (profile_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def annotate_server(
        self,
        registry_id: str,
        profile_id: str,
        label_id: str,
        source: str = "user",
        explanation: str | None = None,
        review_status: str = "active",
    ) -> dict[str, Any]:
        """Attach a label to a server for a profile, preventing duplicates and protecting user decisions."""
        if source not in VALID_ANNOTATION_SOURCES:
            raise ValueError(f"Invalid source: {source}")
        if review_status not in VALID_REVIEW_STATUSES:
            raise ValueError(f"Invalid review_status: {review_status}")

        # Never silently override a user decision with an automated source
        if source != "user":
            existing_user = self.conn.execute(
                """
                SELECT 1 FROM server_annotations
                WHERE registry_id = ? AND profile_id = ? AND label_id = ? AND source = 'user'
                """,
                (registry_id, profile_id, label_id),
            ).fetchone()
            if existing_user is not None:
                return {
                    "registry_id": registry_id,
                    "profile_id": profile_id,
                    "label_id": label_id,
                    "source": source,
                    "skipped_reason": "user_decision_preserved",
                }

        ts = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO server_annotations (
                    registry_id, profile_id, label_id, source, explanation,
                    review_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(registry_id, profile_id, label_id, source) DO UPDATE SET
                    explanation = COALESCE(excluded.explanation, server_annotations.explanation),
                    review_status = excluded.review_status,
                    updated_at = excluded.updated_at
                """,
                (registry_id, profile_id, label_id, source, explanation, review_status, ts, ts),
            )
        row = self.conn.execute(
            """
            SELECT * FROM server_annotations
            WHERE registry_id = ? AND profile_id = ? AND label_id = ? AND source = ?
            """,
            (registry_id, profile_id, label_id, source),
        ).fetchone()
        assert row is not None
        return dict(row)

    def remove_annotation(self, registry_id: str, profile_id: str, label_id: str, source: str = "user") -> bool:
        with self.conn:
            cur = self.conn.execute(
                """
                DELETE FROM server_annotations
                WHERE registry_id = ? AND profile_id = ? AND label_id = ? AND source = ?
                """,
                (registry_id, profile_id, label_id, source),
            )
        return cur.rowcount > 0

    def get_annotations(self, registry_id: str, profile_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM server_annotations
            WHERE registry_id = ? AND profile_id = ?
            ORDER BY label_id ASC, source ASC
            """,
            (registry_id, profile_id),
        ).fetchall()
        return [dict(r) for r in rows]

    def set_exclusive_selection(
        self,
        registry_id: str,
        profile_id: str,
        group: str,
        value: str | None,
        explanation: str | None = None,
    ) -> dict[str, Any]:
        """Atomically set or clear the single active user choice in `label` or `tag` group.

        Leaves the other group and any custom/non-exclusive annotations untouched.
        """
        if group == "label":
            group_members = EXCLUSIVE_LABELS
        elif group == "tag":
            group_members = EXCLUSIVE_TAGS
        else:
            raise ValueError(f"Invalid exclusive group: {group!r} (expected 'label' or 'tag')")

        if value is not None and value not in group_members:
            raise ValueError(f"Invalid {group} value: {value!r} (expected one of {group_members} or None)")

        ts = utc_now_iso()
        placeholders = ",".join("?" for _ in group_members)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                f"""
                DELETE FROM server_annotations
                WHERE registry_id = ?
                  AND profile_id = ?
                  AND source = 'user'
                  AND review_status = 'active'
                  AND label_id IN ({placeholders})
                """,
                (registry_id, profile_id, *group_members),
            )
            if value is not None:
                self.conn.execute(
                    """
                    INSERT INTO server_annotations (
                        registry_id, profile_id, label_id, source, explanation,
                        review_status, created_at, updated_at
                    ) VALUES (?, ?, ?, 'user', ?, 'active', ?, ?)
                    ON CONFLICT(registry_id, profile_id, label_id, source) DO UPDATE SET
                        explanation = COALESCE(excluded.explanation, server_annotations.explanation),
                        review_status = 'active',
                        updated_at = excluded.updated_at
                    """,
                    (registry_id, profile_id, value, explanation, ts, ts),
                )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return self.get_selection_state(registry_id, profile_id)

    def get_selection_state(self, registry_id: str, profile_id: str) -> dict[str, Any]:
        """Return single-choice label & tag state without silently discarding legacy conflicts."""
        rows = self.conn.execute(
            """
            SELECT label_id FROM server_annotations
            WHERE registry_id = ? AND profile_id = ? AND source = 'user' AND review_status = 'active'
            ORDER BY updated_at DESC, label_id ASC
            """,
            (registry_id, profile_id),
        ).fetchall()
        active_labels = [r[0] for r in rows if r[0] in EXCLUSIVE_LABELS]
        active_tags = [r[0] for r in rows if r[0] in EXCLUSIVE_TAGS]
        return {
            "registry_id": registry_id,
            "profile_id": profile_id,
            "label": active_labels[0] if len(active_labels) == 1 else None,
            "tag": active_tags[0] if len(active_tags) == 1 else None,
            "legacy_ambiguous_labels": active_labels if len(active_labels) > 1 else [],
            "legacy_ambiguous_tags": active_tags if len(active_tags) > 1 else [],
        }

    def find_legacy_annotation_conflicts(self, profile_id: str | None = None) -> list[dict[str, Any]]:
        """Read-only report of any server/profile with >1 active user label or tag in the same group."""
        if profile_id is not None:
            pairs = self.conn.execute(
                """
                SELECT DISTINCT registry_id, profile_id FROM server_annotations
                WHERE profile_id = ? AND source = 'user' AND review_status = 'active'
                ORDER BY profile_id ASC, registry_id ASC
                """,
                (profile_id,),
            ).fetchall()
        else:
            pairs = self.conn.execute(
                """
                SELECT DISTINCT registry_id, profile_id FROM server_annotations
                WHERE source = 'user' AND review_status = 'active'
                ORDER BY profile_id ASC, registry_id ASC
                """
            ).fetchall()
        conflicts: list[dict[str, Any]] = []
        for rid, pid in pairs:
            st = self.get_selection_state(rid, pid)
            if st["legacy_ambiguous_labels"] or st["legacy_ambiguous_tags"]:
                conflicts.append(st)
        return conflicts

    # --- Research Notes (with history) ---

    def add_note(
        self,
        profile_id: str,
        registry_id: str,
        content: str,
        tags: list[str] | None = None,
        note_id: str | None = None,
    ) -> dict[str, Any]:
        nid = note_id or f"note-{uuid.uuid4().hex[:12]}"
        ts = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO research_notes (
                    note_id, profile_id, registry_id, content, tags_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (nid, profile_id, registry_id, content, json.dumps(tags or []), ts, ts),
            )
        return {
            "note_id": nid,
            "profile_id": profile_id,
            "registry_id": registry_id,
            "content": content,
            "tags": tags or [],
            "created_at": ts,
            "updated_at": ts,
        }

    def update_note(self, note_id: str, content: str, tags: list[str] | None = None) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM research_notes WHERE note_id = ?", (note_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown note_id: {note_id}")
        ts = utc_now_iso()
        new_tags_json = json.dumps(tags) if tags is not None else row["tags_json"]
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO research_note_history (note_id, previous_content, previous_tags_json, changed_at)
                VALUES (?, ?, ?, ?)
                """,
                (note_id, row["content"], row["tags_json"], ts),
            )
            self.conn.execute(
                """
                UPDATE research_notes
                SET content = ?, tags_json = ?, updated_at = ?
                WHERE note_id = ?
                """,
                (content, new_tags_json, ts, note_id),
            )
        return {
            "note_id": note_id,
            "profile_id": row["profile_id"],
            "registry_id": row["registry_id"],
            "content": content,
            "tags": json.loads(new_tags_json),
            "created_at": row["created_at"],
            "updated_at": ts,
        }

    def list_notes(self, profile_id: str, registry_id: str | None = None) -> list[dict[str, Any]]:
        if registry_id is not None:
            rows = self.conn.execute(
                """
                SELECT * FROM research_notes
                WHERE profile_id = ? AND registry_id = ?
                ORDER BY updated_at DESC
                """,
                (profile_id, registry_id),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT * FROM research_notes
                WHERE profile_id = ?
                ORDER BY updated_at DESC
                """,
                (profile_id,),
            ).fetchall()
        return [
            {
                "note_id": r["note_id"],
                "profile_id": r["profile_id"],
                "registry_id": r["registry_id"],
                "content": r["content"],
                "tags": json.loads(r["tags_json"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def get_note_history(self, note_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT history_id, note_id, previous_content, previous_tags_json, changed_at
            FROM research_note_history
            WHERE note_id = ?
            ORDER BY changed_at DESC, history_id DESC
            """,
            (note_id,),
        ).fetchall()
        return [
            {
                "history_id": r["history_id"],
                "note_id": r["note_id"],
                "previous_content": r["previous_content"],
                "previous_tags": json.loads(r["previous_tags_json"]),
                "changed_at": r["changed_at"],
            }
            for r in rows
        ]

    # --- Research Findings & Evidence-Based Security Model ---

    def add_research_finding(
        self,
        registry_id: str,
        source_url: str,
        source_type: str,
        evidence: str,
        assessment_method: str,
        confidence: str = "medium",
        stance: str = "neutral",
        affected_versions: str | None = None,
        expires_at: str | None = None,
        recheck_policy: str | None = None,
        retrieved_at: str | None = None,
    ) -> dict[str, Any]:
        if source_type not in VALID_SOURCE_TYPES:
            raise ValueError(f"Invalid source_type: {source_type}")
        if confidence not in VALID_CONFIDENCE:
            raise ValueError(f"Invalid confidence: {confidence}")
        if stance not in VALID_STANCES:
            raise ValueError(f"Invalid stance: {stance}")

        fid = f"find-{uuid.uuid4().hex[:12]}"
        ts = utc_now_iso()
        ret_ts = retrieved_at or ts
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO research_findings (
                    finding_id, registry_id, source_url, source_type, retrieved_at,
                    evidence, assessment_method, confidence, stance,
                    affected_versions, expires_at, recheck_policy, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fid, registry_id, source_url, source_type, ret_ts,
                    evidence, assessment_method, confidence, stance,
                    affected_versions, expires_at, recheck_policy, ts,
                ),
            )
        return {
            "finding_id": fid,
            "registry_id": registry_id,
            "source_url": source_url,
            "source_type": source_type,
            "retrieved_at": ret_ts,
            "evidence": evidence,
            "assessment_method": assessment_method,
            "confidence": confidence,
            "stance": stance,
            "affected_versions": affected_versions,
            "expires_at": expires_at,
            "recheck_policy": recheck_policy,
        }

    def list_findings(self, registry_id: str, as_of: str | None = None) -> list[dict[str, Any]]:
        now = as_of or utc_now_iso()
        rows = self.conn.execute(
            """
            SELECT * FROM research_findings
            WHERE registry_id = ?
            ORDER BY retrieved_at DESC, created_at DESC
            """,
            (registry_id,),
        ).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["is_expired"] = bool(item["expires_at"] and item["expires_at"] < now)
            results.append(item)
        return results

    def has_conflicting_evidence(self, registry_id: str) -> bool:
        stances = {
            r["stance"]
            for r in self.conn.execute(
                "SELECT DISTINCT stance FROM research_findings WHERE registry_id = ?",
                (registry_id,),
            ).fetchall()
        }
        return ("conflicting" in stances) or ("supporting" in stances and "concerning" in stances)

    def record_security_assessment(
        self,
        registry_id: str,
        *,
        registry_status: str = UNKNOWN_SECURITY_STATE,
        operational_availability: str = UNKNOWN_SECURITY_STATE,
        maintenance_activity: str = UNKNOWN_SECURITY_STATE,
        known_vulnerabilities: str = UNKNOWN_SECURITY_STATE,
        supply_chain_evidence: str = UNKNOWN_SECURITY_STATE,
        permission_exposure: str = UNKNOWN_SECURITY_STATE,
        community_reputation: str = "insufficient_evidence",
        research_confidence: str = "insufficient_evidence",
        affected_versions: str | None = None,
        summary: str | None = None,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        """Record an 8-dimension security/reputation assessment.

        Never asserts guaranteed safety; unverified dimensions default to
        `unknown` or `insufficient_evidence`.
        """
        aid = f"sec-{uuid.uuid4().hex[:12]}"
        ts = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO security_assessments (
                    assessment_id, registry_id, registry_status, operational_availability,
                    maintenance_activity, known_vulnerabilities, supply_chain_evidence,
                    permission_exposure, community_reputation, research_confidence,
                    affected_versions, summary, assessed_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid, registry_id, registry_status, operational_availability,
                    maintenance_activity, known_vulnerabilities, supply_chain_evidence,
                    permission_exposure, community_reputation, research_confidence,
                    affected_versions, summary, ts, expires_at,
                ),
            )
        return self.get_latest_security_assessment(registry_id)

    def get_latest_security_assessment(self, registry_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            """
            SELECT * FROM security_assessments
            WHERE registry_id = ?
            ORDER BY assessed_at DESC, rowid DESC
            LIMIT 1
            """,
            (registry_id,),
        ).fetchone()
        if row is None:
            return {
                "registry_id": registry_id,
                "registry_status": UNKNOWN_SECURITY_STATE,
                "operational_availability": UNKNOWN_SECURITY_STATE,
                "maintenance_activity": UNKNOWN_SECURITY_STATE,
                "known_vulnerabilities": UNKNOWN_SECURITY_STATE,
                "supply_chain_evidence": UNKNOWN_SECURITY_STATE,
                "permission_exposure": UNKNOWN_SECURITY_STATE,
                "community_reputation": "insufficient_evidence",
                "research_confidence": "insufficient_evidence",
                "affected_versions": None,
                "summary": None,
                "assessed_at": None,
                "expires_at": None,
            }
        return dict(row)

"""Staged deterministic classification and SQLite FTS5 indexing (Milestone 2)."""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso

CLASSIFICATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS categories (
    category_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS classification_rules (
    rule_id TEXT PRIMARY KEY,
    category_id TEXT NOT NULL REFERENCES categories(category_id),
    rule_version TEXT NOT NULL,
    pattern_type TEXT NOT NULL,
    pattern_value TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS automated_classifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    category_id TEXT NOT NULL REFERENCES categories(category_id),
    source_stage TEXT NOT NULL,
    source_name TEXT NOT NULL,
    confidence REAL,
    evidence TEXT NOT NULL,
    classified_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS human_classifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    category_id TEXT NOT NULL REFERENCES categories(category_id),
    decision TEXT NOT NULL CHECK (decision IN ('confirmed', 'rejected', 'flagged')),
    reviewer TEXT NOT NULL DEFAULT 'tyler',
    notes TEXT,
    reviewed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auto_class_registry ON automated_classifications(registry_id);
CREATE INDEX IF NOT EXISTS idx_auto_class_category ON automated_classifications(category_id);
CREATE INDEX IF NOT EXISTS idx_human_class_registry ON human_classifications(registry_id);
CREATE INDEX IF NOT EXISTS idx_human_class_category ON human_classifications(category_id);

CREATE VIRTUAL TABLE IF NOT EXISTS servers_fts USING fts5(
    registry_id UNINDEXED,
    name,
    title,
    description,
    repository_url,
    website_url,
    remotes_text,
    packages_text,
    tokenize = 'unicode61'
);
"""

DEFAULT_RULE_VERSION = "rules-v1.0"

DEFAULT_CATEGORIES: list[tuple[str, str, str]] = [
    ("ai-learning-education", "AI learning and education", "AI tutoring, learning resources, courses, and educational MCP tools."),
    ("canadian-economics", "Canadian economics", "Bank of Canada, inflation, CPI, GDP, housing, trade, and economic indicators for Canada."),
    ("canadian-government-public-data", "Canadian government and public data", "Open Canada, Statistics Canada, federal/provincial/municipal government datasets and legislation."),
    ("history-archives", "History and archives", "Historical documents, museums, library archives, genealogy, and primary sources."),
    ("anthropology-sociology", "Anthropology and sociology", "Culture, ethnography, social science, demographics, and community research."),
    ("psychology", "Psychology", "Cognitive science, behavioral research, mental models, therapy, and well-being tools."),
    ("linguistics", "Linguistics", "Languages, etymology, translation, phonetics, corpora, dictionaries, and NLP."),
    ("science", "Science", "Physics, chemistry, biology, astronomy, ecology, academic papers, and lab/research data."),
    ("obsidian-dewlos", "Obsidian and Dewlos", "Obsidian vaults, markdown knowledge graphs, PKM, YAML frontmatter, and Dewlos-adjacent tooling."),
    ("trope-lover", "Trope Lover", "Fiction, storytelling, screenwriting, narrative tropes, books, media analysis, and creative writing."),
    ("archvale", "Archvale", "Worldbuilding, tabletop RPGs, fantasy lore, maps, character sheets, and campaign tools."),
    ("split-shift", "Split-Shift", "Scheduling, shift work, calendars, time zones, rosters, and ICS export tools."),
    ("pwa-development", "PWA development", "Progressive web apps, service workers, web manifests, offline-first, Vite, TypeScript, and React."),
    ("game-development", "Game development", "Unity, Godot, Unreal, Steam, game engines, sprites, shaders, and level design."),
    ("pokemon", "Pokémon", "Pokémon data, Pokédex, TCG, competitive meta, sprites, and fan databases."),
    ("personal-productivity", "Personal productivity", "Tasks, notes, email, reminders, automation, bookmarks, and personal workflows."),
    ("creative-tools", "Creative tools", "Design, illustration, audio, music, video, 3D, photography, and generative media."),
    ("whimsical-discoveries", "Whimsical discoveries", "Playful, quirky, unusual, humorous, or delightfully unexpected MCP servers."),
    ("social-relationship-services", "Social and relationship services", "Dating, friendships, messaging, community platforms, polling, and social coordination."),
    ("unexpected-discoveries", "Unexpected discoveries", "Unclassified or intriguing outliers preserved for serendipitous exploration."),
]

# (rule_id, category_id, pattern_type, pattern_value, weight)
DEFAULT_RULES: list[tuple[str, str, str, str, float]] = [
    ("r-ai-edu-1", "ai-learning-education", "regex", r"\b(learn|learning|tutor|course|courses|lesson|lessons|curriculum|education|educational|study|flashcard|quiz|academy|teach|teaching|mooc)\b", 1.0),
    ("r-ca-econ-1", "canadian-economics", "regex", r"\b(bank of canada|statcan|statistics canada|cpi|inflation|gdp|cad|canadian economy|canadian economics|boc|valet api|mortgage|housing market)\b", 1.2),
    ("r-ca-econ-2", "canadian-economics", "regex", r"\b(canada|canadian)\b.*\b(econom|financ|tax|cra|rrsp|tfsa|interest rate|bank|currency|price|trade)\b", 1.1),
    ("r-ca-gov-1", "canadian-government-public-data", "regex", r"\b(open canada|open\.canada\.ca|statcan|statistics canada|parliament of canada|ontario|british columbia|alberta|quebec|manitoba|saskatchewan|nova scotia|new brunswick|pei|newfoundland|yukon|nunavut|nwt|toronto|vancouver|ottawa|montreal|calgary|edmonton)\b", 1.2),
    ("r-ca-gov-2", "canadian-government-public-data", "regex", r"\b(gc\.ca|canada\.ca|canadian government|open data canada|canlii|municipal data canada)\b", 1.3),
    ("r-history-1", "history-archives", "regex", r"\b(history|historical|archive|archives|archival|museum|genealogy|manuscript|library of congress|wayback|chronicle|ancient|medieval|heritage)\b", 1.0),
    ("r-anthro-1", "anthropology-sociology", "regex", r"\b(anthropolog|sociolog|ethnograph|demograph|census|culture|cultural|folklore|societ|civiliz|urban studies)\b", 1.0),
    ("r-psych-1", "psychology", "regex", r"\b(psycholog|cognitive|behavioral|behavioural|neurosci|mental health|therapy|cbt|habit|mood|emotion|personality|attachment)\b", 1.0),
    ("r-ling-1", "linguistics", "regex", r"\b(linguistic|etymolog|dictionary|dictionaries|thesaurus|phonetic|ipa|grammar|syntax|corpus|corpora|translation|translate|lexicon|wiktionary|wordnet|morphology|language learning)\b", 1.0),
    ("r-science-1", "science", "regex", r"\b(arxiv|pubmed|scientific|physics|chemistry|biology|astronomy|nasa|genomics|ecology|climate|geology|research paper|preprint|scholar|doi|molecular|quantum|bioinformatics)\b", 1.0),
    ("r-obs-1", "obsidian-dewlos", "regex", r"\b(obsidian|dewlos|pkm|second brain|knowledge graph|wikilink|frontmatter|markdown vault|zettelkasten|logseq|dataview)\b", 1.3),
    ("r-trope-1", "trope-lover", "regex", r"\b(trope|tvtropes|storytelling|screenplay|screenwriting|novel|fiction|narrative|plot|character arc|book|books|goodreads|imdb|tmdb|movie|movies|tv show|cinema|anime|manga|comic)\b", 1.0),
    ("r-archvale-1", "archvale", "regex", r"\b(worldbuild|rpg|ttrpg|dnd|d&d|dungeons|pathfinder|fantasy|lore|mapmaker|campaign|character sheet|dice|tabletop|quest)\b", 1.0),
    ("r-shift-1", "split-shift", "regex", r"\b(shift work|schedule|scheduling|roster|rota|calendar|ical|ics|timezone|time zone|availability|appointment|meeting poll|shift-split|split-shift)\b", 1.0),
    ("r-pwa-1", "pwa-development", "regex", r"\b(pwa|progressive web app|service worker|web manifest|offline-first|vite|react|nextjs|next\.js|typescript|lighthouse|indexeddb|tailwindcss|frontend)\b", 1.0),
    ("r-gamedev-1", "game-development", "regex", r"\b(unity|godot|unreal|steam|gamedev|game dev|game engine|shader|sprite|pixel art|level design|itch\.io|roguelike|multiplayer|ban list)\b", 1.0),
    ("r-pokemon-1", "pokemon", "regex", r"\b(pokemon|pokémon|pokedex|pokédex|pokeapi|tcg|pikachu|nintendo|bulbapedia|smogon|showdown)\b", 1.4),
    ("r-prod-1", "personal-productivity", "regex", r"\b(todo|task manager|notion|linear|jira|asana|bookmark|email|gmail|outlook|slack|reminder|note-taking|notes|workflow|automation|zapier|spreadsheet|airtable)\b", 0.9),
    ("r-creative-1", "creative-tools", "regex", r"\b(figma|canva|blender|music|audio|midi|synth|video|image generation|illustration|design|photography|color palette|typography|3d model|font|podcast)\b", 1.0),
    ("r-whimsy-1", "whimsical-discoveries", "regex", r"\b(joke|jokes|meme|memes|trivia|riddle|fortune|horoscope|astrology|tarot|emoji|cat fact|dog fact|random|fun|weird|absurd|quirky|poetry|haiku|ascii)\b", 1.0),
    ("r-social-1", "social-relationship-services", "regex", r"\b(social|community|messaging|chat|discord|telegram|whatsapp|reddit|bluesky|mastodon|dating|relationship|friend|meetup|poll|voting|rsvp)\b", 0.9),
]


@dataclass(frozen=True)
class ClassificationRunSummary:
    """Summary returned after running deterministic Stage 1 classification."""

    servers_scanned: int
    total_matches_written: int
    matched_servers: int
    unmatched_servers: int
    rule_version: str


def _json_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    parts: list[str] = []

    def walk(val: Any) -> None:
        if isinstance(val, dict):
            for v in val.values():
                walk(v)
        elif isinstance(val, list):
            for item in val:
                walk(item)
        elif isinstance(val, (str, int, float)):
            parts.append(str(val))

    walk(obj)
    return " ".join(parts)


class ClassificationStore:
    """Manages FTS5 indexing, categories, deterministic rules, and human review."""

    def __init__(self, db: InventoryDatabase) -> None:
        self.db = db
        self.conn: sqlite3.Connection = db.conn
        self.initialize()

    def initialize(self) -> None:
        self.conn.executescript(CLASSIFICATION_SCHEMA_SQL)
        self.conn.commit()

    def seed_defaults(self, rule_version: str = DEFAULT_RULE_VERSION) -> tuple[int, int]:
        """Seed the 20 default categories and versioned heuristic rules idempotently."""
        with self.conn:
            for cid, name, desc in DEFAULT_CATEGORIES:
                self.conn.execute(
                    """
                    INSERT INTO categories (category_id, display_name, description, is_active)
                    VALUES (?, ?, ?, 1)
                    ON CONFLICT(category_id) DO UPDATE SET
                        display_name = excluded.display_name,
                        description = excluded.description
                    """,
                    (cid, name, desc),
                )
            for rid, cid, ptype, pval, weight in DEFAULT_RULES:
                self.conn.execute(
                    """
                    INSERT INTO classification_rules (
                        rule_id, category_id, rule_version, pattern_type, pattern_value, weight, enabled
                    ) VALUES (?, ?, ?, ?, ?, ?, 1)
                    ON CONFLICT(rule_id) DO UPDATE SET
                        category_id = excluded.category_id,
                        rule_version = excluded.rule_version,
                        pattern_type = excluded.pattern_type,
                        pattern_value = excluded.pattern_value,
                        weight = excluded.weight
                    """,
                    (rid, cid, rule_version, ptype, pval, weight),
                )
        return len(DEFAULT_CATEGORIES), len(DEFAULT_RULES)

    def rebuild_fts(self) -> int:
        """Rebuild the FTS5 full-text index from the current `servers` table."""
        with self.conn:
            self.conn.execute("DELETE FROM servers_fts")
            rows = self.conn.execute(
                """
                SELECT registry_id, name, title, description,
                       repository_url, website_url, remotes_json, packages_json
                FROM servers
                """
            ).fetchall()
            for r in rows:
                self.conn.execute(
                    """
                    INSERT INTO servers_fts (
                        registry_id, name, title, description,
                        repository_url, website_url, remotes_text, packages_text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["registry_id"],
                        r["name"] or "",
                        r["title"] or "",
                        r["description"] or "",
                        r["repository_url"] or "",
                        r["website_url"] or "",
                        _json_to_text(r["remotes_json"]),
                        _json_to_text(r["packages_json"]),
                    ),
                )
        return len(rows)

    def search_fts(self, query: str, limit: int = 25) -> list[dict[str, Any]]:
        """Run a fast SQLite FTS5 search and return matching server rows."""
        if not query.strip():
            return []
        rows = self.conn.execute(
            """
            SELECT s.registry_id, s.title, s.description, s.latest_version,
                   s.registry_status, s.repository_url, s.website_url,
                   bm25(servers_fts) AS rank
            FROM servers_fts
            JOIN servers s ON s.registry_id = servers_fts.registry_id
            WHERE servers_fts MATCH ?
            ORDER BY rank ASC
            LIMIT ?
            """,
            (query, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def run_deterministic(
        self,
        rule_version: str = DEFAULT_RULE_VERSION,
        replace_stage: bool = True,
    ) -> ClassificationRunSummary:
        """Run Stage 1 deterministic rule classification over all stored servers.

        Servers matching zero rules are tagged with `unexpected-discoveries`
        so outliers are always preserved for exploration.
        """
        self.seed_defaults(rule_version=rule_version)
        rules_rows = self.conn.execute(
            """
            SELECT rule_id, category_id, pattern_type, pattern_value, weight
            FROM classification_rules
            WHERE enabled = 1
            ORDER BY rule_id ASC
            """
        ).fetchall()
        compiled: list[tuple[str, str, re.Pattern[str], float]] = []
        for rr in rules_rows:
            if rr["pattern_type"] == "regex":
                compiled.append(
                    (
                        rr["rule_id"],
                        rr["category_id"],
                        re.compile(rr["pattern_value"], re.IGNORECASE),
                        float(rr["weight"]),
                    )
                )
            elif rr["pattern_type"] == "keyword":
                compiled.append(
                    (
                        rr["rule_id"],
                        rr["category_id"],
                        re.compile(re.escape(rr["pattern_value"]), re.IGNORECASE),
                        float(rr["weight"]),
                    )
                )

        ts = utc_now_iso()
        servers = self.conn.execute(
            """
            SELECT registry_id, name, title, description,
                   repository_url, website_url, remotes_json, packages_json
            FROM servers
            ORDER BY registry_id ASC
            """
        ).fetchall()

        total_matches = 0
        matched_servers = 0
        unmatched_servers = 0

        with self.conn:
            if replace_stage:
                self.conn.execute(
                    "DELETE FROM automated_classifications WHERE source_stage = 'deterministic' AND source_name = ?",
                    (rule_version,),
                )
            for s in servers:
                haystack = " | ".join(
                    part
                    for part in (
                        s["name"] or "",
                        s["title"] or "",
                        s["description"] or "",
                        s["repository_url"] or "",
                        s["website_url"] or "",
                        _json_to_text(s["remotes_json"]),
                        _json_to_text(s["packages_json"]),
                    )
                    if part
                )
                cat_hits: dict[str, tuple[float, list[str]]] = {}
                for rule_id, cat_id, regex, weight in compiled:
                    match = regex.search(haystack)
                    if match:
                        snippet = match.group(0)
                        prev_weight, prev_ev = cat_hits.get(cat_id, (0.0, []))
                        prev_ev.append(f"{rule_id}:{snippet}")
                        cat_hits[cat_id] = (prev_weight + weight, prev_ev)

                if cat_hits:
                    matched_servers += 1
                    for cat_id, (score, evidence_items) in sorted(cat_hits.items()):
                        confidence = min(1.0, round(score / 2.0, 2))
                        self.conn.execute(
                            """
                            INSERT INTO automated_classifications (
                                registry_id, category_id, source_stage, source_name,
                                confidence, evidence, classified_at
                            ) VALUES (?, ?, 'deterministic', ?, ?, ?, ?)
                            """,
                            (
                                s["registry_id"],
                                cat_id,
                                rule_version,
                                confidence,
                                "; ".join(evidence_items),
                                ts,
                            ),
                        )
                        total_matches += 1
                else:
                    unmatched_servers += 1
                    self.conn.execute(
                        """
                        INSERT INTO automated_classifications (
                            registry_id, category_id, source_stage, source_name,
                            confidence, evidence, classified_at
                        ) VALUES (?, 'unexpected-discoveries', 'deterministic', ?, NULL, ?, ?)
                        """,
                        (
                            s["registry_id"],
                            rule_version,
                            "unmatched:no-rule-hit",
                            ts,
                        ),
                    )
                    total_matches += 1

        return ClassificationRunSummary(
            servers_scanned=len(servers),
            total_matches_written=total_matches,
            matched_servers=matched_servers,
            unmatched_servers=unmatched_servers,
            rule_version=rule_version,
        )

    def add_human_review(
        self,
        registry_id: str,
        category_id: str,
        decision: str,
        notes: str | None = None,
        reviewer: str = "tyler",
    ) -> dict[str, Any]:
        """Record an authoritative human classification without altering automated history."""
        if decision not in ("confirmed", "rejected", "flagged"):
            raise ValueError(f"Invalid decision: {decision}")
        ts = utc_now_iso()
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO human_classifications (
                    registry_id, category_id, decision, reviewer, notes, reviewed_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (registry_id, category_id, decision, reviewer, notes, ts),
            )
        return {
            "id": cur.lastrowid,
            "registry_id": registry_id,
            "category_id": category_id,
            "decision": decision,
            "reviewer": reviewer,
            "notes": notes,
            "reviewed_at": ts,
        }

    def effective_classifications(self, registry_id: str) -> dict[str, Any]:
        """Return both automated hits and authoritative human overrides for a server."""
        auto_rows = [
            dict(r)
            for r in self.conn.execute(
                """
                SELECT category_id, source_stage, source_name, confidence, evidence, classified_at
                FROM automated_classifications
                WHERE registry_id = ?
                ORDER BY category_id ASC, classified_at DESC
                """,
                (registry_id,),
            ).fetchall()
        ]
        human_rows = [
            dict(r)
            for r in self.conn.execute(
                """
                SELECT category_id, decision, reviewer, notes, reviewed_at
                FROM human_classifications
                WHERE registry_id = ?
                ORDER BY reviewed_at DESC, id DESC
                """,
                (registry_id,),
            ).fetchall()
        ]
        effective_categories = {r["category_id"] for r in auto_rows}
        # Apply latest human decision per category
        latest_human: dict[str, str] = {}
        for hr in human_rows:
            cid = hr["category_id"]
            if cid not in latest_human:
                latest_human[cid] = hr["decision"]
        for cid, dec in latest_human.items():
            if dec in ("confirmed", "flagged"):
                effective_categories.add(cid)
            elif dec == "rejected":
                effective_categories.discard(cid)

        return {
            "registry_id": registry_id,
            "effective_categories": sorted(effective_categories),
            "automated": auto_rows,
            "human": human_rows,
        }

    def summary(self) -> dict[str, Any]:
        total_servers = self.db.count_servers()
        auto_counts = self.conn.execute(
            """
            SELECT c.category_id, c.display_name, COUNT(DISTINCT a.registry_id) AS server_count
            FROM categories c
            LEFT JOIN automated_classifications a ON a.category_id = c.category_id
            GROUP BY c.category_id, c.display_name
            ORDER BY server_count DESC, c.category_id ASC
            """
        ).fetchall()
        human_count = int(
            self.conn.execute("SELECT COUNT(*) FROM human_classifications").fetchone()[0]
        )
        fts_count = int(
            self.conn.execute("SELECT COUNT(*) FROM servers_fts").fetchone()[0]
        )
        return {
            "total_servers": total_servers,
            "fts_indexed": fts_count,
            "human_reviews": human_count,
            "categories": [dict(r) for r in auto_counts],
        }

    def export_reports(self, out_dir: str | Path) -> list[str]:
        """Export classification CSV, JSON, and Markdown summary into out_dir."""
        dest_dir = Path(out_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        summary_data = self.summary()

        rows = self.conn.execute(
            """
            SELECT s.registry_id, s.title, s.description, s.latest_version, s.registry_status,
                   GROUP_CONCAT(DISTINCT a.category_id) AS auto_categories
            FROM servers s
            LEFT JOIN automated_classifications a ON a.registry_id = s.registry_id
            GROUP BY s.registry_id
            ORDER BY s.registry_id ASC
            """
        ).fetchall()

        csv_path = dest_dir / "classifications.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=["registry_id", "title", "latest_version", "registry_status", "auto_categories", "description"],
            )
            writer.writeheader()
            for r in rows:
                writer.writerow(dict(r))

        json_path = dest_dir / "classifications.json"
        json_path.write_text(
            json.dumps(
                {
                    "exported_at": utc_now_iso(),
                    "summary": summary_data,
                    "servers": [dict(r) for r in rows],
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        md_path = dest_dir / "classification-summary.md"
        lines = [
            "# MCP Treasure Hunter - Classification Summary",
            "",
            f"- Exported at: {utc_now_iso()}",
            f"- Total servers: {summary_data['total_servers']}",
            f"- FTS5 indexed: {summary_data['fts_indexed']}",
            f"- Human reviews recorded: {summary_data['human_reviews']}",
            "",
            "## Category Breakdown (Automated Stage 1)",
            "",
            "| Category | Servers |",
            "| --- | ---: |",
        ]
        for cat in summary_data["categories"]:
            lines.append(f"| {cat['display_name']} (`{cat['category_id']}`) | {cat['server_count']} |")
        lines.append("")
        md_path.write_text("\n".join(lines), encoding="utf-8")

        return [str(csv_path), str(json_path), str(md_path)]

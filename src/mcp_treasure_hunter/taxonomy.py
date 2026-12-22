"""Milestone 02: Universal Area / Domain / Subject / Topic taxonomy.

Completely independent from personal profiles, interests, labels, and tags.
Uses deterministic local regex rules with explicit evidence and confidence;
unmatched servers are left honestly unresolved (never forced into a bucket).
Taxonomy assignments include `source_id` for future multi-registry support.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso

TAXONOMY_RULE_VERSION = "universal-v1.0"

TAXONOMY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS taxonomy_nodes (
    taxonomy_id TEXT PRIMARY KEY,
    level TEXT NOT NULL CHECK (level IN ('area', 'domain', 'subject', 'topic')),
    parent_id TEXT REFERENCES taxonomy_nodes(taxonomy_id),
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS server_taxonomy_assignments (
    source_id TEXT NOT NULL DEFAULT 'official',
    registry_id TEXT NOT NULL REFERENCES servers(registry_id),
    taxonomy_id TEXT NOT NULL REFERENCES taxonomy_nodes(taxonomy_id),
    rule_version TEXT NOT NULL,
    confidence REAL,
    evidence TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    PRIMARY KEY (source_id, registry_id, taxonomy_id, rule_version)
);

CREATE INDEX IF NOT EXISTS idx_tax_assign_node ON server_taxonomy_assignments(taxonomy_id);
CREATE INDEX IF NOT EXISTS idx_tax_assign_server ON server_taxonomy_assignments(registry_id);
"""

# (taxonomy_id, level, parent_id, display_name, description)
DEFAULT_TAXONOMY_NODES: list[tuple[str, str, str | None, str, str]] = [
    # Areas (6)
    ("technology", "area", None, "Technology", "Software, computing, AI, infrastructure, and engineering."),
    ("science-and-research", "area", None, "Science and Research", "Scientific disciplines, academic literature, and research data."),
    ("business-and-finance", "area", None, "Business and Finance", "Economics, commerce, productivity, and legal domains."),
    ("society-and-government", "area", None, "Society and Government", "Public data, humanities, education, and social systems."),
    ("arts-and-culture", "area", None, "Arts and Culture", "Creative media, literature, publishing, and games."),
    ("lifestyle-and-everyday", "area", None, "Lifestyle and Everyday", "Travel, health, food, home, and daily life."),

    # Domains
    ("technology.software-development", "domain", "technology", "Software Development", "Code, APIs, testing, browsers, and developer tools."),
    ("technology.ai-and-agents", "domain", "technology", "AI and Agents", "LLMs, agent orchestration, prompts, and memory systems."),
    ("technology.data-and-databases", "domain", "technology", "Data and Databases", "SQL, warehouses, graphs, search, and analytics."),
    ("technology.cloud-and-devops", "domain", "technology", "Cloud and DevOps", "Deployment, containers, monitoring, and infrastructure."),
    ("technology.security-and-privacy", "domain", "technology", "Security and Privacy", "Auth, advisories, compliance, and auditing."),
    ("technology.hardware-and-robotics", "domain", "technology", "Hardware and Robotics", "CAD, electronics, IoT, and simulation."),

    ("science-and-research.natural-sciences", "domain", "science-and-research", "Natural Sciences", "Physics, chemistry, biology, and ecology."),
    ("science-and-research.academic-literature", "domain", "science-and-research", "Academic Literature", "Preprints, citations, papers, and journals."),
    ("science-and-research.earth-and-space", "domain", "science-and-research", "Earth and Space", "Geospatial, climate, astronomy, and weather."),

    ("business-and-finance.economics-and-markets", "domain", "business-and-finance", "Economics and Markets", "Macroeconomics, banking, crypto, and pricing."),
    ("business-and-finance.commerce", "domain", "business-and-finance", "Commerce", "Retail, e-commerce, sales, and marketing."),
    ("business-and-finance.productivity-and-work", "domain", "business-and-finance", "Productivity and Work", "Tasks, notes, calendars, email, and workflows."),
    ("business-and-finance.legal-and-compliance", "domain", "business-and-finance", "Legal and Compliance", "Law, regulations, contracts, and tenders."),

    ("society-and-government.public-data", "domain", "society-and-government", "Public Data", "Government portals, census, and open datasets."),
    ("society-and-government.humanities-and-history", "domain", "society-and-government", "Humanities and History", "History, archives, linguistics, and culture."),
    ("society-and-government.education-and-learning", "domain", "society-and-government", "Education and Learning", "Courses, tutoring, study tools, and curricula."),
    ("society-and-government.social-and-communication", "domain", "society-and-government", "Social and Communication", "Messaging, communities, forums, and social media."),

    ("arts-and-culture.media-and-creative", "domain", "arts-and-culture", "Media and Creative", "Design, audio, music, video, and imagery."),
    ("arts-and-culture.literature-and-publishing", "domain", "arts-and-culture", "Literature and Publishing", "Books, ebooks, writing, and narrative media."),
    ("arts-and-culture.games-and-entertainment", "domain", "arts-and-culture", "Games and Entertainment", "Video games, TTRPGs, collectibles, and movies."),

    ("lifestyle-and-everyday.travel-and-places", "domain", "lifestyle-and-everyday", "Travel and Places", "Maps, transit, flights, lodging, and itineraries."),
    ("lifestyle-and-everyday.health-and-wellness", "domain", "lifestyle-and-everyday", "Health and Wellness", "Medical, fitness, nutrition, and mental health."),
    ("lifestyle-and-everyday.food-and-home", "domain", "lifestyle-and-everyday", "Food and Home", "Recipes, restaurants, groceries, and home tools."),

    # Subjects
    ("technology.software-development.testing", "subject", "technology.software-development", "Testing and QA", "Automated testing, browser replay, and mocking."),
    ("technology.software-development.docs", "subject", "technology.software-development", "Developer Documentation", "SDK docs, API references, and guides."),
    ("technology.software-development.web-frontend", "subject", "technology.software-development", "Web and Frontend", "UI frameworks, PWAs, and web standards."),
    ("technology.data-and-databases.sql", "subject", "technology.data-and-databases", "SQL Databases", "SQLite, PostgreSQL, MySQL, and queries."),
    ("technology.data-and-databases.knowledge-graphs", "subject", "technology.data-and-databases", "Knowledge Graphs and PKM", "Graph memory, markdown vaults, and wikilinks."),
    ("technology.hardware-and-robotics.cad", "subject", "technology.hardware-and-robotics", "CAD and 3D Modeling", "Parametric CAD, meshes, and 3D printing."),
    ("business-and-finance.productivity-and-work.scheduling", "subject", "business-and-finance.productivity-and-work", "Scheduling and Calendars", "Calendars, time zones, shifts, and polls."),
    ("society-and-government.humanities-and-history.linguistics", "subject", "society-and-government.humanities-and-history", "Linguistics and Language", "Translation, dictionaries, etymology, and corpora."),
    ("arts-and-culture.games-and-entertainment.game-dev", "subject", "arts-and-culture.games-and-entertainment", "Game Development", "Engines, scenes, shaders, and multiplayer servers."),
    ("arts-and-culture.games-and-entertainment.tcg", "subject", "arts-and-culture.games-and-entertainment", "Trading Card Games", "Card catalogs, decks, and collectible pricing."),

    # Topics
    ("technology.software-development.testing.browser-automation", "topic", "technology.software-development.testing", "Browser Automation", "Playwright, Puppeteer, and headless browser tools."),
    ("technology.data-and-databases.knowledge-graphs.markdown-vaults", "topic", "technology.data-and-databases.knowledge-graphs", "Markdown Vaults", "Obsidian, Logseq, and local markdown knowledge bases."),
    ("arts-and-culture.games-and-entertainment.game-dev.godot", "topic", "arts-and-culture.games-and-entertainment.game-dev", "Godot Engine", "Godot scenes, nodes, scripts, and playtesting."),
    ("arts-and-culture.games-and-entertainment.tcg.pokemon", "topic", "arts-and-culture.games-and-entertainment.tcg", "Pokemon", "Pokemon data, Pokedex, and TCG tools."),
    ("society-and-government.public-data.open-data-portals", "subject", "society-and-government.public-data", "Open Data Portals", "CKAN, open.canada.ca, and government data catalogues."),
    ("science-and-research.academic-literature.preprints", "subject", "science-and-research.academic-literature", "Preprints and Papers", "arXiv, PubMed, DOI, and scholarly search."),
]

# (taxonomy_id, regex_pattern, confidence)
DEFAULT_TAXONOMY_RULES: list[tuple[str, str, float]] = [
    ("technology.software-development.testing.browser-automation", r"\b(playwright|puppeteer|selenium|headless browser|browser automation)\b", 0.9),
    ("technology.software-development.testing", r"\b(unit test|e2e|mock server|mockserver|test runner|qa automation|playwright|cypress)\b", 0.75),
    ("technology.software-development.docs", r"\b(api docs|documentation|sdk guide|reference docs|context7)\b", 0.75),
    ("technology.software-development.web-frontend", r"\b(react|vue|svelte|nextjs|next\.js|vite|pwa|progressive web app|tailwindcss|typescript|frontend)\b", 0.75),
    ("technology.ai-and-agents", r"\b(llm|ai agent|agentic|prompt|rag|embedding|model context protocol|openai|anthropic|claude|gemini)\b", 0.7),
    ("technology.data-and-databases.sql", r"\b(sqlite|postgres|postgresql|mysql|duckdb|sql query|sql database|supabase)\b", 0.85),
    ("technology.data-and-databases.knowledge-graphs.markdown-vaults", r"\b(obsidian|logseq|zettelkasten|markdown vault|wikilink|frontmatter)\b", 0.9),
    ("technology.data-and-databases.knowledge-graphs", r"\b(knowledge graph|neo4j|rdf|ontology|semantic graph|pkm|second brain)\b", 0.8),
    ("technology.cloud-and-devops", r"\b(kubernetes|docker|terraform|aws|gcp|azure|ci/cd|github actions|deployment|serverless|cloudflare)\b", 0.8),
    ("technology.security-and-privacy", r"\b(cve|osv|vulnerability|security audit|advisory|oauth|rbac|dlp|redaction|encryption)\b", 0.8),
    ("technology.hardware-and-robotics.cad", r"\b(freecad|openscad|cadquery|build123d|solidworks|blender|3d model|step file|stl|glb)\b", 0.85),
    ("technology.hardware-and-robotics", r"\b(robotics|mujoco|ros2|pcb|kicad|spice|arduino|esp32|iot|sensor)\b", 0.8),
    ("science-and-research.academic-literature.preprints", r"\b(arxiv|pubmed|preprint|doi|bibtex|citation|scholarly|peer-reviewed)\b", 0.9),
    ("science-and-research.natural-sciences", r"\b(physics|chemistry|biology|genomics|molecule|protein|ecology|quantum|lab data)\b", 0.8),
    ("science-and-research.earth-and-space", r"\b(weather|climate|astronomy|nasa|ephemeris|earthquake|volcano|wildfire|geospatial|gis)\b", 0.8),
    ("business-and-finance.economics-and-markets", r"\b(bank of canada|inflation|cpi|gdp|interest rate|exchange rate|forex|stock|crypto|bitcoin|mortgage|earnings)\b", 0.8),
    ("business-and-finance.commerce", r"\b(shopify|e-commerce|ecommerce|retail|crm|b2b leads|ads library|google ads|meta ads|invoice)\b", 0.75),
    ("business-and-finance.productivity-and-work.scheduling", r"\b(calendar|ical|ics|time zone|timezone|meeting poll|roster|shift work|appointment)\b", 0.8),
    ("business-and-finance.productivity-and-work", r"\b(todo|task manager|kanban|notion|linear|jira|asana|email|gmail|reminder|workflow|spreadsheet)\b", 0.7),
    ("business-and-finance.legal-and-compliance", r"\b(case law|legislation|canlii|contract|tender|procurement|gdpr|compliance|tax filing)\b", 0.8),
    ("society-and-government.public-data.open-data-portals", r"\b(ckan|open\.canada\.ca|data\.gov|open data portal|census|government dataset|public records)\b", 0.9),
    ("society-and-government.humanities-and-history.linguistics", r"\b(linguistic|etymolog|dictionary|thesaurus|phonetic|grammar|corpus|translation|lexicon|wiktionary)\b", 0.85),
    ("society-and-government.humanities-and-history", r"\b(history|historical|archive|museum|genealogy|heritage|anthropolog|sociolog|folklore)\b", 0.8),
    ("society-and-government.education-and-learning", r"\b(tutor|curriculum|lesson|course|flashcard|study guide|stem|education|academy)\b", 0.75),
    ("society-and-government.social-and-communication", r"\b(discord|telegram|whatsapp|slack|reddit|bluesky|mastodon|forum|community|chat|messaging)\b", 0.75),
    ("arts-and-culture.media-and-creative", r"\b(figma|canva|audio|music|midi|synth|video|podcast|photography|illustration|typography|font)\b", 0.75),
    ("arts-and-culture.literature-and-publishing", r"\b(ebook|epub|open library|goodreads|novel|screenplay|story bible|storytelling|fiction|bibliograph)\b", 0.8),
    ("arts-and-culture.games-and-entertainment.game-dev.godot", r"\b(godot|gdscript)\b", 0.95),
    ("arts-and-culture.games-and-entertainment.game-dev", r"\b(unity|unreal engine|gamedev|game engine|shader|sprite|level design|multiplayer server)\b", 0.85),
    ("arts-and-culture.games-and-entertainment.tcg.pokemon", r"\b(pokemon|pokémon|pokedex|pokédex|pokeapi|tcg pocket)\b", 0.95),
    ("arts-and-culture.games-and-entertainment.tcg", r"\b(trading card|tcg|mtg|magic: the gathering|yugioh|card slab)\b", 0.85),
    ("arts-and-culture.games-and-entertainment", r"\b(steam|ttrpg|dnd|d&d|pathfinder|tabletop|board game|anime|manga|imdb|tmdb|movie)\b", 0.75),
    ("lifestyle-and-everyday.travel-and-places", r"\b(flight|airport|hotel|itinerary|trip plan|transit|train|gpx|restaurant)\b", 0.75),
    ("lifestyle-and-everyday.health-and-wellness", r"\b(medical|clinical|medicare|nutrition|fitness|workout|mental health|therapy)\b", 0.8),
    ("lifestyle-and-everyday.food-and-home", r"\b(recipe|meal plan|grocery|cooking|dehumidifier|heat pump|smart home)\b", 0.75),
]


@dataclass(frozen=True)
class TaxonomyRunSummary:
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


class TaxonomyStore:
    """Manages universal 4-level taxonomy nodes and deterministic assignments."""

    def __init__(self, db: InventoryDatabase) -> None:
        self.db = db
        self.conn: sqlite3.Connection = db.conn
        self.initialize()

    def initialize(self) -> None:
        self.conn.executescript(TAXONOMY_SCHEMA_SQL)
        self.conn.commit()

    def seed_defaults(self) -> int:
        with self.conn:
            for tid, level, parent_id, name, desc in DEFAULT_TAXONOMY_NODES:
                self.conn.execute(
                    """
                    INSERT INTO taxonomy_nodes (taxonomy_id, level, parent_id, display_name, description)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(taxonomy_id) DO UPDATE SET
                        level = excluded.level,
                        parent_id = excluded.parent_id,
                        display_name = excluded.display_name,
                        description = excluded.description
                    """,
                    (tid, level, parent_id, name, desc),
                )
        return len(DEFAULT_TAXONOMY_NODES)

    def _ancestors(self, taxonomy_id: str, parent_map: dict[str, str | None]) -> list[str]:
        chain: list[str] = []
        cur: str | None = taxonomy_id
        while cur is not None:
            chain.append(cur)
            cur = parent_map.get(cur)
        return chain

    def run_classification(
        self,
        source_id: str = "official",
        rule_version: str = TAXONOMY_RULE_VERSION,
        limit: int | None = None,
    ) -> TaxonomyRunSummary:
        """Assign universal taxonomy nodes deterministically; leave unmatched unresolved."""
        self.seed_defaults()
        parent_map = {
            r[0]: r[1]
            for r in self.conn.execute("SELECT taxonomy_id, parent_id FROM taxonomy_nodes").fetchall()
        }
        compiled = [
            (tid, re.compile(pattern, re.IGNORECASE), conf)
            for tid, pattern, conf in DEFAULT_TAXONOMY_RULES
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
                matched: dict[str, tuple[float, str]] = {}
                for tid, regex, conf in compiled:
                    m = regex.search(haystack)
                    if m:
                        ev = f"match:{m.group(0)}"
                        for anc in self._ancestors(tid, parent_map):
                            prev = matched.get(anc)
                            if prev is None or conf > prev[0]:
                                matched[anc] = (conf, ev if anc == tid else f"inherited:{tid}:{m.group(0)}")
                # Remove previous assignments for this (source_id, registry_id, rule_version)
                # so metadata changes or newly unmatched servers never leave stale rows behind.
                self.conn.execute(
                    """
                    DELETE FROM server_taxonomy_assignments
                    WHERE source_id = ? AND registry_id = ? AND rule_version = ?
                    """,
                    (source_id, s["registry_id"], rule_version),
                )
                if matched:
                    classified_servers += 1
                    for tid, (conf, ev) in matched.items():
                        self.conn.execute(
                            """
                            INSERT INTO server_taxonomy_assignments (
                                source_id, registry_id, taxonomy_id, rule_version,
                                confidence, evidence, assigned_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (source_id, s["registry_id"], tid, rule_version, conf, ev, ts),
                        )
                        assignments_written += 1
                else:
                    unresolved_servers += 1

        return TaxonomyRunSummary(
            servers_scanned=len(servers),
            assignments_written=assignments_written,
            classified_servers=classified_servers,
            unresolved_servers=unresolved_servers,
            rule_version=rule_version,
            source_id=source_id,
        )

    def list_nodes_with_counts(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT n.taxonomy_id, n.level, n.parent_id, n.display_name, n.description,
                   COUNT(DISTINCT a.registry_id) AS server_count
            FROM taxonomy_nodes n
            LEFT JOIN server_taxonomy_assignments a ON a.taxonomy_id = n.taxonomy_id
            GROUP BY n.taxonomy_id, n.level, n.parent_id, n.display_name, n.description
            ORDER BY n.taxonomy_id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def for_server(self, registry_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT a.source_id, a.taxonomy_id, n.level, n.display_name,
                   a.confidence, a.evidence, a.rule_version, a.assigned_at
            FROM server_taxonomy_assignments a
            JOIN taxonomy_nodes n ON n.taxonomy_id = a.taxonomy_id
            WHERE a.registry_id = ?
            ORDER BY a.taxonomy_id ASC
            """,
            (registry_id,),
        ).fetchall()
        return [dict(r) for r in rows]

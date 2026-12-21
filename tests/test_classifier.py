"""Tests for Milestone 2 FTS5 indexing, deterministic multi-label classification, and human review."""

from __future__ import annotations

import json
from pathlib import Path

from mcp_treasure_hunter.classifier import ClassificationStore, DEFAULT_CATEGORIES
from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.models import parse_server_envelope


def _seed_sample_db(db: InventoryDatabase) -> None:
    db.create_run("run-cls", api_version="v0.1", base_url="https://example.test", page_limit=10)
    entries = [
        {
            "server": {
                "name": "ca.example/boc-rates",
                "title": "Bank of Canada Economic Data",
                "description": "Query Bank of Canada CPI, inflation, and CAD interest rates for Canadian government research.",
            }
        },
        {
            "server": {
                "name": "io.example/obsidian-pkm",
                "title": "Obsidian Vault Bridge",
                "description": "Manage markdown vault notes, wikilinks, and YAML frontmatter for Dewlos workflows.",
            }
        },
        {
            "server": {
                "name": "io.example/pokedex",
                "title": "PokeAPI Assistant",
                "description": "Look up Pokémon stats, sprites, and TCG cards.",
            }
        },
        {
            "server": {
                "name": "io.example/mystery-widget",
                "title": "Zzqvux Telemetry",
                "description": "Obscure industrial valve calibrator.",
            }
        },
    ]
    records = [parse_server_envelope(e, api_version="v0.1") for e in entries]
    db.commit_page(
        run_id="run-cls",
        page_number=1,
        request_cursor=None,
        next_cursor=None,
        records=records,
        seen_cursors=[],
    )


def test_seeds_all_20_categories_and_fts_search(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_sample_db(db)
        store = ClassificationStore(db)
        cats, rules = store.seed_defaults()
        assert cats == len(DEFAULT_CATEGORIES) == 20
        assert rules > 0

        indexed = store.rebuild_fts()
        assert indexed == 4

        hits = store.search_fts("inflation")
        assert [h["registry_id"] for h in hits] == ["ca.example/boc-rates"]

        hits_obs = store.search_fts("Dewlos")
        assert [h["registry_id"] for h in hits_obs] == ["io.example/obsidian-pkm"]


def test_deterministic_multi_label_and_unmatched_preservation(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_sample_db(db)
        store = ClassificationStore(db)
        summary = store.run_deterministic()
        assert summary.servers_scanned == 4
        assert summary.matched_servers == 3
        assert summary.unmatched_servers == 1

        boc = store.effective_classifications("ca.example/boc-rates")
        assert "canadian-economics" in boc["effective_categories"]
        assert "canadian-government-public-data" in boc["effective_categories"]

        poke = store.effective_classifications("io.example/pokedex")
        assert poke["effective_categories"] == ["pokemon"]

        mystery = store.effective_classifications("io.example/mystery-widget")
        assert mystery["effective_categories"] == ["unexpected-discoveries"]


def test_human_review_overrides_without_deleting_automated_history(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_sample_db(db)
        store = ClassificationStore(db)
        store.run_deterministic()

        store.add_human_review(
            registry_id="io.example/mystery-widget",
            category_id="unexpected-discoveries",
            decision="rejected",
            notes="Just industrial telemetry.",
        )
        store.add_human_review(
            registry_id="io.example/mystery-widget",
            category_id="science",
            decision="confirmed",
            notes="Useful for engineering research.",
        )
        eff = store.effective_classifications("io.example/mystery-widget")
        assert eff["effective_categories"] == ["science"]
        # Automated audit row is preserved
        assert len(eff["automated"]) == 1
        assert eff["automated"][0]["category_id"] == "unexpected-discoveries"
        assert len(eff["human"]) == 2


def test_classification_exports(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_sample_db(db)
        store = ClassificationStore(db)
        store.rebuild_fts()
        store.run_deterministic()
        files = store.export_reports(tmp_path / "reports")
        assert len(files) == 3

        data = json.loads((tmp_path / "reports" / "classifications.json").read_text(encoding="utf-8"))
        assert data["summary"]["total_servers"] == 4
        assert data["summary"]["fts_indexed"] == 4
        md = (tmp_path / "reports" / "classification-summary.md").read_text(encoding="utf-8")
        assert "Canadian economics (`canadian-economics`)" in md

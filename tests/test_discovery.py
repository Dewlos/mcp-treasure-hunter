"""Offline Milestone 4 discovery tests."""
from pathlib import Path

import pytest

from mcp_treasure_hunter.classifier import ClassificationStore
from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.discovery import DiscoveryStore


def _add(db, rid, description):
    with db.conn:
        db.conn.execute(
            "INSERT INTO servers (registry_id, name, description, api_version, raw_json, first_observed_at, last_observed_at) "
            "VALUES (?, ?, ?, 'v0.1', '{}', '2026-01-01', '2026-01-01')",
            (rid, rid, description),
        )


def test_gems_explore_and_user_exclusion(tmp_path: Path):
    with InventoryDatabase(tmp_path / "test.db") as db:
        _add(db, "a", "Obsidian markdown vault tools")
        _add(db, "b", "Weather forecasts")
        store = DiscoveryStore(db)
        store.platform.create_profile("p", "Explorer")
        store.platform.add_interest("p", "obsidian", "Obsidian")
        assert [r["registry_id"] for r in store.gems("p")] == ["a"]
        assert store.gems("p")[0]["reasons"] == ["Obsidian"]
        assert [r["registry_id"] for r in store.explore("p", "weather")] == ["b"]
        store.platform.annotate_server("a", "p", "not-interested")
        assert store.gems("p") == []
        assert [r["registry_id"] for r in store.explore("p")] == ["b"]


def test_surprise_is_repeatable_and_read_only(tmp_path: Path):
    with InventoryDatabase(tmp_path / "test.db") as db:
        for i in range(15):
            _add(db, f"s{i:02}", "Miscellaneous tools")
        store = DiscoveryStore(db)
        store.platform.create_profile("p", "Explorer")
        first = store.surprise("p", seed="fixed", limit=5)
        assert first == store.surprise("p", seed="fixed", limit=5)
        assert len({r["registry_id"] for r in first}) == 5
        assert db.count_servers() == 15
        with pytest.raises(ValueError):
            store.explore("missing")
        with pytest.raises(ValueError):
            store.surprise("p", limit=0)


def test_fts5_gems_namespace_diversity_and_notes_untouched(tmp_path: Path):
    with InventoryDatabase(tmp_path / "test.db") as db:
        _add(db, "io.spam/one", "Obsidian notes helper")
        _add(db, "io.spam/two", "Obsidian notes helper")
        _add(db, "io.spam/three", "Obsidian notes helper")
        _add(db, "io.other/four", "Obsidian vault helper")
        _add(db, "io.random/five", "Astronomy star chart")

        ClassificationStore(db).rebuild_fts()
        store = DiscoveryStore(db)
        store.platform.create_profile("p", "Explorer")
        store.platform.add_interest("p", "obsidian", "Obsidian", "markdown vault")
        note = store.platform.add_note("p", "io.other/four", "Keep this note safe.")
        store.platform.annotate_server("io.other/four", "p", "favourite")

        gems = store.gems("p", limit=3, max_per_namespace=1)
        ids = [g["registry_id"] for g in gems]
        # Diversity puts io.other/four in top 2 ahead of second/third io.spam/* entry!
        assert "io.other/four" in ids[:2]

        outside = store.surprise("p", seed="s1", limit=5, exclude_interests=True)
        assert [r["registry_id"] for r in outside] == ["io.random/five"]

        # Verify personal notes and favourites are completely untouched
        assert store.platform.list_notes("p", "io.other/four")[0]["note_id"] == note["note_id"]
        assert any(
            a["label_id"] == "favourite"
            for a in store.platform.get_annotations("io.other/four", "p")
        )


def test_surprise_excludes_interests_without_losing_eligible_results(tmp_path: Path):
    with InventoryDatabase(tmp_path / "test.db") as db:
        store = DiscoveryStore(db)
        store.platform.create_profile("p", "Explorer")
        store.platform.add_interest("p", "obsidian", "Obsidian")

        for i in range(120):
            _add(db, f"matching-{i:03}", "Obsidian integration")
        for i in range(5):
            _add(db, f"eligible-{i:03}", "Weather forecasts")

        first = store.surprise("p", seed="fixed", limit=5, exclude_interests=True)
        assert len(first) == 5
        assert {item["registry_id"] for item in first} == {
            f"eligible-{i:03}" for i in range(5)
        }
        assert first == store.surprise("p", seed="fixed", limit=5, exclude_interests=True)


def test_gems_ignores_bracketed_metadata_prefixes(tmp_path: Path):
    with InventoryDatabase(tmp_path / "test.db") as db:
        _add(db, "io.unrelated/cat", "E-commerce product category manager with zero interest overlap")
        _add(db, "io.real/pokemon", "Pokedex stats and Pokemon TCG lookup")
        store = DiscoveryStore(db)
        store.platform.create_profile("tyler", "Tyler")
        store.platform.add_interest(
            "tyler",
            "pokemon",
            "Pokemon",
            "[Restored taxonomy category] Pokemon data and Pokedex.",
        )
        store.platform.add_interest(
            "tyler",
            "cad-robotics",
            "CAD and Robotics",
            "[New interest] Parametric 3D CAD and MuJoCo simulation.",
        )
        gems = store.gems("tyler", limit=10)
        ids = [g["registry_id"] for g in gems]
        assert ids == ["io.real/pokemon"]
        assert "category" not in gems[0]["matched_terms"]
        assert "interest" not in gems[0]["matched_terms"]

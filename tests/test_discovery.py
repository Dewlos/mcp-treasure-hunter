"""Offline Milestone 4 discovery tests."""
from pathlib import Path

import pytest

from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.discovery import DiscoveryStore


def _add(db, rid, description):
    with db.conn:
        db.conn.execute("INSERT INTO servers (registry_id, name, description, api_version, raw_json, first_observed_at, last_observed_at) VALUES (?, ?, ?, 'v0.1', '{}', '2026-01-01', '2026-01-01')", (rid, rid, description))


def test_gems_explore_and_user_exclusion(tmp_path: Path):
    with InventoryDatabase(tmp_path / 'test.db') as db:
        _add(db, 'a', 'Obsidian markdown vault tools')
        _add(db, 'b', 'Weather forecasts')
        store = DiscoveryStore(db)
        store.platform.create_profile('p', 'Explorer')
        store.platform.add_interest('p', 'obsidian', 'Obsidian')
        assert [r['registry_id'] for r in store.gems('p')] == ['a']
        assert store.gems('p')[0]['reasons'] == ['Obsidian']
        assert [r['registry_id'] for r in store.explore('p', 'weather')] == ['b']
        store.platform.annotate_server('a', 'p', 'not-interested')
        assert store.gems('p') == []
        assert [r['registry_id'] for r in store.explore('p')] == ['b']


def test_surprise_is_repeatable_and_read_only(tmp_path: Path):
    with InventoryDatabase(tmp_path / 'test.db') as db:
        for i in range(15):
            _add(db, f's{i:02}', 'Miscellaneous tools')
        store = DiscoveryStore(db)
        store.platform.create_profile('p', 'Explorer')
        first = store.surprise('p', seed='fixed', limit=5)
        assert first == store.surprise('p', seed='fixed', limit=5)
        assert len({r['registry_id'] for r in first}) == 5
        assert db.count_servers() == 15
        with pytest.raises(ValueError):
            store.explore('missing')
        with pytest.raises(ValueError):
            store.surprise('p', limit=0)

"""Offline tests for Milestone 02 universal Area/Domain/Subject/Topic taxonomy."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.models import parse_server_envelope
from mcp_treasure_hunter.profiles import PlatformStore
from mcp_treasure_hunter.taxonomy import DEFAULT_TAXONOMY_NODES, TaxonomyStore
from mcp_treasure_hunter.web import create_server


def _seed(db: InventoryDatabase) -> None:
    db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
    recs = [
        parse_server_envelope(
            {"server": {"name": "io.example/godot-helper", "description": "Edit Godot scenes and GDScript.", "version": "1.0.0"}},
            api_version="v0.1",
        ),
        parse_server_envelope(
            {"server": {"name": "io.example/mystery", "description": "Zzqvux telemetry adapter.", "version": "0.1.0"}},
            api_version="v0.1",
        ),
    ]
    db.commit_page("r1", 1, None, None, recs, [])


def test_taxonomy_hierarchy_and_deterministic_assignment_and_unresolved(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "tax.db") as db:
        _seed(db)
        store = TaxonomyStore(db)
        seeded = store.seed_defaults()
        assert seeded == len(DEFAULT_TAXONOMY_NODES)

        # Verify every non-area node references a valid parent of the exact preceding level
        level_order = {"area": None, "domain": "area", "subject": "domain", "topic": "subject"}
        by_id = {tid: (lvl, parent) for tid, lvl, parent, _, _ in DEFAULT_TAXONOMY_NODES}
        for tid, lvl, parent, _, _ in DEFAULT_TAXONOMY_NODES:
            expected_parent_level = level_order[lvl]
            if expected_parent_level is None:
                assert parent is None
            else:
                assert parent in by_id
                assert by_id[parent][0] == expected_parent_level

        # Run twice to verify idempotency
        s1 = store.run_classification(source_id="official")
        s2 = store.run_classification(source_id="official")
        assert s1.classified_servers == 1
        assert s1.unresolved_servers == 1
        assert s2.assignments_written == s1.assignments_written

        # Godot inherits full 4-level path: area -> domain -> subject -> topic
        paths = {r["taxonomy_id"] for r in store.for_server("io.example/godot-helper")}
        assert paths == {
            "arts-and-culture",
            "arts-and-culture.games-and-entertainment",
            "arts-and-culture.games-and-entertainment.game-dev",
            "arts-and-culture.games-and-entertainment.game-dev.godot",
        }
        # Mystery stays honestly unresolved (0 assignments)
        assert store.for_server("io.example/mystery") == []

        # Personal labels do not modify universal taxonomy
        pstore = PlatformStore(db)
        pstore.create_profile("u1", "User 1")
        pstore.set_exclusive_selection("io.example/mystery", "u1", "label", "gem")
        assert store.for_server("io.example/mystery") == []

        # Updating server metadata removes stale taxonomy classifications
        with db.conn:
            db.conn.execute(
                "UPDATE servers SET name = 'io.example/sql-helper', description = 'SQLite query helper.' WHERE registry_id = 'io.example/godot-helper'"
            )
        store.run_classification(source_id="official")
        updated_paths = {r["taxonomy_id"] for r in store.for_server("io.example/godot-helper")}
        assert "arts-and-culture.games-and-entertainment.game-dev.godot" not in updated_paths
        assert "technology.data-and-databases.sql" in updated_paths

        # Changing metadata to match no rules clears all stale classifications
        with db.conn:
            db.conn.execute(
                "UPDATE servers SET name = 'io.example/plain', description = 'Zzqvux nothing matches.' WHERE registry_id = 'io.example/godot-helper'"
            )
        s_clear = store.run_classification(source_id="official")
        assert s_clear.unresolved_servers == 2
        assert store.for_server("io.example/godot-helper") == []


def test_taxonomy_read_only_web_api(tmp_path: Path) -> None:
    db_path = tmp_path / "taxweb.db"
    with InventoryDatabase(db_path) as db:
        _seed(db)
        TaxonomyStore(db).run_classification()

    server = create_server(db_path=db_path, host="127.0.0.1", port=0)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(base + "/", timeout=5) as r:
            html = r.read().decode("utf-8")
        for token in ("Universal Library", 'id="tax-area"', 'id="tax-domain"', 'id="tax-subject"', 'id="tax-topic"'):
            assert token in html

        with urllib.request.urlopen(base + "/api/taxonomy", timeout=5) as r:
            nodes = json.loads(r.read().decode("utf-8"))
        assert len(nodes) == len(DEFAULT_TAXONOMY_NODES)

        with urllib.request.urlopen(
            base + "/api/taxonomy/arts-and-culture.games-and-entertainment.game-dev.godot?limit=10&offset=0",
            timeout=5,
        ) as r:
            data = json.loads(r.read().decode("utf-8"))
        assert data["total"] == 1
        assert data["results"][0]["registry_id"] == "io.example/godot-helper"
        assert data["results"][0]["source_id"] == "official"

        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(base + "/api/taxonomy/nonexistent.node", timeout=5)
        assert exc.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

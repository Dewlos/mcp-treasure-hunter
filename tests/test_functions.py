"""Offline tests for Milestone 03 universal function classification."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.functions import DEFAULT_FUNCTIONS, FunctionStore
from mcp_treasure_hunter.models import parse_server_envelope
from mcp_treasure_hunter.profiles import PlatformStore
from mcp_treasure_hunter.web import create_server


def _seed(db: InventoryDatabase) -> None:
    db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
    recs = [
        parse_server_envelope(
            {"server": {"name": "io.example/doc-conv", "description": "Convert PDFs and OCR tables into Markdown.", "version": "1.0.0"}},
            api_version="v0.1",
        ),
        parse_server_envelope(
            {"server": {"name": "io.example/mystery", "description": "Zzqvux widget.", "version": "0.1.0"}},
            api_version="v0.1",
        ),
    ]
    db.commit_page("r1", 1, None, None, recs, [])


def test_function_classification_idempotent_stale_cleanup_and_isolation(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "fn.db") as db:
        _seed(db)
        store = FunctionStore(db)
        assert store.seed_defaults() == len(DEFAULT_FUNCTIONS)

        s1 = store.run_classification(source_id="official")
        s2 = store.run_classification(source_id="official")
        assert s1.classified_servers == 1
        assert s1.unresolved_servers == 1
        assert s2.assignments_written == s1.assignments_written

        fids = {r["function_id"] for r in store.for_server("io.example/doc-conv")}
        assert "file-and-document-processing" in fids
        assert store.for_server("io.example/mystery") == []

        # Personal labels do not modify function classification
        pstore = PlatformStore(db)
        pstore.create_profile("u1", "User 1")
        pstore.set_exclusive_selection("io.example/mystery", "u1", "label", "gem")
        assert store.for_server("io.example/mystery") == []

        # Metadata update purges stale assignments
        with db.conn:
            db.conn.execute(
                "UPDATE servers SET name = 'io.example/calc', description = 'Mortgage calculator and math solver.' WHERE registry_id = 'io.example/doc-conv'"
            )
        store.run_classification(source_id="official")
        new_fids = {r["function_id"] for r in store.for_server("io.example/doc-conv")}
        assert "file-and-document-processing" not in new_fids
        assert "calculation-and-simulation" in new_fids


def test_functions_read_only_web_api(tmp_path: Path) -> None:
    db_path = tmp_path / "fnweb.db"
    with InventoryDatabase(db_path) as db:
        _seed(db)
        FunctionStore(db).run_classification()

    server = create_server(db_path=db_path, host="127.0.0.1", port=0)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(base + "/", timeout=5) as r:
            html = r.read().decode("utf-8")
        assert 'id="fn-select"' in html

        with urllib.request.urlopen(base + "/api/functions", timeout=5) as r:
            items = json.loads(r.read().decode("utf-8"))
        assert len(items) == len(DEFAULT_FUNCTIONS)

        with urllib.request.urlopen(base + "/api/functions/file-and-document-processing?limit=10&offset=0", timeout=5) as r:
            data = json.loads(r.read().decode("utf-8"))
        assert data["total"] == 1
        assert data["results"][0]["registry_id"] == "io.example/doc-conv"

        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(base + "/api/functions/unknown-func", timeout=5)
        assert exc.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

"""Tests for CSV, JSON, and Markdown export accuracy."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.exporter import export_csv, export_json, export_markdown
from mcp_treasure_hunter.models import parse_server_envelope


def test_exports_csv_json_and_markdown_accurately(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        db.create_run("run-exp", api_version="v0.1", base_url="https://registry.modelcontextprotocol.io", page_limit=10)
        rec1 = parse_server_envelope(
            {
                "server": {
                    "name": "io.example/alpha",
                    "title": "Alpha Tool",
                    "description": "An example tool | with pipe",
                    "version": "1.0.0",
                    "repository": {"url": "https://github.com/example/alpha"},
                    "websiteUrl": "https://alpha.example.com",
                    "remotes": [{"type": "streamable-http", "url": "https://alpha.example.com/mcp"}],
                    "packages": [{"registryType": "npm", "identifier": "@example/alpha"}],
                },
                "_meta": {
                    "io.modelcontextprotocol.registry/official": {
                        "status": "active",
                        "isLatest": True,
                    }
                },
            },
            api_version="v0.1",
        )
        rec2 = parse_server_envelope(
            {
                "server": {"name": "io.example/beta"},
                "_meta": {
                    "io.modelcontextprotocol.registry/official": {
                        "status": "deprecated",
                        "isLatest": True,
                    }
                },
            },
            api_version="v0.1",
        )
        db.commit_page(
            run_id="run-exp",
            page_number=1,
            request_cursor=None,
            next_cursor=None,
            records=[rec1, rec2],
            seen_cursors=[],
        )
        db.mark_run_status("run-exp", status="completed")

        csv_path = export_csv(db, tmp_path / "out" / "inventory.csv")
        json_path = export_json(db, tmp_path / "out" / "inventory.json")
        md_path = export_markdown(db, tmp_path / "out" / "inventory-summary.md")

    # Verify CSV
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2
    assert rows[0]["registry_id"] == "io.example/alpha"
    assert rows[0]["remote_count"] == "1"
    assert rows[0]["package_count"] == "1"
    assert rows[1]["registry_id"] == "io.example/beta"
    assert rows[1]["registry_status"] == "deprecated"
    assert rows[1]["description"] == ""

    # Verify JSON
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["total_servers"] == 2
    assert data["status_breakdown"] == {"active": 1, "deprecated": 1}
    assert data["servers"][0]["remotes"][0]["url"] == "https://alpha.example.com/mcp"
    assert data["servers"][0]["raw_record"]["server"]["name"] == "io.example/alpha"

    # Verify Markdown
    md = md_path.read_text(encoding="utf-8")
    assert "Total unique servers: 2" in md
    assert "| active | 1 |" in md
    assert "| deprecated | 1 |" in md
    assert "`io.example/alpha`" in md
    assert "\\| with pipe" in md

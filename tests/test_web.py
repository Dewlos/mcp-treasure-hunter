"""Offline tests for Milestone 5 local web interface (bound to 127.0.0.1 ephemeral port)."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.models import parse_server_envelope
from mcp_treasure_hunter.web import create_server


def _req(base: str, path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


def test_local_web_ui_end_to_end(tmp_path: Path) -> None:
    db_path = tmp_path / "web.db"
    export_dir = tmp_path / "exports"
    with InventoryDatabase(db_path) as db:
        db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
        rec = parse_server_envelope(
            {
                "server": {
                    "name": "io.example/obsidian-gem",
                    "title": "Obsidian Gem",
                    "description": "Helpful markdown vault assistant.",
                    "version": "1.0.0",
                },
                "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}},
            },
            api_version="v0.1",
        )
        db.commit_page("r1", 1, None, None, [rec], [])

    server = create_server(db_path=db_path, host="127.0.0.1", port=0, export_dir=export_dir)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # 1. Index HTML serves cleanly
        code, html = _req(base, "/")
        assert code == 200
        assert "MCP Treasure Hunter" in html

        # 2. Status endpoint
        _, raw = _req(base, "/api/status")
        assert json.loads(raw)["total_servers"] == 1

        # 3. Create profile & add interest
        code, _ = _req(base, "/api/profiles", method="POST", payload={"profile_id": "tyler", "display_name": "Tyler"})
        assert code == 201
        code, _ = _req(
            base,
            "/api/profiles/tyler/interests",
            method="POST",
            payload={"display_name": "Obsidian", "description": "markdown vault"},
        )
        assert code == 201

        # 4. Find My Gems
        _, raw = _req(base, "/api/discover/gems?profile=tyler")
        assert [r["registry_id"] for r in json.loads(raw)["results"]] == ["io.example/obsidian-gem"]

        # 5. Toggle Favourite on & check My Collection
        _, raw = _req(
            base,
            "/api/labels/toggle",
            method="POST",
            payload={"profile_id": "tyler", "registry_id": "io.example/obsidian-gem", "label_id": "favourite"},
        )
        assert json.loads(raw)["action"] == "added"
        _, raw = _req(base, "/api/collection?profile=tyler&label=favourite")
        assert len(json.loads(raw)["results"]) == 1

        # 6. Add note & verify Server Details
        code, _ = _req(
            base,
            "/api/notes",
            method="POST",
            payload={"profile_id": "tyler", "registry_id": "io.example/obsidian-gem", "content": "Worth trying!"},
        )
        assert code == 201
        _, raw = _req(base, "/api/servers/io.example%2Fobsidian-gem?profile=tyler")
        detail = json.loads(raw)
        assert detail["notes"][0]["content"] == "Worth trying!"

        # 7. Generate report
        _, raw = _req(
            base,
            "/api/reports/export",
            method="POST",
            payload={"profile_id": "tyler", "report_type": "favourites", "format": "markdown"},
        )
        files = json.loads(raw)["exported_files"]
        assert len(files) == 1
        assert Path(files[0]).exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_refuses_non_loopback_bind(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="127.0.0.1"):
        create_server(db_path=tmp_path / "x.db", host="0.0.0.0", port=0)

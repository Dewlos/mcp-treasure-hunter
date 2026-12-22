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


def test_duplicate_port_fails_cleanly_and_original_stays_up(tmp_path: Path) -> None:
    db_path = tmp_path / "port.db"
    server = create_server(db_path=db_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Second bind on the same port must fail cleanly (even on Windows)
        with pytest.raises(OSError):
            create_server(db_path=db_path, host="127.0.0.1", port=port)

        # Original server remains fully operational
        code, raw = _req(base, "/api/status")
        assert code == 200
        assert json.loads(raw)["total_servers"] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_url_scheme_validation_and_origin_and_path_traversal(tmp_path: Path) -> None:
    import urllib.error
    from mcp_treasure_hunter.web import is_safe_external_url

    # Legitimate URLs allowed
    assert is_safe_external_url("https://github.com/Dewlos/mcp-treasure-hunter") is True
    assert is_safe_external_url("https://example.com/path?a=1&b=2#top") is True
    assert is_safe_external_url("http://example.org:8080/docs") is True
    # Unsafe URL schemes rejected
    assert is_safe_external_url("javascript:alert(1)") is False
    assert is_safe_external_url("data:text/html,<script>alert(1)</script>") is False
    assert is_safe_external_url("vbscript:msgbox(1)") is False
    assert is_safe_external_url("file:///C:/Windows/win.ini") is False
    assert is_safe_external_url("") is False
    assert is_safe_external_url(None) is False

    db_path = tmp_path / "sec.db"
    export_dir = tmp_path / "exports"
    server = create_server(db_path=db_path, host="127.0.0.1", port=0, export_dir=export_dir)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Cross-origin POST rejected with 403
        req = urllib.request.Request(
            base + "/api/profiles",
            data=json.dumps({"profile_id": "evil", "display_name": "Evil"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code == 403

        # Same-origin loopback POST allowed (201)
        req_ok = urllib.request.Request(
            base + "/api/profiles",
            data=json.dumps({"profile_id": "safe", "display_name": "Safe"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base},
            method="POST",
        )
        with urllib.request.urlopen(req_ok, timeout=5) as resp:
            assert resp.status == 201

        # Path traversal in report export rejected with 400
        req_trav = urllib.request.Request(
            base + "/api/reports/export",
            data=json.dumps({"profile_id": "../escape", "report_type": "all", "format": "json"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_trav:
            urllib.request.urlopen(req_trav, timeout=5)
        assert exc_trav.value.code == 400
        assert not (tmp_path / "escape").exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_profile_counts_switching_and_readonly_category_browser(tmp_path: Path) -> None:
    from mcp_treasure_hunter.classifier import ClassificationStore

    db_path = tmp_path / "cat.db"
    with InventoryDatabase(db_path) as db:
        db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
        rec = parse_server_envelope(
            {
                "server": {
                    "name": "io.example/poke",
                    "title": "Poke Helper",
                    "description": "Pokemon TCG card data.",
                    "version": "1.0.0",
                },
                "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}},
            },
            api_version="v0.1",
        )
        db.commit_page("r1", 1, None, None, [rec], [])
        ClassificationStore(db).run_deterministic()

    server = create_server(db_path=db_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Index includes category browser & profile-refresh wiring (no localStorage required)
        _, html = _req(base, "/")
        assert "Browse Categories" in html
        assert "onProfileChanged()" in html
        assert "localStorage" not in html

        # Create personal profile with interest + individual investigate promotion
        _req(base, "/api/profiles", "POST", {"profile_id": "tyler", "display_name": "Tyler"})
        _req(base, "/api/profiles/tyler/interests", "POST", {"display_name": "Pokemon", "description": "TCG"})
        _req(base, "/api/labels/toggle", "POST", {"profile_id": "tyler", "registry_id": "io.example/poke", "label_id": "investigate"})

        # /api/profiles exposes interest_count and annotation_count
        _, raw_profs = _req(base, "/api/profiles")
        profs = {p["profile_id"]: p for p in json.loads(raw_profs)}
        assert profs["default"]["interest_count"] == 0
        assert profs["tyler"]["interest_count"] == 1
        assert profs["tyler"]["annotation_count"] == 1

        # /api/categories returns automated suggestions read-only
        _, raw_cats = _req(base, "/api/categories")
        cats = {c["category_id"]: c for c in json.loads(raw_cats)}
        assert cats["pokemon"]["server_count"] == 1

        _, raw_poke = _req(base, "/api/categories/pokemon?profile=tyler")
        poke = json.loads(raw_poke)
        assert poke["count"] == 1
        assert poke["results"][0]["classification_type"] == "automated_suggestion"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_get_host_validation_and_category_pagination_and_errors(tmp_path: Path) -> None:
    import urllib.error
    import urllib.parse
    from mcp_treasure_hunter.classifier import ClassificationStore

    db_path = tmp_path / "pag.db"
    with InventoryDatabase(db_path) as db:
        db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
        recs = [
            parse_server_envelope(
                {
                    "server": {"name": f"io.example/poke-{i}", "description": "Pokemon TCG card data.", "version": "1.0.0"},
                    "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}},
                },
                api_version="v0.1",
            )
            for i in (1, 2)
        ]
        db.commit_page("r1", 1, None, None, recs, [])
        ClassificationStore(db).run_deterministic()

    server = create_server(db_path=db_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # 1. Non-loopback GET Host header rejected with 403 on both / and /api/status
        for target_path in ("/", "/api/status"):
            req = urllib.request.Request(base + target_path, headers={"Host": "evil.example"})
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=5)
            assert exc.value.code == 403

        # 2. Non-loopback POST Host header still rejected with 403
        req_post = urllib.request.Request(
            base + "/api/profiles",
            data=json.dumps({"profile_id": "bad", "display_name": "Bad"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Host": "evil.example"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_post:
            urllib.request.urlopen(req_post, timeout=5)
        assert exc_post.value.code == 403

        # 3. Invalid category_id returns 400; unknown valid slug returns 404
        for bad_cid in ("../bad", "BAD!", "a/b"):
            with pytest.raises(urllib.error.HTTPError) as exc_bad:
                _req(base, f"/api/categories/{urllib.parse.quote(bad_cid, safe='')}")
            assert exc_bad.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as exc_404:
            _req(base, "/api/categories/does-not-exist")
        assert exc_404.value.code == 404

        # 4. Empty valid category returns 200 with zero results
        code, raw_empty = _req(base, "/api/categories/science")
        assert code == 200
        empty_data = json.loads(raw_empty)
        assert empty_data["count"] == 0
        assert empty_data["total"] == 0
        assert empty_data["has_more"] is False

        # 5. Bounded pagination works accurately
        _, raw_p1 = _req(base, "/api/categories/pokemon?limit=1&offset=0")
        p1 = json.loads(raw_p1)
        assert p1["total"] == 2
        assert p1["count"] == 1
        assert p1["has_more"] is True
        _, raw_p2 = _req(base, "/api/categories/pokemon?limit=1&offset=1")
        p2 = json.loads(raw_p2)
        assert p2["total"] == 2
        assert p2["count"] == 1
        assert p2["has_more"] is False
        assert p1["results"][0]["registry_id"] != p2["results"][0]["registry_id"]

        # 6. Out-of-range / non-integer pagination returns 400
        for bad_qs in ("limit=0", "limit=101", "offset=-1", "limit=abc", "offset=xyz"):
            with pytest.raises(urllib.error.HTTPError) as exc_q:
                _req(base, f"/api/categories/pokemon?{bad_qs}")
            assert exc_q.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_previously_discussed_collection_view(tmp_path: Path) -> None:
    from mcp_treasure_hunter.profiles import PlatformStore

    db_path = tmp_path / "hist.db"
    with InventoryDatabase(db_path) as db:
        db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
        rec = parse_server_envelope(
            {
                "server": {"name": "io.example/hist-one", "title": "Hist One", "description": "Historical MCP.", "version": "1.0.0"},
                "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}},
            },
            api_version="v0.1",
        )
        db.commit_page("r1", 1, None, None, [rec], [])
        pstore = PlatformStore(db)
        pstore.create_profile("tyler", "Tyler")
        pstore.annotate_server("io.example/hist-one", "tyler", "investigate", source="user")
        pstore.add_note(
            "tyler",
            "io.example/hist-one",
            "Historical code: B03\nHistorical categories: canadian-economics, canadian-government-public-data\nOriginal description: Test.",
            tags=["copilot-historical", "previously-discussed"],
        )

    server = create_server(db_path=db_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _, html = _req(base, "/")
        assert "Previously Discussed" in html
        _, raw = _req(base, "/api/notes/previously-discussed?profile=tyler&limit=10&offset=0")
        data = json.loads(raw)
        assert data["total"] == 1
        assert data["count"] == 1
        assert data["has_more"] is False
        item = data["results"][0]
        assert item["registry_id"] == "io.example/hist-one"
        assert item["historical_categories"] == "canadian-economics, canadian-government-public-data"
        assert item["labels"] == ["investigate"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_exclusive_labels_tags_api_and_icons(tmp_path: Path) -> None:
    db_path = tmp_path / "excl.db"
    with InventoryDatabase(db_path) as db:
        db.create_run("r1", api_version="v0.1", base_url="https://example.test", page_limit=10)
        rec = parse_server_envelope(
            {
                "server": {"name": "io.example/excl", "title": "Excl", "description": "Test.", "version": "1.0.0"},
                "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}},
            },
            api_version="v0.1",
        )
        db.commit_page("r1", 1, None, None, [rec], [])

    server = create_server(db_path=db_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _, html = _req(base, "/")
        for token in ("💎 Gem", "⭐ Favourite", "🔎 Investigate", "🧐 Curiosity", "⚠️ Caution", "✅ Reviewed", "🔄 Recheck", "🚫 No Interest"):
            assert token in html

        _req(base, "/api/profiles", "POST", {"profile_id": "u1", "display_name": "U1"})
        _, r1 = _req(base, "/api/selection/set", "POST", {"profile_id": "u1", "registry_id": "io.example/excl", "group": "label", "value": "gem"})
        assert json.loads(r1)["label"] == "gem"

        # Toggle another label in the same group replaces it
        _, r2 = _req(base, "/api/labels/toggle", "POST", {"profile_id": "u1", "registry_id": "io.example/excl", "label_id": "curiosity"})
        assert json.loads(r2)["selection"]["label"] == "curiosity"

        # Setting a tag leaves label intact
        _, r3 = _req(base, "/api/selection/set", "POST", {"profile_id": "u1", "registry_id": "io.example/excl", "group": "tag", "value": "recheck"})
        st3 = json.loads(r3)
        assert st3["label"] == "curiosity" and st3["tag"] == "recheck"

        # Clear label via API; tag stays intact
        _, r4 = _req(base, "/api/selection/set", "POST", {"profile_id": "u1", "registry_id": "io.example/excl", "group": "label", "value": None})
        st4 = json.loads(r4)
        assert st4["label"] is None and st4["tag"] == "recheck"

        # Server details exposes selection
        _, det = _req(base, "/api/servers/io.example%2Fexcl?profile=u1")
        assert json.loads(det)["selection"]["tag"] == "recheck"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

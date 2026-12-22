"""Comprehensive tests for MCP Treasure Hunter 2.0 platform features."""

from __future__ import annotations

import json
from pathlib import Path

from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.models import parse_server_envelope
from mcp_treasure_hunter.profiles import PlatformStore, mark_unobserved_servers
from mcp_treasure_hunter.reports import ReportEngine


def _seed_servers(db: InventoryDatabase, run_id: str = "run-1") -> None:
    db.create_run(run_id, api_version="v0.1", base_url="https://example.test", page_limit=10)
    recs = [
        parse_server_envelope(
            {
                "server": {
                    "name": "ca.example/archive",
                    "title": "Canadian Archive",
                    "description": "Historical public data from Canada.",
                    "version": "1.0.0",
                    "repository": {"url": "https://github.com/example/archive"},
                },
                "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}},
            },
            api_version="v0.1",
        ),
        parse_server_envelope(
            {
                "server": {
                    "name": "io.example/curious",
                    "title": "Curious Tool",
                    "description": "A delightfully unusual MCP server.",
                    "version": "0.5.0",
                },
                "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}},
            },
            api_version="v0.1",
        ),
    ]
    db.commit_page(run_id, page_number=1, request_cursor=None, next_cursor=None, records=recs, seen_cursors=[])
    PlatformStore(db)  # ensures v2 migration columns exist
    db.conn.execute("UPDATE servers SET last_seen_run_id = ?", (run_id,))
    db.conn.commit()


def test_profile_isolation_and_custom_labels_and_multi_label(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_servers(db)
        store = PlatformStore(db)
        store.create_profile("tyler", "Tyler")
        store.create_profile("guest", "Guest")
        store.add_interest("tyler", "canadian-history", "Canadian History", "Archives and primary sources.")
        store.create_label("weekend-try", "Weekend Try", profile_id="tyler")

        # Multiple labels on the same server coexist without conflict
        store.annotate_server("ca.example/archive", "tyler", "gem", source="user", explanation="Great source")
        store.annotate_server("ca.example/archive", "tyler", "favourite", source="user")
        store.annotate_server("ca.example/archive", "tyler", "weekend-try", source="user")

        # Different profile disagrees without affecting Tyler
        store.annotate_server("ca.example/archive", "guest", "not-interested", source="user")

        tyler_labels = {a["label_id"] for a in store.get_annotations("ca.example/archive", "tyler")}
        guest_labels = {a["label_id"] for a in store.get_annotations("ca.example/archive", "guest")}
        assert tyler_labels == {"gem", "favourite", "weekend-try"}
        assert guest_labels == {"not-interested"}


def test_duplicate_classification_prevention_and_user_protection(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_servers(db)
        store = PlatformStore(db)
        store.create_profile("tyler", "Tyler")

        store.annotate_server("ca.example/archive", "tyler", "gem", source="user", explanation="Human pick")
        # Duplicate user insert updates rather than creating a second row
        store.annotate_server("ca.example/archive", "tyler", "gem", source="user", explanation="Updated pick")
        # Automated source must NOT overwrite user decision
        res = store.annotate_server("ca.example/archive", "tyler", "gem", source="automated", explanation="Bot pick")
        assert res.get("skipped_reason") == "user_decision_preserved"

        anns = store.get_annotations("ca.example/archive", "tyler")
        assert len(anns) == 1
        assert anns[0]["source"] == "user"
        assert anns[0]["explanation"] == "Updated pick"


def test_notes_history_and_registry_refresh_preservation_and_missing_records(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_servers(db, run_id="run-1")
        store = PlatformStore(db)
        store.create_profile("tyler", "Tyler")
        store.annotate_server("ca.example/archive", "tyler", "favourite", source="user")
        note = store.add_note("tyler", "ca.example/archive", "Initial impression", tags=["history"])
        store.update_note(note["note_id"], "Updated deeper review", tags=["history", "verified"])

        history = store.get_note_history(note["note_id"])
        assert len(history) == 1
        assert history[0]["previous_content"] == "Initial impression"

        # Simulate a second run where ONLY io.example/curious was seen
        db.create_run("run-2", api_version="v0.1", base_url="https://example.test", page_limit=10)
        db.conn.execute("UPDATE servers SET last_seen_run_id = 'run-2' WHERE registry_id = 'io.example/curious'")
        db.conn.commit()
        marked = mark_unobserved_servers(db, run_id="run-2")
        assert marked == 1

        # Missing/unobserved record is NOT deleted, and user favourite/notes persist!
        row = db.conn.execute(
            "SELECT observation_state FROM servers WHERE registry_id = 'ca.example/archive'"
        ).fetchone()
        assert row["observation_state"] == "unobserved"
        assert len(store.get_annotations("ca.example/archive", "tyler")) == 1
        assert store.list_notes("tyler", "ca.example/archive")[0]["content"] == "Updated deeper review"


def test_unknown_security_conflicting_evidence_and_expired_findings(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_servers(db)
        store = PlatformStore(db)

        # Default security status is explicitly unknown / insufficient_evidence
        sec = store.get_latest_security_assessment("ca.example/archive")
        assert sec["known_vulnerabilities"] == "unknown"
        assert sec["community_reputation"] == "insufficient_evidence"
        assert sec["research_confidence"] == "insufficient_evidence"

        # Record conflicting evidence and an expired finding
        store.add_research_finding(
            registry_id="ca.example/archive",
            source_url="https://example.test/review-1",
            source_type="independent_assessment",
            evidence="Clean read-only code review.",
            assessment_method="manual-audit",
            confidence="medium",
            stance="supporting",
            expires_at="2020-01-01T00:00:00Z",
        )
        store.add_research_finding(
            registry_id="ca.example/archive",
            source_url="https://example.test/advisory-1",
            source_type="security_advisory",
            evidence="Potential SSRF on version 0.9.x.",
            assessment_method="advisory-lookup",
            confidence="high",
            stance="concerning",
            affected_versions="<1.0.0",
            expires_at="2099-01-01T00:00:00Z",
        )
        assert store.has_conflicting_evidence("ca.example/archive") is True
        findings = store.list_findings("ca.example/archive", as_of="2026-12-20T00:00:00Z")
        expired = [f for f in findings if f["is_expired"]]
        assert len(expired) == 1


def test_report_generation_all_formats_and_separation(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_servers(db)
        store = PlatformStore(db)
        store.create_profile("tyler", "Tyler")
        store.annotate_server("ca.example/archive", "tyler", "gem", source="user", explanation="Core research tool")
        store.annotate_server("io.example/curious", "tyler", "not-interested", source="user")
        store.add_note("tyler", "ca.example/archive", "Check license details.")

        engine = ReportEngine(db, store)
        files = engine.export_report("tyler", report_type="gems", out_dir=tmp_path / "reports", fmt="all")
        assert len(files) == 4

        data = json.loads((tmp_path / "reports" / "tyler" / "gems-report.json").read_text(encoding="utf-8"))
        assert data["total_items"] == 1
        item = data["items"][0]
        assert "verified_facts" in item
        assert "automated_assessments" in item
        assert "user_opinions" in item
        assert "unresolved_questions" in item
        assert item["automated_assessments"]["security_assessment"]["known_vulnerabilities"] == "unknown"

        md = (tmp_path / "reports" / "tyler" / "gems-report.md").read_text(encoding="utf-8")
        assert "### Verified Facts" in md
        assert "### Automated Assessments" in md
        assert "### User Opinions" in md
        assert "### Unresolved Questions" in md

        html_doc = (tmp_path / "reports" / "tyler" / "gems-report.html").read_text(encoding="utf-8")
        assert "Verified Facts" in html_doc
        assert "ca.example/archive" in html_doc

        # Recommendations exclude explicitly rejected items
        rec_report = engine.build_report("tyler", report_type="recommendations")
        assert [i["registry_id"] for i in rec_report["items"]] == ["ca.example/archive"]


def test_unsafe_existing_profile_id_stays_readable_but_cannot_escape_exports(tmp_path: Path) -> None:
    import pytest

    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_servers(db)
        store = PlatformStore(db)
        store.create_profile("../legacy", "Legacy User")
        # Existing profile remains fully readable
        assert store.get_profile("../legacy")["display_name"] == "Legacy User"
        engine = ReportEngine(db, store)
        assert engine.build_report("../legacy", report_type="all")["profile"]["profile_id"] == "../legacy"
        # Filesystem export rejects unsafe path traversal IDs
        with pytest.raises(ValueError, match="Unsafe profile_id"):
            engine.export_report("../legacy", report_type="all", out_dir=tmp_path / "reports", fmt="json")
        assert not (tmp_path / "legacy").exists()


def test_exclusive_labels_and_tags_and_legacy_conflicts(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        _seed_servers(db)
        store = PlatformStore(db)
        store.create_profile("tyler", "Tyler")
        store.create_profile("guest", "Guest")

        # Set a custom non-exclusive label alongside exclusive label & tag
        store.annotate_server("ca.example/archive", "tyler", "weekend-try", source="user")
        s = store.set_exclusive_selection("ca.example/archive", "tyler", "label", "gem")
        assert s["label"] == "gem" and s["tag"] is None

        # Switching label replaces old label only; tag untouched
        s = store.set_exclusive_selection("ca.example/archive", "tyler", "tag", "reviewed")
        assert s["label"] == "gem" and s["tag"] == "reviewed"
        s = store.set_exclusive_selection("ca.example/archive", "tyler", "label", "curiosity")
        assert s["label"] == "curiosity" and s["tag"] == "reviewed"

        # Profile isolation
        store.set_exclusive_selection("ca.example/archive", "guest", "label", "caution")
        assert store.get_selection_state("ca.example/archive", "tyler")["label"] == "curiosity"
        assert store.get_selection_state("ca.example/archive", "guest")["label"] == "caution"

        # Clear tag independently; custom label remains intact
        s = store.set_exclusive_selection("ca.example/archive", "tyler", "tag", None)
        assert s["label"] == "curiosity" and s["tag"] is None
        assert any(a["label_id"] == "weekend-try" for a in store.get_annotations("ca.example/archive", "tyler"))

        # Legacy ambiguous multi-label is detected without silent loss
        store.annotate_server("io.example/curious", "tyler", "gem", source="user")
        store.annotate_server("io.example/curious", "tyler", "favourite", source="user")
        conflicts = store.find_legacy_annotation_conflicts("tyler")
        assert len(conflicts) == 1
        assert set(conflicts[0]["legacy_ambiguous_labels"]) == {"gem", "favourite"}
        assert conflicts[0]["label"] is None

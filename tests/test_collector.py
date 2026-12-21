"""Tests for collector pagination, deduplication, resume, loops, empty pages, and rollback."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from mcp_treasure_hunter.client import RawHttpResponse, RegistryClient, RegistryClientError
from mcp_treasure_hunter.collector import RepeatedCursorError, resume_collection, start_collection
from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.models import parse_server_envelope


def _make_page(items: list[dict[str, Any]], next_cursor: str | None = None) -> RawHttpResponse:
    payload: dict[str, Any] = {
        "servers": items,
        "metadata": {"count": len(items)},
    }
    if next_cursor is not None:
        payload["metadata"]["nextCursor"] = next_cursor
    return RawHttpResponse(status_code=200, body=json.dumps(payload).encode("utf-8"), headers={})


def _entry(name: str, version: str = "1.0.0", title: str | None = None, status: str = "active") -> dict[str, Any]:
    server: dict[str, Any] = {"name": name, "version": version}
    if title is not None:
        server["title"] = title
    return {
        "server": server,
        "_meta": {
            "io.modelcontextprotocol.registry/official": {
                "status": status,
                "isLatest": True,
            }
        },
    }


def _mock_client(pages: dict[str | None, RawHttpResponse]) -> RegistryClient:
    def transport(url: str, timeout: float, headers: dict[str, str]) -> RawHttpResponse:
        qs = parse_qs(urlparse(url).query)
        cursor = qs["cursor"][0] if "cursor" in qs else None
        if cursor not in pages:
            raise AssertionError(f"Unexpected cursor requested: {cursor!r}")
        return pages[cursor]

    return RegistryClient(max_retries=0, transport=transport, sleep_fn=lambda _: None)


def test_single_page_retrieval_and_end_of_pagination(tmp_path: Path) -> None:
    client = _mock_client({None: _make_page([_entry("io.a/one"), _entry("io.a/two")], next_cursor=None)})
    with InventoryDatabase(tmp_path / "inv.db") as db:
        result = start_collection(db, client, limit=10)
        assert result.status == "completed"
        assert result.pages_retrieved_this_call == 1
        assert result.total_records_processed == 2
        assert result.unique_records_stored == 2
        assert result.last_cursor is None
        assert db.validate()["ok"] is True


def test_multi_page_retrieval(tmp_path: Path) -> None:
    client = _mock_client(
        {
            None: _make_page([_entry("io.a/1"), _entry("io.a/2")], next_cursor="c1"),
            "c1": _make_page([_entry("io.a/3")], next_cursor="c2"),
            "c2": _make_page([_entry("io.a/4")], next_cursor=None),
        }
    )
    with InventoryDatabase(tmp_path / "inv.db") as db:
        result = start_collection(db, client, limit=2)
        assert result.status == "completed"
        assert result.total_pages_retrieved == 3
        assert result.total_records_processed == 4
        assert result.unique_records_stored == 4
        assert db.count_servers() == 4
        assert db.validate()["ok"] is True


def test_duplicate_server_identifiers_are_deduplicated_not_by_title(tmp_path: Path) -> None:
    client = _mock_client(
        {
            None: _make_page(
                [
                    _entry("io.a/same", version="1.0.0", title="Shared Title"),
                    _entry("io.b/different", version="1.0.0", title="Shared Title"),
                    _entry("io.a/same", version="1.1.0", title="Shared Title"),
                ],
                next_cursor=None,
            )
        }
    )
    with InventoryDatabase(tmp_path / "inv.db") as db:
        result = start_collection(db, client, limit=10)
        assert result.total_records_processed == 3
        assert result.unique_records_stored == 2
        rows = {r["registry_id"]: r for r in db.fetch_all_servers()}
        assert set(rows.keys()) == {"io.a/same", "io.b/different"}
        assert rows["io.a/same"]["latest_version"] == "1.1.0"
        assert db.validate()["ok"] is True


def test_interrupted_collection_and_successful_resume(tmp_path: Path) -> None:
    pages = {
        None: _make_page([_entry("io.a/1")], next_cursor="c1"),
        "c1": _make_page([_entry("io.a/2")], next_cursor="c2"),
        "c2": _make_page([_entry("io.a/3")], next_cursor=None),
    }
    client = _mock_client(pages)
    with InventoryDatabase(tmp_path / "inv.db") as db:
        first = start_collection(db, client, limit=1, max_pages=1, run_id="run-test")
        assert first.status == "interrupted"
        assert first.total_pages_retrieved == 1
        assert first.last_cursor == "c1"
        assert db.count_servers() == 1

        resumed = resume_collection(db, client, run_id="run-test")
        assert resumed.status == "completed"
        assert resumed.pages_retrieved_this_call == 2
        assert resumed.total_pages_retrieved == 3
        assert resumed.unique_records_stored == 3
        assert db.count_servers() == 3
        assert db.validate()["ok"] is True


def test_empty_result_pages_handled_safely(tmp_path: Path) -> None:
    client = _mock_client(
        {
            None: _make_page([], next_cursor="c1"),
            "c1": _make_page([], next_cursor=None),
        }
    )
    with InventoryDatabase(tmp_path / "inv.db") as db:
        result = start_collection(db, client, limit=10)
        assert result.status == "completed"
        assert result.total_pages_retrieved == 2
        assert result.total_records_processed == 0
        assert result.unique_records_stored == 0
        assert db.validate()["ok"] is True


def test_repeated_cursor_aborts_to_prevent_infinite_loop(tmp_path: Path) -> None:
    client = _mock_client(
        {
            None: _make_page([_entry("io.a/1")], next_cursor="c1"),
            "c1": _make_page([_entry("io.a/2")], next_cursor="c1"),
        }
    )
    with InventoryDatabase(tmp_path / "inv.db") as db:
        with pytest.raises(RepeatedCursorError, match="c1"):
            start_collection(db, client, limit=1, run_id="run-loop")
        run = db.get_run("run-loop")
        assert run is not None
        assert run["status"] == "failed"
        assert run["pages_retrieved"] == 1
        assert run["last_cursor"] == "c1"


def test_failed_batch_does_not_advance_cursor(tmp_path: Path) -> None:
    client = _mock_client(
        {
            None: _make_page([_entry("io.a/1")], next_cursor="c1"),
            "c1": RawHttpResponse(status_code=200, body=b"{corrupted", headers={}),
        }
    )
    with InventoryDatabase(tmp_path / "inv.db") as db:
        with pytest.raises(RegistryClientError, match="Malformed JSON"):
            start_collection(db, client, limit=1, run_id="run-bad")
        run = db.get_run("run-bad")
        assert run is not None
        assert run["status"] == "failed"
        assert run["last_cursor"] == "c1"
        assert run["pages_retrieved"] == 1
        assert db.count_servers() == 1


def test_transaction_rollback_on_db_write_error(tmp_path: Path) -> None:
    with InventoryDatabase(tmp_path / "inv.db") as db:
        db.create_run("run-rb", api_version="v0.1", base_url="https://example.test", page_limit=2)
        valid_rec = parse_server_envelope(_entry("io.a/ok"), api_version="v0.1")
        # Create a broken record with NULL raw_json to trigger NOT NULL constraint failure mid-batch
        bad_rec = valid_rec.__class__(**{**valid_rec.__dict__, "registry_id": "io.a/bad", "raw_json": None})  # type: ignore[arg-type]

        with pytest.raises(Exception):
            db.commit_page(
                run_id="run-rb",
                page_number=1,
                request_cursor=None,
                next_cursor="cursor-should-not-commit",
                records=[valid_rec, bad_rec],
                seen_cursors=["cursor-should-not-commit"],
            )

        assert db.count_servers() == 0
        run = db.get_run("run-rb")
        assert run is not None
        assert run["pages_retrieved"] == 0
        assert run["records_processed"] == 0
        assert run["last_cursor"] is None

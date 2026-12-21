"""Resumable cursor-based collector orchestrating RegistryClient and InventoryDatabase."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from mcp_treasure_hunter.client import RegistryClient
from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso


class RepeatedCursorError(RuntimeError):
    """Raised when the registry API returns a cursor already seen in this run."""


@dataclass(frozen=True)
class CollectionResult:
    """Summary returned after a collect or resume invocation."""

    run_id: str
    status: str
    pages_retrieved_this_call: int
    total_pages_retrieved: int
    records_processed_this_call: int
    total_records_processed: int
    unique_records_stored: int
    last_cursor: str | None
    error_summary: str | None = None


def _run_loop(
    db: InventoryDatabase,
    client: RegistryClient,
    run_id: str,
    limit: int,
    max_pages: int | None,
) -> CollectionResult:
    run = db.get_run(run_id)
    if run is None:
        raise ValueError(f"Unknown collection run_id: {run_id}")

    cursor: str | None = run["last_cursor"]
    seen_cursors: list[str] = json.loads(run["seen_cursors_json"] or "[]")
    seen_set = set(seen_cursors)
    page_number = int(run["pages_retrieved"])

    pages_this_call = 0
    records_this_call = 0

    try:
        while True:
            if max_pages is not None and pages_this_call >= max_pages:
                db.mark_run_status(run_id, status="interrupted", error_summary=None)
                updated_run = db.get_run(run_id)
                assert updated_run is not None
                return CollectionResult(
                    run_id=run_id,
                    status="interrupted",
                    pages_retrieved_this_call=pages_this_call,
                    total_pages_retrieved=int(updated_run["pages_retrieved"]),
                    records_processed_this_call=records_this_call,
                    total_records_processed=int(updated_run["records_processed"]),
                    unique_records_stored=int(updated_run["unique_records_stored"]),
                    last_cursor=updated_run["last_cursor"],
                )

            page = client.fetch_servers_page(limit=limit, cursor=cursor)
            next_cursor = page.next_cursor

            if next_cursor is not None and next_cursor in seen_set:
                raise RepeatedCursorError(
                    f"Detected repeated cursor '{next_cursor}'; stopping to prevent infinite loop."
                )

            # Empty page with no nextCursor signals end of pagination.
            # Empty page with a new nextCursor advances safely without corrupting state.
            if cursor is not None and cursor not in seen_set:
                seen_cursors.append(cursor)
                seen_set.add(cursor)
            if next_cursor is not None and next_cursor not in seen_set:
                seen_cursors.append(next_cursor)
                seen_set.add(next_cursor)

            page_number += 1
            db.commit_page(
                run_id=run_id,
                page_number=page_number,
                request_cursor=cursor,
                next_cursor=next_cursor,
                records=page.records,
                seen_cursors=seen_cursors,
            )

            pages_this_call += 1
            records_this_call += len(page.records)
            cursor = next_cursor

            if next_cursor is None:
                db.mark_run_status(
                    run_id,
                    status="completed",
                    error_summary=None,
                    ended_at=utc_now_iso(),
                )
                updated_run = db.get_run(run_id)
                assert updated_run is not None
                return CollectionResult(
                    run_id=run_id,
                    status="completed",
                    pages_retrieved_this_call=pages_this_call,
                    total_pages_retrieved=int(updated_run["pages_retrieved"]),
                    records_processed_this_call=records_this_call,
                    total_records_processed=int(updated_run["records_processed"]),
                    unique_records_stored=int(updated_run["unique_records_stored"]),
                    last_cursor=updated_run["last_cursor"],
                )

    except KeyboardInterrupt:
        db.mark_run_status(
            run_id,
            status="interrupted",
            error_summary="Interrupted by user (KeyboardInterrupt)",
        )
        updated_run = db.get_run(run_id)
        assert updated_run is not None
        return CollectionResult(
            run_id=run_id,
            status="interrupted",
            pages_retrieved_this_call=pages_this_call,
            total_pages_retrieved=int(updated_run["pages_retrieved"]),
            records_processed_this_call=records_this_call,
            total_records_processed=int(updated_run["records_processed"]),
            unique_records_stored=int(updated_run["unique_records_stored"]),
            last_cursor=updated_run["last_cursor"],
            error_summary="Interrupted by user (KeyboardInterrupt)",
        )
    except Exception as exc:
        db.mark_run_status(
            run_id,
            status="failed",
            error_summary=str(exc),
        )
        raise


def start_collection(
    db: InventoryDatabase,
    client: RegistryClient,
    limit: int = 100,
    max_pages: int | None = None,
    run_id: str | None = None,
) -> CollectionResult:
    """Start a new collection run from the beginning of the registry."""
    if limit <= 0:
        raise ValueError("limit must be a positive integer")
    rid = run_id or f"run-{uuid.uuid4().hex[:12]}"
    db.create_run(
        run_id=rid,
        api_version=client.api_version,
        base_url=client.base_url,
        page_limit=limit,
    )
    return _run_loop(db=db, client=client, run_id=rid, limit=limit, max_pages=max_pages)


def resume_collection(
    db: InventoryDatabase,
    client: RegistryClient,
    run_id: str | None = None,
    limit: int | None = None,
    max_pages: int | None = None,
) -> CollectionResult:
    """Resume a previously interrupted or failed collection run from its last committed cursor."""
    run: dict[str, Any] | None
    if run_id is not None:
        run = db.get_run(run_id)
    else:
        run = db.get_latest_run(resumable_only=True)

    if run is None:
        raise ValueError("No resumable collection run found")
    if run["status"] == "completed":
        raise ValueError(f"Collection run '{run['run_id']}' is already completed")

    effective_limit = limit if limit is not None else int(run["page_limit"])
    if effective_limit <= 0:
        raise ValueError("limit must be a positive integer")

    db.mark_run_status(run["run_id"], status="running", error_summary=None)
    return _run_loop(
        db=db,
        client=client,
        run_id=run["run_id"],
        limit=effective_limit,
        max_pages=max_pages,
    )

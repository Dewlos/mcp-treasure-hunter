"""Command-line interface for MCP Treasure Hunter."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from mcp_treasure_hunter import DEFAULT_API_VERSION, DEFAULT_BASE_URL
from mcp_treasure_hunter.classifier import ClassificationStore
from mcp_treasure_hunter.client import RegistryClient
from mcp_treasure_hunter.collector import resume_collection, start_collection
from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.exporter import export_csv, export_json, export_markdown

DEFAULT_DB_PATH = Path("data") / "inventory.db"
DEFAULT_EXPORT_DIR = Path("data") / "exports"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-treasure-hunter",
        description="Inventory collector for the Official Model Context Protocol Registry.",
    )
    top_sub = parser.add_subparsers(dest="group", required=True)

    inv = top_sub.add_parser("inventory", help="Manage the MCP registry inventory database.")
    inv_sub = inv.add_subparsers(dest="command", required=True)

    # collect
    p_collect = inv_sub.add_parser("collect", help="Start a new registry inventory collection run.")
    p_collect.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    p_collect.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Registry base URL.")
    p_collect.add_argument("--api-version", default=DEFAULT_API_VERSION, help="Registry API version.")
    p_collect.add_argument("--limit", type=int, default=100, help="Page size limit.")
    p_collect.add_argument("--max-pages", type=int, default=None, help="Stop cleanly after N pages.")
    p_collect.add_argument("--timeout", type=float, default=30.0, help="HTTP request timeout in seconds.")
    p_collect.add_argument("--max-retries", type=int, default=3, help="Max retries for retryable errors.")
    p_collect.add_argument("--run-id", default=None, help="Optional explicit run identifier.")

    # resume
    p_resume = inv_sub.add_parser("resume", help="Resume an interrupted or failed collection run.")
    p_resume.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    p_resume.add_argument("--run-id", default=None, help="Run ID to resume (defaults to latest resumable).")
    p_resume.add_argument("--base-url", default=None, help="Override registry base URL.")
    p_resume.add_argument("--api-version", default=None, help="Override registry API version.")
    p_resume.add_argument("--limit", type=int, default=None, help="Override page size limit.")
    p_resume.add_argument("--max-pages", type=int, default=None, help="Stop cleanly after N additional pages.")
    p_resume.add_argument("--timeout", type=float, default=30.0, help="HTTP request timeout in seconds.")
    p_resume.add_argument("--max-retries", type=int, default=3, help="Max retries for retryable errors.")

    # status
    p_status = inv_sub.add_parser("status", help="Display inventory counts and collection run state.")
    p_status.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    p_status.add_argument("--run-id", default=None, help="Show details for a specific run ID.")

    # export
    p_export = inv_sub.add_parser("export", help="Export inventory to CSV, JSON, and/or Markdown.")
    p_export.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    p_export.add_argument(
        "--format",
        choices=["csv", "json", "markdown", "all"],
        default="all",
        help="Export format.",
    )
    p_export.add_argument("--out-dir", default=str(DEFAULT_EXPORT_DIR), help="Directory for exported files.")
    p_export.add_argument("--output", default=None, help="Explicit output file path (single format only).")

    # validate
    p_validate = inv_sub.add_parser("validate", help="Verify database integrity and run counts.")
    p_validate.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")

    # classify group (Milestone 2)
    cls = top_sub.add_parser("classify", help="Index, search, classify, and review MCP servers.")
    cls_sub = cls.add_subparsers(dest="command", required=True)

    p_c_init = cls_sub.add_parser("init", help="Seed categories/rules and rebuild FTS5 search index.")
    p_c_init.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")

    p_c_run = cls_sub.add_parser("run", help="Run Stage 1 deterministic rule classification.")
    p_c_run.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    p_c_run.add_argument("--rebuild-fts", action="store_true", help="Rebuild FTS5 index before classifying.")

    p_c_search = cls_sub.add_parser("search", help="Run full-text FTS5 search across stored servers.")
    p_c_search.add_argument("query", help="FTS5 search query.")
    p_c_search.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    p_c_search.add_argument("--limit", type=int, default=25, help="Max results to return.")

    p_c_summary = cls_sub.add_parser("summary", help="Show category counts and classification totals.")
    p_c_summary.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")

    p_c_review = cls_sub.add_parser("review", help="Record an authoritative human classification decision.")
    p_c_review.add_argument("registry_id", help="Exact registry server identifier.")
    p_c_review.add_argument("--category", required=True, help="Category slug (e.g. obsidian-dewlos).")
    p_c_review.add_argument("--decision", required=True, choices=["confirmed", "rejected", "flagged"])
    p_c_review.add_argument("--notes", default=None, help="Optional review notes.")
    p_c_review.add_argument("--reviewer", default="tyler", help="Reviewer name.")
    p_c_review.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")

    p_c_export = cls_sub.add_parser("export", help="Export classification CSV, JSON, and Markdown summary.")
    p_c_export.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    p_c_export.add_argument("--out-dir", default=str(Path("data") / "reports"), help="Output directory.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.group == "classify":
        with InventoryDatabase(args.db) as db:
            store = ClassificationStore(db)
            if args.command == "init":
                cats, rules = store.seed_defaults()
                indexed = store.rebuild_fts()
                print(json.dumps({"categories": cats, "rules": rules, "fts_indexed": indexed}, indent=2))
                return 0
            if args.command == "run":
                fts_indexed = store.rebuild_fts() if args.rebuild_fts else None
                res = store.run_deterministic()
                payload = res.__dict__.copy()
                if fts_indexed is not None:
                    payload["fts_indexed"] = fts_indexed
                print(json.dumps(payload, indent=2))
                return 0
            if args.command == "search":
                results = store.search_fts(args.query, limit=args.limit)
                print(json.dumps({"query": args.query, "count": len(results), "results": results}, indent=2))
                return 0
            if args.command == "summary":
                print(json.dumps(store.summary(), indent=2))
                return 0
            if args.command == "review":
                rec = store.add_human_review(
                    registry_id=args.registry_id,
                    category_id=args.category,
                    decision=args.decision,
                    notes=args.notes,
                    reviewer=args.reviewer,
                )
                effective = store.effective_classifications(args.registry_id)
                print(json.dumps({"review": rec, "effective": effective}, indent=2))
                return 0
            if args.command == "export":
                files = store.export_reports(args.out_dir)
                print(json.dumps({"exported_files": files}, indent=2))
                return 0

    if args.command == "collect":
        client = RegistryClient(
            base_url=args.base_url,
            api_version=args.api_version,
            timeout=args.timeout,
            max_retries=args.max_retries,
        )
        with InventoryDatabase(args.db) as db:
            result = start_collection(
                db=db,
                client=client,
                limit=args.limit,
                max_pages=args.max_pages,
                run_id=args.run_id,
            )
        print(json.dumps(result.__dict__, indent=2))
        return 0

    if args.command == "resume":
        with InventoryDatabase(args.db) as db:
            run = db.get_run(args.run_id) if args.run_id else db.get_latest_run(resumable_only=True)
            if run is None:
                print("Error: No resumable collection run found.", file=sys.stderr)
                return 1
            client = RegistryClient(
                base_url=args.base_url or run["base_url"],
                api_version=args.api_version or run["api_version"],
                timeout=args.timeout,
                max_retries=args.max_retries,
            )
            result = resume_collection(
                db=db,
                client=client,
                run_id=run["run_id"],
                limit=args.limit,
                max_pages=args.max_pages,
            )
        print(json.dumps(result.__dict__, indent=2))
        return 0

    if args.command == "status":
        with InventoryDatabase(args.db) as db:
            if args.run_id:
                run = db.get_run(args.run_id)
                if run is None:
                    print(f"Error: Run '{args.run_id}' not found.", file=sys.stderr)
                    return 1
                payload = {
                    "total_servers": db.count_servers(),
                    "status_breakdown": db.status_breakdown(),
                    "run": run,
                }
            else:
                payload = {
                    "total_servers": db.count_servers(),
                    "status_breakdown": db.status_breakdown(),
                    "runs": db.list_runs(),
                }
        print(json.dumps(payload, indent=2))
        return 0

    if args.command == "export":
        out_dir = Path(args.out_dir)
        written: list[str] = []
        with InventoryDatabase(args.db) as db:
            if args.format == "all":
                if args.output:
                    print("Error: --output cannot be used with --format all; use --out-dir.", file=sys.stderr)
                    return 1
                written.append(str(export_csv(db, out_dir / "inventory.csv")))
                written.append(str(export_json(db, out_dir / "inventory.json")))
                written.append(str(export_markdown(db, out_dir / "inventory-summary.md")))
            elif args.format == "csv":
                target = Path(args.output) if args.output else (out_dir / "inventory.csv")
                written.append(str(export_csv(db, target)))
            elif args.format == "json":
                target = Path(args.output) if args.output else (out_dir / "inventory.json")
                written.append(str(export_json(db, target)))
            elif args.format == "markdown":
                target = Path(args.output) if args.output else (out_dir / "inventory-summary.md")
                written.append(str(export_markdown(db, target)))
        print(json.dumps({"exported_files": written}, indent=2))
        return 0

    if args.command == "validate":
        with InventoryDatabase(args.db) as db:
            report = db.validate()
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

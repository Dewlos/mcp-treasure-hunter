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
from mcp_treasure_hunter.community import CommunityStore
from mcp_treasure_hunter.discovery import DiscoveryStore
from mcp_treasure_hunter.functions import FunctionStore
from mcp_treasure_hunter.platforms_datatypes import PlatformDataTypeStore
from mcp_treasure_hunter.collector import resume_collection, start_collection
from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.exporter import export_csv, export_json, export_markdown
from mcp_treasure_hunter.profiles import PlatformStore, VALID_ANNOTATION_SOURCES, get_exclusive_group
from mcp_treasure_hunter.reports import REPORT_TYPES, ReportEngine
from mcp_treasure_hunter.taxonomy import TaxonomyStore
from mcp_treasure_hunter.web import serve as serve_web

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

    # profile group (MCP Treasure Hunter 2.0)
    prof = top_sub.add_parser("profile", help="Manage local user profiles and custom interests.")
    prof_sub = prof.add_subparsers(dest="command", required=True)

    p_pr_create = prof_sub.add_parser("create", help="Create a local profile.")
    p_pr_create.add_argument("profile_id", help="Unique profile identifier.")
    p_pr_create.add_argument("--name", required=True, help="Display name.")
    p_pr_create.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_pr_list = prof_sub.add_parser("list", help="List all local profiles.")
    p_pr_list.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_pr_show = prof_sub.add_parser("show", help="Show a profile and its interests.")
    p_pr_show.add_argument("profile_id")
    p_pr_show.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_pr_del = prof_sub.add_parser("delete", help="Delete a local profile.")
    p_pr_del.add_argument("profile_id")
    p_pr_del.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_pr_int = prof_sub.add_parser("add-interest", help="Add or update a custom interest on a profile.")
    p_pr_int.add_argument("profile_id")
    p_pr_int.add_argument("interest_slug")
    p_pr_int.add_argument("--name", required=True)
    p_pr_int.add_argument("--description", default="")
    p_pr_int.add_argument("--db", default=str(DEFAULT_DB_PATH))

    # label group (MCP Treasure Hunter 2.0)
    lbl = top_sub.add_parser("label", help="Manage persistent multi-label server annotations.")
    lbl_sub = lbl.add_subparsers(dest="command", required=True)

    p_lb_list = lbl_sub.add_parser("list", help="List default and custom labels.")
    p_lb_list.add_argument("--profile", default="", help="Optional profile ID for custom labels.")
    p_lb_list.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_lb_create = lbl_sub.add_parser("create", help="Create a custom label.")
    p_lb_create.add_argument("label_id")
    p_lb_create.add_argument("--name", required=True)
    p_lb_create.add_argument("--profile", default="")
    p_lb_create.add_argument("--description", default="")
    p_lb_create.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_lb_add = lbl_sub.add_parser("add", help="Attach a label to a server for a profile.")
    p_lb_add.add_argument("registry_id")
    p_lb_add.add_argument("--profile", required=True)
    p_lb_add.add_argument("--label", required=True)
    p_lb_add.add_argument("--source", choices=list(VALID_ANNOTATION_SOURCES), default="user")
    p_lb_add.add_argument("--explanation", default=None)
    p_lb_add.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_lb_get = lbl_sub.add_parser("for-server", help="Show all labels for a server and profile.")
    p_lb_get.add_argument("registry_id")
    p_lb_get.add_argument("--profile", required=True)
    p_lb_get.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_lb_clear = lbl_sub.add_parser("clear", help="Clear the exclusive discovery label or review tag.")
    p_lb_clear.add_argument("registry_id")
    p_lb_clear.add_argument("--profile", required=True)
    p_lb_clear.add_argument("--group", required=True, choices=["label", "tag"])
    p_lb_clear.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_lb_conf = lbl_sub.add_parser("conflicts", help="Report legacy ambiguous multi-label conflicts (read-only).")
    p_lb_conf.add_argument("--profile", default=None)
    p_lb_conf.add_argument("--db", default=str(DEFAULT_DB_PATH))

    # note group (MCP Treasure Hunter 2.0)
    nt = top_sub.add_parser("note", help="Manage persistent personal research notes.")
    nt_sub = nt.add_subparsers(dest="command", required=True)

    p_nt_add = nt_sub.add_parser("add", help="Add a note to a server for a profile.")
    p_nt_add.add_argument("registry_id")
    p_nt_add.add_argument("--profile", required=True)
    p_nt_add.add_argument("--content", required=True)
    p_nt_add.add_argument("--tags", nargs="*", default=[])
    p_nt_add.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_nt_list = nt_sub.add_parser("list", help="List notes for a profile (optionally filtered by server).")
    p_nt_list.add_argument("--profile", required=True)
    p_nt_list.add_argument("--server", default=None)
    p_nt_list.add_argument("--db", default=str(DEFAULT_DB_PATH))

    # report group (MCP Treasure Hunter 2.0)
    rep = top_sub.add_parser("report", help="Generate personalized multi-format reports.")
    rep_sub = rep.add_subparsers(dest="command", required=True)

    p_rp_gen = rep_sub.add_parser("generate", help="Export a personalized report.")
    p_rp_gen.add_argument("--profile", required=True)
    p_rp_gen.add_argument("--type", choices=list(REPORT_TYPES), default="all")
    p_rp_gen.add_argument("--format", choices=["markdown", "html", "csv", "json", "all"], default="all")
    p_rp_gen.add_argument("--out-dir", default=str(Path("data") / "reports"))
    p_rp_gen.add_argument("--limit", type=int, default=200)
    p_rp_gen.add_argument("--db", default=str(DEFAULT_DB_PATH))

    # community group (Milestone 3B)
    comm = top_sub.add_parser("community", help="Collect and view read-only community statistics.")
    comm_sub = comm.add_subparsers(dest="command", required=True)

    p_cm_fetch = comm_sub.add_parser("fetch", help="Fetch GitHub & package community stats for a server.")
    p_cm_fetch.add_argument("registry_id")
    p_cm_fetch.add_argument("--skip-downloads", action="store_true")
    p_cm_fetch.add_argument("--skip-release", action="store_true")
    p_cm_fetch.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_cm_hist = comm_sub.add_parser("history", help="Show historical community snapshots for a server.")
    p_cm_hist.add_argument("registry_id")
    p_cm_hist.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_cm_ref = comm_sub.add_parser("add-reference", help="Record a community feedback reference link.")
    p_cm_ref.add_argument("registry_id")
    p_cm_ref.add_argument("--url", required=True)
    p_cm_ref.add_argument(
        "--source-type",
        required=True,
        choices=["independent_review", "maintainer_statement", "user_discussion", "documentation", "blog_post", "other"],
    )
    p_cm_ref.add_argument("--summary", required=True)
    p_cm_ref.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_cm_refs = comm_sub.add_parser("references", help="List recorded community feedback references.")
    p_cm_refs.add_argument("registry_id")
    p_cm_refs.add_argument("--db", default=str(DEFAULT_DB_PATH))

    # discover group (Milestone 4)
    disc = top_sub.add_parser("discover", help="Personalized discovery and Serendipity Mode.")
    disc_sub = disc.add_subparsers(dest="command", required=True)

    p_d_gems = disc_sub.add_parser("gems", help="Find servers matching a profile's interests.")
    p_d_gems.add_argument("--profile", required=True)
    p_d_gems.add_argument("--limit", type=int, default=20)
    p_d_gems.add_argument("--max-per-namespace", type=int, default=2)
    p_d_gems.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_d_exp = disc_sub.add_parser("explore", help="Explore the inventory with optional keywords.")
    p_d_exp.add_argument("--profile", required=True)
    p_d_exp.add_argument("--query", default="")
    p_d_exp.add_argument("--limit", type=int, default=20)
    p_d_exp.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_d_sur = disc_sub.add_parser("surprise", help="Seeded Serendipity Mode picks.")
    p_d_sur.add_argument("--profile", required=True)
    p_d_sur.add_argument("--seed", default="treasure")
    p_d_sur.add_argument("--limit", type=int, default=10)
    p_d_sur.add_argument("--outside-interests", action="store_true")
    p_d_sur.add_argument("--db", default=str(DEFAULT_DB_PATH))

    # web group (Milestone 5)
    p_web = top_sub.add_parser("web", help="Launch the friendly local-only web interface (127.0.0.1).")
    p_web.add_argument("--db", default=str(DEFAULT_DB_PATH))
    p_web.add_argument("--port", type=int, default=8765)
    p_web.add_argument("--no-browser", action="store_true")

    # taxonomy group (Milestone 02)
    tax = top_sub.add_parser("taxonomy", help="Universal Area/Domain/Subject/Topic taxonomy.")
    tax_sub = tax.add_subparsers(dest="command", required=True)

    p_tx_init = tax_sub.add_parser("init", help="Seed universal taxonomy nodes.")
    p_tx_init.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_tx_run = tax_sub.add_parser("run", help="Run deterministic universal taxonomy rules.")
    p_tx_run.add_argument("--db", default=str(DEFAULT_DB_PATH))
    p_tx_run.add_argument("--source-id", default="official")
    p_tx_run.add_argument("--limit", type=int, default=None)

    p_tx_tree = tax_sub.add_parser("tree", help="List universal taxonomy nodes with counts.")
    p_tx_tree.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_tx_srv = tax_sub.add_parser("for-server", help="Show universal taxonomy assignments for a server.")
    p_tx_srv.add_argument("registry_id")
    p_tx_srv.add_argument("--db", default=str(DEFAULT_DB_PATH))

    # functions group (Milestone 03)
    fn = top_sub.add_parser("functions", help="Universal function classification (what servers do).")
    fn_sub = fn.add_subparsers(dest="command", required=True)

    p_fn_init = fn_sub.add_parser("init", help="Seed universal function types.")
    p_fn_init.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_fn_run = fn_sub.add_parser("run", help="Run deterministic function classification rules.")
    p_fn_run.add_argument("--db", default=str(DEFAULT_DB_PATH))
    p_fn_run.add_argument("--source-id", default="official")
    p_fn_run.add_argument("--limit", type=int, default=None)

    p_fn_list = fn_sub.add_parser("list", help="List universal function types with counts.")
    p_fn_list.add_argument("--db", default=str(DEFAULT_DB_PATH))

    p_fn_srv = fn_sub.add_parser("for-server", help="Show function assignments for a server.")
    p_fn_srv.add_argument("registry_id")
    p_fn_srv.add_argument("--db", default=str(DEFAULT_DB_PATH))

    # platforms / datatypes groups (Milestone 04)
    for grp, helptxt in (
        ("platforms", "Platform classification: runtime, transport, integration."),
        ("datatypes", "Data type classification (what data servers handle)."),
    ):
        gp = top_sub.add_parser(grp, help=helptxt)
        gp_sub = gp.add_subparsers(dest="command", required=True)
        p_i = gp_sub.add_parser("init", help="Seed the vocabulary.")
        p_i.add_argument("--db", default=str(DEFAULT_DB_PATH))
        p_r = gp_sub.add_parser("run", help="Run deterministic classification rules.")
        p_r.add_argument("--db", default=str(DEFAULT_DB_PATH))
        p_r.add_argument("--source-id", default="official")
        p_r.add_argument("--limit", type=int, default=None)
        p_l = gp_sub.add_parser("list", help="List vocabulary with server counts.")
        p_l.add_argument("--db", default=str(DEFAULT_DB_PATH))
        if grp == "platforms":
            p_l.add_argument("--kind", choices=["runtime", "transport", "integration"], default=None)
        p_s = gp_sub.add_parser("for-server", help="Show assignments for a server.")
        p_s.add_argument("registry_id")
        p_s.add_argument("--db", default=str(DEFAULT_DB_PATH))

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

    if args.group == "profile":
        with InventoryDatabase(args.db) as db:
            store = PlatformStore(db)
            if args.command == "create":
                print(json.dumps(store.create_profile(args.profile_id, args.name), indent=2))
                return 0
            if args.command == "list":
                print(json.dumps(store.list_profiles(), indent=2))
                return 0
            if args.command == "show":
                prof = store.get_profile(args.profile_id)
                if prof is None:
                    print(f"Error: Profile '{args.profile_id}' not found.", file=sys.stderr)
                    return 1
                print(json.dumps(prof, indent=2))
                return 0
            if args.command == "delete":
                print(json.dumps({"deleted": store.delete_profile(args.profile_id)}, indent=2))
                return 0
            if args.command == "add-interest":
                rec = store.add_interest(args.profile_id, args.interest_slug, args.name, args.description)
                print(json.dumps(rec, indent=2))
                return 0

    if args.group == "label":
        with InventoryDatabase(args.db) as db:
            store = PlatformStore(db)
            if args.command == "list":
                print(json.dumps(store.list_labels(args.profile), indent=2))
                return 0
            if args.command == "create":
                print(json.dumps(store.create_label(args.label_id, args.name, args.profile, args.description), indent=2))
                return 0
            if args.command == "add":
                group = get_exclusive_group(args.label) if args.source == "user" else None
                if group is not None:
                    rec = store.set_exclusive_selection(
                        args.registry_id, args.profile, group, args.label, explanation=args.explanation,
                    )
                else:
                    rec = store.annotate_server(
                        args.registry_id, args.profile, args.label,
                        source=args.source, explanation=args.explanation,
                    )
                print(json.dumps(rec, indent=2))
                return 0
            if args.command == "for-server":
                print(json.dumps({
                    "selection": store.get_selection_state(args.registry_id, args.profile),
                    "annotations": store.get_annotations(args.registry_id, args.profile),
                }, indent=2))
                return 0
            if args.command == "clear":
                state = store.set_exclusive_selection(args.registry_id, args.profile, args.group, None)
                print(json.dumps(state, indent=2))
                return 0
            if args.command == "conflicts":
                print(json.dumps(store.find_legacy_annotation_conflicts(args.profile), indent=2))
                return 0

    if args.group == "note":
        with InventoryDatabase(args.db) as db:
            store = PlatformStore(db)
            if args.command == "add":
                rec = store.add_note(args.profile, args.registry_id, args.content, args.tags)
                print(json.dumps(rec, indent=2))
                return 0
            if args.command == "list":
                print(json.dumps(store.list_notes(args.profile, args.server), indent=2))
                return 0

    if args.group == "report":
        with InventoryDatabase(args.db) as db:
            engine = ReportEngine(db)
            files = engine.export_report(
                profile_id=args.profile,
                report_type=args.type,
                out_dir=args.out_dir,
                fmt=args.format,
                limit=args.limit,
            )
            print(json.dumps({"exported_files": files}, indent=2))
            return 0

    if args.group == "community":
        with InventoryDatabase(args.db) as db:
            store = CommunityStore(db)
            if args.command == "fetch":
                res = store.fetch_all_for_server(
                    args.registry_id,
                    include_release=not args.skip_release,
                    include_downloads=not args.skip_downloads,
                )
                print(json.dumps(res, indent=2))
                return 0
            if args.command == "history":
                print(json.dumps(store.get_history(args.registry_id), indent=2))
                return 0
            if args.command == "add-reference":
                ref = store.add_reference(args.registry_id, args.url, args.source_type, args.summary)
                print(json.dumps(ref, indent=2))
                return 0
            if args.command == "references":
                print(json.dumps(store.list_references(args.registry_id), indent=2))
                return 0

    if args.group == "web":
        serve_web(db_path=args.db, port=args.port, open_browser=not args.no_browser)
        return 0

    if args.group == "functions":
        with InventoryDatabase(args.db) as db:
            store = FunctionStore(db)
            if args.command == "init":
                print(json.dumps({"functions_seeded": store.seed_defaults()}, indent=2))
                return 0
            if args.command == "run":
                res = store.run_classification(source_id=args.source_id, limit=args.limit)
                print(json.dumps(res.__dict__, indent=2))
                return 0
            if args.command == "list":
                print(json.dumps(store.list_functions_with_counts(), indent=2))
                return 0
            if args.command == "for-server":
                print(json.dumps(store.for_server(args.registry_id), indent=2))
                return 0

    if args.group in ("platforms", "datatypes"):
        is_plat = args.group == "platforms"
        with InventoryDatabase(args.db) as db:
            store = PlatformDataTypeStore(db)
            if args.command == "init":
                key = "platforms_seeded" if is_plat else "data_types_seeded"
                n = store.seed_platforms() if is_plat else store.seed_data_types()
                print(json.dumps({key: n}, indent=2))
                return 0
            if args.command == "run":
                runner = store.run_platforms if is_plat else store.run_data_types
                res = runner(source_id=args.source_id, limit=args.limit)
                print(json.dumps(res.__dict__, indent=2))
                return 0
            if args.command == "list":
                items = store.list_platforms(getattr(args, "kind", None)) if is_plat else store.list_data_types()
                print(json.dumps(items, indent=2))
                return 0
            if args.command == "for-server":
                items = store.platforms_for_server(args.registry_id) if is_plat else store.data_types_for_server(args.registry_id)
                print(json.dumps(items, indent=2))
                return 0

    if args.group == "taxonomy":
        with InventoryDatabase(args.db) as db:
            store = TaxonomyStore(db)
            if args.command == "init":
                count = store.seed_defaults()
                print(json.dumps({"nodes_seeded": count}, indent=2))
                return 0
            if args.command == "run":
                res = store.run_classification(source_id=args.source_id, limit=args.limit)
                print(json.dumps(res.__dict__, indent=2))
                return 0
            if args.command == "tree":
                print(json.dumps(store.list_nodes_with_counts(), indent=2))
                return 0
            if args.command == "for-server":
                print(json.dumps(store.for_server(args.registry_id), indent=2))
                return 0

    if args.group == "discover":
        with InventoryDatabase(args.db) as db:
            store = DiscoveryStore(db)
            if args.command == "gems":
                items = store.gems(args.profile, limit=args.limit, max_per_namespace=args.max_per_namespace)
                print(json.dumps({"mode": "gems", "count": len(items), "results": items}, indent=2))
                return 0
            if args.command == "explore":
                items = store.explore(args.profile, query=args.query, limit=args.limit)
                print(json.dumps({"mode": "explore", "query": args.query, "count": len(items), "results": items}, indent=2))
                return 0
            if args.command == "surprise":
                items = store.surprise(
                    args.profile,
                    seed=args.seed,
                    limit=args.limit,
                    exclude_interests=args.outside_interests,
                )
                print(json.dumps({"mode": "surprise", "seed": args.seed, "count": len(items), "results": items}, indent=2))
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

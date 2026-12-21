"""Export utilities for CSV, JSON, and Markdown summary outputs."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso

CSV_COLUMNS = [
    "registry_id",
    "name",
    "title",
    "description",
    "latest_version",
    "registry_status",
    "is_latest",
    "published_at",
    "updated_at",
    "status_changed_at",
    "repository_url",
    "website_url",
    "remote_count",
    "remote_urls",
    "package_count",
    "package_identifiers",
    "has_auth_metadata",
    "api_version",
    "first_observed_at",
    "last_observed_at",
]


def _json_loads_opt(value: str | None) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None


def _flatten_row(row: dict[str, Any]) -> dict[str, Any]:
    remotes = _json_loads_opt(row.get("remotes_json"))
    remote_list = remotes if isinstance(remotes, list) else []
    remote_urls = "; ".join(
        str(r.get("url")) for r in remote_list if isinstance(r, dict) and r.get("url")
    )

    packages = _json_loads_opt(row.get("packages_json"))
    package_list = packages if isinstance(packages, list) else []
    package_ids = "; ".join(
        str(p.get("identifier")) for p in package_list if isinstance(p, dict) and p.get("identifier")
    )

    is_latest = row.get("is_latest")
    is_latest_str = "" if is_latest is None else ("true" if is_latest else "false")

    return {
        "registry_id": row.get("registry_id") or "",
        "name": row.get("name") or "",
        "title": row.get("title") or "",
        "description": row.get("description") or "",
        "latest_version": row.get("latest_version") or "",
        "registry_status": row.get("registry_status") or "",
        "is_latest": is_latest_str,
        "published_at": row.get("published_at") or "",
        "updated_at": row.get("updated_at") or "",
        "status_changed_at": row.get("status_changed_at") or "",
        "repository_url": row.get("repository_url") or "",
        "website_url": row.get("website_url") or "",
        "remote_count": len(remote_list),
        "remote_urls": remote_urls,
        "package_count": len(package_list),
        "package_identifiers": package_ids,
        "has_auth_metadata": "true" if row.get("auth_metadata_json") else "false",
        "api_version": row.get("api_version") or "",
        "first_observed_at": row.get("first_observed_at") or "",
        "last_observed_at": row.get("last_observed_at") or "",
    }


def export_csv(db: InventoryDatabase, output_path: str | Path) -> Path:
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    rows = db.fetch_all_servers()
    with dest.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(_flatten_row(row))
    return dest


def export_json(db: InventoryDatabase, output_path: str | Path) -> Path:
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    rows = db.fetch_all_servers()
    servers_out: list[dict[str, Any]] = []
    for row in rows:
        servers_out.append(
            {
                "registry_id": row["registry_id"],
                "name": row["name"],
                "title": row["title"],
                "description": row["description"],
                "latest_version": row["latest_version"],
                "registry_status": row["registry_status"],
                "is_latest": None if row["is_latest"] is None else bool(row["is_latest"]),
                "published_at": row["published_at"],
                "updated_at": row["updated_at"],
                "status_changed_at": row["status_changed_at"],
                "repository_url": row["repository_url"],
                "repository": _json_loads_opt(row["repository_json"]),
                "website_url": row["website_url"],
                "remotes": _json_loads_opt(row["remotes_json"]),
                "packages": _json_loads_opt(row["packages_json"]),
                "auth_metadata": _json_loads_opt(row["auth_metadata_json"]),
                "schema_url": row["schema_url"],
                "api_version": row["api_version"],
                "first_observed_at": row["first_observed_at"],
                "last_observed_at": row["last_observed_at"],
                "raw_record": _json_loads_opt(row["raw_json"]),
            }
        )

    payload = {
        "exported_at": utc_now_iso(),
        "total_servers": len(servers_out),
        "status_breakdown": db.status_breakdown(),
        "runs": db.list_runs(),
        "servers": servers_out,
    }
    dest.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return dest


def export_markdown(db: InventoryDatabase, output_path: str | Path, sample_limit: int = 25) -> Path:
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    rows = db.fetch_all_servers()
    statuses = db.status_breakdown()
    runs = db.list_runs()

    with_repo = sum(1 for r in rows if r.get("repository_url"))
    with_website = sum(1 for r in rows if r.get("website_url"))
    with_remotes = sum(1 for r in rows if r.get("remotes_json"))
    with_packages = sum(1 for r in rows if r.get("packages_json"))
    with_auth = sum(1 for r in rows if r.get("auth_metadata_json"))

    lines: list[str] = [
        "# MCP Treasure Hunter - Inventory Summary",
        "",
        f"- Exported at: {utc_now_iso()}",
        f"- Total unique servers: {len(rows)}",
        f"- With repository URL: {with_repo}",
        f"- With website URL: {with_website}",
        f"- With remote endpoints: {with_remotes}",
        f"- With package declarations: {with_packages}",
        f"- With auth metadata: {with_auth}",
        "",
        "## Status Breakdown",
        "",
        "| Status | Count |",
        "| --- | ---: |",
    ]
    if statuses:
        for key, count in statuses.items():
            lines.append(f"| {key} | {count} |")
    else:
        lines.append("| (none) | 0 |")

    lines.extend(["", "## Collection Runs", ""])
    if runs:
        lines.append("| Run ID | Status | Pages | Processed | Unique Stored | Last Cursor |")
        lines.append("| --- | --- | ---: | ---: | ---: | --- |")
        for run in runs:
            cursor_disp = run["last_cursor"] or ""
            lines.append(
                f"| `{run['run_id']}` | {run['status']} | {run['pages_retrieved']} | "
                f"{run['records_processed']} | {run['unique_records_stored']} | `{cursor_disp}` |"
            )
    else:
        lines.append("No collection runs recorded yet.")

    lines.extend(["", f"## Sample Listings (first {min(sample_limit, len(rows))})", ""])
    if rows:
        lines.append("| Registry ID | Version | Status | Description |")
        lines.append("| --- | --- | --- | --- |")
        for row in rows[:sample_limit]:
            desc = (row.get("description") or "").replace("|", "\\|").replace("\n", " ").strip()
            if len(desc) > 100:
                desc = desc[:97] + "..."
            lines.append(
                f"| `{row['registry_id']}` | {row.get('latest_version') or ''} | "
                f"{row.get('registry_status') or ''} | {desc} |"
            )
    else:
        lines.append("No servers stored yet.")

    lines.append("")
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest

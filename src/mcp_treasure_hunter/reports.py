"""Personalized multi-format reporting engine for MCP Treasure Hunter 2.0.

Explicitly distinguishes:
- Verified facts (official registry metadata & observation state)
- Automated assessments (rule/automated labels & evidence-based security dimensions)
- User opinions (profile-scoped user labels, explanations, and research notes)
- Unresolved questions (unknown security dimensions, expired/conflicting evidence, unreviewed items)

Never writes directly into an Obsidian vault.
"""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase, utc_now_iso
from mcp_treasure_hunter.profiles import PlatformStore

REPORT_TYPES = (
    "all",
    "gems",
    "favourites",
    "investigations",
    "curiosities",
    "security-concerns",
    "recently-changed",
    "unreviewed",
    "recommendations",
)

LABEL_FILTER_MAP = {
    "gems": "gem",
    "favourites": "favourite",
    "investigations": "investigate",
    "curiosities": "curiosity",
    "security-concerns": "caution",
}


class ReportEngine:
    """Builds structured reports per profile and exports Markdown, HTML, CSV, and JSON."""

    def __init__(self, db: InventoryDatabase, store: PlatformStore | None = None) -> None:
        self.db = db
        self.store = store or PlatformStore(db)
        self.conn = db.conn

    def _select_server_ids(self, profile_id: str, report_type: str, limit: int = 200) -> list[str]:
        if report_type not in REPORT_TYPES:
            raise ValueError(f"Unsupported report_type: {report_type}")

        if report_type in LABEL_FILTER_MAP:
            label = LABEL_FILTER_MAP[report_type]
            rows = self.conn.execute(
                """
                SELECT DISTINCT registry_id FROM server_annotations
                WHERE profile_id = ? AND label_id = ? AND review_status = 'active'
                ORDER BY registry_id ASC
                LIMIT ?
                """,
                (profile_id, label, limit),
            ).fetchall()
            return [r["registry_id"] for r in rows]

        if report_type == "recently-changed":
            rows = self.conn.execute(
                """
                SELECT registry_id FROM servers
                ORDER BY COALESCE(updated_at, last_observed_at) DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [r["registry_id"] for r in rows]

        if report_type == "unreviewed":
            rows = self.conn.execute(
                """
                SELECT s.registry_id FROM servers s
                WHERE NOT EXISTS (
                    SELECT 1 FROM server_annotations a
                    WHERE a.registry_id = s.registry_id
                      AND a.profile_id = ?
                      AND a.label_id = 'reviewed'
                      AND a.source = 'user'
                )
                ORDER BY s.registry_id ASC
                LIMIT ?
                """,
                (profile_id, limit),
            ).fetchall()
            return [r["registry_id"] for r in rows]

        if report_type == "recommendations":
            # Exclude items explicitly rejected by the user (`not-interested`)
            rows = self.conn.execute(
                """
                SELECT s.registry_id FROM servers s
                WHERE NOT EXISTS (
                    SELECT 1 FROM server_annotations a
                    WHERE a.registry_id = s.registry_id
                      AND a.profile_id = ?
                      AND a.label_id = 'not-interested'
                      AND a.source = 'user'
                )
                ORDER BY
                    EXISTS (
                        SELECT 1 FROM server_annotations g
                        WHERE g.registry_id = s.registry_id
                          AND g.profile_id = ?
                          AND g.label_id IN ('gem', 'favourite')
                    ) DESC,
                    s.registry_id ASC
                LIMIT ?
                """,
                (profile_id, profile_id, limit),
            ).fetchall()
            return [r["registry_id"] for r in rows]

        # "all"
        rows = self.conn.execute(
            "SELECT registry_id FROM servers ORDER BY registry_id ASC LIMIT ?",
            (limit,),
        ).fetchall()
        return [r["registry_id"] for r in rows]

    def build_report(self, profile_id: str, report_type: str = "all", limit: int = 200) -> dict[str, Any]:
        profile = self.store.get_profile(profile_id)
        if profile is None:
            raise ValueError(f"Unknown profile_id: {profile_id}")

        server_ids = self._select_server_ids(profile_id, report_type, limit=limit)
        now = utc_now_iso()
        items: list[dict[str, Any]] = []

        for rid in server_ids:
            row = self.conn.execute("SELECT * FROM servers WHERE registry_id = ?", (rid,)).fetchone()
            if row is None:
                continue
            annotations = self.store.get_annotations(rid, profile_id)
            user_labels = [a for a in annotations if a["source"] == "user"]
            automated_labels = [a for a in annotations if a["source"] != "user"]
            notes = self.store.list_notes(profile_id, rid)
            findings = self.store.list_findings(rid, as_of=now)
            sec = self.store.get_latest_security_assessment(rid)

            unresolved: list[str] = []
            if sec["known_vulnerabilities"] == "unknown":
                unresolved.append("Known vulnerabilities not yet checked.")
            if sec["operational_availability"] == "unknown":
                unresolved.append("Operational availability not yet verified.")
            if sec["community_reputation"] == "insufficient_evidence":
                unresolved.append("Insufficient independent community evidence.")
            if any(f["is_expired"] for f in findings):
                unresolved.append("One or more research findings have expired and need rechecking.")
            if self.store.has_conflicting_evidence(rid):
                unresolved.append("Conflicting research evidence recorded.")
            if not any(a["label_id"] == "reviewed" and a["source"] == "user" for a in annotations):
                unresolved.append("Not yet marked reviewed by user.")

            items.append(
                {
                    "registry_id": rid,
                    "verified_facts": {
                        "name": row["name"],
                        "title": row["title"],
                        "description": row["description"],
                        "latest_version": row["latest_version"],
                        "registry_status": row["registry_status"],
                        "observation_state": row["observation_state"] if "observation_state" in row.keys() else "observed",
                        "repository_url": row["repository_url"],
                        "website_url": row["website_url"],
                        "updated_at": row["updated_at"],
                        "last_observed_at": row["last_observed_at"],
                    },
                    "automated_assessments": {
                        "labels": automated_labels,
                        "security_assessment": sec,
                        "research_findings": findings,
                    },
                    "user_opinions": {
                        "labels": user_labels,
                        "notes": notes,
                    },
                    "unresolved_questions": unresolved,
                }
            )

        return {
            "report_type": report_type,
            "generated_at": now,
            "profile": {
                "profile_id": profile["profile_id"],
                "display_name": profile["display_name"],
            },
            "total_items": len(items),
            "items": items,
        }

    @staticmethod
    def _safe_profile_dir(out_dir: str | Path, profile_id: str) -> Path:
        """Resolve export directory safely inside `out_dir`.

        Existing profiles remain readable in SQLite even if their ID contains
        unusual characters, but unsafe IDs cannot create paths outside `out_dir`.
        """
        if not profile_id or not profile_id.strip():
            raise ValueError("profile_id must not be blank for report export")
        if (
            "\x00" in profile_id
            or "/" in profile_id
            or "\\" in profile_id
            or ".." in profile_id
            or profile_id in (".", "..")
            or (len(profile_id) >= 2 and profile_id[1] == ":")
        ):
            raise ValueError(f"Unsafe profile_id for filesystem export: {profile_id!r}")
        base_dir = Path(out_dir).resolve()
        dest_dir = (base_dir / profile_id).resolve()
        try:
            dest_dir.relative_to(base_dir)
        except ValueError as exc:
            raise ValueError(f"Unsafe profile_id escapes report directory: {profile_id!r}") from exc
        return dest_dir

    def export_report(
        self,
        profile_id: str,
        report_type: str = "all",
        out_dir: str | Path = "data/reports",
        fmt: str = "all",
        limit: int = 200,
    ) -> list[str]:
        dest_dir = self._safe_profile_dir(out_dir, profile_id)
        report = self.build_report(profile_id=profile_id, report_type=report_type, limit=limit)
        dest_dir.mkdir(parents=True, exist_ok=True)
        base = f"{report_type}-report"
        written: list[str] = []

        if fmt in ("json", "all"):
            p = dest_dir / f"{base}.json"
            p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            written.append(str(p))

        if fmt in ("csv", "all"):
            p = dest_dir / f"{base}.csv"
            with p.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(
                    fh,
                    fieldnames=[
                        "registry_id", "title", "latest_version", "registry_status",
                        "observation_state", "user_labels", "automated_labels",
                        "known_vulnerabilities", "community_reputation",
                        "unresolved_count", "notes_count", "findings_count",
                    ],
                )
                writer.writeheader()
                for item in report["items"]:
                    vf = item["verified_facts"]
                    sec = item["automated_assessments"]["security_assessment"]
                    writer.writerow(
                        {
                            "registry_id": item["registry_id"],
                            "title": vf["title"] or "",
                            "latest_version": vf["latest_version"] or "",
                            "registry_status": vf["registry_status"] or "",
                            "observation_state": vf["observation_state"] or "",
                            "user_labels": "; ".join(a["label_id"] for a in item["user_opinions"]["labels"]),
                            "automated_labels": "; ".join(a["label_id"] for a in item["automated_assessments"]["labels"]),
                            "known_vulnerabilities": sec["known_vulnerabilities"],
                            "community_reputation": sec["community_reputation"],
                            "unresolved_count": len(item["unresolved_questions"]),
                            "notes_count": len(item["user_opinions"]["notes"]),
                            "findings_count": len(item["automated_assessments"]["research_findings"]),
                        }
                    )
            written.append(str(p))

        if fmt in ("markdown", "all"):
            p = dest_dir / f"{base}.md"
            lines = [
                f"# MCP Treasure Hunter Report - {report_type}",
                "",
                f"- Profile: {report['profile']['display_name']} (`{report['profile']['profile_id']}`)",
                f"- Generated at: {report['generated_at']}",
                f"- Total items: {report['total_items']}",
                "",
            ]
            for item in report["items"]:
                vf = item["verified_facts"]
                sec = item["automated_assessments"]["security_assessment"]
                lines.append(f"## `{item['registry_id']}`")
                lines.append("")
                lines.append("### Verified Facts")
                lines.append(f"- Title: {vf['title'] or '(unspecified)'}")
                lines.append(f"- Version: {vf['latest_version'] or '(unspecified)'}")
                lines.append(f"- Registry status: {vf['registry_status'] or 'unknown'} (observation: {vf['observation_state']})")
                if vf["repository_url"]:
                    lines.append(f"- Repository: {vf['repository_url']}")
                lines.append("")
                lines.append("### Automated Assessments")
                auto_lbls = ", ".join(a["label_id"] for a in item["automated_assessments"]["labels"]) or "none"
                lines.append(f"- Automated labels: {auto_lbls}")
                lines.append(f"- Known vulnerabilities: {sec['known_vulnerabilities']}")
                lines.append(f"- Community reputation: {sec['community_reputation']}")
                lines.append(f"- Research confidence: {sec['research_confidence']}")
                if item["automated_assessments"]["research_findings"]:
                    lines.append("- Evidence sources:")
                    for f in item["automated_assessments"]["research_findings"]:
                        exp = " [EXPIRED]" if f["is_expired"] else ""
                        lines.append(f"  - [{f['source_type']}] {f['source_url']} ({f['stance']}, {f['retrieved_at']}){exp}")
                lines.append("")
                lines.append("### User Opinions")
                u_lbls = ", ".join(a["label_id"] for a in item["user_opinions"]["labels"]) or "none"
                lines.append(f"- User labels: {u_lbls}")
                for n in item["user_opinions"]["notes"]:
                    lines.append(f"- Note ({n['updated_at']}): {n['content']}")
                lines.append("")
                lines.append("### Unresolved Questions")
                if item["unresolved_questions"]:
                    for q in item["unresolved_questions"]:
                        lines.append(f"- {q}")
                else:
                    lines.append("- None recorded.")
                lines.append("")
            p.write_text("\n".join(lines), encoding="utf-8")
            written.append(str(p))

        if fmt in ("html", "all"):
            p = dest_dir / f"{base}.html"
            esc = html.escape
            cards: list[str] = []
            for item in report["items"]:
                vf = item["verified_facts"]
                sec = item["automated_assessments"]["security_assessment"]
                u_lbls = ", ".join(esc(a["label_id"]) for a in item["user_opinions"]["labels"]) or "none"
                unresolved_html = "".join(f"<li>{esc(q)}</li>" for q in item["unresolved_questions"]) or "<li>None recorded.</li>"
                cards.append(
                    f"<section class='card'>"
                    f"<h2>{esc(item['registry_id'])}</h2>"
                    f"<h3>Verified Facts</h3>"
                    f"<p><strong>Version:</strong> {esc(vf['latest_version'] or 'unknown')} | "
                    f"<strong>Status:</strong> {esc(vf['registry_status'] or 'unknown')} ({esc(vf['observation_state'])})</p>"
                    f"<h3>Automated Assessments</h3>"
                    f"<p><strong>Vulnerabilities:</strong> {esc(sec['known_vulnerabilities'])} | "
                    f"<strong>Reputation:</strong> {esc(sec['community_reputation'])}</p>"
                    f"<h3>User Opinions</h3>"
                    f"<p><strong>Labels:</strong> {u_lbls}</p>"
                    f"<h3>Unresolved Questions</h3><ul>{unresolved_html}</ul>"
                    f"</section>"
                )
            doc = (
                "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
                f"<title>MCP Treasure Hunter - {esc(report_type)}</title>"
                "<style>body{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;}"
                ".card{border:1px solid #ddd;border-radius:8px;padding:1rem;margin-bottom:1rem;}"
                "h1,h2{margin-top:0;}</style></head><body>"
                f"<h1>MCP Treasure Hunter Report: {esc(report_type)}</h1>"
                f"<p>Profile: {esc(report['profile']['display_name'])} ({esc(report['profile']['profile_id'])}) | "
                f"Generated: {esc(report['generated_at'])} | Items: {report['total_items']}</p>"
                f"{''.join(cards)}</body></html>"
            )
            p.write_text(doc, encoding="utf-8")
            written.append(str(p))

        return written

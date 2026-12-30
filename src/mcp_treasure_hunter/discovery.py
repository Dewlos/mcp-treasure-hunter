"""Offline, deterministic discovery over the local inventory. No server execution."""
from __future__ import annotations

import hashlib
import heapq
import re
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.profiles import PlatformStore

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was",
        "were", "have", "has", "not", "but", "all", "can", "use", "using",
        "mcp", "server", "servers", "tool", "tools", "api",
    }
)


_BRACKET_PREFIX_RE = re.compile(r"\[[^\]]*\]")


def _strip_metadata_prefixes(value: str) -> str:
    """Remove bracketed metadata tags such as `[Restored taxonomy category]` or `[New interest]`."""
    return _BRACKET_PREFIX_RE.sub(" ", value)


def _tokens(value: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9]+", value.casefold())
        if len(w) >= 3 and w not in _STOPWORDS
    }


def _namespace(registry_id: str) -> str:
    return registry_id.split("/", 1)[0] if "/" in registry_id else registry_id


def _fts_quote(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


class DiscoveryStore:
    """Read-only discovery; never modifies user annotations or registry data."""

    def __init__(self, db: InventoryDatabase):
        self.db = db
        self.platform = PlatformStore(db)

    def _profile(self, profile_id: str) -> dict[str, Any]:
        profile = self.platform.get_profile(profile_id)
        if profile is None:
            raise ValueError(f"Unknown profile: {profile_id}")
        return profile

    def _has_populated_fts(self) -> bool:
        row = self.db.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='servers_fts'"
        ).fetchone()
        if row is None:
            return False
        count = self.db.conn.execute("SELECT 1 FROM servers_fts LIMIT 1").fetchone()
        return count is not None

    def _excluded_ids(self, profile_id: str) -> set[str]:
        rows = self.db.conn.execute(
            """
            SELECT DISTINCT registry_id FROM server_annotations
            WHERE profile_id = ? AND label_id = 'not-interested' AND review_status = 'active'
            """,
            (profile_id,),
        ).fetchall()
        return {row[0] for row in rows}

    def _candidates(self, profile_id: str, query: str = "") -> list[dict[str, Any]]:
        hidden = self._excluded_ids(profile_id)
        terms = _tokens(query)
        results = []
        for row in self.db.conn.execute(
            "SELECT registry_id, name, title, description, registry_status, repository_url FROM servers ORDER BY registry_id"
        ):
            if row["registry_id"] in hidden:
                continue
            item = dict(row)
            text = " ".join(str(item.get(k) or "") for k in ("name", "title", "description"))
            if terms and not terms.issubset(_tokens(text)):
                continue
            results.append(item)
        return results

    def _hydrate(self, registry_ids: list[str]) -> list[dict[str, Any]]:
        if not registry_ids:
            return []
        placeholders = ",".join("?" for _ in registry_ids)
        rows = self.db.conn.execute(
            f"""
            SELECT registry_id, name, title, description, registry_status, repository_url
            FROM servers
            WHERE registry_id IN ({placeholders})
            """,
            registry_ids,
        ).fetchall()
        by_id = {r["registry_id"]: dict(r) for r in rows}
        return [by_id[rid] for rid in registry_ids if rid in by_id]

    def explore(self, profile_id: str, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        self._profile(profile_id)
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")

        terms = sorted(_tokens(query))
        if not terms:
            rows = self.db.conn.execute(
                """
                SELECT s.registry_id, s.name, s.title, s.description, s.registry_status, s.repository_url
                FROM servers s
                WHERE NOT EXISTS (
                    SELECT 1 FROM server_annotations a
                    WHERE a.registry_id = s.registry_id
                      AND a.profile_id = ?
                      AND a.label_id = 'not-interested'
                      AND a.review_status = 'active'
                )
                ORDER BY s.registry_id ASC
                LIMIT ?
                """,
                (profile_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

        if self._has_populated_fts():
            fts_query = " AND ".join(_fts_quote(t) for t in terms)
            rows = self.db.conn.execute(
                """
                SELECT s.registry_id, s.name, s.title, s.description, s.registry_status, s.repository_url
                FROM servers_fts
                JOIN servers s ON s.registry_id = servers_fts.registry_id
                WHERE servers_fts MATCH ?
                  AND NOT EXISTS (
                      SELECT 1 FROM server_annotations a
                      WHERE a.registry_id = s.registry_id
                        AND a.profile_id = ?
                        AND a.label_id = 'not-interested'
                        AND a.review_status = 'active'
                  )
                ORDER BY bm25(servers_fts) ASC, s.registry_id ASC
                LIMIT ?
                """,
                (fts_query, profile_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

        return self._candidates(profile_id, query)[:limit]

    def gems(
        self,
        profile_id: str,
        limit: int = 20,
        max_per_namespace: int = 2,
    ) -> list[dict[str, Any]]:
        profile = self._profile(profile_id)
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")

        interests = [
            (
                i["display_name"],
                _tokens(i["display_name"] + " " + _strip_metadata_prefixes(i["description"])),
            )
            for i in profile["interests"]
        ]
        interests = [(name, toks) for name, toks in interests if toks]
        excluded_subjects = [_tokens(s) for s in profile["excluded_subjects"]]
        if not interests:
            return []

        if self._has_populated_fts():
            all_terms = sorted({t for _, toks in interests for t in toks})
            fts_query = " OR ".join(_fts_quote(t) for t in all_terms)
            # Pull a generous candidate pool from FTS5 instead of scanning all 100k+ rows in Python.
            pool_limit = max(500, limit * 25)
            candidate_rows = [
                dict(r)
                for r in self.db.conn.execute(
                    """
                    SELECT s.registry_id, s.name, s.title, s.description, s.registry_status, s.repository_url
                    FROM servers_fts
                    JOIN servers s ON s.registry_id = servers_fts.registry_id
                    WHERE servers_fts MATCH ?
                      AND NOT EXISTS (
                          SELECT 1 FROM server_annotations a
                          WHERE a.registry_id = s.registry_id
                            AND a.profile_id = ?
                            AND a.label_id = 'not-interested'
                            AND a.review_status = 'active'
                      )
                    ORDER BY bm25(servers_fts) ASC, s.registry_id ASC
                    LIMIT ?
                    """,
                    (fts_query, profile_id, pool_limit),
                ).fetchall()
            ]
        else:
            candidate_rows = self._candidates(profile_id)

        matches: list[dict[str, Any]] = []
        for item in candidate_rows:
            words = _tokens(" ".join(str(item.get(k) or "") for k in ("name", "title", "description")))
            if any(subject and subject.issubset(words) for subject in excluded_subjects):
                continue
            reasons: list[str] = []
            matched_terms: set[str] = set()
            for name, toks in interests:
                overlap = toks.intersection(words)
                if overlap:
                    reasons.append(name)
                    matched_terms.update(overlap)
            if reasons:
                reasons.sort()
                # Primary sort by number of matched interests; tie-break by distinct matched terms.
                matches.append(
                    {
                        **item,
                        "score": len(reasons),
                        "term_hits": len(matched_terms),
                        "reasons": reasons,
                        "matched_terms": sorted(matched_terms),
                        "explanation": f"Matched interest(s): {', '.join(reasons)}.",
                    }
                )

        matches.sort(key=lambda r: (-r["score"], -r["term_hits"], r["registry_id"]))

        if max_per_namespace > 0:
            diverse: list[dict[str, Any]] = []
            overflow: list[dict[str, Any]] = []
            ns_counts: dict[str, int] = {}
            for m in matches:
                ns = _namespace(m["registry_id"])
                cnt = ns_counts.get(ns, 0)
                if cnt < max_per_namespace:
                    ns_counts[ns] = cnt + 1
                    diverse.append(m)
                else:
                    overflow.append(m)
                if len(diverse) >= limit:
                    return diverse
            diverse.extend(overflow[: limit - len(diverse)])
            return diverse

        return matches[:limit]

    def surprise(
        self,
        profile_id: str,
        seed: str = "treasure",
        limit: int = 10,
        exclude_interests: bool = False,
    ) -> list[dict[str, Any]]:
        profile = self._profile(profile_id)
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")

        # Fast path: stream only registry_id values and keep top `limit` via heapq.nsmallest.
        id_rows = self.db.conn.execute(
            """
            SELECT s.registry_id
            FROM servers s
            WHERE NOT EXISTS (
                SELECT 1 FROM server_annotations a
                WHERE a.registry_id = s.registry_id
                  AND a.profile_id = ?
                  AND a.label_id = 'not-interested'
                  AND a.review_status = 'active'
            )
            """,
            (profile_id,),
        )
        prefix = (seed + ":").encode("utf-8")

        if not exclude_interests:
            picked = heapq.nsmallest(
                limit,
                id_rows,
                key=lambda r: hashlib.sha256(prefix + r[0].encode("utf-8")).digest(),
            )
            items = self._hydrate([r[0] for r in picked])
            return [
                {**item, "explanation": f"Seeded serendipity pick (seed={seed})."}
                for item in items
            ]

        # When exclude_interests=True, skip servers matching established profile interest tokens.
        interest_tokens = {
            t
            for i in profile["interests"]
            for t in _tokens(i["display_name"] + " " + _strip_metadata_prefixes(i["description"]))
        }
        eligible = (
            row for row in self.db.conn.execute(
                """
                SELECT s.registry_id, s.name, s.title, s.description
                FROM servers s
                WHERE NOT EXISTS (
                    SELECT 1 FROM server_annotations a
                    WHERE a.registry_id = s.registry_id
                      AND a.profile_id = ?
                      AND a.label_id = 'not-interested'
                      AND a.review_status = 'active'
                )
                """,
                (profile_id,),
            )
            if not interest_tokens.intersection(
                _tokens(" ".join(str(row[k] or "") for k in ("name", "title", "description")))
            )
        )
        picked = heapq.nsmallest(
            limit,
            eligible,
            key=lambda row: (
                hashlib.sha256(prefix + row["registry_id"].encode("utf-8")).digest(),
                row["registry_id"],
            ),
        )
        return [
            {**item, "explanation": f"Outside established interests (seed={seed})."}
            for item in self._hydrate([row["registry_id"] for row in picked])
        ]

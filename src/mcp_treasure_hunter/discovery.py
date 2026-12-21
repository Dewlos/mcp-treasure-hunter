"""Offline, deterministic discovery over the local inventory. No server execution."""
from __future__ import annotations

import hashlib
import random
import re
from typing import Any

from mcp_treasure_hunter.db import InventoryDatabase
from mcp_treasure_hunter.profiles import PlatformStore


def _tokens(value: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", value.casefold()) if len(w) >= 3}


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

    def _candidates(self, profile_id: str, query: str = "") -> list[dict[str, Any]]:
        excluded = self.db.conn.execute(
            "SELECT DISTINCT registry_id FROM server_annotations WHERE profile_id = ? AND label_id = 'not-interested' AND review_status = 'active'",
            (profile_id,),
        ).fetchall()
        hidden = {row[0] for row in excluded}
        terms = _tokens(query)
        results = []
        for row in self.db.conn.execute(
            "SELECT registry_id, name, title, description, registry_status, repository_url FROM servers ORDER BY registry_id"
        ):
            item = dict(row)
            if item['registry_id'] in hidden:
                continue
            text = ' '.join(str(item.get(k) or '') for k in ('name', 'title', 'description'))
            if terms and not terms.issubset(_tokens(text)):
                continue
            results.append(item)
        return results

    def explore(self, profile_id: str, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        self._profile(profile_id)
        if not 1 <= limit <= 100:
            raise ValueError('limit must be between 1 and 100')
        return self._candidates(profile_id, query)[:limit]

    def gems(self, profile_id: str, limit: int = 20) -> list[dict[str, Any]]:
        profile = self._profile(profile_id)
        if not 1 <= limit <= 100:
            raise ValueError('limit must be between 1 and 100')
        interests = [(i['display_name'], _tokens(i['display_name'] + ' ' + i['description'])) for i in profile['interests']]
        excluded_subjects = [_tokens(s) for s in profile['excluded_subjects']]
        if not interests:
            return []
        matches = []
        for item in self._candidates(profile_id):
            words = _tokens(' '.join(str(item.get(k) or '') for k in ('name', 'title', 'description')))
            if any(subject and subject.issubset(words) for subject in excluded_subjects):
                continue
            reasons = [name for name, tokens in interests if tokens and tokens.intersection(words)]
            if reasons:
                matches.append({**item, 'score': len(reasons), 'reasons': sorted(reasons)})
        matches.sort(key=lambda r: (-r['score'], r['registry_id']))
        return matches[:limit]

    def surprise(self, profile_id: str, seed: str = 'treasure', limit: int = 10) -> list[dict[str, Any]]:
        self._profile(profile_id)
        if not 1 <= limit <= 100:
            raise ValueError('limit must be between 1 and 100')
        candidates = self._candidates(profile_id)
        # Stable independent of Python hash randomization and database insertion order.
        candidates.sort(key=lambda r: hashlib.sha256((seed + ':' + r['registry_id']).encode()).digest())
        return candidates[:limit]

# Multi-Registry Readiness Assessment (Milestone 3A)

> Status: **Architecture readiness assessment only.** Glama, Smithery, and PulseMCP are **not** implemented here. The existing 100,272-server inventory, profiles, labels, notes, and reports remain completely unchanged.

## 1. Existing Architecture Assessment

Inspection of `src/mcp_treasure_hunter/` shows **one core registry-specific assumption**: `servers.registry_id` (populated from Official MCP Registry `server.name`) is currently used as the global primary key and foreign-key target across the database.

| Layer | Current State | Registry-Specific Assumptions Found |
| --- | --- | --- |
| **DB primary keys** (`db.py`) | `servers.registry_id TEXT PRIMARY KEY` | Assumes `server.name` is globally unique across all sources. |
| **Server identifiers** (`models.py`) | `ServerRecord.registry_id = server.name` | Assumes the Official Registry `v0.1` envelope (`server` + `_meta["io.modelcontextprotocol.registry/official"]`). |
| **Inventory collection** (`client.py`, `collector.py`) | `GET /v0.1/servers?limit=...&version=latest&cursor=...` | Hard-coded to Official Registry pagination (`metadata.nextCursor`), no adapter interface, no source ID column on `collection_runs`. |
| **Synchronization** (`profiles.py`) | `mark_unobserved_servers(db, run_id)` | Assumes a single global `last_seen_run_id` per server; would break if two registries run on separate schedules. |
| **Classification** (`classifier.py`) | `automated_classifications.registry_id`, `human_classifications.registry_id` | Tied directly to `servers.registry_id`. |
| **Profile annotations & notes** (`profiles.py`) | `server_annotations.registry_id`, `research_notes.registry_id`, `research_findings.registry_id`, `security_assessments.registry_id` | Tied directly to `servers.registry_id`. Works cleanly for one registry, but merging two registry listings into one canonical server requires a stable canonical ID. |
| **Reporting** (`reports.py`) | Reads `servers` directly | No source-attribution block per registry listing or required credit links (e.g., Glama attribution). |
| **CLI commands** (`cli.py`) | `inventory collect --base-url ... --api-version ...` | No `--source` selector yet; defaults implicitly to `official`. |

**Good news:** Because Milestone 1 and 2 already separated *shared inventory*, *personal annotations/notes*, and *evidence findings*, the smallest migration that unlocks multi-registry support is **additive and non-destructive**.

## 2. Proposed Registry Adapter Interface

Introduce a small `RegistryAdapter` Protocol (when Milestone 7 begins — do **not** add unused abstractions early):

```python
class RegistryAdapter(Protocol):
    source_id: str                  # "official", "glama", "smithery", "pulsemcp"
    display_name: str               # "Official MCP Registry", "Glama", ...
    attribution_required: bool
    attribution_url: str | None     # e.g., "https://glama.ai"

    def configure_auth(self, env: Mapping[str, str]) -> Mapping[str, str]: ...
    def fetch_page(self, limit: int, cursor: str | None, updated_since: str | None) -> AdapterPage: ...
    def normalize_record(self, raw: Mapping[str, Any]) -> SourceListing: ...
    def parse_rate_limit(self, status_code: int, headers: Mapping[str, str]) -> RateLimitAdvice: ...
```

Each adapter handles:
- **Source identification**: unique `source_id` + listing URL.
- **Source-specific authentication**: optional API key loaded from env vars (never stored in SQLite or logged).
- **Pagination & incremental sync**: opaque `next_cursor` + optional `updated_since`.
- **Metadata normalization**: maps into `SourceListing` while preserving verbatim `raw_json`.
- **Rate-limit handling**: respects `Retry-After` and IETF `RateLimit-*` headers (`RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset`), stopping safely before penalties.
- **Source attribution & error reporting**: exposes required credit metadata and typed errors.

## 3. Proposed Database Changes (Additive Only)

Preserve the existing `servers` table and all 100,272 rows intact. Add four lightweight tables when multi-registry ingestion is enabled:

1. **`sources`**
   - `source_id TEXT PRIMARY KEY` (`official`, `glama`, `smithery`, `pulsemcp`)
   - `display_name TEXT NOT NULL`, `base_url TEXT NOT NULL`
   - `license_name TEXT`, `attribution_required INTEGER NOT NULL DEFAULT 0`, `attribution_url TEXT`, `attribution_notes TEXT`
2. **`canonical_servers`**
   - `canonical_id TEXT PRIMARY KEY` (internal opaque ID, e.g., `mth-<uuid>` — initially 1:1 with existing `servers.registry_id` via a deterministic backfill!)
   - `display_name TEXT`, `created_at TEXT`, `updated_at TEXT`
3. **`registry_listings`**
   - `source_id TEXT NOT NULL REFERENCES sources(source_id)`
   - `source_server_id TEXT NOT NULL` (original ID inside that registry)
   - `canonical_id TEXT NOT NULL REFERENCES canonical_servers(canonical_id)`
   - `listing_url TEXT`, `raw_json TEXT NOT NULL`
   - `normalized_name TEXT`, `normalized_version TEXT`, `repository_url TEXT`, `packages_json TEXT`, `remotes_json TEXT`
   - `source_status TEXT`, `observation_state TEXT NOT NULL DEFAULT 'observed'`, `last_seen_run_id TEXT`
   - `first_observed_at TEXT NOT NULL`, `last_observed_at TEXT NOT NULL`
   - `PRIMARY KEY (source_id, source_server_id)`
4. **`identity_links`**
   - `link_id TEXT PRIMARY KEY`
   - `left_source_id TEXT`, `left_source_server_id TEXT`
   - `right_source_id TEXT`, `right_source_server_id TEXT`
   - `match_status TEXT CHECK (match_status IN ('confirmed_match', 'possible_match', 'distinct', 'unresolved'))`
   - `evidence_summary TEXT NOT NULL`, `resolved_by TEXT NOT NULL` (`rule` | `user`), `resolved_at TEXT NOT NULL`

Add optional `source_id TEXT DEFAULT 'official'` to `collection_runs`.

**Key guarantee:** Original source records and conflicting metadata are **never overwritten**. If Official says `v2.1` and Glama says `v2.0`, both rows stay intact inside `registry_listings`.

## 4. Identity-Resolution Strategy

Never merge records solely by display name or description similarity.

| Match Status | Rule / Evidence Required |
| --- | --- |
| **`confirmed_match`** | Identical verified package coordinate (`registryType + identifier`) **or** canonical normalized GitHub repo URL + matching subfolder/entrypoint, or explicit user confirmation. |
| **`possible_match`** | Similar name/description or shared repo root without unique entrypoint confirmation. Queued for human review — **never auto-merged**. |
| **`distinct`** | Evidence indicates separate implementations (even if targeting the same external service). |
| **`unresolved`** | Insufficient metadata to decide. |

**Annotation survival & reversible mapping:** Never automatically reassign personal annotations during identity resolution. User labels (`server_annotations`) and notes (`research_notes`) must retain an immutable, reversible reference to the original `(source_id, source_server_id)` listing alongside any resolved `canonical_id`. If two records are merged and later split, every user immediately retains exact provenance of which original server they annotated.

## 5. Source Attribution & Licensing Matrix

| Registry | Auth | Rate Limits (Documented) | Attribution & Licensing Notes |
| --- | --- | --- | --- |
| **Official MCP Registry** | Public (no key for reads) | Standard HTTP `429` / `Retry-After` | Public discovery metadata; preserve source link & observation date. |
| **Glama** | Required (`Authorization: Bearer <key>`) | 100 req/s per IP pooled; `RateLimit-Limit/Remaining/Reset`; 10 consecutive rejections trigger temp ban; continued abuse risks non-auto-clearing `403` | **Mandatory attribution** under Glama API Data License: visible credit on every screen displaying Glama data, link to `https://glama.ai` (no `nofollow`/`sponsored`/`ugc`), and direct link from each server to its Glama listing. |
| **Smithery** | Required (`Authorization: Bearer <key>`) | Per user/key quota; `429` with `Retry-After` | API-only access; do not redistribute raw dumps without checking current Smithery terms. |
| **PulseMCP** | Partner-oriented / API key | Check partner terms prior to integration | Website scraping prohibited outside official API terms; verify attribution and redistribution clauses before public display. |

**Design consequence:** `reports.py` and the future local web UI must include a **Data Sources & Attribution** block on every view/export that renders records from an attribution-required source (e.g., Glama).

## 6. Migration & Rollback Plan

1. **Back up** `data/inventory.db` via SQLite `.backup` before applying any schema migration.
2. **Additive migration (`v3.0-multiregistry`)**: create `sources`, `canonical_servers`, `registry_listings`, and `identity_links`. Seed `source_id = 'official'`.
3. **Non-destructive backfill**: populate `canonical_servers` and `registry_listings` from existing `servers` rows (100,272 rows) inside a single transaction; keep `servers` untouched as a read-compatible mirror until all readers migrate.
4. **Rollback**: because `servers`, `server_annotations`, `research_notes`, `research_findings`, and `security_assessments` are not altered or dropped, rolling back simply stops using the new tables (or restores the pre-migration SQLite backup).

## 7. Estimated Implementation Effort (When Ready)

- **Milestone 3A (this doc + schema stub later)**: ~0.5 day (docs already done here; no runtime changes yet).
- **Milestone 7 (Glama as 2nd registry + `RegistryAdapter` + attribution UI/report hooks + backfill)**: ~2–3 days.
- **Identity-resolution review CLI/UI**: ~1–2 days.
- **Milestone 8 (Smithery & PulseMCP evaluation/adapters)**: ~1–2 days per registry once licensing/keys are confirmed.

## 8. Risks & Compatibility Concerns

- **Glama `403` lockout risk**: Must strictly honor `RateLimit-Remaining`/`Reset` and stop immediately on consecutive `429`s.
- **Attribution compliance in public beta**: If Glama data is ever displayed or exported publicly, omitting per-screen credits or direct links violates its API license.
- **False-positive merges**: Merging two unrelated servers with similar names would corrupt user notes and security warnings; keeping `possible_match` manual prevents this.
- **Database bloat**: Storing full `raw_json` from 3–4 registries multiplies DB size (~3–4× current size). Keep raw blobs in `registry_listings` and index only normalized search fields in `servers_fts`.
- **Single-source focus risk**: Do **not** implement Glama/Smithery/PulseMCP until the Official Registry experience (community stats, Serendipity Mode, local web UI, public beta) is complete and polished.

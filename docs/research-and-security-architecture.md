# Research, Security Evaluation, Serendipity, and UI Architecture

> Status: **Architecture specification** (Milestone 2 implements the schema, persistence, and reporting foundation; live external security scanning is intentionally deferred until reviewed.)

## 1. Core Trust Separation

MCP Treasure Hunter **never** labels an MCP server simply "safe." It separates:

1. **Shared registry inventory (`servers`)** — factual discovery metadata from the Official MCP Registry.
2. **Personal profiles & annotations (`profiles`, `server_annotations`, `research_notes`)** — subjective opinions, bookmarks, and labels isolated per profile.
3. **Shared research evidence (`research_findings`)** — sourced findings with provenance, confidence, stance, and expiration dates.
4. **8-dimension security & reputation assessments (`security_assessments`)** — explicit `unknown` / `insufficient_evidence` defaults.

## 2. Research Provider System (Milestone 3 Scope)

Keep providers pluggable via a simple protocol/interface so no single provider or AI model is hard-coded:

- `RegistryMetadataProvider` — extracts self-declared metadata from `servers.raw_json`.
- `GitHubRepositoryProvider` — repository activity, license, archived status, commit recency (read-only API; never clones/executes).
- `SecurityAdvisoryProvider` — GitHub Security Advisories & OSV vulnerability lookups (must capture affected versions).
- `OpenSSFScorecardProvider` — public OpenSSF Scorecard signals where available.
- `PackageRegistryProvider` — npm/PyPI package metadata (never downloads or installs packages).

Every finding must record `source_url`, `source_type`, `retrieved_at`, `evidence`, `assessment_method`, `confidence`, `stance` (`supporting|neutral|concerning|conflicting`), optional `affected_versions`, `expires_at`, and `recheck_policy`.

### Non-Negotiable Rules
- Do **not** treat an AI-generated summary as independent evidence.
- Do **not** infer security from GitHub stars or download counts.
- Do **not** infer abandonment from a single old commit timestamp alone.
- Do **not** mark a remote endpoint offline merely because it returns HTTP `401`/`403` (authentication required).
- Preserve conflicting evidence instead of overwriting it.
- Never execute discovered MCP servers or send user secrets to untrusted endpoints.

## 3. Eight-Dimension Security & Reputation Model (Milestone 4 Scope)

1. `registry_status` — `active`, `deprecated`, `deleted`, `unobserved`, `unknown`
2. `operational_availability` — `responding`, `unreachable`, `auth_required`, `not_tested`, `unknown`
3. `maintenance_activity` — `active`, `sporadic`, `archived`, `unknown`
4. `known_vulnerabilities` — `none_known`, `concerns_identified`, `critical_findings`, `unknown`
5. `supply_chain_evidence` — sourced scorecard/provenance summary or `unknown`
6. `permission_exposure` — declared env vars/headers/scopes or `unknown`
7. `community_reputation` — `positive`, `mixed`, `negative`, `insufficient_evidence`
8. `research_confidence` — `high`, `medium`, `low`, `insufficient_evidence`

Future live endpoint checks must be **opt-in**, bounded by strict timeouts, read-only, free of credentials, and rate-limited.

## 4. Serendipity Mode Design (Milestone 5 Scope)

Intentionally surfaces servers outside a profile's established interests while avoiding servers marked `not-interested`:

- `surprise-me` — weighted mix of low-overlap, non-rejected servers with clear descriptions.
- `educational` — learning/archive/science/linguistics servers outside the user's top projects.
- `strange` — whimsical, quirky, or unusual terms & rare namespace domains.
- `creative` — art, audio, narrative, and generative design tools.
- `useful` — high-clarity tools with repository + website + docs metadata.
- `hidden-gems` — servers with complete metadata that have few or no automated category hits.
- `random` — reproducible seeded random draw from non-rejected inventory.

Every recommendation must include a plain-language **why this was selected** explanation.

## 5. User Interface Evaluation (Milestone 6 Scope)

For nontechnical users, a **local-only web interface** (e.g., lightweight FastAPI or stdlib HTTP server bound strictly to `127.0.0.1` serving clean HTML/JS templates over the existing SQLite DB) is recommended over CLI-only usage:
- Keeps the local-first, zero-cloud guarantee.
- Allows visual label toggles, reading/editing notes, FTS5 search, Serendipity buttons, and one-click report downloads.
- Requires no public accounts, no external hosting, and no Electron packaging overhead initially.
- Defer building the full UI until Milestones 3–4 (evidence providers & security scoring) are stable.

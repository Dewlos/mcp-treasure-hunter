# MCP Treasure Hunter — Workbench

## 1. Project Identity
- **Name**: MCP Treasure Hunter (`Dewlos/mcp-treasure-hunter`)
- **Creator**: Dewlo
- **License**: MIT (`Copyright (c) 2026 Dewlo`)
- **Type**: Local-first Official MCP Registry discovery, classification, and research companion (zero runtime dependencies, Python 3.11+ stdlib only)

## 2. Current Development Status
- **Status**: `PAUSED - beta feedback collection` (updated `2026-12-23`)
- **Current branch**: `main` (synced with `origin/main` at `6eb764c`)
- **Latest published beta**: `v0.1.0-beta.3` (prerelease, `62db81a`)
- **Latest merged milestone**: **Milestone 04** — Platform and Data Type classification, merged into `main` via PR #19 (`6eb764c`)
- **Previous milestone**: Milestone 03 (universal function classification) merged via PR #18 (`50fc78c`)

## 3. Where We Left Off
- Milestones 01–04 (through PR #19, `6eb764c`) and all beta UI polish branches are squash-merged into `main` and synced with `origin/main`.
- Development is paused for beta feedback collection.

## 4. Stable Commit
- **Branch**: `main`
- **Commit**: `6eb764c4989551b9b355e7886cfc120e01038db3` (`6eb764c`, Milestone 04 / PR #19)
- **Latest tagged prerelease**: `62db81aecc8fd9a313ddb486fbbb27cb90047532` (`v0.1.0-beta.3`)

## 5. Implemented Capabilities
- Resumable, cursor-based Official MCP Registry collector (`inventory collect|resume|status|export|validate`)
- SQLite inventory with WAL mode, transactional batch commits, and FTS5 full-text search (`classify`)
- Local user profiles, custom interests, two independent single-choice groups (5 exclusive discovery labels: `💎 Gem`, `⭐ Favourite`, `🔎 Investigate`, `🧐 Curiosity`, `⚠️ Caution`; 3 exclusive review tags: `✅ Reviewed`, `🔄 Recheck`, `🚫 No Interest`), non-destructive legacy conflict reporting (`label conflicts`), and research notes with edit history (`profile`, `label`, `note`)
- Personalized discovery (`discover gems|explore|surprise`), namespace diversity, and bracketed-prefix stripping
- Read-only, rate-limited community statistics with per-host cooldowns (`community fetch|history|add-reference|references`)
- Multi-format report exports (`report generate` — Markdown, HTML, CSV, JSON)
- Loopback-only (`127.0.0.1`) local web UI with URL scheme guard, report path-traversal guard, GET/POST `Host` and POST `Origin` checks, strict Windows exclusive port binding, read-only **Browse Categories**, and **Previously Discussed** view

## 6. Milestone 04 — Platforms & Data Types (Merged via PR #19)
- Module `platforms_datatypes.py`; additive tables `platform_types`, `server_platform_assignments`, `data_types`, `server_data_type_assignments` (all carry `source_id` default `official`, `rule_version`, `confidence`, `evidence`).
- Platforms: `runtime` (npm, pypi, oci-docker), `transport` (stdio, sse, streamable-http), `integration` (SaaS + operating systems). Runtime/transport come from `packages_json` / `remotes_json` (confidence 1.0); integration and data types use text rules over name/title/description (0.5–0.8). Unmatched servers stay unresolved.
- Re-run replaces rows only for scanned servers of the given `source_id` (all rule versions); unscanned servers and other sources are preserved.
- CLI: `platforms|datatypes init|run|list|for-server`. API (read-only): `/api/platforms[/id]`, `/api/datatypes[/id]`, `/api/servers/<id>/classification`, `/api/library` (Topic AND Function AND Platform AND Data Type; OR within a dimension via comma/repeated values; limit 1..100, offset >= 0).
- Universal Library tab: Platform and Data Type dropdowns, combined filtering, pagination reset on change.

## 6b. Planned Capabilities (Post-Beta)
- Multi-registry adapters (Glama first, then evaluate Smithery/PulseMCP — see `docs/multi-registry-readiness.md`)
- Expanded community feedback & evidence providers (when prioritized)
- Public feedback triage from beta issue forms

## 7. Known Issues & Limitations
- No bundled starter database yet; first-run users run a bounded `inventory collect` + `classify init`.
- Official MCP Registry only.
- Platform/data-type text rules are heuristic; only registry runtime/transport metadata is authoritative. Registry package types `mcpb`, `cargo`, `nuget` are not in the runtime vocabulary yet.
- Stars, forks, and download counts are popularity signals only — never proof of security.
- Not an MCP server installer or security scanner.

## 8. Development Environment
- **OS**: Windows 11 (CI covers Ubuntu & Windows, Python 3.11 & 3.12)
- **Local Python**: `3.13.14` inside `.venv`
- **Runtime deps**: None (stdlib only) | **Dev deps**: `pytest>=8.0` (`pytest==9.2.0`)

## 9. Verified Setup & Test Commands
```powershell
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\pytest.exe -q
.venv\Scripts\mcp-treasure-hunter.exe web --db data/inventory.db
```

## 10. Privacy & Governance Boundaries
- Personal databases (`data/*.db`), backups (`data/backups/`), reports (`data/reports/`), profiles, and notes stay **strictly local** and must never be pushed to GitHub.
- Do not rely on `.gitignore` alone — always verify both `.gitignore` rules and tracked Git files (`git ls-files` and relevant history) before pushing.
- Never modify an external Obsidian vault automatically.
- Never install or execute discovered MCP servers.

## 11. Branch & PR Workflow
- Work on dedicated feature/fix/docs branches off `main`.
- Require all 4 GitHub Actions checks (Ubuntu/Windows Python 3.11 & 3.12) and Graphify to pass before squash-merging.
- Do not force-push or rewrite history.

## 12. Next Recommended Action
- Review beta feedback submitted through GitHub issue forms before starting post-beta feature work.

## 13. Five-Item Shutdown Checklist
1. Confirm `git status` is clean and `main` matches `origin/main`.
2. Stop any running `mcp-treasure-hunter web` process (`Ctrl+C`).
3. Confirm both `.gitignore` and tracked files exclude any local databases, backups, or private reports.
4. Confirm zero open PRs or unintended unpushed commits.
5. Record the current stable commit SHA before closing the editor.

## 14. Resume Procedure
1. `git status` (confirm clean working tree and current branch).
2. `git fetch origin` (read-only check for remote updates; compare `HEAD` vs. `origin/main` before deciding whether to merge/pull).
3. `.venv\Scripts\pytest.exe -q` (confirm offline tests pass).
4. `.venv\Scripts\mcp-treasure-hunter.exe web --db data/inventory.db` and open the printed `http://127.0.0.1:<port>/` URL.

# MCP Treasure Hunter

Standalone, resumable inventory collector for the **Official Model Context Protocol Registry** (`https://registry.modelcontextprotocol.io/`).

> Milestone 1 status: Registry Inventory Collector implemented locally. Milestone 2 (Classification) and Milestone 3 (Research & Evaluation) are documented as design proposals only under `docs/`.

## Project Structure

```text
mcp-treasure-hunter/
├── data/                 # Local SQLite DB and exports (gitignored)
├── docs/                 # Future milestone design proposals
├── src/
│   └── mcp_treasure_hunter/
│       ├── __init__.py
│       ├── __main__.py
│       ├── cli.py        # CLI interface (`inventory collect|resume|status|export|validate`)
│       ├── client.py     # HTTP client with timeouts, retries, backoff, jitter, 429 handling
│       ├── collector.py  # Cursor pagination, loop detection, interruption & resume
│       ├── db.py         # SQLite schema, transactional batch commits, validation
│       ├── exporter.py   # CSV, JSON, and Markdown summary exports
│       └── models.py     # Pure v0.1 response parser and dataclasses
├── tests/                # Offline pytest suite (mocked HTTP)
├── pyproject.toml
└── README.md
```

## Requirements

- Python 3.11+ (zero runtime dependencies; standard library only)
- `pytest` for running automated tests

## Setup

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
```

## CLI Usage

Run via the installed console script (`mcp-treasure-hunter`) or `python -m mcp_treasure_hunter`.

### Collect inventory
```powershell
mcp-treasure-hunter inventory collect --limit 100
# Controlled smoke test (e.g., 3 pages of 10 servers):
mcp-treasure-hunter inventory collect --limit 10 --max-pages 3
```

### Resume an interrupted or failed run
```powershell
mcp-treasure-hunter inventory resume
# Resume a specific run and fetch 2 more pages:
mcp-treasure-hunter inventory resume --run-id run-xxxxxxxxxxxx --max-pages 2
```

### Check status
```powershell
mcp-treasure-hunter inventory status
```

### Export data
Exports stay inside `data/exports/` by default and never write to an Obsidian vault.
```powershell
mcp-treasure-hunter inventory export --format all --out-dir data/exports
mcp-treasure-hunter inventory export --format csv --output data/exports/inventory.csv
mcp-treasure-hunter inventory export --format json --output data/exports/inventory.json
mcp-treasure-hunter inventory export --format markdown --output data/exports/inventory-summary.md
```

### Validate database integrity
```powershell
mcp-treasure-hunter inventory validate
```

## API Details

Uses the official MCP Registry API:

- Endpoint: `GET /v0.1/servers`
- Query parameters: `limit`, `version=latest`, `cursor`
- Primary identity: `server.name` (reverse-DNS unique registry identifier)
- Official registry metadata: `_meta["io.modelcontextprotocol.registry/official"]`
- Pagination token: `metadata.nextCursor`

Missing optional fields are stored as `NULL` and never fabricated. The full raw JSON envelope is preserved in `servers.raw_json`.

## Running Tests

Tests run completely offline with mocked HTTP responses:

```powershell
.venv\Scripts\pytest
```

## Future Milestones (Design Only)

- [Milestone 2: Classification Architecture Proposal](docs/milestone-2-classification-proposal.md)
- [Milestone 3: Research and Evaluation Architecture Proposal](docs/milestone-3-evaluation-proposal.md)

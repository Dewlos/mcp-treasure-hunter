# First run: MCP Treasure Hunter

This is a pre-beta cold-start guide. The application does not yet ship with a starter inventory. Collection requires an internet connection and access to the Official MCP Registry. Do not copy another person's `data/inventory.db`, profiles, notes, or reports.

## Fresh install (PowerShell, from a clean checkout)

1. Install a supported Python version (check `pyproject.toml`) and open PowerShell in the checkout folder.
2. Create and activate an isolated environment:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

3. Bootstrap a small live inventory in a NEW disposable database. This is a bounded one-page collection, not the full registry:

```powershell
.\.venv\Scripts\mcp-treasure-hunter.exe inventory collect --db data/starter-test.db --limit 25 --max-pages 1
.\.venv\Scripts\mcp-treasure-hunter.exe classify init --db data/starter-test.db
.\.venv\Scripts\mcp-treasure-hunter.exe inventory status --db data/starter-test.db
.\.venv\Scripts\mcp-treasure-hunter.exe inventory validate --db data/starter-test.db
```

4. If collection succeeds and status reports nonzero servers, launch:

```powershell
.\.venv\Scripts\mcp-treasure-hunter.exe web --db data/starter-test.db
```

*(Note: `classify init` builds the local SQLite FTS5 search index used by Explore Everything and Find My Gems. If the default port `8765` is already in use, pass `--port 8766`.)*

Use the local URL printed by the command. The web server should bind only to loopback. If collection fails or returns zero servers, do not claim discovery is working: check connectivity, rate limits and registry availability; retry later. No data is collected from your browser history.

## Beta exit checks (not yet verified)

- [ ] Run all commands from a disposable clean checkout with no existing DB.
- [ ] Confirm the inventory is nonempty and first discovery succeeds.
- [ ] Verify create profile, add interest, search, favourite, note, report export.
- [ ] Verify notes and favourites persist after normal restart and forced stop in disposable data.
- [ ] Verify errors for unavailable registry, port conflict and unwritable DB directory are actionable.
- [ ] Confirm an upgrade preserves existing local profile data.
- [ ] Review the registry's terms before distributing a bundled snapshot; this guide does not include one.

This guide does not modify or replace the developer's existing `data/inventory.db`.

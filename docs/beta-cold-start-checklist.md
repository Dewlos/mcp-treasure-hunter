# MCP Treasure Hunter: Public Beta Cold-Start Gate

Status: NOT VERIFIED. Do not publish or tag a beta until each check is evidenced.

Use a disposable directory outside the developer repository. Never delete or overwrite a real user's database.

## Gate 1: privacy and licensing
- [ ] Review LICENSE, third-party assets and vendored content for redistribution compatibility.
- [ ] Inspect tracked files and relevant Git history for secrets, personal paths, profile exports, notes, and databases.
- [ ] Verify localhost-only binding, browser request handling, and report export path restrictions.
- [ ] Confirm public-facing attribution as Dewlo and repository ownership under Dewlos.

## Gate 2: clean install and inventory
- [ ] Install from a fresh checkout in a new Python environment without VS Code.
- [ ] Verify documented Python version and a single launch command.
- [ ] Start with no database. Confirm a clear empty-state explanation and a supported inventory bootstrap path.
- [ ] If shipping a starter inventory, verify its source, timestamp, redistribution rights, and absence of personal data.
- [ ] Check failure messages for unavailable registry, rate limits, port conflict, and unwritable DB directory.

## Gate 3: user acceptance
- [ ] Create a profile and add interests.
- [ ] Discover, search, and dismiss entries.
- [ ] Save favourites and notes; restart normally and verify persistence.
- [ ] Repeat persistence test after a forced stop using disposable test data.
- [ ] Export Markdown, HTML, CSV and JSON; inspect for private data leaks.
- [ ] Upgrade an existing populated test DB without losing annotations or history.

## Gate 4: release
- [ ] Record command outputs, OS, Python version, and test results with private paths redacted.
- [ ] Verify issue forms work and required labels exist before adding label metadata.
- [ ] Merge reviewed changes only after gates pass.
- [ ] Tag v0.1.0-beta.1 only after all gates pass and explicitly authorize public visibility.

Browser-history personalization is out of scope for this beta.

# First public beta: Dewlo's last look before launch

Nothing below is automatically complete just because a previous local test passed. Check the final release candidate and keep the repo private until the gates are signed off.

## Make sure it is safe
- [ ] Review tracked files and history one last time for secrets, private notes, personal paths, and database files.
- [ ] Verify MIT license and no incompatible bundled assets.
- [ ] Confirm local-only web binding, safe external links, report path protection, and request-origin checks.
- [ ] Confirm `data/inventory.db`, profiles, and exports are not included in the public repository.

## Make sure a newcomer can have fun
- [ ] Follow README from a fresh Windows install with Python 3.11+ and no existing DB.
- [ ] Collect a small nonempty inventory and run `classify init`.
- [ ] Launch browser interface without VS Code.
- [ ] Create profile, add interest, discover, favourite, take note, and export.
- [ ] Confirm notes/favourites survive normal restart and forced stop using disposable test data.
- [ ] Verify Linux clean install and CI matrix are green on final commit.
- [ ] Check failure messages for offline registry, rate limits, port conflict, and unwritable DB.

## Welcome people in
- [ ] Proofread README and release notes in Dewlo's voice.
- [ ] Verify GitHub Issue forms open and privacy reminders appear.
- [ ] Verify screenshots, if included, contain no personal data.
- [ ] Confirm project description, creator credit, and support expectations are honest.
- [ ] Merge reviewed documentation PR into main and rerun CI.

## Only then release
- [ ] Confirm final main commit and clean Git state.
- [ ] Create tag `v0.1.0-beta.1` at the verified commit.
- [ ] Create GitHub prerelease with `docs/releases/v0.1.0-beta.1.md` text.
- [ ] Explicitly approve changing repository visibility to public.
- [ ] Open the public README and issue forms as a stranger would.
- [ ] Invite feedback, then triage bugs before considering new features.

Post-beta ideas, including browser-history personalization and more registries, stay parked.

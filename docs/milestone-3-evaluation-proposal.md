# Milestone 3 Proposal: Research and Evaluation Architecture

> Status: **Design proposal only** — do not implement until Milestone 2 is reviewed and approved.

## Safety Baseline

**Never treat a registry listing as proof of security, trustworthiness, or endorsement.** Registry entries are self-declared metadata from third parties.

## Evaluation Dimensions

Each shortlisted server can be evaluated across structured, evidence-backed dimensions:

1. **Relevance** — Fit with Tyler's active projects and research domains.
2. **Documentation Quality** — Presence and clarity of README, setup instructions, tool schemas, and examples.
3. **Maintenance** — Publication/update recency, repository activity (when externally inspected), and deprecation status.
4. **Permissions** — Declared environment variables, tokens, filesystem/network scopes, and remote headers.
5. **Security Concerns** — Risk signals such as unverified domains, broad credentials, remote execution risks, or missing source links.
6. **Costs** — Free/open-source vs. paid API/SaaS requirements (marked `unknown` unless explicitly documented).
7. **Privacy** — Local-only vs. hosted remote endpoint, data retention/third-party transmission unknowns.
8. **Compatibility** — Transport type (`stdio`, `streamable-http`, `sse`), runtime (`npm`, `pypi`, `oci`, etc.), OS/client notes.
9. **Competitive Overlap** — Overlap with Dewlos, Trope Lover, Archvale, Split-Shift, or already-evaluated MCP servers.
10. **Integration Opportunities** — Concrete ways the server could enhance research, workflows, or products.
11. **Research Value** — Uniqueness of dataset, archival source, or domain capability.
12. **Entertainment Value** — Novelty, creative spark, or whimsical appeal.

## Proposed Storage Model

Keep evaluations separate from `servers` and `classifications`:

- `evaluations`:
  - `evaluation_id`, `registry_id` (FK -> `servers`)
  - `evaluator_type` (`automated` | `human`), `evaluator_id`
  - `dimension_scores_json` (12 dimensions with score/rating, `unknown` allowed, never fabricated)
  - `evidence_notes`, `security_flags_json`, `verdict` (`investigate` | `watch` | `skip` | `adopt`)
  - `evaluated_at`
- `evaluation_evidence`:
  - `evidence_id`, `evaluation_id`, `source_url`, `source_type`, `excerpt`, `captured_at`

## Research Output Workflow

- Exports generate standalone Markdown dossiers in `data/reports/` for human review first.
- Any import into Tyler's Obsidian vault remains an explicit, separate, user-approved step conforming to v6.0 governance.

# Milestone 2 Proposal: Classification Architecture

> Status: **Design proposal only** — do not implement until Milestone 1 is reviewed and approved.

## Guiding Principle

Do **not** send 98,000+ server descriptions directly to an LLM. Use a **staged, auditable classification pipeline**:

1. **Stage 1 — Deterministic Indexing & Keyword/Heuristic Tagging (cheap, repeatable, local)**
   - Build SQLite FTS5 full-text index over `name`, `title`, `description`, `repository_url`, `website_url`, package identifiers, and remote URLs.
   - Apply versioned rule sets (regex/token/domain rules) to produce candidate category matches with explicit evidence snippets and rule IDs.
   - Preserve unmatched/outlier entries so "unexpected discoveries" are never discarded.
2. **Stage 2 — Automated Relevance Classification (selective, batched)**
   - Run LLM or embedding-based classification only on:
     - candidates flagged by Stage 1,
     - random audit samples of unmatched servers (to surface novel/whimsical discoveries),
     - newly added or updated servers on subsequent registry syncs.
   - Record model identifier, prompt version, confidence score, rationale, and timestamp.
3. **Stage 3 — Human Review & Curation (authoritative)**
   - Tyler reviews shortlisted candidates and confirms, rejects, or adds categories.
   - Human classifications always override automated ones without overwriting automated audit history.

## Proposed Taxonomy (Multi-Label)

Each server may belong to **zero, one, or many** categories:

- AI learning and education
- Canadian economics
- Canadian government and public data
- History and archives
- Anthropology and sociology
- Psychology
- Linguistics
- Science
- Obsidian and Dewlos
- Trope Lover
- Archvale
- Split-Shift
- PWA development
- Game development
- Pokémon
- Personal productivity
- Creative tools
- Whimsical discoveries
- Social and relationship services
- Unexpected discoveries

## Proposed SQLite Schema Extensions

Keep classification data separate from raw `servers` records:

- `categories`: `category_id` (slug), `display_name`, `description`, `is_active`
- `classification_rules`: `rule_id`, `category_id`, `rule_version`, `pattern_type`, `pattern_value`, `weight`, `enabled`
- `automated_classifications`:
  - `id`, `registry_id` (FK -> `servers`), `category_id` (FK -> `categories`)
  - `source_stage` (`deterministic` | `model`)
  - `source_name` (rule version or model name/version)
  - `confidence` (REAL, nullable for deterministic hits)
  - `evidence` (matched fields/snippet)
  - `classified_at`
- `human_classifications`:
  - `id`, `registry_id` (FK -> `servers`), `category_id` (FK -> `categories`)
  - `decision` (`confirmed` | `rejected` | `flagged`)
  - `reviewer`, `notes`, `reviewed_at`

## Obsidian Governance Alignment

When future milestones generate Obsidian-ready research notes (only after explicit approval), note templates must satisfy Tyler's v6.0 governance rules:
- No `title` YAML key.
- No underscores in YAML keys or values.
- Mandatory nonblank `id`.
- Identifier keys without spaces; ASCII hyphens only.
- Double-quote YAML values containing colons or Obsidian wikilinks.
- Never write directly into a vault without explicit approval.

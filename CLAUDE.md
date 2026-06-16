# CLAUDE.md — meetings-cli

Context for Claude Code sessions working in this repo.

## What this repo is

Python CLI (uv + click + rich) that lists/opens/transcribes Google Meet recordings across three sources (Meet API, Calendar, Drive). Owner: Ricardo Fuentes (ricardo.fuentes@producepay.com), ProducePay Ops team.

Current main-branch commands: `auth`, `list`, `get`, `open`, `transcript`, `transcribe`, `extract`, `report`. All POST-HOC — they read finished `conferenceRecords` from Google.

## What is being built on this branch (`live/foundation`)

Adding `meetings-cli live` subcommand — real-time meeting intelligence layer that:
1. Pre-loads briefing card from Concept-KG (attendee RACI, recent meetings, related processes/policies)
2. Captures Meet audio via BlackHole-2ch → `whisper-stream` subprocess → rolling transcript buffer
3. Every 180s summarizes buffer via Ollama `gpt-oss:120b-cloud` → Presidio redaction → ConceptKG extractor
4. Runs insight detectors against KG via `kg-discover` — surfaces ops-automation candidates, policy conflicts, process churn
5. Post-meeting writes digest to `summaries/<date>-<meet-code>-live.md`

**Source of truth for design**: `blackboards/live-insights/verdict.md`. Read this FIRST. It locks: architecture, profile schema, 5 resolved tensions, 12-item consensus, 15-issue sprint plan.

**Full multi-agent discussion** (6 specialists + moderator, 1003 lines): `blackboards/live-insights/discussion-round-1.md`. Read when context-summary feels insufficient — every claim cites file:line.

## Hard constraints (non-negotiable)

1. **K1 raw-ban**: raw transcripts MUST NOT reach the LLM extractor. Only post-summarization text crosses the boundary. K1 hand-audit proved raw precision = 0.652 (FAIL). Summary path passed at 0.909.
2. **0.85 precision floor**: no insight type promotes from LOW (silent log) to MED (terminal banner) until hand-audit over ≥5 historical transcripts shows ≥0.85 precision. `audit_state` field in profile.yaml tracks per-insight state.
3. **Local-only LLM in v1**: `allowed_llm_providers: [ollama]` default. Cloud STT default-deny. Cloud LLM gated by `cloud_llm_allowed: false`.
4. **Tamper-evident audit log** at `~/.local/share/meetings-cli/audit/<session>.jsonl` — Merkle-chained, mandatory, cannot be disabled via profile.
5. **Two-stage Presidio**: Stage A on every rolling window before LLM call, Stage B on summary text before KG write. Singleton `Redactor` warmed at session start. `ORGANIZATION` MUST be in `DEFAULT_ENTITIES` (currently absent — ConceptKG `redact.py:138`).
6. **5 insights/meeting cap**, terminal-only surface default, 10-min cooldown per entity. False-positive fatigue kills trust.
7. **KG holds redacted summary text + `(session_id, line_lo, line_hi)` pointer only** — never raw quotes.

## Architecture overview

```
meetings_cli/
  cli.py                    # existing CLI group — adds `profile`, `live` subgroups
  profile.py                # NEW — pydantic schema + loader (Issue #1)
  live/                     # NEW — entire live pipeline (Issues #2-#14)
    capture/
      base.py               # abstract Capture protocol
      blackhole.py          # v1 adapter (whisper-stream subprocess)
      # future: meet_media.py (Path B, Meet Media API — deferred, see verdict)
    buffer.py               # rolling JSONL, post-Stage-A text only
    summarize.py            # N-second LLM cycle → structured JSON
    insights.py             # 5 detectors: BRIEFING, MANUAL, CHURN, DUP-stub, CONFLICT-stub, DECISION-stub
    briefing.py             # pre-meeting RACI fanout — direct sqlite against concept.db (Option A)
    scorer.py               # profile boost_weights applied to DiscoveryResult.hits
    notifier.py             # Notifier protocol — TerminalTail default, osascript adapter (off by default)
    consent.py              # per-session typed confirm + Meet recording probe
    audit.py                # append-only tamper-evident Merkle JSONL
    digest.py               # post-meeting markdown + JSON sidecar writer
```

Profile location: `~/.config/meetings-cli/profile.yaml` (symlink) → `~/.config/meetings-cli/profiles/<name>.yaml`. Resolution: `MEETINGS_CLI_PROFILE` env var wins → symlink → bundled `defaults.yaml`.

## External deps already in place

- ConceptKG at `~/Workspaces/Personal/Active/RAG/ConceptKG/` — extractor, Presidio redactor, multi-provider LLM, store. Live mode imports as `conceptkg`.
- kg-core at `~/Workspaces/Personal/Active/RAG/kg-core/` — Discovery primitive, `kg-discover` CLI, scope policies. Live mode imports as `kg_core` and exec's `kg-discover query` where appropriate.
- Concept-KG sqlite DB at `~/.local/share/concept-kg/concept.db` — 713+ governance entities, edges. Live briefing queries this directly via sqlite3.
- whisper.cpp installed at `/opt/homebrew/Cellar/whisper-cpp/1.8.4/` — provides BOTH `whisper-cli` (post-hoc, used by current `transcribe.py`) AND `whisper-stream` (live, used by new Capture adapter). Model `ggml-small.bin` already at `~/.cache/meetings-cli/models/`.
- Ollama Cloud subscription on Ricardo's account — `gpt-oss:120b-cloud` is default extractor.
- **BlackHole-2ch NOT yet installed.** One-time user setup per Issue #15.

## Reality checks from blackboard discussion (load-bearing)

These were verified by specialists with grep + sqlite. DO NOT assume the orchestrator brief is accurate where it conflicts with these:

1. **ConceptKG has no `provenance` field.** Use `metadata.source_kind='live_meeting'` + `metadata.source_artifact_id='live-<session-id>'` on `ExtractedConcept` (pipeline.py:213). Adding a real `provenance` column is deferred.
2. **KG table is `entities` not `concepts`.** Semantic kind is in `metadata.concept_kind` JSON, not a column.
3. **`bridges` table has only 15 rows, all `ALIASES`.** No governance bridges populated yet. PR-BW backfill runs as parallel ConceptKG track — not blocking. Insight detectors that need bridges check `SELECT COUNT(*) FROM bridges` precondition and gate themselves OFF if <100.
4. **`entity_tags` table is empty.** `store_concepts` deliberately skips it. Tag matching collapses to title+summary LIKE in `_query_concepts` (kg-core discovery.py:158).
5. **Karla is FinOps, not Risk.** `concept:karla-martinez MEMBER_OF concept:finops`. Orchestrator brief's example was wrong.
6. **Anvyl is NOT in the KG.** Zero rows. Insights referencing "Anvyl→sheet sync" need a `concept:system:*` namespace ingestion first — out of scope for v1.

## How to start the next implementation step (Issue #1)

Read `blackboards/live-insights/verdict.md` first. Then:

1. **Issue #1 — Profile loader.** Scope:
   - New `src/meetings_cli/profile.py` with pydantic schema matching verdict.md §"Profile schema (locked)"
   - New `profile` subgroup in `src/meetings_cli/cli.py` with subcommands: `init`, `show`, `edit`, `list`, `switch`
   - Add `pydantic` to pyproject.toml via `uv add pydantic`
   - Filesystem convention: `~/.config/meetings-cli/profile.yaml` (symlink) → `profiles/<name>.yaml`
   - Resolution order: `MEETINGS_CLI_PROFILE` env var → symlink → `defaults.yaml`
   - Tests: invalid YAML produces rich-formatted error w/ line pointer; env-var override; atomic symlink swap

2. Verify K1 raw-ban understanding before writing any code that touches transcripts.

3. **Do NOT start Issues #2-#15 until #1 is reviewed.** 7 of 15 issues import the profile module — getting the schema right first prevents downstream rework.

## Reference paths

- This branch: `live/foundation` (Issues #1-3 staged here; later issues may branch separately)
- Discussion artifact: `blackboards/live-insights/{context-summary,discussion-round-1,verdict}.md`
- ConceptKG project memory: `~/.claude/projects/-Users-ricardofuentes/memory/project_kg_mvp.md` (read for K-experiment context)
- KG query routing: `~/.claude/projects/-Users-ricardofuentes/memory/kg_query_howto.md`
- ProducePay governance docs: `~/Workspaces/Personal/Active/RAG/producepay-docs/`

## Style notes for this repo

- Python 3.13, uv-managed (`uv sync`, `uv add <pkg>`, `uv run meetings-cli ...`)
- click for CLI, rich for output (existing pattern at `cli.py:23-24`)
- Type hints required (pydantic forces this anyway)
- `from __future__ import annotations` at top of every module (matches existing files)
- Errors to stderr via `err.print(...)` rich console, data to stdout via `click.echo(json.dumps(...))` — pipe-safe (see `cli.py:24`)
- No comments unless the why is non-obvious. Don't restate what the code does.
- No docstrings on simple functions. Multi-line docstrings only for module-level intent or non-trivial classes.

## Slash commands and skills relevant here

- `/blackboard-discuss` — already used for the live-insights design (`blackboards/live-insights/`). Re-invoke if a new design tension surfaces.
- `/tdd` — test-driven development loop. Use for Issue #1 onwards.
- `/diagnose` — disciplined bug-hunting if something doesn't work.
- `/caveman` — current default; user prefers terse responses.

## What this branch does NOT include

See `verdict.md` §"Scope cuts" for the full list. Highlights:
- No Meet Media API capture (Path B) — Developer Preview enrollment is a non-starter for external-customer meetings
- No cloud STT (Deepgram/AssemblyAI) — code wired but off by default
- No speaker diarization — replaced by ambiguity-triggered keystroke prompt
- No menubar / Slack notifications — terminal only
- Insight types CONFLICT, DUP, DECISION ship as stubs (gated off) until KG bridges backfilled + 0.85 audited

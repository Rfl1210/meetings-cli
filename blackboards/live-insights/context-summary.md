# Context Summary — `meetings-cli live` real-time intelligence layer

**Date**: 2026-06-15
**Author**: orchestrator (pre-discussion investigation pass)

## WARNING TO ALL AGENTS

This context-summary is a STARTING POINT, not complete context.
You MUST independently explore using grep/glob to find:
- Code that CALLS the functions mentioned here
- Code that INVOKES the skills/commands mentioned here
- Entry points and full execution paths
- Files in `src/` that relate to this topic but weren't listed
- The actual schema of `~/.local/share/concept-kg/concept.db`

DO NOT limit your investigation to these files. Cite file:line for every claim.

---

## Problem

Add `meetings-cli live` subcommand that:
1. **Pre-meeting**: briefing card from Concept-KG governance graph (RACI roles for attendees, last N meetings, related processes/policies)
2. **During meeting**: capture local audio → faster-whisper stream → rolling buffer → periodic summary (NOT raw, K1 ban) → ConceptKG extractor with `provenance=live`
3. **Real-time insights**: per new concept/edge, query kg-discover for automation candidates, policy conflicts, duplicate work, contradictions
4. **Post-meeting**: action-item list filtered by "automatable by ops team"

**Hard constraint**: Insights ops-automation-flavored. Not generic meeting-summary slop. Examples:
- "Manual step at 14:23 (Karla pulling invoices from Anvyl into sheet) — RACI shows Risk owns, candidate for Anvyl→sheet sync"
- "Decision conflicts with policy POL-2024-funding-hold-threshold"
- "3rd meeting this month touching funding-review SOP — process churn signal"

**User profile constraint (added in follow-up)**: Ricardo's role/team must NOT be hardcoded. Project may be shared with other ops team members. Need user-profile config (name, team, role focus, automation themes). All "insight relevance" heuristics must read from the profile.

---

## Files investigated by orchestrator

### meetings-cli (target repo)

- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/pyproject.toml` — Python 3.13, deps: google-api-python-client, click, rich, python-dateutil. **No audio/STT deps yet.**
- `src/meetings_cli/cli.py` — Click group with commands: `auth`, `logout`, `list`, `get`, `open`, `transcript`, `transcribe`, `extract`, `report`. Entry point at `pyproject.toml:20` (`meetings-cli = meetings_cli.cli:cli`).
- `src/meetings_cli/transcribe.py` — Post-hoc pipeline: Drive download → ffmpeg 16kHz mono WAV → `whisper-cli` subprocess (whisper.cpp via brew, model `ggml-small.bin`). NOT streaming. `run_whisper()` at line 56 is blocking subprocess on a finished file.
- `src/meetings_cli/config.py` — Paths under `~/.cache/meetings-cli/` (recordings/audio/transcripts/frames/analysis/models). `WHISPER_MODEL = MODELS_DIR / "ggml-small.bin"`. `WHISPER_BIN = "whisper-cli"`. Config dir `~/.config/meetings-cli/`. **No live/streaming dir, no profile file.**
- `src/meetings_cli/sources/` — Has `meet.py`, `calendar.py`, `drive.py` modules (used by `_collect` in cli.py:46).
- `src/meetings_cli/analyze.py`, `merge.py`, `models.py`, `auth.py` — not yet read by orchestrator. AGENTS MUST READ.

### ConceptKG (~/Workspaces/Personal/Active/RAG/ConceptKG)

- `src/conceptkg/redact.py` — Presidio wrapper. `Redactor` class at line 135, `RedactionResult` at 45, `RedactionMapStore` at 55 (reverse-map for re-hydration). Already PR-3 hardened (K3 = 0/4 leaks).
- `src/conceptkg/extract/pipeline.py:196` — `store_concepts(concepts, store, ...)` — entry for writing extracted concepts. AGENTS MUST READ args + how `provenance` flows in.
- `src/conceptkg/extract/prompts.py` — extraction prompts. K6 hardened with INJECTION_DEFANSE block. AGENTS MUST READ for live-mode prompt design.
- `src/conceptkg/extract/llm.py` — multi-provider client (Ollama → Gemini → Anthropic, default `gpt-oss:120b-cloud`). `max_tokens` bumped 4096→16384 in PR-MP.
- `src/conceptkg/store.py:33` — `ConceptKGStore` class. AGENTS MUST READ for transactional/streaming write semantics.
- `src/conceptkg/ingest.py:134` — `ingest_meetings()` already exists. Live mode should reuse or parallel this.
- `src/conceptkg/cli.py:148` — current capture pipeline calls `extract_session, store_concepts`.

### kg-core (~/Workspaces/Personal/Active/RAG/kg-core)

- `src/kg_core/discovery.py:231` — `discover(query, scope, intent, ...)` — primary entry. L1 LRU cache. RRF fusion. `_query_concepts` at 145, `_query_tree_nodes` at 179.
- `src/kg_core/cli.py:33` — `kg-discover query "..." [--banner|--json] [--scope] [--intent] [--scope-policy] [--no-kg]`. AGENTS MUST READ for live-mode query construction.
- `src/kg_core/banner.py` — banner format. UX agent must read.
- `src/kg_core/policy.py` — scope policies. Live mode may need a new `live-insight` policy.

### Concept-KG database

- Path: `~/.local/share/concept-kg/concept.db`
- Contents (from memory): 713 governance entities + 1915 edges + 431 bridges
  - 211 RACI activities, 173 processes, 47 policies, 282 lookups
  - Bridges from meeting concepts → governance entities (PR-BW `extract.bridge`)
- Schema: AGENTS MUST inspect via `sqlite3 ~/.local/share/concept-kg/concept.db ".schema"` before designing live writes.

---

## Key findings from orchestrator pass

1. **No audio capture code exists.** `transcribe.py:21` `download_recording()` only handles Drive downloads. `extract_audio()` runs ffmpeg on a file, not a stream. Live mode = new pipeline.
2. **Whisper invocation is subprocess-on-file.** `run_whisper(audio, out_dir, ...)` writes `.txt` to disk. Streaming whisper (faster-whisper Python lib, or whisper.cpp with `--step --length` flags) is NOT used yet. Need new dependency.
3. **No user profile config exists.** `pyproject.toml` hardcodes Ricardo's email as the author, but there's no runtime profile. Live mode insight relevance scoring must externalize this.
4. **`provenance` field in `store_concepts`**: not yet verified by orchestrator. Memory mentions `provenance=live` tag — AGENTS MUST read `extract/pipeline.py:196` to confirm signature.
5. **kg-discover has `--scope` and `--scope-policy`.** Live mode briefing card likely needs a new scope policy that fans out: governance attendees → RACI → processes → recent meeting bridges.
6. **macOS audio plumbing**: BlackHole/Loopback drivers needed. Chrome (Meet) → BlackHole → coreaudio device → whisper. Permissions: System Settings > Privacy > Microphone. Agents MUST verify which app actually outputs Meet audio (Chrome tab vs PWA vs Meet desktop).

---

## Open questions for specialists

| # | Question | Owner |
|---|----------|-------|
| Q1 | Local faster-whisper latency on M-series mac for 5–10s rolling chunks? Acceptable WER? | Realtime engineer |
| Q2 | Streaming KG writes — is `ConceptKGStore` transactional enough to handle mid-meeting writes + crash recovery? | KG retrieval engineer |
| Q3 | What `kg-discover` query shape best surfaces "automation candidate"? Tag set? Scope policy? | KG retrieval engineer |
| Q4 | What signal patterns in transcript actually correlate with "ops can automate this"? | Ops domain expert |
| Q5 | Does Presidio handle streaming chunks safely (cross-chunk entity boundaries)? | Privacy engineer |
| Q6 | What's the right notification surface — terminal? menubar? desktop notif? Slack DM? | UX engineer |
| Q7 | Per-meeting cost ceiling? Local-only feasible vs cloud STT necessary? | Cost/infra engineer |
| Q8 | Profile schema — yaml? json? where does it live? How do team members switch profiles? | UX engineer + Ops expert |
| Q9 | False-positive trigger threshold for "insight worth surfacing" — false-positive fatigue kills the tool | All |

---

## Pre-loaded files for agents (MANDATORY READS, then go beyond)

All agents MUST read these before proposing:
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/src/meetings_cli/cli.py`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/src/meetings_cli/transcribe.py`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/src/meetings_cli/config.py`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/pyproject.toml`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/README.md`
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/src/conceptkg/redact.py`
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/src/conceptkg/extract/pipeline.py`
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/kg-core/src/kg_core/discovery.py`
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/kg-core/src/kg_core/cli.py`

Then independently grep/explore. NO assumptions. Cite file:line.

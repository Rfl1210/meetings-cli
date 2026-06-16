# Verdict — `meetings-cli live` real-time intelligence layer

**Problem ID**: PROB-20260615-live-insights
**Approved**: 2026-06-15 by Ricardo Fuentes
**Discussion**: `discussion-round-1.md` (1003 lines, 6 specialists + moderator)
**Status**: APPROVED — ready to start Issue #1

---

## Locked architecture

New module `meetings_cli/live/` owns the full pipeline. ConceptKG gets small extensions (`ORGANIZATION` redactor entity, `source_kind='live_meeting'` metadata, `live_mode` LLM cap). kg-core gets scope policies + cache injection + `invalidate_by_tag`. One profile file at `~/.config/meetings-cli/profile.yaml` drives all per-user behavior.

**`Capture` protocol** isolates the audio-source decision. `live/capture/base.py` defines the abstract protocol; `live/capture/blackhole.py` is the v1 implementation (whisper-stream subprocess reading from BlackHole device). Any future capture path (Meet Media API, Zoom SDK, etc.) ships as a sibling adapter and the rest of `live/` (buffer, summarize, insights, notifier) needs zero changes.

**Audio capture path: BlackHole (Path A).** Google Meet Media API (Path B) was evaluated and rejected for v1 because Developer Preview Program enrollment is required for the GCP project, OAuth principal, AND every meeting participant — blocks meetings with external growers/customers/vendors. Path A works for any meeting source (Meet, Zoom, Teams, in-person on speaker) with no per-participant ceremony. Path B remains a clean future swap via the `Capture` protocol (see Issue #4 update below).

**Data flow (locked):**
```
Meet audio → BlackHole-2ch → whisper-stream → Presidio Stage A
  → transcript.jsonl (redacted only, never raw on disk past 60s)
  → 180s rolling summarizer → Ollama gpt-oss:120b-cloud → Presidio Stage B
  → 5 detectors (BRIEFING, MANUAL, CHURN, DUP-stub, CONFLICT-stub)
  → profile.boost_weights scorer → severity tier → terminal notifier
  → store_concepts(source_kind='live_meeting') + post-meeting digest
  → Merkle-chained audit log throughout
```

---

## Open tensions — RESOLVED

| # | Tension | Decision |
|---|---------|----------|
| 1 | Briefing edge-expansion location | **A** — direct sqlite inside `meetings_cli/live/briefing.py`. Migrate to kg-core later only when usage patterns are clear. |
| 2 | Speaker tagging keystroke | **Ship with `auto` default.** Prompt fires only when an insight would emit AND speaker is ambiguous. Enter = most-recent-speaker fast path. Profile flag `speaker_prompt: auto \| always \| never` (default auto). |
| 3 | Digest file location | **Repo-local** `<repo>/summaries/<date>-<meet-code>-live.md` + hard `.gitignore` + pre-commit hook guard. `meetings-cli live` refuses to write if guard absent. |
| 4 | BlackHole prerequisite | **Manual + README + `meetings-cli live doctor`** diagnoses missing pieces and prints exact `brew` / Audio MIDI Setup commands. No AppleScript automation. |
| 5 | Precision floor before MED promotion | **0.85 locked.** Per-insight `audit_state: untested \| in_audit \| passed \| failed` in profile. System cannot promote insight to MED until `passed`. Same rigor as K-experiments. |

---

## Consensus already locked (from moderator section)

1. STT = `whisper-stream` subprocess (existing binary at `/opt/homebrew/Cellar/whisper-cpp/1.8.4/bin/whisper-stream`, reuses `ggml-small.bin`)
2. K1 raw-ban honored via two-stage Presidio (window + summary), singleton Redactor warmed at session start, `ORGANIZATION` added to `DEFAULT_ENTITIES`
3. `metadata.source_kind='live_meeting'` discriminator (no new `provenance` field)
4. Single `~/.config/meetings-cli/profile.yaml` with privacy/roles/cost/ux blocks; named profiles + symlink + `MEETINGS_CLI_PROFILE` env override
5. Local-only LLM in v1 (`allowed_llm_providers: [ollama]`, default `gpt-oss:120b-cloud`); cloud STT default-deny; cloud LLM gated by `cloud_llm_allowed: false`
6. 5 frozen kind-tags: `MANUAL` `CONFLICT` `CHURN` `DUP` `DECISION`
7. Hard cap: 5 insights/meeting, terminal-only surface, 10-min entity cooldown
8. Briefing card folds consent confirmation in one Panel
9. Audit log mandatory + tamper-evident (Merkle chain) at `~/.local/share/meetings-cli/audit/<session>.jsonl` — cannot be disabled
10. Insight cadence 180s default, auto-throttle to 300s if projected $ > $0.10/meeting
11. Post-meeting digest at `summaries/<date>-<meet-code>-live.md` + JSON sidecar
12. KG holds redacted summary text + `(session_id, line_lo, line_hi)` pointer only; no raw quotes

---

## Scope cuts (NOT in v1)

- **Meet Media API capture adapter (Path B)** — Developer Preview, requires all-participant enrollment (blocks external meetings), no Python SDK yet (C++ reference client only), still needs Whisper downstream. v2 candidate once internal-only meeting volume justifies the IT enrollment ceremony. Architecture pre-wired via `Capture` protocol so the swap is one file (`live/capture/meet_media.py`) without touching the rest of the pipeline.
- Cloud STT (Deepgram/AssemblyAI) — wired as code, off by default, no v1 testing
- Speaker diarization (pyannote etc.) — keystroke prompt is the v1 substitute
- macOS menubar/Slack DM notifications — terminal only
- Insight types `CONFLICT`, `DUP`, `DECISION` ship as stubs only — gated `enable_*: false` until KG bridges backfill + 0.85 audit
- PR-BW bridge backfill runs as **parallel ConceptKG track**, not blocking meetings-cli v1
- AppleScript automation of Audio MIDI Setup
- kg-core `discover_with_expansion()` API — postponed to v2 once briefing.py usage patterns are observable
- Diarization-based RACI auto-attribution — replaced by ambiguity-triggered keystroke
- Cross-org-restricted multi-tenant support — single user per machine

---

## Active profile (Ricardo)

```yaml
# ~/.config/meetings-cli/profile.yaml — ships as profiles/ricardo.yaml + symlink
user:
  name: ricardo
  display_name: Ricardo Fuentes
  email: ricardo.fuentes@producepay.com
  team: ops-automation

roles:
  primary: concept:role:finance-ops
  also: [concept:role:ops, concept:role:operations]

automation_focus:
  themes: [funding-review, raci-manual-handoff, anvyl-sync, netsuite-entry]
  tool_keywords: [sheet, manual, copy, paste, email, screenshot, anvyl, netsuite, smartsheets, retool]
  process_keywords: [funding, advance, quick-pay, pre-season, kyc]

insight_filters:
  enable_briefing: true            # MED — no FP risk by construction
  enable_manual_handoff: true      # MED once audit_state=passed (5-meeting hand-audit required)
  enable_process_churn: true       # LOW post-meeting only
  enable_raci_conflict: false      # gated on bridges_populated + audit
  enable_policy_conflict: false    # gated on bridges_populated + audit

audit_state:                       # per-insight precision audit tracking (0.85 floor)
  briefing: passed
  manual_handoff: untested
  process_churn: untested
  raci_conflict: untested
  policy_conflict: untested

ux:
  notification_surface: terminal
  speaker_prompt: auto             # auto | always | never
  briefing_density: full
  rate_limit_per_meeting: 5
  cooldown_seconds_per_entity: 600

privacy:
  pii_redaction: high              # adds ORGANIZATION + GPE + DATE_TIME
  cloud_stt_allowed: false
  cloud_llm_allowed: false
  allowed_llm_providers: [ollama]
  audit_log: true
  consent_required: strict
  organization_allowlist: [Anvyl, NetSuite, Salesforce, Smartsheets, Modern Treasury, Retool, TMS, CMS, LMS, Nanonets, bedrock]
  organization_denylist: []

cost:
  cost_profile: cheap
  insight_cadence_seconds: 180     # auto-throttles to 300s if projected $/meeting > 0.10
  max_tokens_per_cycle: 2048
  cycle_wall_timeout_seconds: 15
  cpu_threads_whisper: 6
  ram_soft_cap_gb: 4
  ram_hard_cap_gb: 6
  disk_audio_cap_mb: 500

audio:
  capture_device_id: null          # set via `meetings-cli live doctor` then `profile edit`
  capture_device_name: null
```

To share with another ops teammate: copy `profiles/ricardo.yaml` → `profiles/<name>.yaml`, edit user/roles/automation_focus blocks, `meetings-cli profile switch <name>`.

---

## Sprint plan (15 issues, dependency-ordered)

See `discussion-round-1.md` lines 851–969 for full issue bodies. Order:

**Unblocked (parallel start):**
- #1 — Profile loader + pydantic schema + `profile init/show/edit/list/switch`
- #3 — ConceptKG redactor extensions (`ORGANIZATION`, Stage A/B singleton, overlap API) — separate ConceptKG PR
- #8 — kg-core extensions (live-* scope policies, cache injection, `invalidate_by_tag`) — separate kg-core PR

**Sequenced:**
- #2 — Consent layer (depends on #1)
- #4 — Audio capture: abstract `Capture` protocol + `live/capture/blackhole.py` adapter (whisper-stream subprocess). Protocol shape: `start() -> Iterator[TranscriptChunk]`, `stop()`, `list_devices()`. Future `meet_media.py` adapter (Path B) implements same protocol — zero downstream changes. Depends on #1.
- #5 — Rolling buffer + Stage A redaction + crash recovery (depends on #3, #4)
- #6 — Audit log (depends on #1)
- #7 — Briefing card + RACI fanout via direct sqlite (depends on #1, #8)
- #9 — Summarizer LLM cycle + Stage B (depends on #5, #3)
- #10 — Insight detectors v1 (BRIEFING, MANUAL, CHURN) + profile scorer (depends on #7, #9, #8)
- #11 — Notifier (depends on #1)
- #12 — Resource ceilings + cascading degradation (depends on #4, #9)
- #13 — Post-meeting digest + JSON sidecar (depends on #10)
- #14 — `meetings-cli live` top-level command wiring + speaker keystroke prompt (integration capstone)
- #15 — README + setup docs (BlackHole prereq, profile init, consent flow)

**Audit gates (post-implementation, before MED promotion):**
- 5-meeting hand-audit of `manual_handoff` insight → flip `audit_state.manual_handoff: passed`
- Subsequent insight types only after their own 5-meeting audits

---

## Next action

Start Issue #1 — Profile loader. Files touched: new `meetings_cli/profile.py` (pydantic), `meetings_cli/cli.py` (add `profile` subgroup with `init/show/edit/list/switch`), new `~/.config/meetings-cli/profiles/` dir convention. Acceptance: invalid YAML produces rich-formatted line-pointer error; `MEETINGS_CLI_PROFILE=alice meetings-cli profile show` works; symlink swap is atomic.

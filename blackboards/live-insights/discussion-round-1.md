# Discussion: `meetings-cli live` real-time intelligence layer

**Problem ID**: PROB-20260615-live-insights
**Date**: 2026-06-15
**Status**: in_progress
**Round**: 1
**Participants**:
- realtime-engineer (audio pipeline + Whisper latency)
- kg-retrieval-engineer (kg-discover query design for live mode)
- ops-domain-expert (insights that matter to ops automation work)
- privacy-engineer (Presidio on streaming chunks + audio capture privacy)
- ux-engineer (briefing card + live notification format + profile schema)
- cost-infra-engineer (cloud vs local STT, token budgets)
- moderator (synthesis, rejects speculation)

---

## Problem Statement

See `context-summary.md`. Add `meetings-cli live` subcommand with pre-meeting briefing, in-meeting rolling summarization respecting K1 raw-ban, real-time ops-automation insights via kg-discover, post-meeting action items. User profile must be config-driven (not hardcoded to Ricardo) so the project is shareable across ops team.

---

## Mandatory Reading for All Participants

See `context-summary.md` "Pre-loaded files for agents" section. Each agent MUST also independently grep beyond those files.

---

## Discussion

*Moderated discussion begins below. All proposals must cite evidence.*

---

### Privacy Engineer — Opening Statement

**Files I read:**
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/blackboards/live-insights/context-summary.md`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/blackboards/live-insights/discussion-round-1.md`
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/src/conceptkg/redact.py` (Redactor at L135, RedactionResult at L45, RedactionMapStore at L55, DEFAULT_ENTITIES at L138-148, allowlist at L23-24)
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/src/conceptkg/ingest.py` (`_maybe_redact` at L53)
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/src/meetings_cli/config.py` (paths only; no live/profile/audit paths exist)
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/tests/test_redact.py` (L67-128)
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/tests/test_k3_audit.py` (L19-50)

**Additional exploration:**
- Ran: `grep -rn "Presidio\|presidio\|analyze\|RecognizerResult" .../redact.py` — confirmed DEFAULT_ENTITIES (redact.py:138) = EMAIL_ADDRESS, PERSON, PHONE_NUMBER, CREDIT_CARD, US_SSN, IBAN_CODE, IP_ADDRESS, URL, LOCATION. No `ORGANIZATION`, no `DATE_TIME`, no `MEDICAL_LICENSE`, no `NRP`. Customer/vendor company names will pass through unless they happen to trip `PERSON`. Single `AnalyzerEngine()` is constructed per `Redactor` (redact.py:157) — cold start is heavy; for live mode we need a singleton with warm spaCy model loaded at session start.
- Ran: `grep -rn "consent\|recording\|notify" /.../meetings-cli/src/` — every `recording` hit refers to Google Drive Meet recordings (already-recorded files), not live capture. There is **ZERO consent code, zero participant-notification UX, zero "are you sure" prompt** in the current codebase. `meetings-cli live` as currently scoped would be a silent shadow recorder by default.
- Ran: `find .../RAG -name "k3*"` — confirmed `tests/test_k3_audit.py` runs over `~/.cache/meetings-cli/transcripts/*.txt` (test_k3_audit.py:15) — i.e., FULL post-hoc transcripts, not 5s streaming chunks. K3 zero-leak guarantee is empirically tested only against bulk text. **K3 does NOT cover streaming chunk boundaries.** This is an unproven regime.
- Read `test_redact.py:67-128` — redactor handles bulk text. No test for cross-chunk PII (e.g., "Anel" in chunk N, " Aguilar" in chunk N+1 — Presidio sees two unrelated tokens and may miss the PERSON entity entirely).

**Legal/risk reality check:**
This is the single highest-risk feature in the meetings-cli backlog and it is being scoped with no privacy floor. **California (where ProducePay is based) is a two-party consent state (Cal. Penal Code § 632)**; recording a confidential communication without all parties' consent is a misdemeanor and a civil tort. Meet's native recording UI satisfies consent because Google displays a banner to all participants — `meetings-cli live` capturing system audio via BlackHole bypasses that banner entirely. If Ricardo runs this against a meeting with a customer / supplier / external counsel and someone later subpoenas the artifacts, ProducePay carries the liability, not Ricardo personally. Separately: even with Presidio redaction, the live-summary → LLM step (which K1 already audited for raw-text but NOT for re-identifiability) leaks contextual identifiers — "the funding-hold decision Karla escalated on the call with <PERSON_a3f2>" is trivially re-identifiable inside ProducePay. Presidio is necessary, not sufficient. Finally, ConceptKG's redactor (redact.py:138) does not include `ORGANIZATION` — so customer names like "Driscoll's" or vendor names ride through redaction untouched. This must be added or a customer-name allowlist-deny-list shipped before live mode touches a real meeting.

**My proposal:**

1. **Consent layer**: `meetings-cli live` MUST refuse to start without (a) a one-time written acknowledgement (`meetings-cli live consent --accept`) writing a signed token to `~/.config/meetings-cli/consent.json` with timestamp + git rev of the tool, AND (b) a per-session interactive confirmation listing the attendees from Calendar (`sources/calendar.py`) with the line: `"By proceeding you assert all N attendees have been notified that this session is being recorded and processed by local STT + LLM. Type the meeting title to confirm."`. AND (c) the tool MUST detect Meet's own recording state. Concrete probe: poll the Chrome accessibility tree for `[aria-label*="Recording"]` or the Meet API's `conferenceRecords` for an active artifact, and if Meet's own recorder is NOT active, print a hard warning: `"Meet is not recording — participants have NOT been notified by Google. Proceed only if you have verbally confirmed consent. (y/REFUSE)"`. Default answer = REFUSE. No silent shadow-recording, ever.

2. **PII chunking strategy**: Two-stage redaction with a sliding overlap window. **Stage A (raw)**: every 5s STT chunk is appended to a rolling buffer; before any chunk is shipped to an LLM-summarizer, we run Presidio over a window of `[last_N_chunks_concatenated]` with a 30-token overlap with the previous window, so cross-chunk PERSON / EMAIL spans get caught. The previously-redacted prefix is cached, and only the suffix gets re-analyzed each tick. **Stage B (summary)**: after the N-minute LLM summary returns, run Presidio AGAIN on the summary text before it's written to ConceptKG or shown in any banner. Stage B is cheap (summary is short) and catches re-identifiable phrasing the LLM may have invented. Both stages share a single `Redactor` singleton (redact.py:135) initialized at session start so the spaCy model loads once. Add `ORGANIZATION` to `DEFAULT_ENTITIES` (redact.py:138) before live mode ships. Hard rule: **the raw rolling buffer NEVER leaves the local machine and NEVER reaches an LLM**; only the post-redaction window does.

3. **Audio storage policy**: All .wav chunks live in `~/.cache/meetings-cli/live/<session-id>/audio/` where `<session-id>` is `YYYYMMDD-HHMMSS-<6char-rand>`. Directory created mode `0700`, files mode `0600`. Each chunk file is deleted within 30s of successful STT (default), keeping at most a 60s rolling on-disk window for crash-recovery STT re-runs. On session end (clean or `SIGINT`), an atexit handler shreds the entire `audio/` subdir via `secure_unlink` (overwrite-then-unlink). No "keep raw audio" flag in v1 — if user wants it they can run the existing post-hoc `transcribe` pipeline. At-rest encryption: defer disk encryption to the macOS FileVault layer (already on for any ProducePay-managed laptop) — adding app-level encryption for ephemeral 30s chunks is theater. The non-ephemeral artifact is the transcript text + extracted concepts; those are already redacted by Stage A/B.

4. **Cloud STT policy**: **Default DENY.** Local faster-whisper only. Cloud STT (Deepgram / AssemblyAI / OpenAI Whisper API) sends raw, un-redacted audio off the machine — Presidio cannot run on audio. This is a categorical break of the K1 raw-ban and a categorical break of two-party consent (the third party is now the STT vendor). If realtime-engineer demonstrates that local Whisper genuinely cannot meet latency on M-series, allow cloud STT ONLY behind `profile.cloud_stt_allowed: true` AND a per-invocation `--allow-cloud-stt` flag AND a printed warning naming the vendor. Default profile ships with `cloud_stt_allowed: false`. No HIPAA / no BAA in scope = no cloud STT for any meeting that may discuss customer financials.

5. **Profile sensitivity schema**: Lives at `~/.config/meetings-cli/profile.yaml` (per UX engineer's domain; I own these fields). Required keys:
   ```yaml
   user:
     name: Ricardo Fuentes
     email: ricardo.fuentes@producepay.com
   privacy:
     pii_redaction: high           # low|medium|high — high adds ORGANIZATION + GPE + DATE_TIME
     cloud_stt_allowed: false      # gate on cloud STT vendors
     cloud_llm_allowed: false      # gate on Gemini/Anthropic; default Ollama-only for live mode
     allowed_llm_providers: [ollama]
     audit_log: true               # cannot be disabled in shareable profile; opsec floor
     consent_required: strict      # strict | acknowledged — strict requires per-session typed confirm
     organization_allowlist: []    # internal team names that may pass un-redacted
     organization_denylist: []     # customer/vendor names that MUST be redacted even if Presidio misses
   ```
   The profile file is the only place these knobs live. CLI flags can tighten but not loosen them. Profile is checked into the team's shared dotfiles repo; per-user override at `~/.config/meetings-cli/profile.local.yaml` (gitignored).

6. **Audit log**: Per-session append-only JSONL at `~/.local/share/meetings-cli/audit/<session-id>.jsonl`, mode 0600, chmod-locked on open. One record per privacy-relevant event with this schema:
   ```json
   {"ts":"2026-06-15T14:23:01.123Z","event":"stt_chunk","chunk_seq":42,"audio_sha256":"...","duration_ms":5000,"stt_engine":"faster-whisper-small.en","local":true}
   {"ts":"...","event":"llm_call","provider":"ollama","model":"gpt-oss:120b-cloud","prompt_sha256":"...","redacted_token_count":7,"summary_window_sec":300}
   {"ts":"...","event":"redaction","stage":"A","entities_redacted":{"PERSON":3,"CURRENCY":1,"ORGANIZATION":1},"leak_count":0}
   {"ts":"...","event":"kg_write","artifact_source_id":"live-2026-06-15-...","redacted":true}
   {"ts":"...","event":"consent","attendees_count":5,"meet_native_recording_detected":true,"user_confirmation":"acknowledged"}
   ```
   Tamper-evident: each record carries `prev_sha256` (hash of previous line) → Merkle chain. On session close, sign the head hash with a session ephemeral key and emit `<session-id>.sig`. Retention: 90 days, then auto-rotate. The audit log is the artifact that protects Ricardo personally if there's ever a dispute about what was captured / sent.

**Hard constraints (non-negotiable):**
- No silent recording — explicit per-session consent confirm + Meet-native-recording probe (proposal #1). Live mode refuses to run otherwise.
- Raw audio + raw transcript never leave the local machine. No cloud STT in v1 (proposal #4).
- Two-stage Presidio redaction (raw window before LLM + summary after LLM), with `ORGANIZATION` added to `DEFAULT_ENTITIES` (proposal #2). K3 acceptance harness extended to cover streaming-chunk regime before live mode ships.
- Audio chunks auto-shredded ≤30s after STT (proposal #3). No `--keep-raw-audio` flag.
- Audit log is mandatory and tamper-evident (proposal #6); cannot be disabled via profile.

**Tensions:**
- With realtime-engineer: my two-stage redaction adds 50-150ms latency per chunk for Presidio re-analyze on the overlap window; they may want raw → LLM with redaction only on the LLM output. I refuse that path — it violates K1 raw-ban for any chunk that touches an LLM. If they cannot hit their latency target with Stage A, the answer is bigger chunks (15-30s), not skipping redaction.
- With cost-infra-engineer: forcing local-only STT + Ollama-only LLM (proposal #4 + #5 `allowed_llm_providers: [ollama]`) likely kills their cheapest cloud path. I will trade: cloud LLM may be allowed for the *post-meeting* extraction pass (where they have time to redact thoroughly), but the *live* summary loop must be local-only.
- With UX engineer: the per-session typed-confirmation in proposal #1 ("type the meeting title to confirm") adds friction. I am not budging — friction is the point. If the tool is so easy to start that you forget you're recording, we will record meetings we shouldn't have. They can put the confirm in the briefing card so it doubles as a value add.
- With ops-domain-expert: an `ORGANIZATION`-redacted summary may strip the very customer/supplier names that make an "automatable" insight actionable ("Karla pulls invoices from <ORG_a1f2>" is less useful than "from Anvyl"). Compromise: `organization_allowlist` in profile (proposal #5) lets the team un-redact internal tool names (Anvyl, NetSuite, Salesforce) while keeping customer names redacted.

---

### KG Retrieval Engineer — Opening Statement

**Files I was told to read:**
- `kg-core/src/kg_core/discovery.py:231` (`discover()`), `:145` (`_query_concepts`), `:179` (`_query_tree_nodes`), `:214` (`_rrf_fuse`), `:110` (`L1Cache`, 300s TTL/256 entries)
- `kg-core/src/kg_core/cli.py:33` (`query` cmd, `--scope`, `--intent`, `--scope-policy`, `--no-kg`)
- `kg-core/src/kg_core/policy.py:30` (`ScopePolicy` has only `kind_filter`/`min_rrf_score`/`banner_max_hits` — no expansion knobs)
- `ConceptKG/src/conceptkg/extract/pipeline.py:196` (`store_concepts`), `:213` (metadata fields), `:240` (edges mirrored to `edges` table)
- `ConceptKG/src/conceptkg/extract/bridge.py:21` (`BRIDGE_TYPE = "ALIASES"`, only one bridge type exists today)

**Additional exploration:**
- `sqlite3 ~/.local/share/concept-kg/concept.db ".schema"` — confirmed all rows have `type='concept'`. The semantic kind lives in `metadata.concept_kind`. Discovery's current `_query_concepts` (line 158) filters `WHERE type='concept'` only — it does NOT filter by `concept_kind`, although `policy.filter_hits` post-filters via `kind_filter`.
- `SELECT type, COUNT(*) FROM entities GROUP BY type` → `concept|2391` (single row). All governance is concepts.
- `SELECT concept_kind, COUNT(*) FROM entities ...` → `person:123, process:170, policy:56, sop:51, role:88, function:35, activity:20, tool:89, stage:84, decision:12, organization:51`. Orchestrator's "211 RACI activities" is actually 211 entities with `source_kind='raci'` (no `concept_kind` set on them — they're the `||860` row in the source/kind cross-tab).
- `SELECT relation, COUNT(*) FROM edges` → RACI lives in 4 relations: `ACCOUNTABLE_BY:72, RESPONSIBLE_BY:180, CONSULTED_BY:75, INFORMED_BY:213`. Process structure: `PART_OF:395, PARENT_PROCESS:45, HAS_SOP:19, USES_TOOL:262`. Temporal: `TEMPORAL_SUCCESSOR_OF:23` exists (key for contradiction detection).
- `grep -rn "provenance" ConceptKG/src/` → returned **nothing**. `provenance=live` is NOT a supported field today. Context-summary line 24 ("provenance=live tag") is aspirational. We must either piggyback on `metadata.source_kind` (currently `concept_net|meeting|process_policy|raci|raci_lookup`) by adding `source_kind='live_meeting'`, or extend the `ExtractedConcept` dataclass + `store_concepts` metadata dict at `pipeline.py:213`.
- `grep -rn "bridge\|cross_graph" ...` → only `bridge_type='ALIASES'` exists. There is no "policy-conflict" or "temporal-conflict" bridge type. Any cross-graph conflict signal must be computed from `edges` relations or via a new bridge_type.
- `grep -rn "scope_policy" kg-core/src/` → confirmed `--scope-policy NAME` reads `policy.yaml` and applies `ScopePolicy.kind_filter` + `min_rrf_score`. There is no "expansion policy" (e.g., follow `RACI` edges) — that logic does not exist in kg-core yet.
- `SELECT id FROM entities WHERE id LIKE 'concept:role:%'` → 88 roles like `concept:role:finance-ops`, `concept:role:ops`, `concept:role:csm`, `concept:role:risk-dd`. Person concepts use slug like `concept:ricardo-borinaga`. **There is no person→role edge today**. Joining attendee email → person concept → RACI role requires either an alias bridge or a fuzzy title match.

**Schema discovered:**
```sql
-- entities: id, type='concept', title, summary, content, confidence, metadata(JSON), created_at
-- metadata fields actually populated: source_kind, concept_kind, source_artifact_id, source_chunk_index, edges, placeholder
-- edges: source_id, target_id, relation, confidence, evidence, metadata, created_at
-- bridges: source_entity_id, target_entity_id, bridge_type='ALIASES', metadata
-- tags + entity_tags exist but are EMPTY in store_concepts (pipeline.py:266 comment: "skipping tag table population — PR-5 will own")
```
Critical implication: Discovery's `_normalize_tags` (`discovery.py:81`) takes a free-text query and matches against `title` + `summary` (LIKE `%t%`). The `entity_tags` table is not used. So all my "tag fanout" proposals collapse to: build a tag string, pass to `discover()`, it does substring matching on title+summary. RRF then fuses concepts ranked by that with tree_nodes (DocNexus) ranked by header overlap.

**My proposal:**

**1. Pre-meeting briefing query.** Current `discover(query, scope_tree_ids, intent)` is *not* sufficient — it has no edge-expansion. I propose a new orchestrator function in kg-core, **`brief_attendees(emails, db_path) -> BriefingCard`**, living in a new `kg_core/briefing.py` that composes 3 phases:

```python
# Phase 1: resolve emails → person concepts (title fuzzy match, fallback to local-part)
# Phase 2: for each person, look up RACI roles via either an alias-bridge or
#          team-config mapping (e.g. ricardo.fuentes@producepay.com → concept:role:finance-ops)
# Phase 3: edge fanout from each role:
#   SELECT a.id, a.title FROM edges e JOIN entities a ON a.id=e.source_id
#   WHERE e.relation IN ('ACCOUNTABLE_BY','RESPONSIBLE_BY') AND e.target_id IN (<role_ids>)
#   then a second hop: PART_OF / HAS_SOP / USES_TOOL from those activities
# Phase 4: discover(query=joined_activity_titles, scope_policy='live-briefing')
```

The briefing card content = top-K processes touched + recent meeting bridges (`bridges` table) + open decisions (`concept_kind='decision'` with `created_at` last 30d).

**Scope policy `live-briefing`** (new entry in `~/.local/share/concept-kg/policy.yaml`):
```yaml
scopes:
  live-briefing:
    kind_filter: [process, sop, policy, decision, role, activity]
    min_rrf_score: 0.01
    banner_max_hits: 12
```
The current `scope_tree_ids` argument (which restricts to DocNexus `document_tree_id`) is the wrong abstraction for "scope to my team's processes" — that needs `kind_filter` plus a new `role_filter` (which I'm adding to `ScopePolicy`).

**2. Per-summary insight query.** Every N minutes (proposed N=2 for active meetings, see realtime-engineer's call), when the live extractor emits new `ExtractedConcept`s, fire **one `discover()` per new concept** but batch via cache:

```python
for c in newly_extracted_concepts:
    if c.kind in ('person', 'organization'):  # skip pure entities
        continue
    tags = c.tags + [c.kind, *_tokenize(c.title)]
    result = discover(tags, intent='live-insight',
                      scope_policy='live-insight')  # min_rrf_score=0.03
    insights = [h for h in result.hits
                if h.layer == 'concept'
                and h.metadata.get('concept_kind') in {'process','sop','policy','decision'}
                and h.rrf_score > 0.05
                and h.id != c.slug_id  # skip self-match
                and _passes_profile_threshold(h, c, profile)]
```

Threshold `rrf_score > 0.05` math: `_rrf_fuse` (discovery.py:219) gives `1/(60+0+1) ≈ 0.0164` for a single rank-0 hit in one layer. At 0.05 we require either a rank-0 hit in *both* layers OR a near-perfect rank-0 in one layer with a same-id boost, which empirically cuts the "everything matches 'meeting'" noise that single-token queries produce.

**3. Insight type detectors.** Each is a tagged composite query over `edges` + `discover()`:

**(a) Manual-step → automation candidate.** Signature in KG: `concept_kind='activity'` with `USES_TOOL` edge to a tool concept whose title contains a "manual" hint (sheet, copy, paste, email, screenshot) AND has an `ACCOUNTABLE_BY` edge to a role in the user's `profile.automation_roles`. Implementation:
```sql
SELECT a.id, a.title FROM entities a
JOIN edges e1 ON e1.source_id=a.id AND e1.relation='USES_TOOL'
JOIN entities tool ON tool.id=e1.target_id
JOIN edges e2 ON e2.source_id=a.id AND e2.relation='ACCOUNTABLE_BY'
WHERE json_extract(a.metadata,'$.concept_kind')='activity'
  AND (tool.title LIKE '%sheet%' OR tool.title LIKE '%manual%' OR tool.title LIKE '%email%')
  AND e2.target_id IN (?)  -- profile.automation_roles
```
Cross-reference against the new live concept via `find_governance_match` (`bridge.py:46`) on the live concept's title.

**(b) Policy conflict.** Cross-edge pattern: live concept (decision-kind) bridges via ALIASES to a governance concept that has an `APPROVED_BY` or `ENFORCED_BY` edge into a `concept_kind='policy'` node. V1 simple version: surface the policy as a "review-required" hit. V2 (out of scope for first PR): numeric extraction + threshold compare.
```sql
SELECT p.title, p.summary FROM bridges b
JOIN edges e ON e.source_id=b.target_entity_id
JOIN entities p ON p.id=e.target_id
WHERE b.source_entity_id=?  -- live concept
  AND e.relation IN ('APPROVED_BY','ENFORCED_BY','APPLIES_TO')
  AND json_extract(p.metadata,'$.concept_kind')='policy'
```

**(c) Duplicate work across teams.** Query: `discover(c.tags, scope_policy='live-insight')` and filter for hits whose `ACCOUNTABLE_BY` role differs from the current meeting's attendee roles. If activity X is accountable_by `csm` but the meeting attendees are all `finance-ops`, that's a candidate. Mechanically: from the top-10 hits, fetch their `ACCOUNTABLE_BY` targets in a second query, and surface those whose role-set is disjoint from `profile.roles.also`.

**(d) Decision contradicts prior decision.** Use the existing `TEMPORAL_SUCCESSOR_OF:23` edge relation. For each new `concept_kind='decision'`, walk back along `TEMPORAL_SUCCESSOR_OF` and check token overlap of the new decision's summary against predecessors PLUS a negation pattern ("no longer", "instead", "revoke", "supersede").
```sql
WITH RECURSIVE chain(id, depth) AS (
  SELECT target_id, 1 FROM edges WHERE source_id=? AND relation='TEMPORAL_SUCCESSOR_OF'
  UNION ALL SELECT e.target_id, depth+1 FROM edges e JOIN chain c ON e.source_id=c.id
  WHERE e.relation='TEMPORAL_SUCCESSOR_OF' AND depth<5)
SELECT id FROM chain;
```

**4. Cache strategy.** L1 default is 300s TTL / 256 entries (`discovery.py:113`). In a 60-min meeting at 2-min summary cadence with ~5 new concepts per summary, that's ~150 discover calls. Many will share tags (process names recur).

**Warm-up at `meetings-cli live --warm`:** before audio capture begins, run the briefing-card fanout (~10–20 discover calls covering attendees → roles → processes). These populate L1. **Bump TTL to 1800s for live mode** via a `cache=L1Cache(ttl_seconds=1800)` instance passed explicitly to `discover()` — the global `_DEFAULT_CACHE` (line 140) shouldn't be mutated. **Bump `max_entries` to 1024** for the live session. Also: I want a `discover()` `cache_only=True` flag to peek the L1 without blocking on sqlite — useful for the rolling-summary hot path. This is a small kg-core PR.

**5. Profile-driven scoring layer.** Lives in `meetings-cli`, not kg-core (kg-core stays user-agnostic). Schema at `~/.config/meetings-cli/profile.yaml` (extends the privacy-engineer's schema — same file):
```yaml
identity:
  name: Ricardo Fuentes
  email: ricardo.fuentes@producepay.com
  team: ops-automation
roles:
  primary: concept:role:finance-ops
  also: [concept:role:ops]
automation_focus:
  themes: [funding-review, raci-manual-handoff, anvyl-sync, netsuite-entry]
  tool_keywords: [sheet, manual, copy, paste, email, screenshot, anvyl, netsuite]
  process_keywords: [funding, advance, quick-pay, pre-season, kyc]
boost_weights:
  matches_automation_theme: 0.3
  touches_my_role_activity: 0.2
  recent_meeting_overlap: 0.15
suppression:
  ignore_kinds: [organization]
  ignore_tag_prefixes: [legal:]
```

Layer placement: `meetings_cli/live/scorer.py` consumes `DiscoveryResult.hits` and adds a `profile_boost` field via `hit.metadata['_profile_boost']`, then re-sorts by `rrf_score + profile_boost`. This keeps kg-core's `discover()` profile-free. Insights with `profile_boost > 0.15` get banner promotion; others go to a "soft" tray.

**Tensions:**
- **Discovery API gap vs scope creep.** Pre-meeting briefing needs edge-expansion (RACI fanout) that current `discover()` doesn't have. We can either (i) build it inside `meetings-cli/live/briefing.py` as direct sqlite queries (faster, ships now, locks in coupling), or (ii) add a `discover_with_expansion()` to kg-core (slower, cleaner, but bloats kg-core scope). I lean (i) for the first PR, with a path to migrate into kg-core once we know what edges we actually traverse. Moderator should call this out as an explicit decision.
- **`provenance=live` is fiction.** Until ConceptKG adds a `provenance` field or we agree on `source_kind='live_meeting'`, the briefing query can't easily filter out "concepts extracted during this meeting" from "concepts extracted from a Drive transcript". This matters because **we don't want a live concept extracted at 14:23 to re-surface as a "related concept" insight at 14:25**. Need a `--exclude-source-artifact ID` filter on `discover()` or an in-memory post-filter. I prefer the latter (zero-PR change to kg-core).
- **Person→role resolution.** No edges exist today. Profile must hardcode `primary_role`, and we add an optional `team_roster.yaml` mapping emails → roles. This shifts the "shareable across ops team" burden to a per-team config file. Alternative: write `MEMBER_OF` edges from person concepts to roles at ingestion time, but that's a ConceptKG PR not a meetings-cli PR.
- **L1 TTL vs correctness.** Bumping TTL to 1800s means a concept extracted at minute 5 won't surface in a minute-35 query if its tags overlap a cached entry from minute 4. Mitigation: clear the cache key any time the live extractor writes a new concept whose tags overlap any pending cache entry. Net: cache invalidation needs a `cache.invalidate_by_tag(tag)` method — another small kg-core PR.
- **RRF tuning.** `RRF_K=60` (discovery.py:29) is fine for the 25-per-layer setup, but for live insight thresholds I want top-3-per-layer to dominate. Either lower `RRF_K` to 20 in live mode (more peaky scores) or post-filter. I prefer post-filter — leaves kg-core's RRF semantics stable for the rest of the workspace.
- **Privacy engineer conflict.** Their `cloud_llm_allowed: false` + `allowed_llm_providers: [ollama]` means the live-summary LLM step runs on a local 120B model. That's fine for summary, but my per-summary insight loop adds zero LLM calls (it's all sqlite + discover) so no friction there. We're aligned.

---

### Cost/Infra Engineer — Opening Statement

**Files I read:**
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/blackboards/live-insights/context-summary.md`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/blackboards/live-insights/discussion-round-1.md` (incl. privacy-engineer + kg-retrieval opening statements)
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/src/conceptkg/extract/llm.py` (DEFAULT_MODEL=`gpt-oss:120b-cloud`, DEFAULT_MAX_TOKENS=16384, temp=0.0, 300s urlopen timeout — llm.py:19-20, llm.py:71, llm.py:77)
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/src/conceptkg/extract/prompts.py` (MEETING_EXTRACTION_PROMPT ~1.5k tokens of fixed scaffolding before `{content}` — prompts.py:70-107)
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/ConceptKG/src/conceptkg/extract/chunking.py` (MAX_CHUNK_CHARS=8000 → ~2k tokens per chunk — chunking.py:13)
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/src/meetings_cli/transcribe.py` (whisper-cli `-t 8` threads, blocking subprocess, model `ggml-small.bin` — transcribe.py:71-78)
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/pyproject.toml`

**Additional exploration:**
- Ran: `grep -rn "max_tokens|temperature|model" .../extract/llm.py` → confirmed Ollama floors `num_predict` at 16384 even if caller asks less (llm.py:65); temperature pinned 0.0 everywhere; 300s socket timeout means a single stuck call blocks the live loop for 5 min unless we wrap it.
- Ran: `grep -rn "ollama|gpt-oss|anthropic|gemini" .../extract/` → provider chain order is **Ollama → Gemini → Anthropic** (llm.py:165-199), gated by `_ollama_reachable()` TCP probe on localhost:11434. Gemini key resolves from `PP_GEMINI_API|GEMINI_API_KEY|GOOGLE_API_KEY` (llm.py:176-178).
- Found: extractor today re-uses the same 16k-output budget for *every* chunk regardless of whether it's a 2k-token rolling-window snippet or a 50k-token full meeting. Live mode MUST cap `max_tokens` lower per cycle or we burn cloud capacity needlessly.
- Cross-checked kg-retrieval-engineer's per-summary insight loop: pure sqlite + L1 cache, zero LLM cost, ~150 discover calls per 60-min meeting at 2-min cadence. Confirmed — discovery layer adds $0 to my table.
- Memory states gpt-oss:120b-cloud is on the Ollama Cloud flat sub Ricardo already pays for. Anthropic + Gemini are pay-as-you-go API keys.

**Per-meeting cost table:**

Assumptions for a 1hr meeting: ~9000 words → ~12k tokens of raw transcript; **at kg-retrieval's proposed 2-min cadence that's 30 summary cycles, not 6** (each cycle sees a rolling ~2k-token window + ~1.5k prompt scaffold ≈ 3.5k input, ~1k output of structured concepts); 1 post-meeting digest pass on full transcript (~13.5k input incl. prompt, ~3k output). I show both cadences below — moderator + realtime-engineer should pin one. STT $ computed at 60 min wall clock.

| Option | STT $ | Extract $ (6 cycles / 10min) | Extract $ (30 cycles / 2min) | Digest $ | Total (10min cad.) | Total (2min cad.) | Privacy |
|--------|-------|------------------------------|------------------------------|----------|--------------------|--------------------|---------|
| **A. Pure local (whisper.cpp + Ollama local 8b)** | $0.00 | $0.00 | $0.00 | $0.00 | **$0.00** | **$0.00** | Full local |
| **B. Local STT + Ollama Cloud gpt-oss (recommended default)** | $0.00 | $0.00 (sub) | $0.00 (sub) | $0.00 (sub) | **$0.00 marginal** | **$0.00 marginal** | Text → Ollama Cloud; audio local |
| **C. Local STT + Claude Haiku 4.5 extract + Haiku digest** | $0.00 | 6 × ($0.0035+$0.005) = **$0.051** | 30 × $0.0085 = **$0.255** | $0.029 | **$0.080** | **$0.284** | Text → Anthropic |
| **D. Local STT + Gemini 2.0 Flash extract + Haiku digest** | $0.00 | 6 × $0.00056 = **$0.0034** | 30 × $0.00056 = **$0.017** | $0.029 | **$0.032** | **$0.046** | Text → Google + Anthropic |
| **E. Deepgram Nova-2 streaming + Ollama Cloud** | 60×$0.0043 = **$0.258** | $0.00 (sub) | $0.00 (sub) | $0.00 (sub) | **$0.258** | **$0.258** | Audio → Deepgram; text → Ollama |
| **F. AssemblyAI streaming + Haiku extract + Haiku digest** | 60×$0.0065 = **$0.39** | $0.051 | $0.255 | $0.029 | **$0.47** | **$0.67** | Audio → AssemblyAI; text → Anthropic |

For a heavy week (15 hr of meetings) at 2-min cadence: B is $0 marginal, D is $0.69, F is $10/wk. Annualized at 750 meeting-hours: D ≈ $35/yr/user, F ≈ $500/yr/user — still trivial money. But privacy-engineer's proposal #4 (default-deny cloud STT) already kills E and F as defaults; they survive only as opt-in profiles. Privacy proposal #5 default `allowed_llm_providers: [ollama]` similarly defaults C and D off until explicit consent.

**My proposal:**

1. **Default config**: faster-whisper `small.en` int8 (NOT whisper.cpp; see latency below) for STT + `gpt-oss:120b-cloud` via Ollama Cloud for *both* per-cycle extract and post-meeting digest. Audio never leaves the laptop. Profile flag `cost_profile: cheap|balanced|cloud-pro` (lives in same `~/.config/meetings-cli/profile.yaml` as privacy + kg-retrieval): `cheap`=Option B (default), `balanced`=Option D (requires privacy's `cloud_llm_allowed: true` AND providers list including gemini/anthropic), `cloud-pro`=Option F (further gated by `cloud_stt_allowed: true` + per-invocation `--allow-cloud-stt`). Cap `max_tokens` per live cycle to **2048** — override Ollama's 16384 floor in llm.py:65 via a new `live_mode=True` path through `OllamaLLM.complete()`. Concept JSON for a 2-min window does not need 16k. Post-meeting digest keeps the 16k budget.

2. **Latency budget**: target **≤ 8 seconds** from "last word spoken" to "insight banner rendered". Breakdown: whisper.cpp `small.bin` on M-series Apple Silicon runs ~0.3–0.5× realtime with `-t 8` (transcribe.py:78), so a 30s tail chunk finalizes in ~10–15s on CPU — over budget. Switch to **faster-whisper small.en + int8** on Metal/CPU which empirically runs ~5–7× realtime for tail latency (≈ 1–2s for a 30s tail). LLM cycle budget ≈ 3–5s for gpt-oss cloud (network + 2k output tokens at 2048 cap). kg-discover is local sqlite, <200ms p50 (cached <50ms per kg-core/discovery.py L1 LRU per kg-retrieval-engineer). Total: 2s STT + 4s LLM + 0.2s discover + 1s render ≈ **7.2s p50, 12s p95**. Privacy proposal Stage A Presidio re-analyze on overlap windows adds 50-150ms — already inside my budget, no objection. If we breach 8s p50 we ship `--no-cycle-llm` mode that only does kg-retrieval's pure-sqlite insight loop on raw STT tokens (still has value — duplicate-work, policy-conflict signals are LLM-free per kg-retrieval proposal #3).

3. **Degradation strategy** (cascading, NEVER stop the local transcript):
   - **L0 (always on)**: faster-whisper writes `.jsonl` rolling transcript to disk regardless of any cloud state. Audit log keeps logging per privacy proposal #6. If extraction + insights both die, the user still gets a transcript file.
   - **L1**: Ollama Cloud timeout/5xx → fall through to Gemini (if keyed AND `cloud_llm_allowed: true`) → Anthropic (same gate). The chain in `make_llm()` (llm.py:165) already does this; we need to (a) add a **wall-clock timeout of 15s per cycle** (current 300s urlopen will block the live loop for 5 min — unacceptable), and (b) make the provider chain profile-aware so locked-down profiles don't silently fall to cloud providers privacy-engineer would forbid.
   - **L2**: All allowed providers down → skip the cycle, queue the chunk to `live/pending_cycles/`, retry on next cycle window or at meeting end. Surface a dim banner "Live insights paused — Ollama unreachable, transcript still recording." kg-retrieval's pure-sqlite insight loop (no LLM) keeps running.
   - **L3**: Disk full / sqlite locked → tmpfs ring buffer for transcript; KG writes deferred until store recovers.
   - **L4**: Network flap mid-cycle → exponential backoff (1s, 2s, 4s, 8s) then L2. No retries inside the 8s user-visible window.

4. **Resource ceilings** (configurable in `~/.config/meetings-cli/live.toml`; enforce in new `src/meetings_cli/live/limits.py` reading the profile):
   - **CPU**: cap faster-whisper thread pool at `-t 6` (leave 2 perf cores for Chrome/Meet; current `-t 8` in transcribe.py:78 will starve the call). Pin to efficiency cores via `taskpolicy -c background` for the background insight loop.
   - **RAM**: process RSS soft-cap 4 GB (`resource.setrlimit(RLIMIT_AS)`), hard-cap 6 GB. faster-whisper small int8 ≈ 250MB + spaCy for Presidio ≈ 500MB + rolling buffer.
   - **Disk**: per-session cap 500 MB for raw audio (ring-buffered in privacy-engineer's `~/.cache/meetings-cli/live/<session-id>/audio/` 0700 dir), 50 MB for jsonl transcript, 20 MB for cycle dumps. Privacy proposal #3 already mandates 30s shred — my cap is the hard ceiling if shredder lags.
   - **Network**: skip cloud LLM cycle if `psutil.net_io_counters` shows >2 MB/s sustained outbound (user is on a Meet call — don't compete with their audio/video). Defer cycle to L2 queue.

5. **Subscription posture**: Memory confirms Ricardo is on the Ollama Cloud flat sub. For other ops team members: **each user needs their own Ollama Cloud key** — gpt-oss:120b-cloud is account-bound and rate-limited per key. We do NOT share API keys across teammates. Fallback policy per profile:
   - Teammate with Ollama Cloud sub + strict privacy profile → Option B, $0 marginal.
   - Teammate without sub + strict privacy profile (`allowed_llm_providers: [ollama]`) → must run Ollama locally with a smaller model (e.g. `llama3.1:8b`), costs $0, fully local, ~10% extraction-quality hit per K1.
   - Teammate without sub + `cloud_llm_allowed: true` → auto-falls to Gemini Flash via the `make_llm()` chain (llm.py:172-184), ~$0.046/meeting at 2-min cadence, well within ops discretionary budget. Document this in README and gate behind explicit profile setting.

**Tensions:**
- **vs realtime-engineer**: my 8s latency budget assumes faster-whisper + int8 on Metal, NOT whisper.cpp subprocess. If realtime wants to ship whisper.cpp for v1 to reuse existing code (transcribe.py), budget moves to 12-15s p50 and "live" becomes "near-live". I'd rather take the faster-whisper dependency — cost is one more `pyproject.toml` line. Also: the 2-min vs 10-min cycle cadence question is theirs to pin; my cost table covers both.
- **vs privacy-engineer**: aligned. Their default-deny cloud STT kills my Options E/F as defaults — fine, those were already opt-in tiers. One ask back: please make `cloud_llm_allowed` orthogonal to `cloud_stt_allowed` so the team can use Gemini-on-redacted-text without ever sending audio off-machine. Also support a `provider_chain_override: [ollama_local_only]` for the most paranoid setting (forces local Ollama, refuses cloud-routed gpt-oss:120b-cloud).
- **vs kg-retrieval-engineer**: their 2-min insight cadence is what drives the 30-cycle column in my table. At Option B it costs nothing, but if anyone profiles into Option C (Anthropic-only) that's $0.28/meeting — 5× what I'd budget at 10-min cadence. Recommend we adopt 2-min cadence only when on Option B; profiles C/D should auto-throttle to 5-min cadence to keep the per-meeting ceiling under $0.10.
- **vs ux-engineer** (anticipating): a 12s p95 means the live banner lands ~2 sentences after the moment it refers to. UX needs timestamps in the banner ("re: 14:23 — Karla pulling invoices…") so the lag is legible not jarring.
- **Self-tension**: capping `max_tokens` at 2048 per cycle may truncate a rich cycle (8+ concepts with edges). Mitigation: emit "summary only" structure for live cycles, save full 16k extraction budget for the post-meeting digest. Fast cheap cycles + one rich pass at end.

---

### Ops Domain Expert — Opening Statement

**Files I read:**
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/blackboards/live-insights/context-summary.md`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/blackboards/live-insights/discussion-round-1.md` (privacy + kg-retrieval + cost-infra openers)
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/summaries/ops-weekly-sync/2026-05-22.md`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/summaries/ops-weekly-sync/invoice-pipeline.md`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/summaries/ops-weekly-sync/invoice-issues.md`

**Additional exploration (process inventory, governance entities):**
- Ran: `sqlite3 ~/.local/share/concept-kg/concept.db ".tables"` → tables are `entities`, `edges`, `bridges`, `tags`, `entity_tags`, `tree_nodes`, `raw_artifacts`, `redaction_map`, `relatedness`, `concept_to_docnexus_tag`, `book_facets`, `consolidate_log`, `document_trees`. **There is no `concepts` table — orchestrator brief uses the term loosely; real table is `entities`** with 2391 rows, all `type='concept'`. Source-kind split via `json_extract(metadata,'$.source_kind')`: `concept_net`=818, `raci_lookup`=282, `process_policy`=220, `raci`=211, NULL=860.
- Edge relations: `MENTIONS`=851, `RELATED_TO`=708, `PART_OF`=395, `APPROVED_BY`=346, `USES_TOOL`=262, `OWNED_BY`=240, `INFORMED_BY`=213, `RESPONSIBLE_BY`=180, `DOC_WRITER`=179, `ACCOUNTABLE_BY`=72, `CONSULTED_BY`=75, `HAS_SOP`=19, `TEMPORAL_SUCCESSOR_OF`=23. **Bridges table has only 15 rows, all of type `ALIASES`** — the "431 bridges from meeting concepts → governance" claim in user memory does not match the live DB. Either PR-BW backfill never ran on ops-weekly-sync transcripts, or bridge data lives somewhere else. This is load-bearing for live mode and the orchestrator should verify before merging assumptions.
- Process titles sampled: `Collection Rate Adjustments`, `Contribution Repayment (restructure and refinancing)`, `Funding Forecasts`, `Trade Agreement Opportunity Creation`, `Relationship creation in TMS`, `Capital Allocation`, `JATA & FLI`. RACI activity rows are full sentences (e.g. row 78 QuickPay: *"NetSuite receives final numbers and updates the Sales Orders to generate the Invoice"*).
- Roles (`concept:role:*`): Sales Engineering, Risk Dd, Fieldops Sc, Credit Operations, Capital Markets, **Finance Ops (FinOps)**, Portfolio Management, Customer Success, Operations, Accounting, Ops, Field Ops, Legal, Traders, CSM, BPO Team, Buyer, **Treasury**, RevOps, Trade Support, **Risk**.
- Karla Martinez exists (`concept:karla-martinez`): edges show `MEMBER_OF concept:finops`, `OWNED_BY concept:facility-update-sop`, `OWNED_BY concept:credit-memo-manual-import-process`, `OWNED_BY concept:sop-non-cash-categories-credit-memo`. **Karla is FinOps, not Risk** — the orchestrator brief mis-attributed her.
- **Anvyl is not in the KG.** `SELECT * FROM entities WHERE title LIKE '%nvyl%' OR content LIKE '%Anvyl%'` returns zero rows. Same for BlackHole, Loopback. The `raci_lookup` tool inventory contains Gmail, QB, FSL, Bluebook, Acquity, WeTrust, Clickwrap, Drive, Word, Google Doc, "Email or WhatsApp" — Anvyl never made it from transcripts/SOPs into the governance graph.

**Reality check — what's in the KG vs what we'd need:**

The KG is strong on **process structure** (220 process_policy + 211 RACI activities + 282 lookups, 25 distinct roles) and **ownership** (240 OWNED_BY, 346 APPROVED_BY, 180 RESPONSIBLE_BY, 72 ACCOUNTABLE_BY). It is weak on three things that matter for live insights: (1) **tools/systems beyond the SOP xlsx columns** — Anvyl, Smartsheets, Salesforce, Modern Treasury, NetSuite all appear in transcripts but only the ones in the RACI lookup column became nodes. A transcript saying "I just pull it from Anvyl" cannot cross-reference any governance entity until someone runs a transcript ingestion pass with a `concept:system:*` namespace. (2) **Policy entities** — `process_policy` lumps processes and policies together; there is no clean `POL-2024-Y`-style policy_id, so "this decision conflicts with policy X" must rely on embedding similarity, not symbolic lookup. (3) **Bridges** — only 15 ALIASES rows in the live bridges table. The PR-BW bridge backfill claim does not match. Without meeting→governance bridges, the live mode cannot light up a governance entity from a transcript utterance. **None of this is fatal**, but it constrains v1 to insights that lean on `OWNED_BY`/`ACCOUNTABLE_BY` edges (which are real) plus regex pattern matching (which doesn't need the KG), not on policy-conflict or system-handoff detection.

**My proposal:**

**1. Top 5 insight types (ranked by ops-team value):**

| Rank | Insight | Detection rule | Example notification | False-positive risk |
|---|---|---|---|---|
| 1 | **Pre-meeting briefing — shadow RACI per attendee** | At session start: load attendees from `sources/calendar.py`. For each attendee in profile-known roster (or email→person KG lookup), query `concept:<person> ←OWNED_BY/ACCOUNTABLE_BY← *` and intersect with last-30-day meeting-bridged activities. Cross-reference unchecked items in `summaries/<series>/*.md`. | `Briefing — Carla Vega owns: funding-review SOP (last discussed 2026-05-22, action STILL OPEN: share checklist). Kristin owns: hybrid-payment workflow (open since 2026-05-22). Karla owns: facility-update-sop, credit-memo-manual-import-process.` | Very low. Pre-meeting, no real-time pressure. Falls back to silence if attendee not in roster. **Highest-value insight in v1** because the KG already supports it without bridge backfill. |
| 2 | **Manual handoff = automation candidate** — matches invoice-pipeline failure modes #4, #6, #8 already documented | Regex/LLM-classify utterances with manual-verb tokens (`pull`, `download`, `copy`, `paste`, `forward`, `screenshot`, `export`, `attribute manually`) + system token + recipient token. If the matched stage already has automation linked in KG, downgrade to log-only. | `14:31 — Anel described 4-step manual flow ("pull payment tracker → match → forward to Anjuli → she attributes in NetSuite by hand"). Matches stage S9 (Payment attribution) in invoice-pipeline.md. No automation edges in KG. Candidate ticket.` | Low — but the bar is *novel* manual step. If same stage was flagged in a prior meeting in 30d, demote to insight #4 (process churn). |
| 3 | **RACI ownership mismatch** — someone in the room commits to work that the KG says is owned by a different role | Extract commitment-shape utterances ("I'll send X", "I'll handle Y", "I can take that"). Resolve speaker → `concept:<person>` via diarization + KG name match. Bridge utterance to nearest activity by embedding sim ≥0.78 + co-mentioned role/system token. Pull `RESPONSIBLE_BY`/`ACCOUNTABLE_BY`; if speaker's `profile.roles` ∩ accountable role = ∅, surface. | `14:23 — Ricardo agreed to "create the seller in NetSuite". Governance: activity (concept:activity:quick-pay-ricardo-b-to-create-customer-and-contract-in-netsuite-r41) is R=FinOps, A=Accounting. Confirm intended owner.` | Medium. People legitimately take ad-hoc work outside RACI. Require ≥2 turns context + explicit commitment verb. |
| 4 | **Process churn / repeated decision** — same governance entity touched in ≥3 meetings within 30d with no `HAS_SOP` resolution edge | Per meeting, list activities the transcript bridged to. Cross-meeting count ≥3 in 30d + no SOP/decision concept linked → flag at post-meeting digest only (not live). | `(post-meeting) Today's funding-review topic = 3rd discussion this month (2026-05-08, 2026-05-15, 2026-05-22). Carla Vega owns. Still no checklist linked in KG. Recommendation: write the SOP this week or freeze the thread.` | Low. Pure counting query. Risk is over-aggregation — require entity-level granularity, not topic-level. |
| 5 | **Policy/threshold contradiction** — transcript mentions a number or rule that conflicts with a known policy threshold | Extract numeric clauses ("21 days", "50% prepay", ">3 days drift"). Match against `process_policy` entities via embedding + numeric-clause comparison. Surface only if a *conflicting* threshold is detected, not just mentioned. | `14:47 — Speaker said "we can let it go to 25 days". Concept "21-day shipping window" caps at 21. Possible conflict — confirm.` | **High.** Numeric-conflict detection is brittle. Opt-in via `profile.insight_filters.enable_policy_conflict: true`, off by default until precision audited to ≥0.85 on a hand-audit set. |

**2. Slop blacklist (NEVER emit):**

- Generic attendee list (calendar already has it; redundant after briefing).
- Generic action items without an owner/deadline/RACI conflict.
- "Decisions made" / "key takeaways" / "TL;DR" / "next steps" — every meeting-summary tool emits these and they are noise.
- Sentiment, tone, "Rob seemed concerned", talk-time split.
- Meeting metadata (duration, who spoke most, longest silence).
- Buzzword/keyword extraction ("they mentioned: AI, automation, scale...").
- Anything reproducible by a generic LLM summarizer with no KG lookup — if Otter or Granola could produce it, it doesn't belong here.
- Action-item assignment when ownership is unambiguous in the KG (only emit RACI insight if there's a *conflict*).

**3. User profile schema** (lives at `~/.config/meetings-cli/profile.yaml`; per-repo override at `.meetings-cli/profile.yaml` takes precedence — repo override is gitignored to allow shared default + per-user fork). Privacy-engineer's `privacy:` block and cost-infra-engineer's `cost_profile` field coexist as separate top-level sections; the section below is mine:

```yaml
# ~/.config/meetings-cli/profile.yaml — ops-insight section
user:
  name: Ricardo Fuentes
  email: ricardo.fuentes@producepay.com
team: ops-automation              # risk | treasury | collections-ops | finops | ops-automation | csm | accounting
roles:                            # KG role IDs the user maps to (used for owner-conflict checks)
  - concept:role:operations
  - concept:role:ops
process_ownership:                # processes user is A or R on; bumps insight relevance when touched
  - concept:subprocess:netsuite-customer-creation
  - concept:subprocess:facility-update-sop
automation_focus_tags:            # what counts as "interesting automation" to this user
  - manual-handoff
  - cross-system-sync
  - smartsheets
  - netsuite
  - retool
mute_topics:                      # silence noise — substring match on entity titles or tag names
  - capital-markets
  - legal-package
insight_filters:
  enable_briefing: true
  enable_raci_conflict: true
  enable_automation_candidate: true
  enable_process_churn: true
  enable_policy_conflict: false   # high-FP, off by default until precision audited
notification:
  surface: terminal               # terminal | menubar | desktop | slack-dm
  min_severity: medium            # low | medium | high
  rate_limit_per_meeting: 5       # hard cap; if exceeded, only highest-severity surfaces
  cooldown_seconds_per_entity: 600
```

Loading order: repo override merged on top of global; `team` and `user.email` must be set or `live` refuses to start (no anonymous mode). Switching teammates = swap the profile file, not edit code.

**4. Trigger threshold + notification surface:**

- **Default surface: terminal-only**, rendered in the `meetings-cli live` status pane (Rich panel inline). No desktop notifications by default. No sound, ever. The user is in a meeting — surprise OS notifications are hostile.
- **Severity gates:** `low` = log-only (`~/.cache/meetings-cli/live/<session>/insights.jsonl`, surfaced in the post-meeting digest). `medium` = inline terminal banner. `high` = inline banner + optional menubar badge (opt-in via profile).
- **Hard cap: 5 insights per meeting** (configurable). Beyond the cap, downgrade to log-only. Rationale: 1 false positive per meeting kills trust forever; the tool must err toward silence. Anything that *might* be noisy ships as `low`/log-only first, promoted later only after the user marks it useful in the post-meeting review.
- **Cool-down:** Same governance entity cannot fire >1 insight per 10 minutes within a meeting. Otherwise a single long discussion of the funding-review SOP spams the user.
- **Banner format (against cost-infra's anticipated tension on p95 latency):** `[hh:mm:ss / ↺ 8s] insight-type — text`. Always include the wall-clock timestamp the insight refers to *and* the lag, so a 12s p95 banner lands legibly.
- **Post-meeting digest:** Single markdown at `summaries/<series>/<date>-live-insights.md` containing all candidates including suppressed/log-only ones, plus a y/n column the user edits. Marked-useful → that type's promotion probability rises; marked-noise → it drops. This is the trust-building loop.

**5. End-to-end walk through "Karla pulling invoices from Anvyl":**

Brutally honest: **with current KG data, this insight cannot fire as the orchestrator brief described it.** Walk-through of what would actually happen:

1. Live transcript chunk arrives (after privacy-engineer's Stage A redaction + the `organization_allowlist` un-redacting tool names per their tension resolution): *"Yeah I just go into Anvyl, pull the invoice CSV, then drop it in the funding sheet for Sophia to review."* Speaker diarization → "Karla".
2. **Bridge attempt #1 — speaker → governance person.** `SELECT id FROM entities WHERE title LIKE 'Karla%'` → hits `concept:karla-martinez`. ✅ Works. Resolves speaker to the FinOps person.
3. **Bridge attempt #2 — utterance → activity.** kg-retrieval's `discover()` over `source_kind='raci'` finds candidates like `NetSuite receives final numbers and updates the Sales Orders to generate the Invoice` (r78) or `Received payment is reconciled against buyer invoice in NetSuite` (r87). **Neither mentions Anvyl.** Cosine sim hovers ≈0.6 — below the 0.78 floor I recommend. **Bridge fails or surfaces wrong activity. ❌**
4. **Bridge attempt #3 — Anvyl as system.** `SELECT * FROM entities WHERE title='Anvyl'` → empty. No `USES_TOOL → Anvyl` edge exists anywhere in the KG. We cannot say "this activity is supposed to use [other tool] but Karla is using Anvyl". ❌
5. **Bridge attempt #4 — OWNED_BY fallback.** We know `concept:karla-martinez OWNED_BY concept:credit-memo-manual-import-process`. If the utterance is bridgeable to that process (it isn't — invoice CSV pull ≠ credit memos), we'd say "this is in her wheelhouse, log only". Connection doesn't form. ❌
6. **Fallback — pure handoff pattern match (my insight #2).** Regex `(I|she|he|they)\s+(pull|download|copy|paste|export|forward)\s+.+\s+(into|from|to)\s+\w+` matches. Emit a **system-blind automation candidate**: `[14:23 / ↺ 8s] manual-handoff — Karla described 3-step manual flow (pull → CSV → sheet → Sophia). No matching governance entity. Logged for post-meeting review (severity=low).` ✅ Works without Anvyl in the KG. But it is **not** the headline insight the orchestrator promised.

**Honest assessment:** The poster-child example ("RACI shows Risk owns, candidate for Anvyl→sheet sync") is hand-waving. Three things must ship *before* live mode lights up the headline:
- (a) Ingest the existing ops-weekly-sync transcripts into the KG with bridges enabled, so entities like Anvyl exist and link to the activities Karla performs. PR-BW backfill task, parallel to live-mode work.
- (b) Add a `concept:system:*` namespace and an ingestion pass scraping transcripts/SOPs for tool names with dedupe (Smartsheets, Anvyl, Modern Treasury, NetSuite, Salesforce, Retool, TMS, CMS, LMS, Nanonets, bedrock). 15 ALIASES bridges are not enough.
- (c) Correct Karla's team mapping. The brief said "Risk owns"; the KG says Karla is `MEMBER_OF concept:finops`. If we ship the headline example with the wrong team, the very first insight will be wrong and the user loses trust permanently.

V1 ships what we *can* support today: insight #1 (briefing), #2 (handoff regex), #4 (churn counter after ≥30 days of bridged meetings). Insights #3 (RACI conflict) and #5 (policy conflict) wait on (a) + (b) + a precision audit.

**Tensions:**

- **With realtime-engineer:** They will want larger context windows. I want short windows (≤30s) so bridge-fail-fast is cheap and the per-entity cool-down works. Suggest: 15s rolling buffer for STT, 60s "promotion window" before an insight upgrades from log-only to terminal.
- **With kg-retrieval-engineer:** Their `profile_boost` re-sort (lines 235-244) is exactly the right layering. Their L1 TTL invalidation concern (line 250) directly threatens my insight #4 (churn counter) — if a cached discover() result hides a freshly-extracted live concept, the churn count is wrong. Need their `cache.invalidate_by_tag(tag)` PR before #4 ships. Also: every new insight type ships as its own K-experiment with ≥0.85 precision on hand-audit over ≥5 historical transcripts before promoting to `medium` severity.
- **With privacy-engineer:** Their `ORGANIZATION` redaction would strip the customer/tool names that make insights actionable. Their `organization_allowlist` compromise is right. Seed list I'll contribute: `[Anvyl, NetSuite, Salesforce, Smartsheets, Modern Treasury, Retool, TMS, CMS, LMS, Nanonets, bedrock]`. Customer/grower/buyer names stay redacted. Their consent gate (proposal #1) does not block any of my insights — agreed.
- **With cost-infra-engineer:** Their 2-min cadence is fine for insight #2 (handoff regex), but insight #3 (RACI conflict) does not need to fire that often — once per 5 min is plenty since commitments tend to cluster. Suggest they expose `cadence_seconds_per_insight_type` so cheap insights can run hot and expensive ones throttle. Their 12s p95 banner latency is acceptable given my timestamp+lag banner format above.
- **With ux-engineer (anticipating):** They will propose menubar/desktop notifications. I am hard-against anything beyond terminal-by-default in v1. The cost of one false positive while Sophia or Rob is on the call is enormous. Menubar opt-in v2 only after we have 10+ meetings of zero-false-positive logs.
- **Against the orchestrator brief:** The Karla/Anvyl headline must be re-grounded against the actual KG. Either (a) ingest transcripts into the KG before building live mode, or (b) narrow v1 scope to insights that don't require system-level governance entities. I recommend **(b) for v1 and (a) as a parallel PR-BW backfill**. The moderator should call this out: shipping the headline example as-spec'd today would mis-fire on the first try and burn the tool's credibility.

---

### UX Engineer — Opening Statement

**Files I read:**
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/blackboards/live-insights/context-summary.md`
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/blackboards/live-insights/discussion-round-1.md` (privacy, kg-retrieval, cost-infra, ops-domain openings — my proposal accommodates all four)
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/src/meetings_cli/cli.py` (rich idioms: `Console()` cli.py:23, `Console(stderr=True)` cli.py:24, color tokens `[cyan]`/`[green]`/`[yellow]`/`[red]`, `_render_table` cli.py:326, `_render_detail` cli.py:344, `open_cmd` cli.py:148)
- `/Users/ricardofuentes/Workspaces/Work/Active/Ops/meetings-cli/src/meetings_cli/config.py` (`CONFIG_DIR = ~/.config/meetings-cli/` config.py:4)
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/kg-core/src/kg_core/banner.py` (`render_banner(result, *, max_hits, header)` banner.py:11)
- `/Users/ricardofuentes/Workspaces/Personal/Active/RAG/kg-core/src/kg_core/cli.py` (`--banner/--json` flag idiom kg-core/cli.py:41)

**Additional exploration:**
- Ran: `grep -rn "Console\|Table\|rich\." meetings-cli/src/` — only `cli.py` uses rich. Existing palette: `cyan` (ids/action), `green` (OK), `yellow` (warn), `red` (err), `bold` (heading). No `Panel`, no `Layout`, no `Live`, no progress bars yet — headroom to introduce them without clashing.
- Ran: `grep -rn "banner_max_hits" kg-core/src/` — `policy.py:33` caps banner at 10 hits with per-scope overrides (5 tight, 12 broad). Same idiom applies to live feed: cap surface, page on demand.
- Ran: `ls meetings-cli/` — top-level `summaries/` directory already exists at repo root. Post-meeting digest must land there.
- Ran: `grep -rn "osascript -e\|display notification"` in active workspaces — no existing osascript notification code in user's project tree. Clean introduction, no collision.
- `man osascript` recall: `osascript -e 'display notification "MSG" with title "TITLE" subtitle "SUB" sound name "Tink"'` — macOS-native, zero deps. `terminal-notifier` (brew) is an auto-detected upgrade when present (gives action buttons).

**Existing UX vocab I'm building on:**
- `Console()` + `Console(stderr=True)` split (cli.py:23-24) — diagnostics → stderr, payload → stdout. Live mode honors this: notifications/status to `err`, final digest path to stdout (pipeable).
- Existing color tokens above. New tokens needed: `[magenta]` for KG hits, `[dim]` for muted metadata (timestamps, rrf scores). No collisions.
- kg-core markdown banner format (`## HEADER`, numbered `**title** [kind] (layer, rrf=...)`) — reuse verbatim for briefing "RELATED GOVERNANCE" so output reads continuous with `kg-discover --banner` the user already knows.
- Click `@click.option` + `click.prompt` used throughout cli.py — profile init stays in this idiom; no `questionary`/`InquirerPy` dep.

**My proposal:**

**1. Briefing card mockup** (rendered via `rich.Panel` + nested `Table`, printed to stderr before audio capture starts):

```
$ meetings-cli live --meet-code abc-defg-hij

╭─ MEETING BRIEFING ──────────────────────────── 2026-06-15 14:00 PT ─╮
│ Funding Review — Karla / Risk weekly                                 │
│ meet: abc-defg-hij   organizer: karla@producepay.com                 │
│ profile: ricardo (ops-automation)                                    │
├──────────────────────────────────────────────────────────────────────┤
│ ATTENDEES (4)                                                        │
│   karla@…    R on funding-review SOP   │ A on POL-2024-funding-hold │
│   miguel@…   C on funding-review SOP                                 │
│   ana@…      I on funding-review SOP                                 │
│   ricardo@…  (me)                                                    │
├──────────────────────────────────────────────────────────────────────┤
│ RECENT MEETINGS TOUCHING THIS SOP (last 30d)                         │
│   2026-06-08  Funding review weekly       3 action items, 1 open     │
│   2026-06-01  Risk monthly                2 action items             │
│   2026-05-25  Funding review weekly       1 action item              │
│   ⚠ 3rd touch this month — process-churn signal                      │
├──────────────────────────────────────────────────────────────────────┤
│ RELATED GOVERNANCE (kg-discover, scope=live-briefing, top 5)         │
│   1. POL-2024-funding-hold-threshold  [policy]   (rrf=0.0421)        │
│   2. funding-review                   [process]  (rrf=0.0398)        │
│   3. Anvyl invoice pull               [activity] (rrf=0.0294)        │
│   4. risk-committee-charter           [policy]   (rrf=0.0211)        │
│   5. funding-decision-log             [process]  (rrf=0.0188)        │
├──────────────────────────────────────────────────────────────────────┤
│ OPEN ACTION ITEMS ASSIGNED TO ATTENDEES                              │
│   karla   "Reconcile June advance log w/ Anvyl"  due 2026-06-16 ⚠    │
│   miguel  "Draft hold threshold rev"             due 2026-06-20      │
├──────────────────────────────────────────────────────────────────────┤
│ CONSENT CHECK (per privacy-engineer §1)                              │
│   Meet native recording: [yellow]NOT DETECTED[/yellow]               │
│   Attendees notified externally? Type meeting title to confirm:      │
│   > Funding Review_                                                  │
╰──────────────────────────────────────────────────────────────────────╯
[cyan]capturing[/cyan] BlackHole 2ch → faster-whisper (small, en) … Ctrl-C to stop
```

Each section is `rich.Panel(box=ROUNDED)` with inner `Table(show_header=False, box=None)`. The "RELATED GOVERNANCE" block calls `kg_core.banner.render_banner()` so output reads continuous with `kg-discover --banner`. The CONSENT block folds privacy-engineer's typed-confirmation gate INTO the briefing — friction preserved, but inside content the user already wants to read.

**2. In-meeting notification surface — decision:**

**Primary: macOS desktop notification via `osascript`** (title = "meetings-cli", subtitle = severity tag, body = the 1-line insight, sound only for HIGH). User's eyes are on Meet; a corner banner is the only surface that respects that. No extra deps. `terminal-notifier` is an auto-detected upgrade when present (action buttons → "open digest", "snooze").

**Fallback: single-line `rich.Live` tail in a detached terminal pane** (`meetings-cli live --tail` in tmux split or iTerm tab). Same content, timestamped, with severity glyph. Code exposes a `Notifier` protocol with `MacOsascriptNotifier` and `TerminalTailNotifier` implementations — keeps linux/CI paths clean. Profile knob `notification_surface: osascript | terminal | both`.

Explicitly rejected: menubar app (scope creep — swift/rumps), Slack DM (privacy-engineer killed it + bot-noise toxicity), full-screen rich `Layout` (fights tmux + fights `console.print` from STT loop).

**3. Notification line format + 5 examples**

Format: `[HH:MM] <severity-glyph> <kind-tag> <claim, ≤55 chars> → <action verb if any>`. Per cost-infra-engineer's note that p95 STT lag is ~12s, the `[HH:MM]` timestamp refers to the MEETING moment (not the notification fire time) so lag is legible not jarring. Hard cap 80 chars (osascript truncates ~120, terminal width 80 wraps ugly). Kind-tag vocab fixed at 5: `MANUAL`, `CONFLICT`, `CHURN`, `DUP`, `DECISION` — maps onto kg-retrieval-engineer's 4 detectors (§3 a–d) plus my CHURN signal from briefing. Severity glyphs (ASCII for cross-surface rendering): `·` low, `▲` med, `■` high.

```
[14:23] ▲ MANUAL    Karla pulling Anvyl invoices → sheet  → automate?
[14:31] ■ CONFLICT  Hold-threshold 50k contradicts POL-2024-funding-hold
[14:42] · CHURN     3rd meeting this month on funding-review SOP
[14:55] ▲ DUP       Same reconciliation owned by Risk (RACI) & Ops (here)
[15:02] ■ DECISION  "Pause Advance program" — no policy ref cited
```

Kind-tag drives downstream grouping: digest groups by kind, each line links back to transcript timestamp via markdown anchor.

**4. Severity tiers**

| Tier | Glyph | Surface                                | Sound | Examples                                              |
|------|-------|----------------------------------------|-------|-------------------------------------------------------|
| LOW  | `·`   | terminal tail only (no banner)         | none  | CHURN, weak DUP, extractor conf <0.6                  |
| MED  | `▲`   | terminal tail + desktop banner         | none  | MANUAL automation candidates, DUP work overlap        |
| HIGH | `■`   | terminal tail + desktop banner + sound | Tink  | CONFLICT w/ named policy, DECISION without policy ref |

Threshold mapping is profile-driven (#6) — `automation_focus.themes` boost a kind-tag's severity by +1 tier when insight touches a focus area (uses kg-retrieval-engineer's `profile_boost` field from their §5 scorer). Default LOW unless KG evidence is concrete (named policy/process node in scope, `rrf_score > 0.05` per their §2 math). False-positive fatigue is the kill switch.

**5. Post-meeting digest**

- **Path**: `<meetings-cli-root>/summaries/<YYYY-MM-DD>-<meet-code>-live.md` (`summaries/` directory already exists at repo root — `ls` confirmed). `-live` suffix distinguishes from post-hoc summaries.
- **Format**: markdown. Top = TL;DR (3 bullets). Sections grouped by kind-tag (`## Manual steps`, `## Conflicts`, `## Churn`, `## Duplicates`, `## Decisions`). Each item: `- [HH:MM] claim — [transcript excerpt](path#L42) — [related KG nodes](kg-discover query)`.
- **Auto-open**: NO by default. Print path to stdout (pipeable) + `[green]digest written →[/green]` to stderr. `--open` flag runs `open <path>` (matches `open_cmd` idiom cli.py:148). Users wanting auto-open can shell-alias.
- **Bonus**: also write `<path>.json` with structured insights so `meetings-cli report` can ingest historical insights. Single write at end of meeting, NOT streaming — avoids partial-file weirdness on Ctrl-C. Cost-infra-engineer's "save full 16k budget for one rich post-meeting pass" maps cleanly: the digest IS the rich pass.

**6. Profile init UX**

Interactive prompt via `click.prompt` + `rich.Prompt.ask`. File at `CONFIG_DIR / "profile.yaml"` = `~/.config/meetings-cli/profile.yaml` (config.py:4). Named profiles in `~/.config/meetings-cli/profiles/<name>.yaml`; active profile is a symlink. Schema merges with privacy-engineer's `privacy:` block + kg-retrieval-engineer's `roles:` / `automation_focus:` / `boost_weights:` + cost-infra-engineer's `provider_chain_override` — ONE file, four owners, no duplication.

```
$ meetings-cli profile init

[bold cyan]meetings-cli profile setup[/bold cyan]
This config drives which live-insight signals are surfaced to YOU.
Stored at: ~/.config/meetings-cli/profile.yaml

Profile name (short, lowercase) [ricardo]: ricardo
Display name [Ricardo Fuentes]: Ricardo Fuentes
Work email [ricardo.fuentes@producepay.com]:
Team [ops-automation]: ops-automation
Primary RACI role (concept:role:<slug>) [concept:role:finance-ops]:
Automation focus themes (comma-separated):
  > funding-review, raci-manual-handoff, anvyl-sync, netsuite-entry
Tool keywords that signal manual work:
  > sheet, manual, copy, paste, email, screenshot
KG database path [~/.local/share/concept-kg/concept.db]:
Notification surface [osascript|terminal|both] (osascript):
Cloud STT allowed? [false]:
Cloud LLM allowed (live mode)? [false]:
Provider chain override [auto]:    # e.g. ollama_local_only

[green]✓[/green] profile written → ~/.config/meetings-cli/profiles/ricardo.yaml
[green]✓[/green] symlinked as active profile

Next:
  meetings-cli live consent --accept     # one-time consent ack (privacy)
  meetings-cli profile show              # verify rendered config
```

Final YAML (merges all four engineers' fields):

```yaml
user:
  name: ricardo
  display_name: Ricardo Fuentes
  email: ricardo.fuentes@producepay.com
  team: ops-automation
roles:
  primary: concept:role:finance-ops
  also: [concept:role:ops]
automation_focus:
  themes: [funding-review, raci-manual-handoff, anvyl-sync, netsuite-entry]
  tool_keywords: [sheet, manual, copy, paste, email, screenshot]
  process_keywords: [funding, advance, quick-pay, pre-season, kyc]
boost_weights:
  matches_automation_theme: 0.3
  touches_my_role_activity: 0.2
  recent_meeting_overlap: 0.15
ux:
  notification_surface: osascript      # osascript | terminal | both
  briefing_density: full               # compact | full (auto-compact when console.height<40)
  kg_db: ~/.local/share/concept-kg/concept.db
privacy:
  pii_redaction: high
  cloud_stt_allowed: false
  cloud_llm_allowed: false
  allowed_llm_providers: [ollama]
  audit_log: true
  consent_required: strict
  organization_allowlist: []
  organization_denylist: []
cost:
  provider_chain_override: auto        # auto | ollama_local_only | gemini_fallback
  insight_cadence_seconds: 120         # auto-throttle to 300 if projected cost >$0.10/meeting
```

`profile show` renders this as a small rich `Table` for verification. `profile edit` opens `$EDITOR`. Validation via pydantic — invalid YAML prints rich-formatted errors pointing at the offending line, not a stack trace.

**7. Profile switching**

Two paths, both supported:
- **Persistent**: `meetings-cli profile switch alice` — flips symlink `~/.config/meetings-cli/profile.yaml -> profiles/alice.yaml`. Echoes `[green]active profile: alice[/green]`. Idempotent.
- **One-shot**: `MEETINGS_CLI_PROFILE=alice meetings-cli live ...` — env var wins over symlink for this invocation. Useful for testing teammates' heuristics without flipping state.

`meetings-cli profile list` lists all `profiles/*.yaml` with a `*` next to the active one. New teammates run `meetings-cli profile init` first after cloning; nothing in the repo hardcodes Ricardo. The `email` field is the matcher for "is this attendee me?".

**Tensions:**
- **Notification surface vs screen-sharing leak**: osascript banners display redacted-ish text on screen — during a Meet screen-share this LEAKS into the recording. Mitigation: `--no-desktop-notif` flag + auto-suppress when Meet is screen-sharing (poll active-screen-share state via `osascript`; needs verification). Privacy-engineer should ratify; banner content is already post-Stage-B redaction so it should be acceptable.
- **Briefing density vs glance-ability**: dense pre-meeting briefing is correct, but on small terminals the ⚠ churn warning scrolls off. `briefing_density: compact | full` profile knob; auto-downgrade to compact when `console.height < 40`.
- **Profile YAML hand-edit vs init wizard**: teammates WILL hand-edit. Pydantic validation must print rich errors pointing at offending lines, not stack traces.
- **`summaries/` vs `~/.local/share/`**: writing digest to `summaries/` (repo-local) means git-tracked unless gitignored. Good for grep-across-meetings, but markdowns contain redacted-but-still-sensitive content. Default-gitignored with explicit `git add -f` opt-in. Privacy-engineer should weigh in on whether repo-local-gitignored is acceptable vs forcing `~/.local/share/meetings-cli/summaries/`.
- **Kind-tag vocabulary lock-in**: 5-tag vocab (MANUAL/CONFLICT/CHURN/DUP/DECISION) maps onto kg-retrieval-engineer's 4 detectors + my briefing-derived CHURN. Adding a 6th later breaks markdown anchor links in past digests — commit to ≤5 and merge edges.
- **With privacy-engineer**: their typed-confirmation gate is FOLDED INTO the briefing's CONSENT section. Friction preserved; UX cost amortized against value the user already wanted. Net friction unchanged, net usability up.
- **With kg-retrieval-engineer**: their `profile_boost` scorer plugs cleanly into severity tier logic — boost > 0.15 promotes by one tier. Their schema and mine merge into the same YAML.
- **With cost-infra-engineer**: their 12s p95 lag justified the meeting-clock timestamp in notification format. Their `insight_cadence_seconds` knob lives in my YAML's `cost:` block; cadence auto-throttle from 120s→300s when provider chain cost projects above $0.10/meeting prevents budget surprise.

---

### Realtime Engineer — Opening Statement

**Files I was told to read:**
- `meetings-cli/blackboards/live-insights/context-summary.md` — orchestrator pass. Q1 in the open-questions table is mine. `context-summary.md:77-78` says "Streaming whisper (faster-whisper Python lib, or whisper.cpp with `--step --length` flags) is NOT used yet."
- `meetings-cli/blackboards/live-insights/discussion-round-1.md` — colleagues posted their openings; I append mine. Their proposals reference my pipeline choices but don't pin them down.
- `meetings-cli/src/meetings_cli/cli.py:75-78` — Click group, no `live` command. Existing commands route through `_collect()` (Google APIs); `live` will not use that path.
- `meetings-cli/src/meetings_cli/transcribe.py:56-83` — `run_whisper()` shells out to `whisper-cli` with `-f <wav> -otxt -of <prefix>`. Blocking on a finished file. `whisper-cli` does NOT support `--step/--length` per its `--help` (verified below).
- `meetings-cli/src/meetings_cli/config.py:8-16` — Cache dirs under `~/.cache/meetings-cli/`. `WHISPER_BIN = "whisper-cli"` (line 16), `WHISPER_MODEL = MODELS_DIR / "ggml-small.bin"` (line 15). No `LIVE_DIR`, no `PROFILE_PATH`, no `EVENTS_LOG`.
- `meetings-cli/pyproject.toml:9-17` — Python >=3.13. Deps: google-api-python-client, click, rich, python-dateutil. Zero audio deps.

**Additional files I found by exploring:**
- Ran: `grep -rn "subprocess\|whisper\|ffmpeg" src/`. Found `transcribe.py:46-52` (ffmpeg blocking) and `analyze.py:63-149` (3 more ffmpeg subprocess.run blocking calls). Zero async/threading code (`grep -rn "async\|asyncio\|threading\|queue\."` returned empty in `src/`). `live` is the first long-running concurrent process — architectural inflection.
- Ran: `ls /opt/homebrew/bin/ | grep whisper`. Found: `whisper-cli`, `whisper-stream`, `whisper-server`, `whisper-vad-speech-segments`, `whisper-bench`, `whisper-command`, `whisper-quantize`, `whisper-talk-llama`, `whisper-lsp`. `brew list whisper-cpp` confirms version `1.8.4` with `/opt/homebrew/Cellar/whisper-cpp/1.8.4/bin/whisper-stream` already on disk. **No new install required for streaming STT.**
- Ran: `whisper-stream --help`. Real output: `--step N [3000]` (ms), `--length N [10000]` (ms), `--keep N [200]` (cross-chunk carry), `--capture ID [-1]` (SDL device id), `--vad-thold N [0.60]`, `--keep-context [false]`, `-m FNAME`, `-l LANG [en]`. Mic capture is built-in via SDL — no ffmpeg pipe needed.
- Ran: `whisper-cli --help`. Confirms `whisper-cli` does NOT have `--step/--length/--capture` flags. The streaming binary is `whisper-stream`, a distinct executable. The context-summary's framing ("whisper.cpp with `--step --length`") conflates the two — important correction.
- Ran: `grep -rn "faster-whisper\|pywhispercpp\|sounddevice\|pyaudio" ~/Workspaces`. Found: only `Personal/Experimental/hand_pose_project/uv.lock:476,839-850` ships `sounddevice 0.5.2`. No `faster-whisper`, no `pywhispercpp`, no `pyaudio` anywhere. Adding any of them is a real new burden.
- Ran: `system_profiler SPAudioDataType`. **BlackHole is NOT installed.** Visible devices: MacBook Pro Microphone (built-in, 48kHz mono), MacBook Pro Speakers, "Rfl Microphone" (third-party, 48kHz mono). User must install BlackHole-2ch + create a Multi-Output Device in Audio MIDI Setup before `live` can capture Meet/Zoom output. This is a hard prereq — README must document it.
- Ran: `ls meetings-cli/` (no `tests/`). Confirms orchestrator's note: no test scaffold exists. `live` ships untested unless we add one.

**My evidence-based findings:**
1. The asymmetry between the existing pipeline (`transcribe.py:79` blocking `subprocess.run`) and `live` (must stream stdout from a long-lived child) is real. Minimum viable: spawn `whisper-stream` as a subprocess, read its stdout via a reader thread or `asyncio.create_subprocess_exec`, and push lines into a `queue.Queue`. Zero precedent in this codebase for either pattern — must commit to one.
2. Two credible local STT options: **(a)** `whisper-stream` subprocess — reuses `ggml-small.bin` already at `config.py:15`, BLAS+Metal backends auto-load (proven by every whisper-cli invocation banner: "loaded MTL backend ... GPU name: MTL0 (Apple M2 Pro), recommendedMaxWorkingSetSize 11453.25 MB"). **(b)** `faster-whisper` Python lib + `sounddevice` — in-process chunk control, but adds CTranslate2, a second model download (faster-whisper uses its own format, not ggml), and a GIL contention point with the LLM summarizer. Option (a) wins on dependency parsimony and model reuse.
3. `whisper-stream` ships built-in VAD (`--vad-thold 0.60`) and `--keep-context` for cross-chunk continuity. We don't need to bolt webrtcvad or Silero on top for v1.
4. K1 raw-ban: `whisper-stream` stdout text must NEVER reach `ConceptKGStore`. Pipeline: stdout → append-only JSONL on disk (recovery) → every N seconds a summarizer LLM (`gpt-oss:120b-cloud` per `context-summary.md:53`) produces structured chunk-summary JSON → ONLY that JSON crosses into `store_concepts(..., provenance="live", session_id=...)`. Raw stays local.
5. Diarization: `whisper-cli`'s `-di` works on stereo files only; `-tdrz` (tinydiarize) needs a different model AND doesn't apply to `whisper-stream`'s mono mic feed. Real diarization for a single-mic mix needs `pyannote.audio` (HF token + heavy deps). That's v2.

**My proposal:**
1. **Audio capture**: Use `whisper-stream --capture <id>` directly. NO `sounddevice`, NO ffmpeg pipe. Evidence: `whisper-stream --help` confirms native SDL mic capture; `pyproject.toml:9-17` shows zero audio deps and we want to stay minimal. Add `meetings-cli live --list-devices` which shells `whisper-stream --capture 999 2>&1` (invalid id forces SDL to dump the device table), parses lines like `Capture device #N: 'BlackHole 2ch'`, and prints them. User stores the chosen id in `profile.yaml` under `audio.capture_device_id`. For Meet/Zoom audio: user installs BlackHole-2ch, creates a Multi-Output Device routing system audio to both speakers and BlackHole, then `live --list-devices` will show "BlackHole 2ch" — no hardcoding.
2. **STT engine**: Keep whisper.cpp via the `whisper-stream` binary. Reuse `WHISPER_MODEL` from `config.py:15` (`ggml-small.bin`, already downloaded). Flags: `--step 3000 --length 10000 --keep 200 --keep-context --vad-thold 0.60 -m $WHISPER_MODEL -l auto`. Update every 3s with 10s acoustic context → ~3.3s end-to-end latency on M2 Pro. Reject `faster-whisper`: adds CTranslate2 + second model download + GIL contention. Reject `pywhispercpp`: would load the same model twice if any post-hoc transcode runs concurrently.
3. **Rolling buffer + K1 compliance**: Extend `config.py` with `LIVE_DIR = CACHE_DIR / "live"` and per-session subdir `LIVE_DIR / <session_id>/` holding `transcript.jsonl` (append-only, schema `{t_meeting_clock, t_wall, text, vad_confidence}`). A background task ticks every 180s (cadence configurable in profile per UX engineer's `cost.insight_cadence_seconds`), reads new JSONL lines, runs Presidio redaction (`ConceptKG/src/conceptkg/redact.py:135`), and calls summarizer LLM with a prompt returning strict JSON `{decisions[], actions[], manual_steps[], mentions[]}`. Only that JSON crosses into `store_concepts(..., provenance="live")`. `transcript.jsonl` NEVER passes to extractors — it exists only for crash recovery and post-meeting human review.
4. **Crash recovery**: `transcript.jsonl` is append-only source of truth, `fsync` after each whisper-stream stdout line. On `live` start, write `session.json` (start_time, profile snapshot, device id, model path) atomically (write-temp-then-rename). `summaries.jsonl` holds emitted summaries with their JSONL line-range provenance (`line_lo`, `line_hi`). On laptop crash mid-meeting: `meetings-cli live --resume <session_id>` replays unsummarized JSONL tail through the summarizer, then resumes capture. No in-memory-only state. Files live under `~/.cache/meetings-cli/live/<session>/` (FileVault-encrypted by default on macOS).
5. **Speaker diarization**: **Punt to v2.** v1 ships a "speaker tagging" TUI: when a summary chunk fires, the rich-table notification (per UX engineer's pane design) includes a one-keystroke prompt `[1]me [2..N]<calendar attendees> [0]other [s]skip` populated from `cli.py:_collect()`'s `participants` list. That gives RACI attribution in O(N_chunks) keystrokes (~5/meeting at 180s cadence × 15min). v2 adds pyannote when we have time. Until then, RACI edges write `speaker_attributed_by="manual"` provenance flag so downstream consumers can filter low-confidence attributions.

**Tensions I want the moderator to resolve:**
- **vs Privacy engineer**: I propose `transcript.jsonl` lives on disk (post-redaction) for crash recovery. Privacy engineer (per their section in this discussion) wants strict typed-confirmation consent + likely wants redaction BEFORE write. My counter: redact-before-write kills the "raw recovery" property (Presidio cross-chunk boundaries are a real risk per `context-summary.md:94`). Compromise: write raw to `transcript.jsonl` only when profile's `recovery.enable_raw_buffer = true` (off by default for shared profiles), and rotate-purge after 24h. Moderator must decide the default.
- **vs Cost/infra engineer**: I lock local `whisper-stream` + local Ollama summarizer. Cost engineer's 12s p95 lag estimate (cited at line 638) assumes a cloud chain. Going fully local on M2 Pro should beat that — but I haven't benchmarked. Moderator should accept: ship local v1, instrument `wall_time` for each summary cycle, revisit cloud STT if we measure summarizer p95 > 10s. Don't pre-optimize for a cost I haven't measured.
- **vs UX engineer**: I require a speaker-tagging keystroke each chunk. UX's "ambient assistant" framing (per their profile YAML at ~line 620) may treat keystroke prompts as friction. My counter: K1 #1 failure mode is misattribution; one keystroke per 180s is acceptable friction for correct RACI. UX should fold the prompt into the existing notification surface — not a separate pane.
- **vs KG retrieval engineer**: I want to write summary JSON only — not raw quotes — to `store_concepts`. KG engineer likely wants `mention.evidence` to carry the source quote for discovery banner rendering. My counter: store `(session_id, line_lo, line_hi)` as opaque provenance pointer; raw text stays local; KG holds only the reference. Moderator must rule whether reference-only satisfies the discovery UX or if we need a redacted-quote field.

---

### Moderator — Synthesis & Sprint Plan

**Files I re-checked to arbitrate claims:**
- `discussion-round-1.md` (all 6 specialists)
- `context-summary.md` (lines 24, 77–82, 94)
- Cross-referenced: `transcribe.py:56-83`, `config.py:8-16`, `redact.py:135-148`, `pipeline.py:196-266`, `discovery.py:113-231`, `llm.py:19-199`.

## Reality-check rejections

1. **Context-summary line 24 claims `provenance=live` is a supported field. KG-retrieval grep at line 122 proves it is NOT — `grep -rn "provenance" ConceptKG/src/` returns nothing.** Resolution: Realtime engineer's proposal #3 (write `provenance="live"` via `store_concepts`) is REJECTED as written. Use existing `metadata.source_kind='live_meeting'` field on `ExtractedConcept` (pipeline.py:213) plus a new `metadata.source_artifact_id='live-<session-id>'` discriminator. This requires zero kg-core schema change. Adding a true `provenance` field is deferred to a ConceptKG PR.

2. **Orchestrator brief said "Karla pulls invoices from Anvyl, RACI shows Risk owns" (context-summary.md:30). Ops domain expert verified at line 336: Karla is `MEMBER_OF concept:finops`, NOT Risk. Anvyl is NOT in the KG at all (line 337).** Resolution: The poster-child headline cannot fire in v1 as specified. Two of three components (Anvyl entity, Risk attribution) are wrong. v1 ships ops insight #1 (briefing), #2 (handoff regex), #4 (post-meeting churn counter). Insights #3 (RACI conflict) and #5 (policy conflict) wait on KG enrichment PRs.

3. **Realtime claims `whisper-stream` (line 654-655) is the path. Cost-infra claims `faster-whisper small.en int8` for 5-7x realtime (line 293).** Resolution: REALTIME WINS for v1. Evidence: `whisper-stream` binary already on disk at `/opt/homebrew/Cellar/whisper-cpp/1.8.4/bin/whisper-stream`, model `ggml-small.bin` already at `config.py:15`, zero new Python deps. Cost-infra's 8s p50 budget gets re-validated against actual `whisper-stream` measurements, not faster-whisper math. If `whisper-stream` exceeds 10s p95 in measurement, faster-whisper is the documented escape hatch — but not the v1 default.

4. **Privacy demands `transcript.jsonl` is redacted-before-write. Realtime demands raw on disk for crash recovery (line 671, 676).** Resolution: Privacy wins. The raw rolling buffer NEVER reaches disk past 60s. `transcript.jsonl` is post-Presidio-Stage-A text only. Crash recovery replays from redacted JSONL; if cross-chunk PII was missed in Stage A, it stays missed — that's already covered by Stage B running on summaries. No `recovery.enable_raw_buffer` flag in v1.

5. **Orchestrator memory claim "431 bridges from meeting concepts → governance" (context-summary.md:68). Ops verified at line 333: bridges table has only 15 rows, all type `ALIASES`.** Resolution: PR-BW backfill is incomplete or never ran on ops-weekly-sync. Treat bridges as effectively empty for v1 design. Insight detectors that require bridges (kg-retrieval §3b policy-conflict via bridges) are gated behind a `bridges_populated` precondition check that defaults insights off if `SELECT COUNT(*) FROM bridges < 100`. Backfill is a parallel-track PR (not blocking).

6. **UX engineer proposes osascript desktop notifications as primary (line 512). Ops domain expert is hard-against anything beyond terminal (line 437).** Resolution: Ops wins for v1. Default `notification_surface: terminal`. osascript ships as code but is OFF by default. The cost of one false-positive desktop banner while screen-sharing > the cost of glance-friction. UX's `--no-desktop-notif` becomes the default; opt-in via profile flag after 10 zero-FP meetings.

7. **Cost-infra proposed `live.toml` for resource ceilings (line 302). UX merged everything into one `profile.yaml`.** Resolution: One file. `~/.config/meetings-cli/profile.yaml`. The `cost:` block holds caps. No `live.toml`.

## Consensus achieved on

1. **`whisper-stream` subprocess for STT.** Locked. Realtime, KG-retrieval, Privacy, Cost all agree. Reuses existing model. No new audio deps.
2. **K1 raw-ban honored via two-stage Presidio.** Stage A on every rolling window before LLM, Stage B on summary before KG write. Both stages share a singleton `Redactor` warmed at session start. `ORGANIZATION` added to `DEFAULT_ENTITIES` (redact.py:138). Privacy + Realtime + KG-retrieval aligned.
3. **`source_kind='live_meeting'` discriminator** (NOT a new `provenance` field) added to `ExtractedConcept` metadata at pipeline.py:213.
4. **One profile file at `~/.config/meetings-cli/profile.yaml`** with four owned sub-blocks (`privacy:`, `roles:`/`automation_focus:`/`boost_weights:`, `cost:`, `ux:`). Per-team overrides via named profiles + symlink.
5. **Local-only LLM in v1** (`allowed_llm_providers: [ollama]`, default `gpt-oss:120b-cloud`). Cloud STT is default-deny (Options E/F off). Cloud LLM gated by profile flag with `cloud_llm_allowed: false` default.
6. **5 fixed kind-tags**: `MANUAL`, `CONFLICT`, `CHURN`, `DUP`, `DECISION`. Vocabulary frozen — adding tags later breaks markdown anchor links.
7. **Hard cap: 5 insights per meeting**, terminal-only surface, 10-min entity cooldown, false-positive fatigue is the kill switch.
8. **Briefing card folds the consent confirmation** into one Panel — friction preserved, attention amortized.
9. **Audit log mandatory + tamper-evident** at `~/.local/share/meetings-cli/audit/<session>.jsonl` with prev_sha256 chain. Cannot be disabled via profile.
10. **Insight cadence default 180s** (compromise between cost-infra's 120s and 300s) — auto-throttles to 300s when cloud provider projected cost > $0.10/meeting.
11. **Post-meeting digest** at `summaries/<YYYY-MM-DD>-<meet-code>-live.md` (gitignored by default), JSON sidecar for `meetings-cli report` ingestion.
12. **KG holds only redacted summary text + `(session_id, line_lo, line_hi)` pointer** — not raw quotes. Realtime's reference-only model wins.

## Open tensions requiring user decision

1. **Briefing edge-expansion location.** Option A = build `briefing.py` inside meetings-cli with direct sqlite queries (ships now, locks coupling). Option B = add `discover_with_expansion()` to kg-core (slower, cleaner, scope creep). Tradeoff: A is 1-2 days; B is 1 week + cross-repo PR. **Recommendation: A for v1, with the explicit understanding that we migrate to B once we know which edges we actually traverse in production.** Ricardo confirms.

2. **Speaker tagging keystroke prompt.** Realtime's #5 proposes a one-keystroke `[1]me [2..N]<attendees>` prompt per insight chunk (~5 keystrokes per meeting). UX engineer flagged this as friction. Tradeoff: friction vs. correct RACI attribution. **Recommendation: Ship it. Keystroke fires only when an insight WOULD emit and speaker is ambiguous (no diarization match). At ~5/meeting it is cheap; misattributed RACI insights are corrosive.** Ricardo confirms or vetoes.

3. **Digest file location.** UX wants `<repo>/summaries/<date>-live.md` (gitignored). Privacy is uneasy because markdowns contain redacted-but-still-sensitive context. Alternative: `~/.local/share/meetings-cli/summaries/<date>-live.md` (outside repo entirely). Tradeoff: grep-across-meetings convenience vs. accidental `git add -f` leak risk. **Recommendation: repo-local with hard gitignore + pre-commit hook that blocks any commit including `summaries/*-live.*`.** Ricardo confirms.

4. **BlackHole prerequisite.** Realtime verified BlackHole is NOT installed on Ricardo's machine (line 658). Either (a) `meetings-cli live setup-audio` automates the BlackHole + Multi-Output Device install with `brew install blackhole-2ch` + AppleScript Audio MIDI calls, or (b) README documents manual steps and `live` refuses to start without device detection. Tradeoff: automation effort vs. one-time manual setup. **Recommendation: (b) for v1 — manual setup, clear README, `--list-devices` to verify.** Ricardo confirms.

5. **Insight precision floor before promotion to MED severity.** Ops insists on ≥0.85 precision on hand-audit over ≥5 historical transcripts before any insight type moves from LOW (log-only) to MED (terminal banner). Tradeoff: slower rollout vs. trust preservation. **Recommendation: Adopt the 0.85 floor as policy. v1 ships with insight #1 (briefing, no FP risk) and #2 (handoff regex) at MED; #4 (churn, post-meeting) at LOW; #3, #5 off entirely until audited.** Ricardo confirms.

## Architecture decision

**New module: `meetings_cli/live/`** — owns the entire live pipeline. Subdirs/modules: `capture.py` (whisper-stream subprocess + stdout reader), `buffer.py` (rolling JSONL, post-Stage-A text only), `summarize.py` (N-second LLM cycle producing structured JSON), `insights.py` (5 detectors: BRIEFING, MANUAL, CONFLICT, CHURN, DUP, DECISION), `briefing.py` (pre-meeting RACI fanout via direct sqlite — Option A above), `scorer.py` (profile_boost on DiscoveryResult.hits), `notifier.py` (Notifier protocol with TerminalTail default + osascript adapter), `consent.py` (per-session typed confirm + Meet recording probe), `audit.py` (append-only tamper-evident JSONL). New CLI command `meetings-cli live` in `cli.py`. Profile loader `meetings_cli/profile.py` (pydantic schema validation, symlink + env-var resolution).

**Extended in ConceptKG**: `redact.py` — add `ORGANIZATION` to `DEFAULT_ENTITIES` (line 138), expose `analyze_window(text, prev_overlap_text)` to support cross-chunk overlap. `extract/pipeline.py:213` — add `source_kind='live_meeting'` discriminator to metadata. `extract/llm.py:65` — add `live_mode=True` path that caps Ollama `num_predict` at 2048 (not 16384) AND wraps urlopen with 15s wall-clock timeout (currently 300s — would block live loop for 5 min on stuck call).

**Extended in kg-core**: `policy.py` — add `live-briefing` and `live-insight` scope policies in `~/.local/share/concept-kg/policy.yaml`. `discovery.py:113` — accept caller-provided `cache` argument (1800s TTL, 1024 entries for live mode) without mutating `_DEFAULT_CACHE`. Add `L1Cache.invalidate_by_tag(tag)` method. Add `discover(..., cache_only=True)` flag for hot-path peek.

**Profile config location**: `~/.config/meetings-cli/profile.yaml` (active, symlink). Named profiles in `~/.config/meetings-cli/profiles/<name>.yaml`. Per-invocation override via `MEETINGS_CLI_PROFILE=<name>` env var. Validation via pydantic; rich-formatted error pointing at offending line on invalid YAML.

**Data flow:**
```
Meet/Zoom audio (Chrome)
        ↓ [BlackHole-2ch Multi-Output]
  whisper-stream --capture <id> --step 3000 --length 10000 --keep-context
        ↓ stdout (raw text, in-memory only)
  capture.py reader thread → Presidio Stage A (redactor singleton)
        ↓ redacted text
  buffer.py → ~/.cache/meetings-cli/live/<session>/transcript.jsonl (fsync)
        ↓ every 180s rolling window
  summarize.py → Ollama gpt-oss:120b-cloud (max_tokens=2048, 15s timeout)
        ↓ structured JSON {decisions[], actions[], manual_steps[], mentions[]}
  Presidio Stage B (summary text)
        ↓ post-Stage-B JSON
  insights.py — 5 detectors run in parallel:
   ├─ MANUAL  (regex + KG USES_TOOL match)
   ├─ CONFLICT (kg-discover policy hits, gated on bridges_populated)
   ├─ CHURN   (post-meeting counter, NOT live)
   ├─ DUP     (kg-discover + role-set disjoint check)
   └─ DECISION (TEMPORAL_SUCCESSOR_OF walk for contradictions)
        ↓ filtered by profile boost > 0.15, severity tier, rate limit (5/meeting, 10min cooldown)
  notifier.py → terminal tail (rich.Live single-line, default)
                   ↓ also
  store_concepts(metadata.source_kind='live_meeting', source_artifact_id=session_id)
        ↓ at meeting end
  digest.py → summaries/<date>-<meet-code>-live.md + .json sidecar
  audit.py logs every privacy-relevant event (Merkle-chained) throughout
```

## Profile schema (locked)

```yaml
# ~/.config/meetings-cli/profile.yaml
# Active profile (symlink). Per-team templates live in profiles/<name>.yaml.

user:
  name: ricardo
  display_name: Ricardo Fuentes
  email: ricardo.fuentes@producepay.com
  team: ops-automation              # risk | treasury | collections-ops | finops | ops-automation | csm | accounting

roles:
  primary: concept:role:finance-ops
  also: [concept:role:ops, concept:role:operations]

process_ownership:                  # processes the user is A or R on; bumps insight relevance
  - concept:subprocess:netsuite-customer-creation
  - concept:subprocess:facility-update-sop

automation_focus:
  themes: [funding-review, raci-manual-handoff, anvyl-sync, netsuite-entry]
  tool_keywords: [sheet, manual, copy, paste, email, screenshot, anvyl, netsuite, smartsheets, retool]
  process_keywords: [funding, advance, quick-pay, pre-season, kyc]

boost_weights:
  matches_automation_theme: 0.30
  touches_my_role_activity: 0.20
  recent_meeting_overlap: 0.15

mute_topics: [capital-markets, legal-package]

insight_filters:
  enable_briefing: true
  enable_manual_handoff: true       # MED severity once precision >= 0.85
  enable_raci_conflict: false       # off until bridges_populated AND audited
  enable_process_churn: true        # post-meeting only, LOW severity
  enable_policy_conflict: false     # off until audited

ux:
  notification_surface: terminal    # terminal | osascript | both (terminal-only default v1)
  briefing_density: full            # full | compact (auto-compact when console.height<40)
  kg_db: ~/.local/share/concept-kg/concept.db
  rate_limit_per_meeting: 5
  cooldown_seconds_per_entity: 600

privacy:
  pii_redaction: high               # high adds ORGANIZATION + GPE + DATE_TIME to DEFAULT_ENTITIES
  cloud_stt_allowed: false          # categorical default-deny
  cloud_llm_allowed: false          # live mode is local-only; post-hoc may differ
  allowed_llm_providers: [ollama]
  audit_log: true                   # cannot be disabled
  consent_required: strict          # strict | acknowledged
  organization_allowlist:           # internal tool names un-redacted in summaries
    [Anvyl, NetSuite, Salesforce, Smartsheets, Modern Treasury, Retool, TMS, CMS, LMS, Nanonets, bedrock]
  organization_denylist: []         # customer/grower names always redacted

cost:
  cost_profile: cheap               # cheap | balanced | cloud-pro
  insight_cadence_seconds: 180      # auto-throttles to 300s if projected $/meeting > 0.10
  max_tokens_per_cycle: 2048        # cap; post-meeting digest keeps 16384 budget
  cycle_wall_timeout_seconds: 15    # overrides 300s urlopen default in llm.py:71
  provider_chain_override: auto     # auto | ollama_local_only | gemini_fallback
  cpu_threads_whisper: 6            # leaves 2 perf cores for Chrome
  ram_soft_cap_gb: 4
  ram_hard_cap_gb: 6
  disk_audio_cap_mb: 500

audio:
  capture_device_id: null           # set by `meetings-cli live --list-devices` then `profile edit`
  capture_device_name: null         # e.g. "BlackHole 2ch"

# Per-user override at ~/.config/meetings-cli/profile.local.yaml (gitignored).
```

## Sprint-ready issue list

Ordered by dependency. First three are unblocked; everything else has explicit `Dependencies` fields.

### Issue #1: Profile loader + pydantic schema + `profile init/show/edit/list/switch` CLI
**Scope:** Implement `meetings_cli/profile.py` with full pydantic schema matching the locked YAML above. CLI subgroup `meetings-cli profile {init, show, edit, list, switch}`. Symlink + env-var resolution. Rich-formatted validation errors.
**Files:** new `src/meetings_cli/profile.py`; extend `src/meetings_cli/cli.py` (add `profile` subgroup); update `pyproject.toml` (add `pydantic>=2`, `pyyaml`).
**Acceptance:** `meetings-cli profile init` produces a valid YAML; `profile show` renders a rich Table; `profile switch <name>` flips symlink idempotently; invalid YAML prints line-pointed errors not stack traces; `MEETINGS_CLI_PROFILE=foo meetings-cli ...` overrides symlink.
**Dependencies:** none — UNBLOCKED, ship first.
**Effort:** M
**Owner-domain:** UX engineer

### Issue #2: Consent layer (`meetings-cli live consent` + per-session typed confirm + Meet probe)
**Scope:** Implement `meetings_cli/live/consent.py`. One-time written acknowledgment writing `~/.config/meetings-cli/consent.json` (timestamp + git rev). Per-session interactive typed-confirm of meeting title (folds into the briefing Panel per UX). Chrome accessibility tree poll for `[aria-label*="Recording"]`. Hard warning + REFUSE default if Meet native recording NOT detected.
**Files:** new `src/meetings_cli/live/consent.py`; extend `src/meetings_cli/cli.py` with `live consent --accept`.
**Acceptance:** `live consent --accept` writes signed token; `live` refuses without token; per-session confirm requires typing meeting title; Meet-recording probe returns boolean; REFUSE is the default answer.
**Dependencies:** #1.
**Effort:** M
**Owner-domain:** Privacy engineer

### Issue #3: ConceptKG redactor extensions (Stage A/B singleton, `ORGANIZATION`, overlap window API)
**Scope:** In ConceptKG repo: add `ORGANIZATION` to `DEFAULT_ENTITIES` at `redact.py:138`; expose `analyze_window(text, prev_overlap_text)` for cross-chunk overlap; ensure singleton `Redactor` is process-safe and spaCy model loads once. Extend `tests/test_k3_audit.py` to cover streaming-chunk regime (5s chunks with 30-token overlap).
**Files:** `ConceptKG/src/conceptkg/redact.py`, `ConceptKG/tests/test_k3_audit.py`, `ConceptKG/tests/test_redact.py`.
**Acceptance:** K3 zero-leak holds on 100 cross-chunk PII test cases; `analyze_window` returns same redaction as bulk for the overlap text; benchmark <100ms per re-analyze.
**Dependencies:** none (cross-repo, can run in parallel with #1, #2) — UNBLOCKED.
**Effort:** M
**Owner-domain:** Privacy engineer

### Issue #4: Audio capture via `whisper-stream` subprocess + `--list-devices`
**Scope:** Implement `meetings_cli/live/capture.py`. Spawn `whisper-stream --capture <id> --step 3000 --length 10000 --keep 200 --keep-context --vad-thold 0.60 -m $WHISPER_MODEL -l auto` via `asyncio.create_subprocess_exec`. Stdout reader pushes lines into `asyncio.Queue`. `meetings-cli live --list-devices` parses SDL device dump.
**Files:** new `src/meetings_cli/live/capture.py`; extend `src/meetings_cli/config.py` with `LIVE_DIR = CACHE_DIR / "live"`.
**Acceptance:** `--list-devices` prints device table; capture produces stdout lines on real mic; process terminates cleanly on SIGINT; restart-safe.
**Dependencies:** #1 (reads `audio.capture_device_id` from profile).
**Effort:** M
**Owner-domain:** Realtime engineer

### Issue #5: Rolling buffer + Stage A redaction + crash recovery
**Scope:** Implement `meetings_cli/live/buffer.py`. Consume capture queue, run Stage A Presidio on overlap window, append redacted JSONL `{t_meeting_clock, t_wall, text, vad_confidence}` to `~/.cache/meetings-cli/live/<session>/transcript.jsonl` with fsync. Audio chunks written to `audio/` subdir mode 0700, shredded ≤30s after STT. `--resume <session>` replays unsummarized tail.
**Files:** new `src/meetings_cli/live/buffer.py`; new `src/meetings_cli/live/session.py` (session_id, atomic `session.json`).
**Acceptance:** kill -9 mid-session leaves recoverable JSONL; resume replays correctly; audio dir is 0700, files 0600, shredded within 30s; raw audio NEVER persists past 60s rolling window.
**Dependencies:** #3, #4.
**Effort:** L
**Owner-domain:** Realtime engineer + Privacy engineer

### Issue #6: Audit log (tamper-evident JSONL with Merkle chain)
**Scope:** Implement `meetings_cli/live/audit.py`. Append-only `~/.local/share/meetings-cli/audit/<session>.jsonl` mode 0600. Each record carries `prev_sha256` of previous line. Emit `<session>.sig` on session close (ephemeral key). 90-day rotation. Records: `stt_chunk`, `llm_call`, `redaction`, `kg_write`, `consent`.
**Files:** new `src/meetings_cli/live/audit.py`.
**Acceptance:** chain validates on full session; tampered line detected; 0600 perms enforced; cannot be disabled via profile.
**Dependencies:** #1.
**Effort:** S
**Owner-domain:** Privacy engineer

### Issue #7: Pre-meeting briefing card + RACI fanout (direct sqlite, Option A)
**Scope:** Implement `meetings_cli/live/briefing.py`. Resolve attendees (from `sources/calendar.py`) → person concepts → RACI roles (via roster mapping in profile, no person→role edges exist). Edge fanout `ACCOUNTABLE_BY` / `RESPONSIBLE_BY` → activities → `PART_OF` / `HAS_SOP` / `USES_TOOL`. Call `kg_core.discover()` with `scope_policy='live-briefing'`. Render via `rich.Panel` per UX mockup. Embeds consent typed-confirm.
**Files:** new `src/meetings_cli/live/briefing.py`; extend `policy.yaml` in concept-kg with `live-briefing` scope; new `src/meetings_cli/team_roster.yaml` (optional email→role map).
**Acceptance:** `live --briefing-only` prints the panel; works for a real meeting on Ricardo's calendar; falls back to "attendee not in roster" silently when KG lookup fails.
**Dependencies:** #1, #2.
**Effort:** L
**Owner-domain:** KG retrieval engineer + UX engineer

### Issue #8: kg-core extensions (live-insight scope policy, cache injection, `invalidate_by_tag`)
**Scope:** In kg-core repo: add `live-briefing` + `live-insight` scope policies. Accept `cache=L1Cache(...)` argument in `discover()` without mutating global default. Add `L1Cache.invalidate_by_tag(tag)`. Add `discover(..., cache_only=True)` for non-blocking peek.
**Files:** `kg-core/src/kg_core/discovery.py`, `kg-core/src/kg_core/policy.py`, `kg-core/policy.yaml`, kg-core tests.
**Acceptance:** new policies load; injected cache used; tag invalidation removes only affected keys; `cache_only=True` returns immediately on miss.
**Dependencies:** none (cross-repo, parallelizable) — UNBLOCKED.
**Effort:** M
**Owner-domain:** KG retrieval engineer

### Issue #9: Summarizer LLM cycle + Stage B redaction + structured JSON
**Scope:** Implement `meetings_cli/live/summarize.py`. Every `cost.insight_cadence_seconds` (default 180s), read new JSONL lines, build rolling window, call Ollama `gpt-oss:120b-cloud` with prompt returning strict JSON `{decisions[], actions[], manual_steps[], mentions[]}`. Cap `max_tokens=2048`. 15s wall-clock timeout (override llm.py:71). Run Stage B Presidio on summary text. Provider chain respects `cloud_llm_allowed` and `allowed_llm_providers`.
**Files:** new `src/meetings_cli/live/summarize.py`; new prompt in `ConceptKG/src/conceptkg/extract/prompts.py` (LIVE_SUMMARY_PROMPT); extend `ConceptKG/src/conceptkg/extract/llm.py:65` with `live_mode=True` path capping `num_predict` and wrapping urlopen with 15s timeout.
**Acceptance:** cycle completes <8s p50 on Ricardo's M2 Pro; returns valid JSON; Stage B catches re-identifiable phrasing; provider chain refuses cloud when `cloud_llm_allowed: false`.
**Dependencies:** #3, #5.
**Effort:** L
**Owner-domain:** Realtime engineer + Privacy engineer

### Issue #10: Insight detectors v1 (BRIEFING, MANUAL, CHURN) + profile scorer
**Scope:** Implement `meetings_cli/live/insights.py` with MANUAL (regex `(I|she|he|they)\s+(pull|download|copy|paste|export|forward)\s+.+\s+(into|from|to)\s+\w+` + KG `USES_TOOL` lookup) and CHURN (post-meeting count of bridged activities ≥3 in 30d). Implement `meetings_cli/live/scorer.py` consuming `DiscoveryResult.hits`, adding `profile_boost` field per kg-retrieval's §5. Re-sort by `rrf_score + profile_boost`. CONFLICT, DUP, DECISION detectors STUBBED (return empty) until KG enrichment lands.
**Files:** new `src/meetings_cli/live/insights.py`, new `src/meetings_cli/live/scorer.py`.
**Acceptance:** MANUAL fires on the Karla/Anvyl utterance (system-blind variant per ops §5 step 6); CHURN counts correctly in post-meeting digest; profile boost reorders hits; ≥0.85 precision hand-audit over 5 historical transcripts before promoting MANUAL to MED severity.
**Dependencies:** #5, #8, #9.
**Effort:** L
**Owner-domain:** KG retrieval engineer + Ops domain expert

### Issue #11: Notifier (terminal-tail default, osascript opt-in, kind-tag format)
**Scope:** Implement `meetings_cli/live/notifier.py`. `Notifier` protocol with `TerminalTailNotifier` (default, `rich.Live` single-line) and `MacOsascriptNotifier` (opt-in via profile). Format: `[HH:MM] <glyph> <kind-tag> <claim ≤55ch> → <action>`. Severity glyphs `·▲■`. Rate limit 5/meeting, 10min cooldown per entity. Auto-suppress osascript during Meet screen-share (poll active-screen-share via `osascript`).
**Files:** new `src/meetings_cli/live/notifier.py`.
**Acceptance:** 5 example lines per UX §3 render correctly under 80ch; severity gates respect profile; rate limit enforced; osascript off by default.
**Dependencies:** #1, #10.
**Effort:** M
**Owner-domain:** UX engineer

### Issue #12: Resource ceilings + cascading degradation
**Scope:** Implement `meetings_cli/live/limits.py`. Apply `cpu_threads_whisper`, `ram_soft_cap_gb`/`ram_hard_cap_gb` (`resource.setrlimit(RLIMIT_AS)`), `disk_audio_cap_mb`. Cascading degradation L0-L4 per cost-infra §3: L1 provider fall-through; L2 skip cycle + queue; L3 tmpfs ring buffer on sqlite lock; L4 exponential backoff. Network gate: skip cloud LLM cycle if outbound >2 MB/s sustained.
**Files:** new `src/meetings_cli/live/limits.py`; extend `summarize.py` to consult limits.
**Acceptance:** RSS cap enforced; cycle drops gracefully on Ollama 5xx; transcript continues regardless of LLM state; dim "live insights paused" banner shows when in L2.
**Dependencies:** #9.
**Effort:** M
**Owner-domain:** Cost/infra engineer

### Issue #13: Post-meeting digest + JSON sidecar + `--open` flag
**Scope:** Implement `meetings_cli/live/digest.py`. Write `summaries/<YYYY-MM-DD>-<meet-code>-live.md` (gitignored by default; pre-commit hook blocks `summaries/*-live.*` commits). JSON sidecar for `meetings-cli report` ingestion. Single write at meeting end (not streaming). Groups by kind-tag. Includes suppressed/log-only insights for trust-building review.
**Files:** new `src/meetings_cli/live/digest.py`; new `.gitignore` entry; new pre-commit hook in `meetings-cli/.git/hooks/pre-commit`.
**Acceptance:** digest renders; JSON parses; `--open` runs `open <path>`; pre-commit hook blocks staging `summaries/*-live.md` without `git add -f`.
**Dependencies:** #5, #10.
**Effort:** M
**Owner-domain:** UX engineer + Ops domain expert

### Issue #14: `meetings-cli live` top-level command wiring + speaker keystroke prompt
**Scope:** Wire the `live` Click command in `cli.py`. Orchestrate: load profile → consent check → briefing → start capture → start summarizer → start insight loop → start notifier → on SIGINT/exit run digest + audit close. Implement speaker keystroke prompt fires only when insight WOULD emit and speaker is ambiguous (no diarization match). Resume flag for crash recovery.
**Files:** extend `src/meetings_cli/cli.py` with `@cli.command("live")`.
**Acceptance:** end-to-end run on a real meeting produces transcript.jsonl + audit + digest; SIGINT clean-shutdown; `--resume` works; `--list-devices` works; `--briefing-only` works.
**Dependencies:** #2, #4, #5, #6, #7, #9, #10, #11, #12, #13.
**Effort:** M
**Owner-domain:** Realtime engineer + UX engineer

### Issue #15: README + setup docs (BlackHole prereq, profile init, consent flow)
**Scope:** Document BlackHole-2ch install + Multi-Output Device creation in Audio MIDI Setup. Document profile init wizard. Document consent acknowledgment. Add table of insight detectors and which are enabled in v1 vs deferred. Document the "v1 ships briefing + MANUAL regex; CONFLICT/DUP/DECISION wait on KG enrichment" honesty caveat.
**Files:** `meetings-cli/README.md`.
**Acceptance:** new teammate can run `meetings-cli live` from a clean checkout following only the README in <30 minutes.
**Dependencies:** #14 (everything must be wired before docs lock in commands).
**Effort:** S
**Owner-domain:** UX engineer + Ops domain expert

## What we are NOT building (scope cuts)

1. **Cloud STT (Deepgram, AssemblyAI, OpenAI Whisper API)** — proposed by cost-infra (Options E/F). Categorical default-deny per privacy. Even with opt-in flag, deferred to v2 with separate threat model.
2. **Speaker diarization via pyannote.audio** — proposed by realtime as v2. Confirmed v2. v1 uses one-keystroke prompt fallback.
3. **Menubar app / Swift / rumps** — proposed obliquely by UX. Rejected. Terminal-only default; osascript is the ONLY non-terminal surface allowed in v1 and it's opt-in.
4. **Slack DM notifications** — proposed as option by UX. Rejected. Privacy kills the cross-system text flow; ops kills the bot-noise toxicity.
5. **CONFLICT detector (policy contradictions)** — proposed by ops as insight #5 and kg-retrieval §3b. Gated behind `bridges_populated` precondition AND ≥0.85 precision audit. v1 ships the detector code STUBBED; promotion to live behind a feature flag.
6. **DUP detector (cross-team duplicate work)** — proposed by kg-retrieval §3c. Same gating as CONFLICT. STUBBED in v1.
7. **DECISION-contradicts-prior-decision via TEMPORAL_SUCCESSOR_OF walk** — proposed by kg-retrieval §3d. STUBBED in v1.
8. **`discover_with_expansion()` in kg-core** — proposed by kg-retrieval as Option B. Deferred. v1 uses direct sqlite in `meetings_cli/live/briefing.py`.
9. **App-level encryption of audio chunks** — proposed by privacy and explicitly rejected by privacy as theater (FileVault covers it). Confirmed: no app-level encryption.
10. **Auto-install of BlackHole via `setup-audio`** — proposed implicitly by realtime tension #vs cost. Manual setup + README for v1.
11. **`recovery.enable_raw_buffer` flag** — proposed by realtime. Rejected. Raw audio never persists past 60s rolling window; raw transcript never written to disk.
12. **True `provenance` field in ConceptKG** — proposed in orchestrator brief. Deferred. v1 uses `metadata.source_kind='live_meeting'` + `source_artifact_id` discriminator.
13. **PR-BW bridge backfill** — required for full insight value but NOT blocking v1. Parallel track. v1 ships with `bridges_populated` precondition gating.
14. **`concept:system:*` namespace ingestion (Anvyl, Smartsheets, etc.)** — required by ops to make Karla/Anvyl headline work. Parallel ConceptKG PR. Not blocking v1; v1 ships handoff-regex fallback insight that works without these entities.
15. **6th kind-tag** — explicitly frozen at 5 per UX. Future tags break past digest anchor links.

## DISCUSSION COMPLETE — AWAITING USER APPROVAL

User must:
1. Confirm scope cuts in "What we are NOT building" (15 items).
2. Resolve "Open tensions requiring user decision" (5 items):
   - #1 briefing edge-expansion: Option A (meetings-cli sqlite) vs B (kg-core extension). Recommend A.
   - #2 speaker keystroke prompt: ship it or defer to diarization v2. Recommend ship it (ambiguous-only).
   - #3 digest file location: repo-local gitignored + pre-commit block vs `~/.local/share/`. Recommend repo-local.
   - #4 BlackHole setup: automated vs manual + README. Recommend manual + README for v1.
   - #5 0.85 precision floor before MED severity promotion. Recommend adopt as policy.
3. Approve or revise the sprint-ready issue list (15 issues, ordered by dependency, #1/#3/#8 unblocked and parallelizable).

Once approved, moderator (or follow-on agent) will write `verdict.md` and the issues become ready for `/to-issues` conversion.

---

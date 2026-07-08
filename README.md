# meetings-cli

CLI to list Google Meet recordings from three sources merged into one view:

- **Meet API** (`conferenceRecords`) — recordings, participants, transcripts
- **Calendar** — event attachments + Meet links for past events
- **Drive** — `Meet Recordings/` folder fallback

Output is JSON by default so coding agents (Claude Code, etc.) can pipe it into reports.

## Setup

OAuth credentials must be at `~/.config/meetings-cli/credentials.json` (Desktop OAuth client from GCP Console).

Enabled APIs required in your GCP project:
- Google Meet API
- Google Calendar API
- Google Drive API

Install:

```bash
uv sync
uv run meetings-cli auth     # opens browser, caches token
```

Token saved to `~/.config/meetings-cli/token.json` (chmod 600).

## Commands

```bash
meetings-cli auth                       # OAuth flow
meetings-cli logout                     # delete cached token

meetings-cli list                       # last 7d, JSON
meetings-cli list --since 30d --pretty  # human table
meetings-cli list --since 24h --source meet --source calendar
meetings-cli list --all                 # include meetings without recordings

meetings-cli get <meet-code>            # full detail JSON
meetings-cli get <meet-code> --pretty

meetings-cli open <meet-code>           # open recording in browser
meetings-cli transcript <meet-code>     # print transcript doc URLs

meetings-cli report --since 30d         # full JSON dump for LLM
```

`<meet-code>` is the Meet URL slug, e.g. `abc-defg-hij`. Calendar event ids also work as fallback.

## Time spec

`--since` / `--until` accept:
- duration: `7d`, `24h`, `30m`
- ISO datetime: `2026-05-01T00:00:00Z`

## Agent usage

The tool prints JSON to stdout, errors and progress go to stderr — pipe-safe:

```bash
meetings-cli report --since 7d > meetings.json
```

Each meeting has stable `id` field (Meet code preferred). Use `meetings-cli open <id>` to launch the recording.

## Notes

- Workspace admins may restrict third-party OAuth apps. If `auth` fails with `access_denied`, ask IT to allowlist the client ID (in `credentials.json`).
- Meet API only returns conferences the authenticated user participated in.
- Drive source is the most reliable fallback when Meet API permissions are limited.

---

## Live mode (`meetings-cli live`)

Real-time meeting intelligence: pre-meeting briefing + live insight tail + post-meeting digest.

```bash
meetings-cli profile init --name ricardo --email ricardo.fuentes@producepay.com
meetings-cli live consent --accept
meetings-cli live doctor              # diagnose prereqs
meetings-cli live list-devices        # find BlackHole device id
meetings-cli profile edit             # set audio.capture_device_id
meetings-cli live start --meeting-id abc-defg-hij
```

### Prerequisites

1. **whisper.cpp** (already on PATH on Ricardo's machine):
   ```bash
   brew install whisper-cpp
   ```
   Model `ggml-small.bin` must be at `~/.cache/meetings-cli/models/`.

2. **BlackHole-2ch** virtual audio:
   ```bash
   brew install --cask blackhole-2ch
   ```
   Then in **Audio MIDI Setup**:
   - Click `+` → "Create Multi-Output Device"
   - Check "MacBook Pro Speakers" + "BlackHole 2ch"
   - Set the Multi-Output as system output **during** the meeting
   - Note the SDL device id of BlackHole 2ch from `meetings-cli live list-devices`

3. **Profile** at `~/.config/meetings-cli/profile.yaml` (symlink to `profiles/<name>.yaml`).
   Configure `audio.capture_device_id` after step 2.

4. **Consent token** at `~/.config/meetings-cli/consent.json` (one-time).

### What ships in v1

| Insight type     | State    | Severity ceiling | Notes                                        |
|------------------|----------|------------------|----------------------------------------------|
| BRIEFING         | ENABLED  | MED              | Pre-meeting Panel, no FP risk by construction |
| MANUAL           | ENABLED  | LOW              | Regex + tool-mention; promotes to MED after 5-meeting audit |
| CHURN            | ENABLED  | LOW              | Post-meeting only, ≥3 occurrences in 30d     |
| CONFLICT         | STUBBED  | —                | Gated on `bridges_populated` + audit          |
| DUP              | STUBBED  | —                | Same gating                                  |
| DECISION         | STUBBED  | —                | Same gating                                  |

### Honesty caveat

- v1 ships the briefing card + MANUAL regex detector against gpt-oss:120b-cloud summaries.
- CONFLICT / DUP / DECISION detectors wait on ConceptKG `bridges` table backfill (currently 15 rows, all ALIASES).
- No insight promotes to MED until a 5-meeting hand-audit shows ≥0.85 precision.
- LLM is local-only (Ollama) in v1. Cloud STT is wired but gated default-deny.

### Privacy guarantees

- Two-stage Presidio redaction (Stage A on every rolling window, Stage B on summaries).
- Raw transcripts never reach the LLM extractor (K1 raw-ban — 0.652 vs 0.909 precision delta).
- Raw audio chunks shredded ≤30s after STT. Audio dir `0700`.
- Tamper-evident Merkle audit log at `~/.local/share/meetings-cli/audit/<session>.jsonl`. Cannot be disabled.
- KG holds redacted summary text only — no raw quotes.

### Digest output

`./summaries/<YYYY-MM-DD>-<meet-code>-live.md` + JSON sidecar. Both `0600`.
Gitignored by `*-live.{md,json}`. A pre-commit hook auto-installed by digest writer blocks staging without `git add -f`.

### Profile subcommands

```bash
meetings-cli profile init --name <name>     # create new profile from defaults
meetings-cli profile list                    # show all + active marker
meetings-cli profile show                    # current profile table
meetings-cli profile edit                    # $EDITOR + re-validate
meetings-cli profile switch <name>           # atomic symlink swap
```

`MEETINGS_CLI_PROFILE=foo meetings-cli ...` overrides the symlink.

### Setup time estimate

For a new teammate from a clean machine: ≤30 minutes (BlackHole install, profile init, consent, dry run with `live doctor`).


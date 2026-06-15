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

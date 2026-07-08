"""Post-meeting digest writer.

Outputs summaries/<YYYY-MM-DD>-<meet-code>-live.md + JSON sidecar.
Single write at meeting end. Groups by kind-tag. Includes suppressed/log-only
insights for trust-building review.

Pre-commit hook (configured via setup script) blocks staging *-live.* without -f.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .insights import Insight


@dataclass
class DigestPayload:
    session_id: str
    meeting_title: str
    meet_code: str | None
    started_at: str
    ended_at: str
    profile_name: str | None
    cycle_count: int
    insights: list[Insight] = field(default_factory=list)
    summaries: list[dict] = field(default_factory=list)


def write_digest(payload: DigestPayload, output_dir: Path, *, ensure_guard: bool = True) -> tuple[Path, Path]:
    if ensure_guard:
        _ensure_precommit_guard(output_dir.parent)
    output_dir.mkdir(parents=True, exist_ok=True)
    code = payload.meet_code or payload.session_id
    date = payload.started_at[:10]
    md_path = output_dir / f"{date}-{code}-live.md"
    json_path = output_dir / f"{date}-{code}-live.json"
    md_path.write_text(_render_md(payload), encoding="utf-8")
    json_path.write_text(_render_json(payload), encoding="utf-8")
    os.chmod(md_path, 0o600)
    os.chmod(json_path, 0o600)
    return md_path, json_path


def _render_md(p: DigestPayload) -> str:
    lines: list[str] = []
    lines.append(f"# {p.meeting_title} — live digest")
    lines.append("")
    lines.append(f"- session: `{p.session_id}`")
    lines.append(f"- meet code: `{p.meet_code or '?'}`")
    lines.append(f"- when: {p.started_at} → {p.ended_at}")
    lines.append(f"- profile: {p.profile_name or '?'}")
    lines.append(f"- cycles: {p.cycle_count}")
    lines.append("")

    by_kind: dict[str, list[Insight]] = {}
    for i in p.insights:
        by_kind.setdefault(i.kind, []).append(i)

    order = ["BRIEFING", "MANUAL", "CHURN", "CONFLICT", "DUP", "DECISION"]
    for kind in order:
        items = by_kind.get(kind, [])
        if not items:
            continue
        lines.append(f"## {kind}")
        for i in items:
            sev = i.severity
            tag = {"MED": "■", "LOW": "▲", "LOG": "·"}.get(sev, "?")
            lines.append(f"- {tag} **[{sev}]** {i.claim}  ")
            if i.action:
                lines.append(f"  → {i.action}")
            if i.entities:
                lines.append(f"  entities: {', '.join(i.entities)}")
            if i.evidence:
                ev = i.evidence[0]
                if len(ev) > 120:
                    ev = ev[:117] + "…"
                lines.append(f"  evidence: _{ev}_")
        lines.append("")

    if p.summaries:
        lines.append("## summary windows")
        for s in p.summaries:
            ts = datetime.fromtimestamp(s.get("ended_at", 0), timezone.utc).strftime("%H:%M:%S")
            lines.append(f"- {ts} · {s.get('window_chars',0)} chars · cycle {s.get('cycle_seconds',0):.2f}s")
        lines.append("")

    return "\n".join(lines)


def _render_json(p: DigestPayload) -> str:
    def _enc(obj):
        if is_dataclass(obj):
            return asdict(obj)
        raise TypeError(type(obj))
    d = asdict(p)
    return json.dumps(d, indent=2, ensure_ascii=False)


def _ensure_precommit_guard(repo_dir: Path) -> None:
    """Install pre-commit hook that blocks *-live.* commits unless -f used.
    Writes only if no existing hook. Idempotent.
    """
    git_dir = repo_dir / ".git"
    if not git_dir.is_dir():
        return
    hook = git_dir / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.exists():
        existing = hook.read_text()
        if "meetings-cli-live-guard" in existing:
            return
        return
    hook.write_text(
        "#!/usr/bin/env bash\n"
        "# meetings-cli-live-guard\n"
        'staged=$(git diff --cached --name-only --diff-filter=AM | grep -E \'-live\\.(md|json)$\' || true)\n'
        'if [ -n "$staged" ]; then\n'
        '  echo "ERROR: live digest files staged:"\n'
        '  echo "$staged" | sed "s/^/  /"\n'
        '  echo "These are sensitive. Use \\\"git add -f\\\" to override."\n'
        "  exit 1\n"
        "fi\n"
    )
    os.chmod(hook, 0o755)


def open_in_finder(path: Path) -> None:
    try:
        subprocess.run(["open", str(path)], check=False)
    except Exception:
        pass


def write_digest_from_session(session, profile, output_dir: Path | None = None,
                              insights: Iterable[Insight] | None = None) -> tuple[Path, Path]:
    """Convenience wrapper for the live CLI capstone."""
    from .session import Session
    s = session
    output_dir = output_dir or Path.cwd() / "summaries"
    summaries: list[dict] = []
    summaries_path = s.base_dir / "summaries.jsonl"
    if summaries_path.exists():
        for line in summaries_path.read_text().splitlines():
            if line.strip():
                try:
                    summaries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    payload = DigestPayload(
        session_id=s.session_id,
        meeting_title=s.state.meeting_title or "(untitled)",
        meet_code=s.state.meet_code,
        started_at=s.state.started_at,
        ended_at=s.state.closed_at or datetime.now(timezone.utc).isoformat(),
        profile_name=profile.user.name,
        cycle_count=len(summaries),
        insights=list(insights or []),
        summaries=summaries,
    )
    return write_digest(payload, output_dir)

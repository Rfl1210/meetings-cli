"""Insight detectors v1.

5 kind-tags frozen:
  BRIEFING   — pre-meeting context (handled by briefing.py, this module only
               formats final insight envelope)
  MANUAL     — manual data-handling step detected (regex + tool mention)
  CHURN      — process touched ≥3x in 30d (post-meeting only)
  CONFLICT   — STUB (gated on bridges_populated + audit)
  DUP        — STUB (gated)
  DECISION   — STUB (gated)

Severity tiers:
  LOG   — silent record only (untested or low confidence)
  LOW   — single dim line in digest (`·`)
  MED   — terminal banner during meeting (`▲`)

Promotion to MED requires profile.audit_state.<kind>=='passed' AND
profile.insight_filters.enable_<kind>==True.
"""
from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

KindTag = str  # BRIEFING | MANUAL | CHURN | CONFLICT | DUP | DECISION


@dataclass
class Insight:
    kind: KindTag
    claim: str
    severity: str  # LOG | LOW | MED
    action: str | None = None
    entities: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    score: float = 0.0
    cycle_ended_at: float = 0.0
    t_meeting_clock: float | None = None


# MANUAL regex — matches sentences like
#   "I copy the sheet into Anvyl"
#   "she pulled the export from Salesforce"
#   "they paste totals to NetSuite"
MANUAL_RE = re.compile(
    r"\b(I|she|he|they|we|you)\s+"
    r"(pull|pulled|download|downloaded|copy|copied|paste|pasted|export|exported|"
    r"forward|forwarded|screenshot|screenshotted|email|emailed|attach|attached)\s+"
    r"(.{1,80}?)\s+"
    r"(into|from|to)\s+(\w[\w\-\s]{0,40})",
    re.IGNORECASE,
)


def detect_manual(parsed: dict, profile, tools_in_kg: set[str] | None = None) -> list[Insight]:
    """Regex over manual_steps[] and decisions[]+actions[].what strings."""
    candidates: list[str] = []
    candidates.extend(parsed.get("manual_steps", []))
    candidates.extend(parsed.get("decisions", []))
    for a in parsed.get("actions", []):
        if isinstance(a, dict) and a.get("what"):
            candidates.append(a["what"])
    if not candidates:
        return []
    out: list[Insight] = []
    tools_lc = {t.lower() for t in (tools_in_kg or set())}
    for text in candidates:
        m = MANUAL_RE.search(text)
        if not m:
            tool_hits = [t for t in tools_lc if t in text.lower()]
            if not tool_hits:
                continue
            out.append(Insight(
                kind="MANUAL",
                claim=_truncate(text, 55),
                severity=_severity_for("manual_handoff", profile, base="LOW"),
                action=f"flag tool {tool_hits[0]} in handoff",
                entities=tool_hits,
                evidence=[text],
                score=0.4,
            ))
            continue
        verb, obj, prep, tool = m.group(2), m.group(3), m.group(4), m.group(5).strip()
        boost = 0.0
        if tools_in_kg and tool.lower() in tools_lc:
            boost += 0.3
        score = 0.5 + boost
        out.append(Insight(
            kind="MANUAL",
            claim=_truncate(f"{verb} {obj} {prep} {tool}", 55),
            severity=_severity_for("manual_handoff", profile, base="LOW"),
            action=f"automation candidate: {verb}→{tool}",
            entities=[tool],
            evidence=[text],
            score=score,
        ))
    return _dedupe(out)


def detect_briefing(card, profile) -> list[Insight]:
    """Wrap briefing card into a single Insight envelope."""
    if card is None:
        return []
    sev = _severity_for("briefing", profile, base="MED")
    titles = [a.title or a.email for a in card.attendees]
    claim = f"briefing for {len(card.attendees)} attendees ready"
    return [Insight(
        kind="BRIEFING",
        claim=claim,
        severity=sev,
        action="review RACI + activities before start",
        entities=titles,
        evidence=[],
        score=1.0,
    )]


def detect_churn(parsed: dict, profile, db_path: Path, days: int = 30) -> list[Insight]:
    """Process churn — count bridged activities ≥3 in <days>. Post-meeting only."""
    mentions = parsed.get("mentions", [])
    if not mentions:
        return []
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    out: list[Insight] = []
    try:
        for term in mentions:
            term = term.strip()
            if not term:
                continue
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM entities WHERE type='concept' AND LOWER(title) LIKE ? AND COALESCE(source_file,'') >= ?",
                (f"%{term.lower()}%", since),
            ).fetchone()
            n = int(row["n"]) if row else 0
            if n >= 3:
                out.append(Insight(
                    kind="CHURN",
                    claim=_truncate(f"{term} mentioned in {n} recent processes", 55),
                    severity=_severity_for("process_churn", profile, base="LOW"),
                    action="post-meeting: review {term} process bundle",
                    entities=[term],
                    score=min(1.0, 0.2 + n / 10),
                ))
    finally:
        conn.close()
    return out


def detect_conflict_stub(*_a, **_kw) -> list[Insight]:
    return []


def detect_dup_stub(*_a, **_kw) -> list[Insight]:
    return []


def detect_decision_stub(*_a, **_kw) -> list[Insight]:
    return []


def _severity_for(insight_kind: str, profile, *, base: str) -> str:
    """LOG unless insight_filters.enable_<kind>=True. MED only if audit passed."""
    flag = getattr(profile.insight_filters, f"enable_{insight_kind}", False)
    state = getattr(profile.audit_state, insight_kind, "untested")
    if not flag:
        return "LOG"
    if base == "MED" and state != "passed":
        return "LOW"
    return base


def _truncate(s: str, n: int) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _dedupe(insights: list[Insight]) -> list[Insight]:
    seen: set[str] = set()
    out: list[Insight] = []
    for i in insights:
        key = f"{i.kind}|{i.claim}"
        if key in seen:
            continue
        seen.add(key)
        out.append(i)
    return out

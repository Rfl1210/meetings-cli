"""Pre-meeting briefing — RACI fanout via direct sqlite on concept.db.

Inputs: attendee emails (from calendar source), profile (for roster + roles).
Outputs: a rich.Panel printed pre-meeting + structured BriefingCard dict
suitable for digest export.

Direct sqlite (verdict tension #1 Option A) — fast, simple, no kg-core
schema migration needed. Migrate to kg-core extension once usage patterns
firm up.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from rich.panel import Panel
from rich.table import Table
from rich.text import Text

DEFAULT_DB = Path.home() / ".local" / "share" / "concept-kg" / "concept.db"

RACI_RELATIONS = ("ACCOUNTABLE_BY", "RESPONSIBLE_BY", "CONSULTED_BY", "INFORMED_BY")
FANOUT_RELATIONS = ("PART_OF", "USES_TOOL", "USES", "OWNED_BY", "RELATED_TO")


@dataclass
class AttendeeBrief:
    email: str
    person_id: str | None = None
    title: str | None = None
    roles: list[str] = field(default_factory=list)
    activities: list[tuple[str, str, str]] = field(default_factory=list)


@dataclass
class BriefingCard:
    meeting_title: str
    attendees: list[AttendeeBrief]
    related_concepts: list[tuple[str, str]] = field(default_factory=list)
    discovery_hits: list = field(default_factory=list)


def _slugify_email(email: str) -> str:
    """rfuentes@x.com → 'rfuentes', 'ricardo.fuentes@x.com' → 'ricardo-fuentes'."""
    local = email.split("@", 1)[0].lower()
    return re.sub(r"[^a-z0-9]+", "-", local).strip("-")


def _resolve_person_id(conn: sqlite3.Connection, email: str,
                      roster: dict[str, str] | None = None) -> tuple[str | None, str | None]:
    """Try roster map first, else slug match against concept:person:<slug>."""
    if roster and email.lower() in roster:
        pid = roster[email.lower()]
        row = conn.execute("SELECT id, title FROM entities WHERE id=?", (pid,)).fetchone()
        if row:
            return row["id"], row["title"]
    slug = _slugify_email(email)
    candidates = [
        f"concept:person:{slug}",
        f"concept:person:{slug.split('-')[0]}",
    ]
    for cid in candidates:
        row = conn.execute("SELECT id, title FROM entities WHERE id=?", (cid,)).fetchone()
        if row:
            return row["id"], row["title"]
    name_parts = slug.split("-")
    if name_parts:
        like = f"%{name_parts[0]}%"
        row = conn.execute(
            "SELECT id, title FROM entities WHERE type='concept' AND id LIKE 'concept:person:%' AND LOWER(title) LIKE ? LIMIT 1",
            (like,),
        ).fetchone()
        if row:
            return row["id"], row["title"]
    return None, None


def _person_roles(conn: sqlite3.Connection, person_id: str) -> list[str]:
    """Edges person → role via MEMBER_OF or similar (best-effort)."""
    rows = conn.execute(
        "SELECT target_id FROM edges WHERE source_id=? AND relation IN ('MEMBER_OF', 'IS_A', 'PART_OF') AND target_id LIKE 'concept:role:%'",
        (person_id,),
    ).fetchall()
    return [r["target_id"] for r in rows]


def _person_activities(conn: sqlite3.Connection, person_id: str) -> list[tuple[str, str, str]]:
    """Edges person ← RACI → activity, including transitive PART_OF fanout."""
    out: list[tuple[str, str, str]] = []
    placeholders = ",".join("?" * len(RACI_RELATIONS))
    rows = conn.execute(
        f"SELECT source_id, relation FROM edges WHERE target_id=? AND relation IN ({placeholders})",
        (person_id, *RACI_RELATIONS),
    ).fetchall()
    seen_ids: set[str] = set()
    for r in rows:
        aid = r["source_id"]
        if aid in seen_ids:
            continue
        seen_ids.add(aid)
        title_row = conn.execute("SELECT title FROM entities WHERE id=?", (aid,)).fetchone()
        if title_row:
            out.append((aid, title_row["title"], r["relation"]))
    return out


def build_briefing(
    meeting_title: str,
    attendee_emails: list[str],
    *,
    db_path: Path = DEFAULT_DB,
    roster: dict[str, str] | None = None,
    profile_keywords: list[str] | None = None,
) -> BriefingCard:
    card = BriefingCard(meeting_title=meeting_title, attendees=[])
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        for email in attendee_emails:
            pid, ptitle = _resolve_person_id(conn, email, roster)
            ab = AttendeeBrief(email=email, person_id=pid, title=ptitle)
            if pid:
                ab.roles = _person_roles(conn, pid)
                ab.activities = _person_activities(conn, pid)[:5]
            card.attendees.append(ab)

        if profile_keywords:
            joined = " OR ".join(["LOWER(title) LIKE ?" for _ in profile_keywords])
            params = [f"%{k.lower()}%" for k in profile_keywords]
            rows = conn.execute(
                f"SELECT id, title FROM entities WHERE type='concept' AND ({joined}) LIMIT 10",
                params,
            ).fetchall()
            card.related_concepts = [(r["id"], r["title"]) for r in rows]
    finally:
        conn.close()

    try:
        from kg_core.discovery import discover
        q_tokens = list({w for a in card.attendees if a.title for w in a.title.split()})
        if profile_keywords:
            q_tokens.extend(profile_keywords)
        if q_tokens:
            result = discover(
                q_tokens,
                intent="live-briefing",
                cache_tags=["live-briefing", meeting_title],
                limit=8,
            )
            if result is not None:
                card.discovery_hits = result.hits
    except Exception:
        pass

    return card


def render_panel(card: BriefingCard, *, density: str = "full") -> Panel:
    body = Table.grid(padding=(0, 1))
    body.add_column(justify="right", style="cyan")
    body.add_column()

    body.add_row("title", Text(card.meeting_title, style="bold"))

    for ab in card.attendees:
        line = Text(f"  {ab.email}")
        if ab.title:
            line.append(f"  ({ab.title})", style="dim")
        body.add_row("attendee", line)
        if density == "full":
            if ab.roles:
                body.add_row("  roles", Text(", ".join(ab.roles), style="green"))
            if ab.activities:
                acts = Text()
                for i, (aid, atitle, rel) in enumerate(ab.activities[:3]):
                    if i:
                        acts.append("  ")
                    acts.append(f"[{rel.split('_')[0]}] {atitle}", style="yellow")
                body.add_row("  activities", acts)

    if card.related_concepts:
        rel = Text()
        for i, (cid, ctitle) in enumerate(card.related_concepts[:6]):
            if i:
                rel.append(" · ")
            rel.append(ctitle)
        body.add_row("relevant", rel)

    if card.discovery_hits:
        hh = Text()
        for i, h in enumerate(card.discovery_hits[:5]):
            if i:
                hh.append(" · ")
            hh.append(getattr(h, "title", "?"))
        body.add_row("discovery", hh)

    return Panel(
        body,
        title="[bold]live briefing — consent required[/bold]",
        subtitle="[dim]Type meeting title verbatim to start.[/dim]",
        border_style="cyan",
    )

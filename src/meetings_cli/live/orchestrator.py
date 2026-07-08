"""Top-level live orchestrator. Composes capture → buffer → summarize → insights → notify.

Used by the `meetings-cli live start` CLI command.
"""
from __future__ import annotations

import asyncio
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator

from rich.console import Console

from .audit import AuditLog
from .briefing import BriefingCard, build_briefing, render_panel
from .buffer import RollingBuffer
from .capture.base import Capture
from .digest import write_digest_from_session
from .insights import Insight, detect_briefing, detect_churn, detect_manual
from .limits import Limiter, apply_rlimits
from .notifier import pick_notifier
from .scorer import cap_and_cooldown, score_insights
from .session import Session
from .summarize import Summarizer

err = Console(stderr=True)


@dataclass
class OrchestratorContext:
    profile: object
    session: Session
    audit: AuditLog
    limiter: Limiter
    notifier: object
    summarizer: Summarizer
    briefing_card: BriefingCard | None = None
    insights_emitted: list[Insight] = field(default_factory=list)
    last_emitted_at_by_entity: dict[str, float] = field(default_factory=dict)
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)


def build_context(
    profile,
    *,
    meeting_title: str,
    attendee_emails: list[str] | None = None,
    session_id: str | None = None,
) -> OrchestratorContext:
    sess = Session(session_id=session_id)
    sess.update(profile_name=profile.user.name, meeting_title=meeting_title)
    audit = AuditLog(sess.session_id)
    audit.append("session_start", {
        "profile": profile.user.name,
        "meeting_title": meeting_title,
        "attendees": attendee_emails or [],
    })
    limiter = Limiter(profile=profile)
    apply_rlimits(profile)
    notifier = pick_notifier(profile)
    summarizer = Summarizer(session=sess, profile=profile, audit=audit)
    return OrchestratorContext(
        profile=profile,
        session=sess,
        audit=audit,
        limiter=limiter,
        notifier=notifier,
        summarizer=summarizer,
    )


async def _capture_loop(ctx: OrchestratorContext, capture: Capture) -> None:
    buf = RollingBuffer(ctx.session, audit=ctx.audit)
    try:
        async for chunk in capture.start():
            if ctx.stop_event.is_set():
                break
            buf.append_chunk(chunk)
    finally:
        buf.close()
        await capture.stop()


async def _summarize_loop(ctx: OrchestratorContext, db_path: Path | None = None) -> None:
    from kg_core.discovery import DEFAULT_DB
    db = db_path or DEFAULT_DB
    cadence = ctx.profile.cost.insight_cadence_seconds
    while not ctx.stop_event.is_set():
        try:
            await asyncio.wait_for(ctx.stop_event.wait(), timeout=cadence)
            break
        except asyncio.TimeoutError:
            pass
        if not ctx.limiter.should_run_cycle():
            continue
        cyc = ctx.summarizer.run_cycle()
        if cyc.error == "empty_window":
            continue
        if cyc.error:
            ctx.limiter.record_failure(cyc.error)
            continue
        ctx.limiter.record_success()
        ctx.summarizer.write_cycle_log(cyc)
        insights = []
        insights.extend(detect_manual(cyc.redacted_parsed, ctx.profile))
        if ctx.briefing_card is not None and not any(i.kind == "BRIEFING" for i in ctx.insights_emitted):
            insights.extend(detect_briefing(ctx.briefing_card, ctx.profile))
        insights = score_insights(insights, ctx.profile)
        insights = cap_and_cooldown(insights, ctx.profile, ctx.last_emitted_at_by_entity)
        for i in insights:
            i.cycle_ended_at = cyc.ended_at
            if i.severity in ("LOW", "MED"):
                ctx.notifier.emit(i)
            ctx.insights_emitted.append(i)


async def run_live(
    profile,
    capture: Capture,
    *,
    meeting_title: str,
    attendee_emails: list[str] | None = None,
    summaries_dir: Path | None = None,
    session_id: str | None = None,
) -> Path:
    ctx = build_context(
        profile, meeting_title=meeting_title,
        attendee_emails=attendee_emails, session_id=session_id,
    )
    if attendee_emails:
        ctx.briefing_card = build_briefing(
            meeting_title, attendee_emails,
            profile_keywords=profile.automation_focus.process_keywords,
        )
        err.print(render_panel(ctx.briefing_card, density=profile.ux.briefing_density))

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, ctx.stop_event.set)
        except NotImplementedError:
            pass

    try:
        await asyncio.gather(
            _capture_loop(ctx, capture),
            _summarize_loop(ctx),
        )
    finally:
        cyc = ctx.summarizer.run_cycle()
        if cyc.error is None:
            ctx.summarizer.write_cycle_log(cyc)
            post = detect_manual(cyc.redacted_parsed, ctx.profile)
            from kg_core.discovery import DEFAULT_DB
            churn = detect_churn(cyc.redacted_parsed, ctx.profile, DEFAULT_DB)
            ctx.insights_emitted.extend(post + churn)
        ctx.session.close()
        ctx.audit.close()
        md_path, _ = write_digest_from_session(
            ctx.session, profile,
            output_dir=summaries_dir,
            insights=ctx.insights_emitted,
        )
        err.print(f"[green]digest written:[/green] {md_path}")
        ctx.notifier.close()
        return md_path

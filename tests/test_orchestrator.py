from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from meetings_cli import profile as pmod
from meetings_cli.live.capture.base import Capture, TranscriptChunk
from meetings_cli.live.orchestrator import build_context, run_live


class FakeCapture(Capture):
    def __init__(self, chunks):
        self.chunks = chunks
        self.stopped = False

    def list_devices(self):
        return []

    async def start(self):
        for c in self.chunks:
            yield c
            await asyncio.sleep(0.001)

    async def stop(self):
        self.stopped = True


class FakeLLM:
    def __init__(self, response):
        self.response = response
        self.model = "fake"

    def complete(self, prompt, *, model=None, max_tokens=2048):
        return self.response


class FakeResult:
    def __init__(self, text):
        self.redacted_text = text


class FakeRedactor:
    def analyze_window(self, text, prev_overlap_text=""):
        return FakeResult(text)
    def redact(self, text):
        return FakeResult(text)


def test_build_context_writes_session_start(tmp_path, monkeypatch):
    monkeypatch.setattr("meetings_cli.config.LIVE_DIR", tmp_path / "live")
    monkeypatch.setattr("meetings_cli.live.session.LIVE_DIR", tmp_path / "live")
    monkeypatch.setattr("meetings_cli.live.audit.AUDIT_DIR", tmp_path / "audit")
    p = pmod.load_profile(pmod.DEFAULTS_FILE)
    ctx = build_context(p, meeting_title="Test", attendee_emails=["a@b.com"])
    assert ctx.session.state.meeting_title == "Test"
    audit_body = ctx.audit.path.read_text()
    assert "session_start" in audit_body


def test_run_live_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr("meetings_cli.config.LIVE_DIR", tmp_path / "live")
    monkeypatch.setattr("meetings_cli.live.session.LIVE_DIR", tmp_path / "live")
    monkeypatch.setattr("meetings_cli.live.audit.AUDIT_DIR", tmp_path / "audit")
    p = pmod.load_profile(pmod.DEFAULTS_FILE)
    p.cost.insight_cadence_seconds = 1
    p.privacy.allowed_llm_providers = ["ollama"]

    chunks = [
        TranscriptChunk(t_meeting_clock=0.5, t_wall=time.time(), text="hi we copy data from Salesforce into Anvyl"),
        TranscriptChunk(t_meeting_clock=1.0, t_wall=time.time(), text="totals add up"),
    ]
    cap = FakeCapture(chunks)

    fake_llm = FakeLLM(json.dumps({
        "decisions": [],
        "actions": [],
        "manual_steps": ["I copy data from Salesforce into Anvyl"],
        "mentions": ["Anvyl", "Salesforce"],
    }))
    red = FakeRedactor()

    async def go():
        ctx = build_context(p, meeting_title="end2end", attendee_emails=[])
        ctx.summarizer.llm = fake_llm
        ctx.summarizer.redactor = red
        ctx.summarizer.prompt_template = "{transcript}"

        from meetings_cli.live.orchestrator import _capture_loop, _summarize_loop
        cap_task = asyncio.create_task(_capture_loop(ctx, cap))
        sum_task = asyncio.create_task(_summarize_loop(ctx))
        await cap_task
        await asyncio.sleep(0.05)
        ctx.stop_event.set()
        await sum_task
        return ctx

    ctx = asyncio.run(go())
    assert cap.stopped
    assert ctx.session.transcript_path.exists()
    assert ctx.session.transcript_path.read_text().strip()

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from meetings_cli import profile as pmod
from meetings_cli.live.buffer import RollingBuffer
from meetings_cli.live.capture.base import TranscriptChunk
from meetings_cli.live.session import Session
from meetings_cli.live.summarize import ProviderDenied, Summarizer, _salvage_json


class FakeLLM:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.model = "fake"

    def complete(self, prompt, *, model=None, max_tokens=2048):
        self.calls.append((prompt, max_tokens))
        return self.response


class FakeResult:
    def __init__(self, text):
        self.redacted_text = text


class FakeRedactor:
    def __init__(self):
        self.scrubbed = []
    def analyze_window(self, text, prev_overlap_text=""):
        return FakeResult(text)
    def redact(self, text):
        self.scrubbed.append(text)
        return FakeResult(text.replace("$50,000", "<CURRENCY>"))


def _profile():
    return pmod.load_profile(pmod.DEFAULTS_FILE)


def test_empty_window_returns_early(tmp_path):
    sess = Session(base_dir=tmp_path)
    s = Summarizer(session=sess, profile=_profile(), llm=FakeLLM("{}"), redactor=FakeRedactor(),
                   prompt_template="{transcript}")
    cyc = s.run_cycle()
    assert cyc.error == "empty_window"


def test_cycle_parses_and_stage_b_redacts(tmp_path):
    sess = Session(base_dir=tmp_path)
    red = FakeRedactor()
    buf = RollingBuffer(sess, redactor=red)
    buf.append_chunk(TranscriptChunk(1.0, time.time(), "we paid $50,000 to the supplier"))
    buf.close()
    llm_response = json.dumps({
        "decisions": ["close deal at $50,000"],
        "actions": [{"what": "send $50,000 to vendor", "who": "Carla", "due": "Tuesday"}],
        "manual_steps": ["copy total $50,000 into Anvyl"],
        "mentions": ["Anvyl"],
    })
    s = Summarizer(session=sess, profile=_profile(), llm=FakeLLM(llm_response),
                   redactor=red, prompt_template="{transcript}")
    cyc = s.run_cycle()
    assert cyc.error is None
    assert cyc.redacted_parsed["decisions"][0].count("<CURRENCY>") == 1
    assert cyc.redacted_parsed["actions"][0]["what"].count("<CURRENCY>") == 1
    assert "Anvyl" in cyc.redacted_parsed["mentions"]
    assert sess.state.last_summarized_offset > 0


def test_provider_denied_when_cloud_off_with_extra_provider(tmp_path):
    sess = Session(base_dir=tmp_path)
    p = _profile()
    p.privacy.allowed_llm_providers = ["ollama", "gemini"]
    p.privacy.cloud_llm_allowed = False
    s = Summarizer(session=sess, profile=p, llm=None, redactor=FakeRedactor(),
                   prompt_template="{transcript}")
    with pytest.raises(ProviderDenied):
        s._ensure_llm()


def test_salvage_json_recovers_from_garbage_prefix():
    raw = 'Here is your JSON: {"a": 1, "b": [1,2]} thanks!'
    assert _salvage_json(raw) == {"a": 1, "b": [1, 2]}


def test_invalid_json_falls_through_with_salvage(tmp_path):
    sess = Session(base_dir=tmp_path)
    red = FakeRedactor()
    buf = RollingBuffer(sess, redactor=red)
    buf.append_chunk(TranscriptChunk(1.0, time.time(), "test"))
    buf.close()
    raw = 'prefix garbage {"decisions": ["x"], "actions": [], "manual_steps": [], "mentions": []} suffix'
    s = Summarizer(session=sess, profile=_profile(), llm=FakeLLM(raw),
                   redactor=red, prompt_template="{transcript}")
    cyc = s.run_cycle()
    assert cyc.parsed["decisions"] == ["x"]


def test_audit_log_records_cycle(tmp_path):
    from meetings_cli.live.audit import AuditLog
    sess = Session(base_dir=tmp_path)
    red = FakeRedactor()
    buf = RollingBuffer(sess, redactor=red)
    buf.append_chunk(TranscriptChunk(1.0, time.time(), "hello"))
    buf.close()
    log = AuditLog(sess.session_id, audit_dir=tmp_path / "audit")
    s = Summarizer(session=sess, profile=_profile(), llm=FakeLLM('{"decisions":[],"actions":[],"manual_steps":[],"mentions":[]}'),
                   redactor=red, prompt_template="{transcript}", audit=log)
    s.run_cycle()
    body = log.path.read_text()
    assert '"llm_call"' in body
    assert '"redaction"' in body

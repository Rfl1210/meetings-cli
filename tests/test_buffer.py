from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from meetings_cli.live.audit import AuditLog
from meetings_cli.live.buffer import RollingBuffer, replay_unsummarized, shred_audio_dir
from meetings_cli.live.capture.base import TranscriptChunk
from meetings_cli.live.session import Session


class FakeSpan:
    def __init__(self, entity_type, score):
        self.entity_type = entity_type
        self.score = score


class FakeResult:
    def __init__(self, redacted_text, spans=None):
        self.redacted_text = redacted_text
        self.spans = spans or []


class FakeRedactor:
    """No-op redactor that uppercases — enough to verify wiring."""
    def __init__(self):
        self.calls = []

    def analyze_window(self, text, prev_overlap_text=""):
        self.calls.append((prev_overlap_text, text))
        return FakeResult(text.upper(), [FakeSpan("PERSON", 0.9)])


def test_buffer_writes_redacted_text(tmp_path):
    sess = Session(base_dir=tmp_path)
    buf = RollingBuffer(sess, redactor=FakeRedactor())
    buf.append_chunk(TranscriptChunk(t_meeting_clock=1.0, t_wall=time.time(), text="hi anel"))
    buf.append_chunk(TranscriptChunk(t_meeting_clock=2.0, t_wall=time.time(), text="bye"))
    buf.close()
    body = sess.transcript_path.read_text()
    assert "HI ANEL" in body
    assert "BYE" in body
    assert "hi anel" not in body


def test_buffer_passes_overlap_to_redactor(tmp_path):
    sess = Session(base_dir=tmp_path)
    fake = FakeRedactor()
    buf = RollingBuffer(sess, redactor=fake)
    buf.append_chunk(TranscriptChunk(1.0, time.time(), "alpha bravo charlie delta echo"))
    buf.append_chunk(TranscriptChunk(2.0, time.time(), "foxtrot golf"))
    buf.close()
    # second call should carry overlap from first
    assert fake.calls[0][0] == ""
    assert fake.calls[1][0] != ""


def test_buffer_fsync_and_perms(tmp_path):
    sess = Session(base_dir=tmp_path)
    buf = RollingBuffer(sess, redactor=FakeRedactor())
    buf.append_chunk(TranscriptChunk(1.0, time.time(), "test"))
    mode = sess.transcript_path.stat().st_mode & 0o777
    assert mode == 0o600
    buf.close()


def test_audit_log_records_chunks(tmp_path):
    sess = Session(base_dir=tmp_path)
    log = AuditLog(sess.session_id, audit_dir=tmp_path / "audit")
    buf = RollingBuffer(sess, audit=log, redactor=FakeRedactor())
    buf.append_chunk(TranscriptChunk(1.0, time.time(), "hello"))
    buf.close()
    body = log.path.read_text()
    assert '"stt_chunk"' in body


def test_replay_unsummarized(tmp_path):
    sess = Session(base_dir=tmp_path)
    buf = RollingBuffer(sess, redactor=FakeRedactor())
    buf.append_chunk(TranscriptChunk(1.0, time.time(), "a"))
    buf.append_chunk(TranscriptChunk(2.0, time.time(), "b"))
    offset = sess.transcript_path.stat().st_size
    buf.close()
    sess.update(last_summarized_offset=offset)
    # mid-meeting: add another chunk
    buf2 = RollingBuffer(sess, redactor=FakeRedactor())
    buf2.append_chunk(TranscriptChunk(3.0, time.time(), "c"))
    buf2.close()
    lines = replay_unsummarized(sess)
    assert len(lines) == 1
    assert lines[0].text == "C"


def test_audio_dir_perms_0700(tmp_path):
    sess = Session(base_dir=tmp_path)
    mode = sess.audio_dir.stat().st_mode & 0o777
    assert mode == 0o700


def test_shred_audio_dir_removes_old_files(tmp_path):
    sess = Session(base_dir=tmp_path)
    f1 = sess.audio_dir / "old.wav"
    f1.write_bytes(b"x")
    f2 = sess.audio_dir / "fresh.wav"
    f2.write_bytes(b"x")
    old_time = time.time() - 60
    os.utime(f1, (old_time, old_time))
    removed = shred_audio_dir(sess, max_age_seconds=30)
    assert removed == 1
    assert not f1.exists()
    assert f2.exists()


def test_session_resume_loads_state(tmp_path):
    s1 = Session(base_dir=tmp_path)
    sid = s1.session_id
    s1.update(meeting_title="Sprint Sync")
    s2 = Session(session_id=sid, base_dir=tmp_path)
    assert s2.state.meeting_title == "Sprint Sync"

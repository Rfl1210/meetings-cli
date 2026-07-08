"""Rolling transcript buffer + Stage A Presidio.

Consumes TranscriptChunk from a capture source, runs Stage A Presidio over
a sliding overlap window so PII split across chunk boundaries gets caught,
appends redacted JSONL to transcript.jsonl with fsync.

K1 raw-ban: only the redacted text reaches disk past 60s; raw audio is the
caller's responsibility (capture adapter shreds chunks).
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import AsyncIterator, Iterable

from .audit import AuditLog
from .capture.base import TranscriptChunk
from .session import Session

OVERLAP_TOKENS = 30


@dataclass
class BufferLine:
    t_meeting_clock: float
    t_wall: float
    text: str
    vad_confidence: float | None
    redacted: bool


def _last_tokens(text: str, n: int) -> str:
    toks = text.split()
    return " ".join(toks[-n:]) if toks else ""


class RollingBuffer:
    """Append-only JSONL writer for a session. Singleton Redactor reused."""

    def __init__(self, session: Session, audit: AuditLog | None = None,
                 redactor=None):
        self.session = session
        self.audit = audit
        self._redactor = redactor
        self._overlap_tail = ""
        self.session.transcript_path.touch(mode=0o600, exist_ok=True)
        try:
            os.chmod(self.session.transcript_path, 0o600)
        except OSError:
            pass
        self._fp = self.session.transcript_path.open("a", encoding="utf-8")

    def _redactor_ready(self):
        if self._redactor is None:
            from conceptkg.redact import get_redactor
            self._redactor = get_redactor()
        return self._redactor

    def append_chunk(self, chunk: TranscriptChunk) -> BufferLine:
        red = self._redactor_ready()
        result = red.analyze_window(chunk.text, prev_overlap_text=self._overlap_tail)
        redacted_text = result.redacted_text
        self._overlap_tail = _last_tokens(redacted_text, OVERLAP_TOKENS)
        line = BufferLine(
            t_meeting_clock=chunk.t_meeting_clock,
            t_wall=chunk.t_wall,
            text=redacted_text,
            vad_confidence=chunk.vad_confidence,
            redacted=True,
        )
        self._fp.write(json.dumps(asdict(line), ensure_ascii=False) + "\n")
        self._fp.flush()
        os.fsync(self._fp.fileno())
        if self.audit is not None:
            self.audit.append("stt_chunk", {
                "chars": len(redacted_text),
                "spans": len(result.spans),
                "t_meeting_clock": chunk.t_meeting_clock,
            })
        return line

    def close(self) -> None:
        if self._fp and not self._fp.closed:
            self._fp.flush()
            try:
                os.fsync(self._fp.fileno())
            except OSError:
                pass
            self._fp.close()

    def read_since_offset(self, offset: int) -> tuple[list[BufferLine], int]:
        """Return (lines, new_offset). offset is byte position in JSONL."""
        path = self.session.transcript_path
        if not path.exists():
            return [], offset
        lines: list[BufferLine] = []
        with path.open("rb") as f:
            f.seek(offset)
            for raw in f:
                if not raw.strip():
                    continue
                d = json.loads(raw)
                lines.append(BufferLine(**d))
            new_offset = f.tell()
        return lines, new_offset

    async def consume(self, source: AsyncIterator[TranscriptChunk]) -> None:
        async for chunk in source:
            self.append_chunk(chunk)


def replay_unsummarized(session: Session) -> list[BufferLine]:
    """For --resume: return BufferLines after state.last_summarized_offset."""
    buf = RollingBuffer(session)
    try:
        lines, _ = buf.read_since_offset(session.state.last_summarized_offset)
        return lines
    finally:
        buf.close()


def shred_audio_dir(session: Session, max_age_seconds: float = 30.0) -> int:
    """Delete audio chunks older than max_age_seconds. Returns count removed."""
    if not session.audio_dir.exists():
        return 0
    now = time.time()
    removed = 0
    for p in session.audio_dir.iterdir():
        try:
            age = now - p.stat().st_mtime
            if age > max_age_seconds and p.is_file():
                p.unlink()
                removed += 1
        except OSError:
            continue
    return removed

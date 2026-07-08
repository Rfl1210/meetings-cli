"""Abstract Capture protocol.

Any audio source (BlackHole/whisper-stream, future Meet Media API, etc.)
implements this interface. Pipeline above the protocol is source-agnostic.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator


@dataclass
class TranscriptChunk:
    """Raw STT output. Must NOT cross K1 boundary unredacted — buffer.py
    runs Stage A Presidio before persisting."""
    t_meeting_clock: float
    t_wall: float
    text: str
    vad_confidence: float | None = None


@dataclass
class CaptureDevice:
    id: int
    name: str


class Capture(ABC):
    @abstractmethod
    def list_devices(self) -> list[CaptureDevice]: ...

    @abstractmethod
    async def start(self) -> AsyncIterator[TranscriptChunk]:
        """Async iterator of TranscriptChunk. Should be cancellable via stop()."""
        ...

    @abstractmethod
    async def stop(self) -> None: ...

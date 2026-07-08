"""BlackHole capture adapter — wraps whisper-stream subprocess.

User must:
  1. brew install --cask blackhole-2ch
  2. Audio MIDI Setup → create Multi-Output Device (Speakers + BlackHole 2ch)
  3. Set Multi-Output as system output during meetings
  4. meetings-cli live doctor --list-devices → put id into profile audio.capture_device_id

The whisper-stream binary streams stdout text lines per inference step.
We re-frame those lines into TranscriptChunk events.
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import time
from pathlib import Path
from typing import AsyncIterator

from ...config import WHISPER_MODEL
from .base import Capture, CaptureDevice, TranscriptChunk

WHISPER_STREAM_BIN = "whisper-stream"

DEVICE_RE = re.compile(r"^init:\s+-\s+Capture device #(\d+):\s+'(.+)'\s*$")
TIMESTAMP_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\.(\d{3})\s+-->\s+(\d{2}):(\d{2}):(\d{2})\.(\d{3})\]\s+(.*)$")


def list_devices_sync(model_path: Path = WHISPER_MODEL, timeout: float = 5.0) -> list[CaptureDevice]:
    """Parse SDL init dump from whisper-stream stderr to enumerate devices."""
    proc = subprocess.Popen(
        [WHISPER_STREAM_BIN, "-c", "-1", "-m", str(model_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    devices: list[CaptureDevice] = []
    start = time.time()
    try:
        for line in iter(proc.stderr.readline, ""):
            m = DEVICE_RE.match(line)
            if m:
                devices.append(CaptureDevice(id=int(m.group(1)), name=m.group(2)))
            if devices and "capture" in line.lower() and line.startswith("init: processing"):
                break
            if time.time() - start > timeout:
                break
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
    return devices


class BlackHoleCapture(Capture):
    def __init__(
        self,
        device_id: int,
        model_path: Path = WHISPER_MODEL,
        step_ms: int = 3000,
        length_ms: int = 10000,
        keep_ms: int = 200,
        vad_threshold: float = 0.60,
        threads: int = 6,
        language: str = "auto",
    ):
        self.device_id = device_id
        self.model_path = model_path
        self.step_ms = step_ms
        self.length_ms = length_ms
        self.keep_ms = keep_ms
        self.vad_threshold = vad_threshold
        self.threads = threads
        self.language = language
        self._proc: asyncio.subprocess.Process | None = None
        self._t0: float | None = None

    def list_devices(self) -> list[CaptureDevice]:
        return list_devices_sync(self.model_path)

    def _argv(self) -> list[str]:
        return [
            WHISPER_STREAM_BIN,
            "-c", str(self.device_id),
            "-m", str(self.model_path),
            "--step", str(self.step_ms),
            "--length", str(self.length_ms),
            "--keep", str(self.keep_ms),
            "--keep-context",
            "--vad-thold", str(self.vad_threshold),
            "-t", str(self.threads),
            "-l", self.language,
        ]

    async def start(self) -> AsyncIterator[TranscriptChunk]:
        self._t0 = time.time()
        self._proc = await asyncio.create_subprocess_exec(
            *self._argv(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        assert self._proc.stdout is not None
        async for line in self._proc.stdout:
            text = line.decode("utf-8", errors="replace").rstrip()
            chunk = _parse_line(text, self._t0)
            if chunk is not None:
                yield chunk

    async def stop(self) -> None:
        if self._proc is None:
            return
        if self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                self._proc.kill()
                await self._proc.wait()
        self._proc = None


def _parse_line(line: str, t0: float | None) -> TranscriptChunk | None:
    if not line.strip():
        return None
    if line.startswith("init:") or line.startswith("whisper_") or line.startswith("main:"):
        return None
    if line.startswith("ggml") or line.startswith("load_backend"):
        return None
    m = TIMESTAMP_RE.match(line)
    text: str
    t_meet: float
    now = time.time()
    if m:
        h, mn, s, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        t_meet = h * 3600 + mn * 60 + s + ms / 1000.0
        text = m.group(9).strip()
    else:
        text = line.strip()
        t_meet = (now - t0) if t0 else 0.0
    if not text:
        return None
    return TranscriptChunk(
        t_meeting_clock=t_meet,
        t_wall=now,
        text=text,
        vad_confidence=None,
    )

from __future__ import annotations

import time

import pytest

from meetings_cli.live.capture.base import CaptureDevice, TranscriptChunk
from meetings_cli.live.capture.blackhole import _parse_line, DEVICE_RE


def test_parse_timestamped_line():
    line = "[00:00:01.500 --> 00:00:04.000]   Hello there friends."
    chunk = _parse_line(line, t0=time.time())
    assert chunk is not None
    assert chunk.text == "Hello there friends."
    assert chunk.t_meeting_clock == pytest.approx(1.5)


def test_parse_skips_init_lines():
    assert _parse_line("init: found 3 capture devices:", None) is None
    assert _parse_line("ggml_metal_init: GPU name: ...", None) is None
    assert _parse_line("whisper_init_state: ...", None) is None
    assert _parse_line("", None) is None
    assert _parse_line("   ", None) is None


def test_parse_plaintext_line_uses_wall_clock():
    t0 = time.time() - 5
    chunk = _parse_line("Plain text without timestamp", t0)
    assert chunk is not None
    assert chunk.text == "Plain text without timestamp"
    assert chunk.t_meeting_clock >= 4.5


def test_device_re_matches():
    m = DEVICE_RE.match("init:    - Capture device #2: 'BlackHole 2ch'")
    assert m is not None
    assert m.group(1) == "2"
    assert m.group(2) == "BlackHole 2ch"

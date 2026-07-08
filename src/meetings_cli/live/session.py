"""Session lifecycle: id allocation + atomic session.json state file."""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..config import LIVE_DIR


def new_session_id() -> str:
    """YYYYMMDD-HHMMSS-<8hex>."""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]


@dataclass
class SessionState:
    session_id: str
    started_at: str
    profile_name: str | None = None
    meeting_title: str | None = None
    meet_code: str | None = None
    last_summarized_offset: int = 0
    closed_at: str | None = None
    metadata: dict = field(default_factory=dict)


class Session:
    """Holds live session paths, manages session.json atomic writes."""

    def __init__(self, session_id: str | None = None, base_dir: Path | None = None):
        self.session_id = session_id or new_session_id()
        self.base_dir = (base_dir or LIVE_DIR) / self.session_id
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.audio_dir = self.base_dir / "audio"
        self.audio_dir.mkdir(mode=0o700, exist_ok=True)
        try:
            os.chmod(self.audio_dir, 0o700)
        except OSError:
            pass
        self.transcript_path = self.base_dir / "transcript.jsonl"
        self.state_path = self.base_dir / "session.json"
        if self.state_path.exists():
            raw = json.loads(self.state_path.read_text())
            self.state = SessionState(**raw)
        else:
            self.state = SessionState(
                session_id=self.session_id,
                started_at=datetime.now(timezone.utc).isoformat(),
            )
            self._write_state()

    def _write_state(self) -> None:
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(self.state), indent=2))
        os.replace(tmp, self.state_path)

    def update(self, **kwargs) -> None:
        for k, v in kwargs.items():
            if hasattr(self.state, k):
                setattr(self.state, k, v)
        self._write_state()

    def close(self) -> None:
        self.state.closed_at = datetime.now(timezone.utc).isoformat()
        self._write_state()

    @classmethod
    def list_sessions(cls, base_dir: Path | None = None) -> list[Path]:
        d = base_dir or LIVE_DIR
        if not d.exists():
            return []
        return sorted([p for p in d.iterdir() if p.is_dir()])

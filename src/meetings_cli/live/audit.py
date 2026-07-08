"""Tamper-evident audit log — append-only JSONL with Merkle chain.

Mandatory for every live session. Cannot be disabled via profile.
File at ~/.local/share/meetings-cli/audit/<session>.jsonl mode 0600.
Each record carries prev_sha256 of previous canonical line. Session-close
writes ephemeral key signature to <session>.sig.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

AUDIT_DIR = Path.home() / ".local" / "share" / "meetings-cli" / "audit"

EventKind = str  # "stt_chunk" | "llm_call" | "redaction" | "kg_write" | "consent" | "session_start" | "session_close"


def _canonical(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class AuditLog:
    GENESIS = "0" * 64

    def __init__(self, session_id: str, audit_dir: Path | None = None):
        self.session_id = session_id
        self.dir = audit_dir or AUDIT_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / f"{session_id}.jsonl"
        self.sig_path = self.dir / f"{session_id}.sig"
        self._key = secrets.token_bytes(32)
        self._prev = self._tail_hash()
        if not self.path.exists():
            self.path.touch(mode=0o600)
        else:
            os.chmod(self.path, 0o600)

    def _tail_hash(self) -> str:
        if not self.path.exists():
            return self.GENESIS
        last_line = None
        with self.path.open("rb") as f:
            for raw in f:
                if raw.strip():
                    last_line = raw
        if last_line is None:
            return self.GENESIS
        rec = json.loads(last_line)
        return rec["sha256"]

    def append(self, kind: EventKind, payload: dict[str, Any]) -> str:
        body = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "session_id": self.session_id,
            "kind": kind,
            "prev_sha256": self._prev,
            "payload": payload,
        }
        canon = _canonical(body)
        sha = _sha256_hex(canon)
        rec = dict(body, sha256=sha)
        line = json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n"
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        self._prev = sha
        return sha

    def close(self) -> Path:
        self.append("session_close", {"closed_at": time.time()})
        tail = self._prev
        sig = hmac.new(self._key, tail.encode(), hashlib.sha256).hexdigest()
        sig_payload = {
            "session_id": self.session_id,
            "tail_sha256": tail,
            "sig_hmac_sha256": sig,
            "key_hex": self._key.hex(),
        }
        self.sig_path.write_text(json.dumps(sig_payload, indent=2))
        os.chmod(self.sig_path, 0o600)
        return self.sig_path


def verify_chain(path: Path) -> tuple[bool, str | None]:
    """Re-walk JSONL, recomputing sha256 on canonical body. Return (ok, err)."""
    prev = AuditLog.GENESIS
    with path.open("rb") as f:
        for i, raw in enumerate(f):
            if not raw.strip():
                continue
            rec = json.loads(raw)
            claimed = rec.pop("sha256")
            if rec.get("prev_sha256") != prev:
                return False, f"line {i+1}: prev_sha256 mismatch (chain broken)"
            recomputed = _sha256_hex(_canonical(rec))
            if recomputed != claimed:
                return False, f"line {i+1}: sha256 mismatch (line tampered)"
            prev = claimed
    return True, None


def verify_signature(jsonl_path: Path, sig_path: Path) -> tuple[bool, str | None]:
    sig = json.loads(sig_path.read_text())
    tail = None
    with jsonl_path.open("rb") as f:
        for raw in f:
            if raw.strip():
                rec = json.loads(raw)
                tail = rec["sha256"]
    if tail != sig["tail_sha256"]:
        return False, "tail hash mismatch"
    expected = hmac.new(bytes.fromhex(sig["key_hex"]), tail.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig["sig_hmac_sha256"]):
        return False, "hmac signature invalid"
    return True, None

"""Summarizer cycle.

Every cost.insight_cadence_seconds:
  1. Read new redacted JSONL lines since session.state.last_summarized_offset
  2. Build rolling window string
  3. Call Ollama gpt-oss:120b-cloud via ConceptKG llm.OllamaLLM(live_mode=True)
  4. Parse strict JSON {decisions, actions, manual_steps, mentions}
  5. Run Stage B Presidio on each surfaced string (catch re-identifiable phrasings)
  6. Persist to summaries/ dir, advance session offset, audit log entry

Stage B is mandatory before any consumer (insight detector, KG write) sees text.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .audit import AuditLog
from .buffer import RollingBuffer
from .session import Session


class ProviderDenied(Exception):
    pass


@dataclass
class SummaryCycle:
    started_at: float
    ended_at: float
    window_chars: int
    cycle_seconds: float
    json_text: str
    parsed: dict
    redacted_parsed: dict
    error: str | None = None


@dataclass
class Summarizer:
    session: Session
    profile: object
    audit: AuditLog | None = None
    llm: object | None = None
    redactor: object | None = None
    prompt_template: str | None = None

    def _ensure_llm(self):
        if self.llm is not None:
            return self.llm
        providers = list(self.profile.privacy.allowed_llm_providers)
        if not providers:
            raise ProviderDenied("no allowed_llm_providers in profile")
        if providers != ["ollama"] and not self.profile.privacy.cloud_llm_allowed:
            raise ProviderDenied(
                f"non-ollama provider in chain {providers} but cloud_llm_allowed=False"
            )
        from conceptkg.extract.llm import OllamaLLM
        self.llm = OllamaLLM(
            live_mode=True,
            live_timeout_seconds=self.profile.cost.cycle_wall_timeout_seconds,
        )
        return self.llm

    def _ensure_redactor(self):
        if self.redactor is not None:
            return self.redactor
        from conceptkg.redact import get_redactor
        self.redactor = get_redactor()
        return self.redactor

    def _ensure_prompt(self) -> str:
        if self.prompt_template is not None:
            return self.prompt_template
        from conceptkg.extract.prompts import LIVE_SUMMARY_PROMPT
        self.prompt_template = LIVE_SUMMARY_PROMPT
        return self.prompt_template

    def _read_window(self) -> tuple[str, int]:
        buf = RollingBuffer(self.session)
        try:
            lines, new_offset = buf.read_since_offset(self.session.state.last_summarized_offset)
        finally:
            buf.close()
        text = "\n".join(l.text for l in lines)
        return text, new_offset

    def _stage_b_redact(self, parsed: dict) -> dict:
        red = self._ensure_redactor()
        def _scrub(s: str) -> str:
            if not isinstance(s, str):
                return s
            return red.redact(s).redacted_text
        out = {
            "decisions": [_scrub(x) for x in parsed.get("decisions", [])],
            "manual_steps": [_scrub(x) for x in parsed.get("manual_steps", [])],
            "mentions": [_scrub(x) for x in parsed.get("mentions", [])],
            "actions": [],
        }
        for a in parsed.get("actions", []):
            if isinstance(a, dict):
                out["actions"].append({
                    "what": _scrub(a.get("what", "")),
                    "who": _scrub(a.get("who")) if a.get("who") else None,
                    "due": a.get("due"),
                })
            else:
                out["actions"].append({"what": _scrub(str(a)), "who": None, "due": None})
        return out

    def run_cycle(self) -> SummaryCycle:
        started = time.time()
        text, new_offset = self._read_window()
        if not text.strip():
            return SummaryCycle(
                started_at=started, ended_at=time.time(),
                window_chars=0, cycle_seconds=0.0,
                json_text="{}", parsed={}, redacted_parsed={},
                error="empty_window",
            )
        prompt_tpl = self._ensure_prompt()
        prompt = prompt_tpl.format(transcript=text)
        llm = self._ensure_llm()
        cap = self.profile.cost.max_tokens_per_cycle
        try:
            raw = llm.complete(prompt, max_tokens=cap)
        except Exception as e:
            ended = time.time()
            if self.audit is not None:
                self.audit.append("llm_call", {
                    "model": getattr(llm, "model", "?"),
                    "tokens_cap": cap,
                    "error": repr(e),
                    "elapsed_s": ended - started,
                })
            return SummaryCycle(
                started_at=started, ended_at=ended,
                window_chars=len(text), cycle_seconds=ended - started,
                json_text="", parsed={}, redacted_parsed={}, error=repr(e),
            )
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = _salvage_json(raw) or {}
        redacted = self._stage_b_redact(parsed) if parsed else {}
        ended = time.time()
        cyc = SummaryCycle(
            started_at=started, ended_at=ended,
            window_chars=len(text), cycle_seconds=ended - started,
            json_text=raw, parsed=parsed, redacted_parsed=redacted,
        )
        self.session.update(last_summarized_offset=new_offset)
        if self.audit is not None:
            self.audit.append("llm_call", {
                "model": getattr(llm, "model", "?"),
                "tokens_cap": cap,
                "window_chars": len(text),
                "elapsed_s": ended - started,
            })
            self.audit.append("redaction", {
                "stage": "B",
                "actions": len(redacted.get("actions", [])),
                "mentions": len(redacted.get("mentions", [])),
            })
        return cyc

    def write_cycle_log(self, cyc: SummaryCycle) -> Path:
        log_path = self.session.base_dir / "summaries.jsonl"
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ended_at": cyc.ended_at,
                "cycle_seconds": cyc.cycle_seconds,
                "window_chars": cyc.window_chars,
                "redacted": cyc.redacted_parsed,
                "error": cyc.error,
            }, ensure_ascii=False) + "\n")
        return log_path


def _salvage_json(raw: str) -> dict | None:
    """Best-effort: find first { ... matching } and parse."""
    if not raw:
        return None
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None

"""Profile boost scoring for DiscoveryResult.hits and Insight ranking.

Reads profile.boost_weights — a dict of `concept_kind → multiplier` and
`tag → multiplier`. Adds `profile_boost` to each hit, re-sorts by
`rrf_score + profile_boost`.
"""
from __future__ import annotations

from dataclasses import dataclass


def _hit_boost(hit, weights: dict[str, float]) -> float:
    if not weights:
        return 0.0
    boost = 0.0
    meta = getattr(hit, "metadata", {}) or {}
    kind = meta.get("concept_kind")
    if kind and kind in weights:
        boost += weights[kind]
    tags = meta.get("tags") or []
    for t in tags:
        if t in weights:
            boost += weights[t]
    return boost


def score_hits(hits: list, profile) -> list:
    weights = dict(profile.boost_weights or {})
    out = []
    for h in hits:
        b = _hit_boost(h, weights)
        if hasattr(h, "metadata"):
            h.metadata = dict(h.metadata or {})
            h.metadata["profile_boost"] = b
        out.append((b + getattr(h, "rrf_score", 0.0), h))
    out.sort(key=lambda x: -x[0])
    return [h for _, h in out]


def score_insights(insights: list, profile) -> list:
    """Re-rank insights by score + per-kind weight if any."""
    weights = dict(profile.boost_weights or {})
    def rank_key(i):
        kind_boost = weights.get(i.kind, 0.0)
        sev_weight = {"MED": 2.0, "LOW": 1.0, "LOG": 0.0}.get(i.severity, 0.0)
        return -(sev_weight + i.score + kind_boost)
    return sorted(insights, key=rank_key)


def cap_and_cooldown(insights: list, profile, last_emitted: dict[str, float], now: float | None = None) -> list:
    """Apply rate_limit_per_meeting and 10-min entity cooldown."""
    import time
    now = now or time.time()
    cooldown = profile.ux.cooldown_seconds_per_entity
    cap = profile.ux.rate_limit_per_meeting
    out = []
    for i in insights:
        if any(last_emitted.get(e, 0.0) + cooldown > now for e in i.entities):
            continue
        out.append(i)
        for e in i.entities:
            last_emitted[e] = now
        if len(out) >= cap:
            break
    return out

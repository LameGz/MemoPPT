"""Stateless validator and loader for the frozen ``memoppt.prefs/1`` preference contract (v5.2).

A prefs snapshot is a whitelisted list of numeric layout rules learned from user edits. Every value is
clamped into a safe band so a preference can tighten or nudge a budget but never break the physical
layout gates (capacity, legibility floors). No free-form text is accepted: every string is an opaque
token matching a strict pattern.

Snapshot source priority (zero silent merge):
1. explicit ``prefs`` dict / ``prefs_path`` file -> ``source="external"`` (the local DB is never touched),
2. store mode ``none`` (``--no-local-store`` or ``MEMOPPT_HOST=hermes``) -> empty external snapshot,
3. an existing local SQLite library -> ``image_store.export_prefs_snapshot``,
4. otherwise an empty local snapshot.
"""

from __future__ import annotations

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sys
from typing import Any, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))

PREFS_SCHEMA = "memoppt.prefs/1"
ALLOWED_EFFECTS = ("budget_scale", "max_chars", "font_shift", "demote", "ban", "avoid_block", "min_area")
TARGET_KINDS = ("role", "archetype", "block_kind")
RULE_STATUSES = ("hint", "active", "banned")
SOURCES = ("external", "local")
STORE_MODES = ("auto", "local", "none")
MAX_RULES = 500

VALUE_BOUNDS: dict[str, tuple[float, float]] = {
    "budget_scale": (0.55, 1.15),
    "max_chars": (6, 200),
    "font_shift": (-4, 4),
    "demote": (0.0, 0.25),
    "min_area": (0.05, 0.70),
    "ban": (1, 1),
    "avoid_block": (1, 1),
}
_INT_EFFECTS = ("max_chars", "font_shift", "ban", "avoid_block")

_TOP_KEYS = frozenset({"schema", "source", "scope_id", "revision", "proposal_sha256", "prefs_sha256", "rules"})
_RULE_KEYS = frozenset({"rule_id", "scope", "genre", "target_kind", "target", "effect", "value", "support",
                        "contra", "status"})
_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_GENRE = re.compile(r"[A-Za-z0-9_-]{0,32}")
_SHA = re.compile(r"[0-9a-f]{64}")


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _token(value: Any, err: str, *, default: str | None = None) -> str:
    if value is None and default is not None:
        return default
    if not isinstance(value, str) or not _TOKEN.fullmatch(value) or ".." in value:
        raise ValueError(err)
    return value


def _count(value: Any, err: str) -> int:
    if value is None:
        return 0
    if type(value) is not int or not 0 <= value <= 1_000_000:
        raise ValueError(err)
    return value


def clamp_value(effect: str, value: Any) -> float | int:
    """Clamp a rule value into the effect's safe band (ints for char/px/flag effects)."""
    if effect not in VALUE_BOUNDS:
        raise ValueError("invalid_prefs_effect")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("invalid_prefs_value")
    lo, hi = VALUE_BOUNDS[effect]
    v = max(lo, min(hi, float(value)))
    return int(round(v)) if effect in _INT_EFFECTS else round(v, 4)


def prefs_sha256(snapshot: Mapping[str, Any]) -> str:
    return sha256(_canonical({k: v for k, v in snapshot.items() if k != "prefs_sha256"}).encode("utf-8")).hexdigest()


def _validate_rule(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("invalid_prefs_rule")
    extra = set(raw) - _RULE_KEYS
    if extra:
        raise ValueError("unknown_prefs_rule_field: " + ",".join(sorted(map(str, extra))))
    effect = raw.get("effect")
    if effect not in ALLOWED_EFFECTS:
        raise ValueError("invalid_prefs_effect")
    target_kind = raw.get("target_kind")
    if target_kind not in TARGET_KINDS:
        raise ValueError("invalid_prefs_target_kind")
    genre = raw.get("genre") or ""
    if not isinstance(genre, str) or not _GENRE.fullmatch(genre):
        raise ValueError("invalid_prefs_genre")
    status = raw.get("status", "hint")
    if status not in RULE_STATUSES:
        raise ValueError("invalid_prefs_status")
    value = raw.get("value", 1 if effect in ("ban", "avoid_block") else None)
    return {
        "rule_id": _token(raw.get("rule_id"), "invalid_prefs_rule_id"),
        "scope": _token(raw.get("scope"), "invalid_prefs_scope", default="global"),
        "genre": genre,
        "target_kind": target_kind,
        "target": _token(raw.get("target"), "invalid_prefs_target"),
        "effect": effect,
        "value": clamp_value(effect, value),
        "support": _count(raw.get("support"), "invalid_prefs_support"),
        "contra": _count(raw.get("contra"), "invalid_prefs_contra"),
        "status": status,
    }


def validate_prefs(raw: Any) -> dict[str, Any]:
    """Strictly validate / canonicalize a ``memoppt.prefs/1`` snapshot and stamp ``prefs_sha256``.

    Unknown keys, free-form strings, bad enums or duplicate rule ids raise ``ValueError``. Numeric values
    are clamped (never rejected) into the safe band of their effect. A supplied ``prefs_sha256`` must match
    the hash of the canonical snapshot.
    """
    if not isinstance(raw, dict) or raw.get("schema") != PREFS_SCHEMA:
        raise ValueError("invalid_prefs_schema")
    extra = set(raw) - _TOP_KEYS
    if extra:
        raise ValueError("unknown_prefs_field: " + ",".join(sorted(map(str, extra))))
    source = raw.get("source", "external")
    if source not in SOURCES:
        raise ValueError("invalid_prefs_source")
    proposal = raw.get("proposal_sha256") or ""
    if not isinstance(proposal, str) or (proposal and not _SHA.fullmatch(proposal)):
        raise ValueError("invalid_prefs_proposal_sha256")
    rules_raw = raw.get("rules", [])
    if not isinstance(rules_raw, list) or len(rules_raw) > MAX_RULES:
        raise ValueError("invalid_prefs_rules")
    rules = [_validate_rule(r) for r in rules_raw]
    ids = [r["rule_id"] for r in rules]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate_prefs_rule_id")
    out: dict[str, Any] = {
        "schema": PREFS_SCHEMA,
        "source": source,
        "scope_id": _token(raw.get("scope_id"), "invalid_prefs_scope_id", default="global"),
        "revision": _token(raw.get("revision"), "invalid_prefs_revision", default="r0"),
        "proposal_sha256": proposal,
        "rules": sorted(rules, key=lambda r: r["rule_id"]),
    }
    digest = prefs_sha256(out)
    given = raw.get("prefs_sha256")
    if given is not None and given != digest:
        raise ValueError("prefs_sha256_mismatch")
    out["prefs_sha256"] = digest
    return out


def empty_prefs(*, source: str = "external", scope_id: str = "global") -> dict[str, Any]:
    return validate_prefs({"schema": PREFS_SCHEMA, "source": source, "scope_id": scope_id, "revision": "r0",
                           "rules": []})


def resolve_store_mode(store_mode: str = "auto", no_local_store: bool = False,
                       env: Mapping[str, str] | None = None) -> str:
    """``none`` when local learning is disabled (flag, explicit mode or a Hermes host), else ``local``."""
    if store_mode not in STORE_MODES:
        raise ValueError("invalid_store_mode")
    if no_local_store or store_mode == "none":
        return "none"
    # Host isolation also applies to a caller that forwards a default --store local.
    if str((os.environ if env is None else env).get("MEMOPPT_HOST", "")).strip().lower() == "hermes":
        return "none"
    return "local"


def load_prefs_snapshot(*, prefs: dict[str, Any] | None = None, prefs_path: str | Path | None = None,
                        db_path: str | Path | None = None, store_mode: str = "auto", no_local_store: bool = False,
                        scope_id: str = "global", genre: str | None = None,
                        env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Load exactly one prefs source by strict priority (never merges external and local rules)."""
    if prefs is not None or prefs_path is not None:
        raw = prefs if prefs is not None else json.loads(Path(prefs_path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("invalid_prefs_schema")
        raw = {k: v for k, v in raw.items() if k != "prefs_sha256"} if raw.get("source") != "external" else raw
        return validate_prefs({**raw, "source": "external"})
    if resolve_store_mode(store_mode, no_local_store, env) == "none":
        return empty_prefs(source="external", scope_id=scope_id)
    if db_path and Path(db_path).is_file():
        import image_store  # lazy: image_store imports this module
        return image_store.export_prefs_snapshot(db_path, scope_id=scope_id, genre=genre)
    return empty_prefs(source="local", scope_id=scope_id)


def rules_for(prefs: dict[str, Any] | None, *, target_kind: str, targets: tuple[str, ...] | list[str],
              status: str | tuple[str, ...] = "active", genre: str | None = None,
              effects: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    """Rules of a validated snapshot that hit one of ``targets`` (genre ``""`` matches every genre)."""
    if not prefs:
        return []
    statuses = (status,) if isinstance(status, str) else tuple(status)
    return [r for r in prefs.get("rules", ())
            if r["target_kind"] == target_kind and r["target"] in targets and r["status"] in statuses
            and r["genre"] in ("", genre or "") and (effects is None or r["effect"] in effects)]

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared canonical taxonomy loader & strict normalizer for agent-to-ppt-kit v3.5.

Eliminates silent empty recalls caused by inconsistent genre / intent / page_type
names across ref_ingest, judgment_store, library_db, adaptive_render, and hermes_ppt.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

TAXONOMY_PATH = Path(__file__).resolve().parent.parent / "taxonomy.json"


@lru_cache(maxsize=4)
def load_taxonomy(path: str | Path | None = None) -> dict[str, Any]:
    p = Path(path) if path else TAXONOMY_PATH
    return json.loads(p.read_text(encoding="utf-8"))


def normalize_genre(value: str, strict: bool = True) -> str:
    tax = load_taxonomy()
    raw = (value or "").strip()
    low = raw.lower()
    for canon, spec in tax["genres"].items():
        if low == canon.lower():
            return canon
        if low == str(spec.get("label_zh", "")).lower():
            return canon
        for alias in spec.get("aliases", []):
            if low == str(alias).lower():
                return canon
    if strict:
        valid = sorted(tax["genres"].keys())
        raise ValueError(f"unknown genre={value!r}; canonical genres: {valid}")
    return low


def normalize_intent(value: str, strict: bool = True) -> str:
    """Normalize any intent or legacy page_type string into a canonical intent."""
    tax = load_taxonomy()
    raw = (value or "").strip()
    low = raw.lower()
    for canon, spec in tax["intents"].items():
        if low == canon.lower():
            return canon
        for alias in spec.get("aliases", []):
            if low == str(alias).lower():
                return canon
    if strict:
        valid = sorted(tax["intents"].keys())
        raise ValueError(f"unknown intent/page_type={value!r}; canonical intents: {valid}")
    return low


def intent_to_archetype(intent: str) -> tuple[str, str]:
    """Return (archetype, default_variant) for a canonical or aliased intent."""
    canon = normalize_intent(intent, strict=True)
    spec = load_taxonomy()["intents"][canon]
    return str(spec["archetype"]), str(spec["variant"])


def trusted_entity_sources() -> set[str]:
    return set(load_taxonomy()["entity_sources"]["trusted_hard_filter"])

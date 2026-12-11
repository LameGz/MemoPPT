#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Falsifiable PPT layout & style judgment store for Hermes self-learning (v3).

Turns reference dissections and user approvals/rejections into a structured,
machine-checkable JSONL ledger (`judgments.jsonl`) that plugs directly into
Hermes Skill orchestration and `MEMORY.md` without bloating context.

Precedence contract: current_request > judgment > genre_template > baseline.
Subcommands:
  record           Validate & append a falsifiable layout/style judgment
  recall           Retrieve Top-K approved rules & avoid anti-patterns
  distill-preview  Group accumulated rulings (default threshold=10) for review
  sync-memory      Update bounded digest block inside Hermes MEMORY.md

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    write_json,
)
from _taxonomy import normalize_genre, normalize_intent  # noqa: E402

MEMORY_START = "<!-- AGENT-PPT-JUDGMENTS:START -->"
MEMORY_END = "<!-- AGENT-PPT-JUDGMENTS:END -->"


def _load_records(store_path: Path) -> list[dict[str, Any]]:
    if not store_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    for idx, line in enumerate(store_path.read_text(encoding="utf-8").splitlines(), 1):
        s = line.strip()
        if not s:
            continue
        try:
            records.append(json.loads(s))
        except json.JSONDecodeError as exc:
            raise ValueError(f"corrupt JSONL at {store_path}:{idx}: {exc}") from exc
    return records


def _validate_relations(relations: Any) -> list[str]:
    problems: list[str] = []
    if not isinstance(relations, list):
        return ["relations must be a JSON list"]
    for i, rel in enumerate(relations):
        if not isinstance(rel, dict):
            problems.append(f"relations[{i}] must be an object")
            continue
        reg = rel.get("region")
        if (
            not isinstance(reg, list)
            or len(reg) != 4
            or not all(isinstance(v, (int, float)) and 0.0 <= float(v) <= 1.0 for v in reg)
        ):
            problems.append(f"relations[{i}].region must be 4 normalized floats [x,y,w,h] in [0,1]")
        if not str(rel.get("must_preserve") or "").strip():
            problems.append(f"relations[{i}].must_preserve must be non-empty")
        if not str(rel.get("failure_signal") or "").strip():
            problems.append(f"relations[{i}].failure_signal must be non-empty")
    return problems


def _next_id(records: list[dict[str, Any]]) -> str:
    max_num = 0
    for rec in records:
        m = re.match(r"^J(\d+)$", str(rec.get("id") or ""))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"J{max_num + 1:03d}"


def record_judgment(
    store_path: str | Path,
    genre: str,
    page_type: str,
    rule_summary: str,
    verdict: str = "approved",
    relations: list[dict[str, Any]] | None = None,
    applies_when: dict[str, Any] | None = None,
    source_ref: dict[str, Any] | None = None,
    judgment_id: str | None = None,
) -> dict[str, Any]:
    sp = Path(store_path)
    problems: list[str] = []
    if not genre.strip():
        problems.append("genre must be non-empty")
    if not page_type.strip():
        problems.append("page_type must be non-empty")
    if len(rule_summary.strip()) < 8:
        problems.append("rule_summary must be a concrete rule (>= 8 chars), not empty praise")
    if verdict not in ("approved", "rejected"):
        problems.append(f"verdict must be 'approved' or 'rejected', got {verdict!r}")
    if relations:
        problems.extend(_validate_relations(relations))
    try:
        canon_genre = normalize_genre(genre, strict=True) if genre.strip() else ""
    except ValueError as exc:
        problems.append(str(exc))
        canon_genre = ""
    try:
        canon_pt = normalize_intent(page_type, strict=True) if page_type.strip() else ""
    except ValueError as exc:
        problems.append(str(exc))
        canon_pt = ""
    if problems:
        return make_report("judgment_store", "failed", problems=problems)

    existing = _load_records(sp)
    if judgment_id and any(r.get("id") == judgment_id for r in existing):
        return make_report("judgment_store", "failed", problems=[f"duplicate judgment id: {judgment_id}"])
    jid = judgment_id or _next_id(existing)
    entry = {
        "id": jid,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "genre": canon_genre,
        "page_type": canon_pt,
        "rule_summary": rule_summary.strip(),
        "relations": relations or [],
        "applies_when": applies_when or {},
        "source_ref": source_ref or {},
        "verdict": verdict,
        "status": "active",
    }
    sp.parent.mkdir(parents=True, exist_ok=True)
    with sp.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    return make_report(
        "judgment_store",
        "passed",
        metrics={"action": "record", "id": jid, "total_records": len(existing) + 1},
        record=entry,
    )


def recall_judgments(
    store_path: str | Path,
    genre: str | None = None,
    page_type: str | None = None,
    query: str | None = None,
    top_k: int = 3,
) -> dict[str, Any]:
    sp = Path(store_path)
    records = [r for r in _load_records(sp) if r.get("status", "active") == "active"]
    g_norm = normalize_genre(genre, strict=True) if (genre or "").strip() else ""
    pt_norm = normalize_intent(page_type, strict=False) if (page_type or "").strip() else ""
    q_tokens = [t for t in re.split(r"[\s,，/]+", (query or "").strip().lower()) if t]

    scored_approved: list[tuple[tuple[int, int], dict[str, Any]]] = []
    scored_rejected: list[tuple[tuple[int, int], dict[str, Any]]] = []

    for idx, rec in enumerate(records):
        rg = normalize_genre(str(rec.get("genre", "")), strict=False) if rec.get("genre") else ""
        rpt = normalize_intent(str(rec.get("page_type", "")), strict=False) if rec.get("page_type") else ""
        # Strict genre isolation when caller specifies --genre (prevent cross-genre bleed)
        if g_norm and rg != g_norm:
            continue
        score = 0
        if g_norm and rg == g_norm:
            score += 4
        if pt_norm and rpt == pt_norm:
            score += 4
        if not g_norm and not pt_norm:
            score += 1
        if q_tokens:
            hay = f"{rg} {rpt} {rec.get('rule_summary', '')}".lower()
            hits = sum(1 for tok in q_tokens if tok in hay)
            score += hits * 2
        if score <= 0:
            continue
        bucket = scored_approved if rec.get("verdict") == "approved" else scored_rejected
        # Higher score first, then newer records (higher idx) first
        bucket.append(((score, idx), rec))

    scored_approved.sort(key=lambda item: item[0], reverse=True)
    scored_rejected.sort(key=lambda item: item[0], reverse=True)

    approved = [r for _, r in scored_approved[:top_k]]
    avoid = [r for _, r in scored_rejected[:top_k]]

    return make_report(
        "judgment_store",
        "passed",
        metrics={
            "action": "recall",
            "total_active": len(records),
            "approved_returned": len(approved),
            "avoid_returned": len(avoid),
            "precedence": "current_request > judgment > genre_template > baseline",
        },
        approved_rules=approved,
        avoid_rules=avoid,
    )


def distill_preview(store_path: str | Path, threshold: int = 10) -> dict[str, Any]:
    sp = Path(store_path)
    records = [r for r in _load_records(sp) if r.get("status", "active") == "active"]
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        key = f"{rec.get('genre', 'general')}::{rec.get('page_type', 'generic')}"
        grouped[key].append(rec)

    candidates: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for key, items in sorted(grouped.items()):
        verdicts = {r.get("verdict") for r in items}
        if len(verdicts) > 1:
            conflicts.append({
                "bucket": key,
                "ids": [r.get("id") for r in items],
                "reason": "contains both approved and rejected rulings; requires human resolution",
            })
        candidates.append({
            "bucket": key,
            "count": len(items),
            "approved_ids": [r.get("id") for r in items if r.get("verdict") == "approved"],
            "rejected_ids": [r.get("id") for r in items if r.get("verdict") == "rejected"],
            "latest_rule": items[-1].get("rule_summary", ""),
        })

    ready = len(records) >= threshold
    return make_report(
        "judgment_store",
        "passed",
        metrics={
            "action": "distill-preview",
            "active_count": len(records),
            "threshold": threshold,
            "ready_to_distill": ready,
            "buckets": len(candidates),
            "conflicts": len(conflicts),
        },
        candidates=candidates,
        conflicts=conflicts,
    )


def sync_memory_markdown(store_path: str | Path, memory_md: str | Path, max_entries: int = 3) -> dict[str, Any]:
    """Write a compact <=300-char pointer block into Hermes MEMORY.md (respects 2,200-char cap)."""
    sp = Path(store_path)
    mp = Path(memory_md)
    records = [r for r in _load_records(sp) if r.get("status", "active") == "active"]
    # Keep pointer strictly <=300 chars total: pointer line + at most 1 latest AVOID (or latest ruling)
    pointer = f"PPT rulings({len(records)}): `{sp.name}`; run `judgment_store.py recall --genre <g>`."
    rejected = [r for r in records if r.get("verdict") == "rejected"]
    highlight = rejected[-1] if rejected else (records[-1] if records else None)

    lines = [MEMORY_START, pointer]
    synced = 0
    if highlight is not None and max_entries > 0:
        tag = "AVOID" if highlight.get("verdict") == "rejected" else "OK"
        rid = str(highlight.get("id", "?"))[:12]
        rg = str(highlight.get("genre", ""))[:16]
        base_len = len("\n".join(lines + [MEMORY_END])) + 1
        prefix = f"- [{rid}][{tag}] {rg}: "
        budget = 300 - base_len - len(prefix)
        if budget >= 12:
            summary = str(highlight.get("rule_summary", "")).strip()[:budget]
            lines.append(f"{prefix}{summary}")
            synced = 1
    lines.append(MEMORY_END)
    block = "\n".join(lines)
    if len(block) > 300:
        # Hard safety cap: drop summary line and trim pointer so block is strictly <=300 chars
        max_ptr = 300 - len(MEMORY_START) - len(MEMORY_END) - 2
        block = f"{MEMORY_START}\n{pointer[:max_ptr]}\n{MEMORY_END}"
        synced = 0

    mp.parent.mkdir(parents=True, exist_ok=True)
    if mp.is_file():
        existing = mp.read_text(encoding="utf-8")
        pattern = re.compile(re.escape(MEMORY_START) + r".*?" + re.escape(MEMORY_END), re.DOTALL)
        if pattern.search(existing):
            updated = pattern.sub(lambda _m: block, existing)
        else:
            updated = existing.rstrip() + "\n\n" + block + "\n"
    else:
        updated = block + "\n"
    mp.write_text(updated, encoding="utf-8")

    return make_report(
        "judgment_store",
        "passed",
        metrics={
            "action": "sync-memory",
            "memory_file": str(mp),
            "entries_synced": synced,
            "block_chars": len(block),
        },
    )


def retire_judgment(
    store_path: str | Path,
    judgment_id: str,
    *,
    superseded_by: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Mark an outdated ruling as retired/superseded without deleting audit history."""
    sp = Path(store_path)
    records = _load_records(sp)
    found = False
    new_status = "superseded" if superseded_by else "retired"
    for r in records:
        if r.get("id") == judgment_id:
            r["status"] = new_status
            r["retired_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if superseded_by:
                r["superseded_by"] = superseded_by
            if reason:
                r["retire_reason"] = reason
            found = True
            break
    if not found:
        return make_report("judgment_store", "failed", problems=[f"judgment id not found: {judgment_id}"])
    sp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    return make_report(
        "judgment_store",
        "passed",
        metrics={"action": "retire", "id": judgment_id, "new_status": new_status, "superseded_by": superseded_by},
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="Append a validated judgment")
    p_rec.add_argument("--store", required=True, help="Path to judgments.jsonl")
    p_rec.add_argument("--genre", required=True)
    p_rec.add_argument("--page-type", required=True)
    p_rec.add_argument("--rule", required=True, help="Concrete rule summary")
    p_rec.add_argument("--verdict", choices=("approved", "rejected"), default="approved")
    p_rec.add_argument("--relations-json", help="JSON list of {region, must_preserve, failure_signal}")
    p_rec.add_argument("--applies-when-json", help="Optional JSON object of applicability conditions")
    p_rec.add_argument("--source-file", help="Optional reference filename")
    p_rec.add_argument("--source-slide", type=int, help="Optional reference slide number")
    p_rec.add_argument("--source-sha", help="Optional reference file SHA-256")
    p_rec.add_argument("--id", help="Optional explicit ID like J021")

    p_rcl = sub.add_parser("recall", help="Recall Top-K active judgments")
    p_rcl.add_argument("--store", required=True)
    p_rcl.add_argument("--genre")
    p_rcl.add_argument("--page-type")
    p_rcl.add_argument("--query")
    p_rcl.add_argument("--top", type=int, default=3)

    p_dst = sub.add_parser("distill-preview", help="Preview distillation candidates")
    p_dst.add_argument("--store", required=True)
    p_dst.add_argument("--threshold", type=int, default=10)

    p_mem = sub.add_parser("sync-memory", help="Sync bounded digest into Hermes MEMORY.md")
    p_mem.add_argument("--store", required=True)
    p_mem.add_argument("--memory-md", required=True)
    p_mem.add_argument("--max-entries", type=int, default=12)

    p_ret = sub.add_parser("retire", help="Retire or supersede an outdated judgment")
    p_ret.add_argument("--store", required=True)
    p_ret.add_argument("--id", required=True)
    p_ret.add_argument("--superseded-by")
    p_ret.add_argument("--reason", default="")

    args = ap.parse_args()
    try:
        if args.cmd == "record":
            rels = json.loads(args.relations_json) if args.relations_json else None
            applies = json.loads(args.applies_when_json) if args.applies_when_json else None
            src_ref = {}
            if args.source_file:
                src_ref["file"] = args.source_file
            if args.source_slide is not None:
                src_ref["slide"] = args.source_slide
            if args.source_sha:
                src_ref["sha256"] = args.source_sha
            report = record_judgment(
                args.store,
                genre=args.genre,
                page_type=args.page_type,
                rule_summary=args.rule,
                verdict=args.verdict,
                relations=rels,
                applies_when=applies,
                source_ref=src_ref,
                judgment_id=args.id,
            )
        elif args.cmd == "recall":
            report = recall_judgments(
                args.store,
                genre=args.genre,
                page_type=args.page_type,
                query=args.query,
                top_k=args.top,
            )
        elif args.cmd == "distill-preview":
            report = distill_preview(args.store, threshold=args.threshold)
        elif args.cmd == "retire":
            report = retire_judgment(args.store, args.id, superseded_by=args.superseded_by, reason=args.reason)
        else:
            report = sync_memory_markdown(args.store, args.memory_md, max_entries=args.max_entries)
    except Exception as exc:
        report = make_report("judgment_store", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()

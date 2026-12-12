#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-growing reusable HTML+SVG Template Library backed by library.sqlite + events.jsonl (v3.6).

Turns boss-approved bespoke HTML slides (authored with `tokens.css`, `data-fact`,
and `data-asset-slot`) into a curated, ranked, reusable template library that
Hermes recalls automatically during `hermes_ppt.py prepare`:
  - `save`            Validate with visual_critic -> extract fact/asset slots -> store HTML + metadata
  - `recall`          Query active templates by canonical genre (+ optional intent), ranked by boss retention
  - `record-outcome`  Track whether boss kept or heavily edited a slide built from a template
  - `retire`          Retire an outdated or underperforming template cleanly

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
from lxml import html as html_parser

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
)
from _taxonomy import normalize_genre, normalize_intent  # noqa: E402
from library_db import _append_event, _open_db  # noqa: E402
from visual_critic import critique_html_dir  # noqa: E402

_CHART_FACT_RE = re.compile(r'"fact"\s*:\s*"([^"]+)"')


def structure_fingerprint(markup: str) -> frozenset[str]:
    """Capture parent/child layout edges independent of copy and bound facts."""
    if not markup.strip():
        return frozenset()
    root = html_parser.document_fromstring(markup)
    body = root.find("body")
    if body is None:
        return frozenset()

    def signature(node):
        classes = ".".join(sorted(node.get("class", "").split()))
        return f"{node.tag}.{classes}[{node.get('data-ppt', '')}]"

    return frozenset(
        f"{signature(node.getparent())}>{signature(node)}"
        for node in body.iterdescendants()
        if isinstance(node.tag, str) and node.tag not in {"script", "style", "meta"}
    )


def structure_similarity(left: frozenset[str], right: frozenset[str]) -> float:
    return len(left & right) / len(left | right) if left and right else 0.0


def _ensure_template_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS html_templates (
            tpl_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            genre TEXT NOT NULL,
            intent TEXT NOT NULL,
            html_path TEXT NOT NULL,
            preview_path TEXT DEFAULT '',
            fact_slots_json TEXT NOT NULL,
            asset_slots_json TEXT NOT NULL,
            source_deck_sha TEXT DEFAULT '',
            kept_count INTEGER NOT NULL DEFAULT 0,
            edited_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        """
    )

    if "structure_fp" not in {row[1] for row in conn.execute("PRAGMA table_info(html_templates)")}:
        conn.execute("ALTER TABLE html_templates ADD COLUMN structure_fp TEXT")




def _extract_slots(html_text: str) -> tuple[list[str], list[str]]:
    doc = html_parser.document_fromstring(html_text or "<html></html>")
    facts = [v.strip() for v in doc.xpath("//*[@data-fact]/@data-fact")]
    f_slots = list(dict.fromkeys(facts + _CHART_FACT_RE.findall(html_text)))
    a_slots = list(dict.fromkeys(v.strip() for v in doc.xpath("//img[@data-asset-slot]/@data-asset-slot")))
    return f_slots, a_slots


def save_template(
    db_path: str | Path,
    events_path: str | Path | None,
    html_file: str | Path,
    genre: str,
    intent: str,
    *,
    name: str = "",
    preview_png: str | Path | None = None,
    critic_html_file: str | Path | None = None,
    source_deck_sha: str = "",
    skip_critic: bool = False,
    initial_kept: int = 1,
    credited_template_id: str | None = None,
) -> dict[str, Any]:
    src = Path(html_file).resolve()
    if not src.is_file():
        return make_report("template_store", "failed", problems=[f"HTML file not found: {src}"])

    canon_genre = normalize_genre(genre, strict=True)
    canon_intent = normalize_intent(intent, strict=True)

    # Gate template quality via visual_critic before admitting to library (never store broken hollow boxes!).
    # When saving a pre-injection parameterized template (empty data-fact / data-asset-slot), validate against
    # its populated rendered HTML (`critic_html_file`) while storing the clean parameterized source HTML.
    if not skip_critic:
        target_critic = Path(critic_html_file).resolve() if (critic_html_file and Path(critic_html_file).is_file()) else src
        vc = critique_html_dir(target_critic)
        if vc["status"] != "passed":
            return make_report(
                "template_store",
                "failed",
                problems=[f"template failed visual_critic ({len(vc['problems'])} problems)"],
                visual_critic=vc,
            )

    raw_text = src.read_text(encoding="utf-8")
    sha8 = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:8]
    tpl_id = f"tpl_{canon_genre[:8]}_{canon_intent[:8]}_{sha8}"
    tpl_name = (name or src.stem).strip()
    fact_slots, asset_slots = _extract_slots(raw_text)

    dbp = Path(db_path)
    tpl_dir = dbp.parent / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    fp = structure_fingerprint(raw_text)
    encoded_fp = json.dumps(sorted(fp))
    conn = _open_db(dbp)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_template_table(conn)
        matches = []
        for row in conn.execute("SELECT tpl_id, html_path, structure_fp FROM html_templates WHERE genre=? AND intent=? AND status='active'", (canon_genre, canon_intent)):
            other = json.loads(row["structure_fp"]) if row["structure_fp"] else None
            if other is None and Path(row["html_path"]).is_file():
                other = sorted(structure_fingerprint(Path(row["html_path"]).read_text(encoding="utf-8")))
                conn.execute("UPDATE html_templates SET structure_fp=? WHERE tpl_id=?", (json.dumps(other), row["tpl_id"]))
            score = structure_similarity(fp, frozenset(other or []))
            if score >= 0.85:
                matches.append((score, row["tpl_id"]))
        merged_into = max(matches)[1] if matches else None
        tpl_id = merged_into or tpl_id
        if tpl_id == credited_template_id:
            initial_kept = 0
        dst_html = tpl_dir / f"{tpl_id}.html"
        dst_html.write_text(raw_text, encoding="utf-8")

        dst_prev_str = ""
        if preview_png and Path(preview_png).is_file():
            dst_prev = tpl_dir / f"{tpl_id}.png"
            shutil.copy2(preview_png, dst_prev)
            dst_prev_str = str(dst_prev.resolve())

        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            """
            INSERT INTO html_templates
                (tpl_id, name, genre, intent, html_path, preview_path, fact_slots_json, asset_slots_json,
                 source_deck_sha, kept_count, edited_count, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'active', ?)
            ON CONFLICT(tpl_id) DO UPDATE SET
                name=excluded.name,
                html_path=excluded.html_path,
                fact_slots_json=excluded.fact_slots_json, asset_slots_json=excluded.asset_slots_json,
                source_deck_sha=excluded.source_deck_sha,
                preview_path=CASE WHEN excluded.preview_path != '' THEN excluded.preview_path ELSE html_templates.preview_path END,
                kept_count=html_templates.kept_count + excluded.kept_count,
                status='active'
            """,
            (
                tpl_id, tpl_name, canon_genre, canon_intent,
                str(dst_html.resolve()), dst_prev_str,
                json.dumps(fact_slots, ensure_ascii=False),
                json.dumps(asset_slots, ensure_ascii=False),
                source_deck_sha, int(initial_kept), now,
            ),
        )
        conn.execute("UPDATE html_templates SET structure_fp=? WHERE tpl_id=?", (encoded_fp, tpl_id))
        conn.commit()
    finally:
        conn.close()

    if events_path is not None:
        _append_event(
            Path(events_path),
            "template_saved",
            {
                "tpl_id": tpl_id,
                "name": tpl_name,
                "genre": canon_genre,
                "intent": canon_intent,
                "html_path": str(dst_html.resolve()),
                "preview_path": dst_prev_str,
                "fact_slots": fact_slots,
                "asset_slots": asset_slots,
                "source_deck_sha": source_deck_sha,
                "structure_fp": sorted(fp),
                "initial_kept": initial_kept,
            },
        )

    return make_report(
        "template_store",
        "passed",
        metrics={
            "action": "save",
            "merged_into": merged_into,
            "tpl_id": tpl_id,
            "genre": canon_genre,
            "intent": canon_intent,
            "html_path": str(dst_html.resolve()),
            "fact_slots": fact_slots,
            "asset_slots": asset_slots,
        },
    )


def recall_templates(
    db_path: str | Path,
    genre: str,
    *,
    intent: str | None = None,
    top_k: int | None = 4,
    per_intent: int | None = None,
) -> dict[str, Any]:
    canon_genre = normalize_genre(genre, strict=True)
    canon_intent = normalize_intent(intent, strict=True) if intent else None

    dbp = Path(db_path)
    if not dbp.is_file():
        return make_report(
            "template_store",
            "passed",
            metrics={"action": "recall", "genre": canon_genre, "intent": canon_intent, "templates_found": 0},
            templates=[],
        )

    conn = _open_db(dbp)
    try:
        _ensure_template_table(conn)
        if canon_intent:
            rows = conn.execute(
                "SELECT * FROM html_templates WHERE genre = ? AND intent = ? AND status = 'active'",
                (canon_genre, canon_intent),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM html_templates WHERE genre = ? AND status = 'active'",
                (canon_genre,),
            ).fetchall()
    finally:
        conn.close()

    ranked: list[tuple[tuple[float, int, str], dict[str, Any]]] = []
    for r in rows:
        if not Path(r["html_path"]).is_file():
            continue
        kept = int(r["kept_count"] or 0)
        edited = int(r["edited_count"] or 0)
        # Laplace-smoothed boss retention rate (prevents 1/1 from dominating 9/10 while rewarding proven keepers)
        retention = round((kept + 1.0) / (kept + edited + 2.0), 4)
        item = {
            "tpl_id": r["tpl_id"],
            "name": r["name"],
            "genre": r["genre"],
            "intent": r["intent"],
            "html_path": r["html_path"],
            "preview_path": r["preview_path"] or None,
            "fact_slots": json.loads(r["fact_slots_json"] or "[]"),
            "asset_slots": json.loads(r["asset_slots_json"] or "[]"),
            "kept_count": kept,
            "edited_count": edited,
            "retention_score": retention,
        }
        ranked.append(((retention, kept, str(r["created_at"])), item))

    ranked.sort(key=lambda pair: pair[0], reverse=True)
    counts: dict[str, int] = {}
    top = []
    for _, item in ranked:
        intent_key = item["intent"]
        count = counts.get(intent_key, 0)
        if per_intent is None or count < per_intent:
            top.append(item)
            counts[intent_key] = count + 1
    top = top[:top_k]
    return make_report(
        "template_store",
        "passed",
        metrics={"action": "recall", "genre": canon_genre, "intent": canon_intent, "templates_found": len(top)},
        templates=top,
    )


def record_template_outcome(
    db_path: str | Path,
    events_path: str | Path | None,
    tpl_id: str,
    *,
    kept: bool = True,
) -> dict[str, Any]:
    conn = _open_db(Path(db_path))
    try:
        _ensure_template_table(conn)
        col = "kept_count" if kept else "edited_count"
        rc = conn.execute(f"UPDATE html_templates SET {col} = {col} + 1 WHERE tpl_id = ?", (tpl_id,)).rowcount
        conn.commit()
    finally:
        conn.close()
    if rc == 0:
        return make_report("template_store", "failed", problems=[f"unknown tpl_id: {tpl_id}"])
    if events_path is not None:
        _append_event(Path(events_path), "template_outcome", {"tpl_id": tpl_id, "kept": bool(kept)})
    return make_report("template_store", "passed", metrics={"action": "record-outcome", "tpl_id": tpl_id, "kept": bool(kept)})


def retire_template(
    db_path: str | Path,
    events_path: str | Path | None,
    tpl_id: str,
    *,
    reason: str = "",
) -> dict[str, Any]:
    conn = _open_db(Path(db_path))
    try:
        _ensure_template_table(conn)
        rc = conn.execute("UPDATE html_templates SET status = 'retired' WHERE tpl_id = ?", (tpl_id,)).rowcount
        conn.commit()
    finally:
        conn.close()
    if rc == 0:
        return make_report("template_store", "failed", problems=[f"unknown tpl_id: {tpl_id}"])
    if events_path is not None:
        _append_event(Path(events_path), "template_retired", {"tpl_id": tpl_id, "reason": reason})
    return make_report("template_store", "passed", metrics={"action": "retire", "tpl_id": tpl_id})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_s = sub.add_parser("save", help="Validate & save a reusable HTML+SVG template into library.sqlite")
    p_s.add_argument("--db", required=True)
    p_s.add_argument("--events")
    p_s.add_argument("html_file")
    p_s.add_argument("--genre", required=True)
    p_s.add_argument("--intent", required=True)
    p_s.add_argument("--name", default="")
    p_s.add_argument("--preview")
    p_s.add_argument("--critic-html", help="Optional populated rendered HTML to run visual_critic against while storing parameterized source HTML")
    p_s.add_argument("--source-deck-sha", default="")
    p_s.add_argument("--skip-critic", action="store_true")

    p_r = sub.add_parser("recall", help="Recall top self-built HTML templates by genre (+ intent)")
    p_r.add_argument("--db", required=True)
    p_r.add_argument("--genre", required=True)
    p_r.add_argument("--intent")
    p_r.add_argument("--top", type=int, default=4)

    p_o = sub.add_parser("record-outcome", help="Increment kept/edited retention signal for a template")
    p_o.add_argument("--db", required=True)
    p_o.add_argument("--events")
    p_o.add_argument("--id", required=True)
    p_o.add_argument("--outcome", choices=("kept", "edited"), default="kept")

    p_x = sub.add_parser("retire", help="Retire an outdated HTML template")
    p_x.add_argument("--db", required=True)
    p_x.add_argument("--events")
    p_x.add_argument("--id", required=True)
    p_x.add_argument("--reason", default="")

    args = ap.parse_args()
    try:
        if args.cmd == "save":
            report = save_template(
                args.db, args.events, args.html_file, args.genre, args.intent,
                name=args.name, preview_png=args.preview, critic_html_file=args.critic_html,
                source_deck_sha=args.source_deck_sha, skip_critic=args.skip_critic,
            )
        elif args.cmd == "recall":
            report = recall_templates(args.db, args.genre, intent=args.intent, top_k=args.top)
        elif args.cmd == "record-outcome":
            report = record_template_outcome(args.db, args.events, args.id, kept=(args.outcome == "kept"))
        else:
            report = retire_template(args.db, args.events, args.id, reason=args.reason)
    except Exception as exc:
        report = make_report("template_store", "error", problems=[str(exc)])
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

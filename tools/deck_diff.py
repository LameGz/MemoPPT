#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Structured diff learner between generated.pptx and boss-finalized.pptx (v3.5 M3).

Replaces naive mutable `rating + 1` counters with concrete, inspectable edit
signals: detects deleted shapes, moved/resized boxes, font-size changes, text
rewrites, and replaced images so Hermes can propose high-signal candidate
rulings for human confirmation.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import json
import sys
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
from ref_ingest import dissect_pptx  # noqa: E402


def _slide_title_and_tokens(slide_prof: dict[str, Any]) -> tuple[str, set[str]]:
    title = ""
    tokens: set[str] = set()
    best_pt = -1.0
    for ly in slide_prof.get("visual_layers", []):
        txt = (ly.get("full_text") or ly.get("text_preview") or "").strip()
        if txt:
            if ly.get("placeholder") in ("title", "ctrTitle") and not title:
                title = txt[:80]
            else:
                pts = ly.get("font_sizes_pt") or []
                mx = max(pts) if pts else 0.0
                if mx > best_pt:
                    best_pt = mx
                    if not title:
                        title = txt[:80]
            for i in range(0, min(len(txt), 120), 4):
                tokens.add(txt[i : i + 4])
        if ly.get("media_sha256_16"):
            tokens.add(f"pic:{ly['media_sha256_16']}")
        if ly.get("name"):
            tokens.add(f"nm:{ly['name']}")
    return title, tokens


def _align_slides(
    slides_g: list[dict[str, Any]],
    slides_f: list[dict[str, Any]],
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Align slides by content similarity (Jaccard on text/media/name tokens) so deleting/inserting a slide
    produces slide_deleted / slide_added instead of shifting every subsequent slide into bogus diffs."""
    sig_g = [_slide_title_and_tokens(s) for s in slides_g]
    sig_f = [_slide_title_and_tokens(s) for s in slides_f]

    pairs: list[tuple[float, int, int]] = []
    for gi, (tg, tokg) in enumerate(sig_g):
        for fi, (tf, tokf) in enumerate(sig_f):
            union = len(tokg | tokf)
            jacc = (len(tokg & tokf) / union) if union else 0.0
            if tg and tf and tg == tf:
                jacc = max(jacc, 0.85)
            # Slight tie-breaker bonus for same relative order
            order_bonus = 0.05 if gi == fi else 0.0
            score = jacc + order_bonus
            if jacc >= 0.25 or (not tokg and not tokf and gi == fi):
                pairs.append((score, gi, fi))

    pairs.sort(key=lambda x: x[0], reverse=True)
    matched_g: set[int] = set()
    matched_f: set[int] = set()
    aligned: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for _sc, gi, fi in pairs:
        if gi in matched_g or fi in matched_f:
            continue
        matched_g.add(gi)
        matched_f.add(fi)
        aligned.append((slides_g[gi], slides_f[fi]))
    aligned.sort(key=lambda pair: int(pair[0]["page"]))
    deleted_slides = [slides_g[i] for i in range(len(slides_g)) if i not in matched_g]
    added_slides = [slides_f[i] for i in range(len(slides_f)) if i not in matched_f]
    return aligned, deleted_slides, added_slides


def _index_layers(slide_prof: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    name_counts: dict[str, int] = {}
    for ly in slide_prof.get("visual_layers", []):
        nm = str(ly.get("name") or "")
        if nm:
            name_counts[nm] = name_counts.get(nm, 0) + 1
    for idx, ly in enumerate(slide_prof.get("visual_layers", [])):
        nm = str(ly.get("name") or "")
        sid = ly.get("id")
        if nm and name_counts.get(nm, 0) == 1:
            key = nm
        elif sid is not None:
            key = f"{nm or ly.get('kind')}@id{sid}"
        else:
            key = f"{nm or ly.get('kind')}#{idx}"
        if key in out:
            key = f"{key}#{idx}"
        out[key] = ly
    return out


def diff_decks(generated_pptx: str | Path, finalized_pptx: str | Path) -> dict[str, Any]:
    rep_g = dissect_pptx(generated_pptx)
    if rep_g["status"] != "passed":
        return make_report("deck_diff", "failed", problems=[f"generated pptx error: {rep_g['problems']}"])
    rep_f = dissect_pptx(finalized_pptx)
    if rep_f["status"] != "passed":
        return make_report("deck_diff", "failed", problems=[f"finalized pptx error: {rep_f['problems']}"])

    pg = rep_g["profile"]
    pf = rep_f["profile"]
    list_g = sorted(pg.get("slides", []), key=lambda s: int(s["page"]))
    list_f = sorted(pf.get("slides", []), key=lambda s: int(s["page"]))

    changes: list[dict[str, Any]] = []
    candidate_insights: list[str] = []

    if len(list_g) != len(list_f):
        changes.append({
            "kind": "slide_count_changed",
            "generated_slides": len(list_g),
            "finalized_slides": len(list_f),
        })

    aligned, deleted_slides, added_slides = _align_slides(list_g, list_f)
    for ds in deleted_slides:
        t_prev, _ = _slide_title_and_tokens(ds)
        changes.append({"kind": "slide_deleted", "page": int(ds["page"]), "title_preview": t_prev[:50]})
    for ads in added_slides:
        t_prev, _ = _slide_title_and_tokens(ads)
        changes.append({"kind": "slide_added", "page": int(ads["page"]), "title_preview": t_prev[:50]})

    final_ranks = {int(sf["page"]):rank for rank, (_, sf) in
                   enumerate(sorted(aligned, key=lambda pair:int(pair[1]["page"])))}
    for rank, (sg, sf) in enumerate(aligned):
        pnum = int(sg["page"])
        pnum_f = int(sf["page"])
        if rank != final_ranks[pnum_f]:
            changes.append({"kind": "slide_moved", "from_page": pnum, "to_page": pnum_f})
        lg = _index_layers(sg)
        lf = _index_layers(sf)

        # Deleted shapes / cards (and detect real-world Delete + Paste photo swaps across shape names!)
        sf_pic_shas = {ly.get("media_sha256_16") for ly in lf.values() if ly.get("kind") == "pic" and ly.get("media_sha256_16")}
        sg_pic_shas = {ly.get("media_sha256_16") for ly in lg.values() if ly.get("kind") == "pic" and ly.get("media_sha256_16")}
        del_pics: list[tuple[str, dict[str, Any]]] = []
        add_pics: list[tuple[str, dict[str, Any]]] = []

        for name, item_g in lg.items():
            if name not in lf:
                entry = {
                    "page": pnum,
                    "kind": "shape_deleted",
                    "name": name,
                    "element_kind": item_g.get("kind"),
                    "text_preview": item_g.get("text_preview", "")[:40],
                }
                if item_g.get("kind") == "pic" and item_g.get("media_sha256_16"):
                    entry["media_sha256_16"] = item_g["media_sha256_16"]
                    if not str(name).lower().startswith("background") and item_g["media_sha256_16"] not in sf_pic_shas:
                        del_pics.append((name, item_g))
                changes.append(entry)

        # Added shapes
        for name, item_f in lf.items():
            if name not in lg:
                entry = {
                    "page": pnum,
                    "kind": "shape_added",
                    "name": name,
                    "element_kind": item_f.get("kind"),
                    "text_preview": item_f.get("text_preview", "")[:40],
                }
                if item_f.get("kind") == "pic" and item_f.get("media_sha256_16"):
                    entry["media_sha256_16"] = item_f["media_sha256_16"]
                    if not str(name).lower().startswith("background") and item_f["media_sha256_16"] not in sg_pic_shas:
                        add_pics.append((name, item_f))
                changes.append(entry)

        # Pair deleted & pasted foreground pictures on the same slide as image_replaced
        for (dn, dg), (an, af) in zip(del_pics, add_pics):
            if dg.get("bbox") == af.get("bbox"):
                changes = [c for c in changes if not (
                    c.get("page") == pnum and
                    (c["kind"], c.get("name")) in {("shape_deleted", dn), ("shape_added", an)}
                )]
            changes.append({
                "page": pnum,
                "kind": "image_replaced",
                "name": f"{dn}->{an}",
                "from_sha": dg["media_sha256_16"],
                "to_sha": af["media_sha256_16"],
            })

        # Modified shapes (position, size, font pt, full text, image SHA)
        for name in sorted(set(lg) & set(lf)):
            a, b = lg[name], lf[name]
            ba, bb = a.get("bbox"), b.get("bbox")
            if ba and bb:
                dx = round(bb[0] - ba[0], 4)
                dy = round(bb[1] - ba[1], 4)
                dw = round(bb[2] - ba[2], 4)
                dh = round(bb[3] - ba[3], 4)
                if abs(dx) >= 0.02 or abs(dy) >= 0.02:
                    changes.append({"page": pnum, "kind": "shape_moved", "name": name, "dx": dx, "dy": dy})
                if abs(dw) >= 0.02 or abs(dh) >= 0.02:
                    changes.append({"page": pnum, "kind": "shape_resized", "name": name, "dw": dw, "dh": dh})

            for field, kind in (("font_faces", "font_family_changed"), ("text_colors", "text_color_changed"), ("fill", "fill_changed")):
                if a.get(field) != b.get(field):
                    changes.append({"page": pnum, "kind": kind, "name": name, "from": a.get(field), "to": b.get(field)})
            pts_a = a.get("font_sizes_pt") or []
            pts_b = b.get("font_sizes_pt") or []
            if pts_a and pts_b and pts_a != pts_b:
                changes.append({
                    "page": pnum,
                    "kind": "font_size_changed",
                    "name": name,
                    "from_pt": pts_a,
                    "to_pt": pts_b,
                })

            ta = (a.get("full_text") or a.get("text_preview") or "").strip()
            tb = (b.get("full_text") or b.get("text_preview") or "").strip()
            if ta and tb and ta != tb:
                changes.append({
                    "page": pnum,
                    "kind": "text_edited",
                    "name": name,
                    "delta_chars": len(tb) - len(ta),
                    "from": ta[:60],
                    "to": tb[:60],
                })

            if a.get("kind") == "group" and b.get("kind") == "group":
                ca = int(a.get("child_shapes") or 0)
                cb = int(b.get("child_shapes") or 0)
                if cb < ca:
                    changes.append({
                        "page": pnum,
                        "kind": "shape_deleted",
                        "name": name,
                        "element_kind": "group_child",
                        "delta_children": cb - ca,
                    })
                elif cb > ca:
                    changes.append({
                        "page": pnum,
                        "kind": "shape_added",
                        "name": name,
                        "element_kind": "group_child",
                        "delta_children": cb - ca,
                    })

            if a.get("kind") == "pic" and b.get("kind") == "pic":
                sa, sb = a.get("media_sha256_16"), b.get("media_sha256_16")
                if sa and sb and sa != sb:
                    changes.append({
                        "page": pnum,
                        "kind": "image_replaced",
                        "name": name,
                        "from_sha": sa,
                        "to_sha": sb,
                    })

    reasons: dict[int, list[str]] = {int(sl["page"]): [] for sl in list_g}
    for change in changes:
        kind = change["kind"]
        if kind in {"text_edited", "image_replaced"}:
            change["category"] = "content"
        elif kind in {"font_size_changed", "font_family_changed", "text_color_changed", "fill_changed"}:
            change["category"] = "style"
        else:
            change["category"] = "layout"
        if kind in {"shape_deleted", "shape_added", "shape_resized", "shape_moved", "slide_deleted"}:
            reasons[change["page"]].append(kind)
    page_verdicts = [{"page": page, "verdict": "edited" if edits else "kept", "reasons": sorted(set(edits))}
                     for page, edits in reasons.items()]
    retained_pages = [v["page"] for v in page_verdicts if v["verdict"] == "kept"]

    # Summarize structured actionable ruling proposals for Hermes (require human confirmation before recording!)
    proposed_rulings: list[dict[str, Any]] = []
    sl_del = [c for c in changes if c["kind"] == "slide_deleted"]
    if sl_del:
        candidate_insights.append(
            f"Boss removed {len(sl_del)} slide(s) (e.g. p{sl_del[0]['page']} {sl_del[0]['title_preview']!r}); review deck pacing/outline"
        )
        proposed_rulings.append({
            "kind": "slide_deleted",
            "suggested_verdict": "rejected",
            "rule_summary": f"避免冗余过渡/同类页（老板删除了 p{sl_del[0]['page']}）",
            "evidence": sl_del[:3],
        })
    font_changes = [c for c in changes if c["kind"] == "font_size_changed"]
    if font_changes:
        candidate_insights.append(
            f"Boss adjusted font sizes on {len(font_changes)} shape(s) (e.g. p{font_changes[0]['page']} {font_changes[0]['name']}: {font_changes[0]['from_pt']} -> {font_changes[0]['to_pt']}pt)"
        )
        proposed_rulings.append({
            "kind": "font_size_changed",
            "suggested_verdict": "approved",
            "rule_summary": f"主标题/关键元素字号按老板偏好调整至 {font_changes[0]['to_pt']}pt",
            "evidence": font_changes[:3],
        })
    shortened = [c for c in changes if c["kind"] == "text_edited" and c["delta_chars"] < -4]
    if shortened:
        candidate_insights.append(
            f"Boss shortened text on {len(shortened)} shape(s); consider tighter character budget for this genre"
        )
        proposed_rulings.append({
            "kind": "text_shortened",
            "suggested_verdict": "approved",
            "rule_summary": f"同体裁单框文案需更精炼（老板在 {len(shortened)} 处大幅删字）",
            "evidence": shortened[:3],
        })
    deleted = [c for c in changes if c["kind"] == "shape_deleted"]
    if deleted:
        candidate_insights.append(
            f"Boss deleted {len(deleted)} element(s) (e.g. p{deleted[0]['page']} {deleted[0]['name']}); inspect for clutter/box-itis"
        )
        proposed_rulings.append({
            "kind": "shape_deleted",
            "suggested_verdict": "rejected",
            "rule_summary": f"减少装饰/冗余模块（老板删除了 {len(deleted)} 个元素）",
            "evidence": deleted[:3],
        })
    img_rep = [c for c in changes if c["kind"] == "image_replaced"]
    if img_rep:
        candidate_insights.append(
            f"Boss replaced {len(img_rep)} image(s); ingest finalized deck to capture preferred pptx_context media"
        )
        proposed_rulings.append({
            "kind": "image_replaced",
            "suggested_verdict": "rejected",
            "rule_summary": f"替换不匹配配图并优先复用老板终稿新图（共替换 {len(img_rep)} 张）",
            "evidence": img_rep[:3],
        })

    return make_report(
        "deck_diff",
        "passed",
        metrics={
            "generated_sha256": pg["source_sha256"],
            "finalized_sha256": pf["source_sha256"],
            "identical_file": pg["source_sha256"] == pf["source_sha256"],
            "total_changes": len(changes),
            "retained_pages_count": len(retained_pages),
            "candidate_insights_count": len(candidate_insights),
        },
        changes=changes,
        alignment={int(sg["page"]):int(sf["page"]) for sg,sf in aligned},
        page_verdicts=page_verdicts,
        retained_pages=retained_pages,
        candidate_insights=candidate_insights,
        proposed_rulings=proposed_rulings,
    )


def outline_signals(diff, slots):
    signals = []
    final_parts = {}
    current_part = None
    for original, final in sorted(diff.get("alignment", {}).items(), key=lambda pair:pair[1]):
        index = int(original) - 1
        if not 0 <= index < len(slots):
            continue
        slot = slots[index]
        if slot.get("intent") == "section" or not slot.get("part_id"):
            current_part = slot.get("part_id")
        final_parts[final] = current_part
    for change in diff["changes"]:
        kind = change["kind"]
        pos = change.get("from_page", change.get("page", 0))
        if not 1 <= pos <= len(slots):
            continue
        slot = slots[pos-1]
        if kind == "text_edited":
            if change.get("from") != slot.get("claim") and "title" not in change.get("name","").lower():
                continue
        elif kind not in ("slide_deleted","slide_moved"):
            continue
        signal = dict(change, **{k:slot.get(k) for k in ("page_id","part_id","intent")})
        if kind == "slide_moved":
            target = final_parts.get(change["to_page"])
            signal.update(to_part_id=target, move_scope="章内" if target == slot.get("part_id") else "跨章")
        signals.append(signal)
    return signals


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("generated", help="Original generated .pptx")
    ap.add_argument("finalized", help="Boss-edited finalized .pptx")
    ap.add_argument("-o", "--output", help="Optional JSON report path")
    args = ap.parse_args()

    try:
        report = diff_decks(args.generated, args.finalized)
    except Exception as exc:
        report = make_report("deck_diff", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.output:
        write_json(args.output, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()

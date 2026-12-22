"""Deterministic, content-free design contracts for the HTML authoring pass."""
from __future__ import annotations

import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from _taxonomy import normalize_genre
from adaptive_render import derive_theme_and_safe_area
from layout_signature import CATEGORIES, NAMES, category
from design_plan_lint import pairing_key
import personal_library
import prefs_contract
import slot_solver
import template_catalog

SCHEMA = "memoppt.design-plan/1"
VERIFY = dict(visual_verified=5, transfer_verified=4, blueprint_trial_passed=3, builtin=2, unverified=0)
# Preferred categories, useful components, and non-negotiable teaching focus.
ROLES = {
    "observe": (("evidence_media", "metrics", "compare"), {"media", "stat"}, "先呈现观察对象，再给观察提示"),
    "mechanism": (("sequence", "compare"), {"flow", "free_svg"}, "保留因果顺序和变化方向"),
    "contrast": (("compare", "chart", "evidence_media"), {"media", "chart"}, "固定对象、比例与标尺，只突出变化项"),
    "evidence": (("evidence_media", "chart", "table", "metrics", "compare"), {"media", "chart", "table", "stat"},
                 "证据优先，保留来源、分母和适用条件"),
    "boundary": (("compare", "summary"), {"text"}, "并列适用条件与反例"),
    "action": (("sequence", "summary"), {"flow"}, "明确动作顺序与验收条件"),
}
PUBLIC = ("entry_id", "origin", "template_category", "label", "skeleton_summary", "pairing_summary",
          "components", "verification")


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _style(prep, entries, genre, area):
    theme = prep.get("theme") or derive_theme_and_safe_area()[0]
    # Corporate theme identifiers can contain the source filename. Retain only color tokens.
    palette = {k: theme[k] for k in ("bg", "surface", "surface_alt", "border", "accent", "accent_2",
                                      "accent_soft", "text", "muted", "primary", "background")
               if re.fullmatch(r"#[0-9a-fA-F]{6}", str(theme.get(k)))}
    result = dict(source="project_theme", palette=palette, type_ladder="project_tokens",
                  safe_area_px=area, locked=["palette", "type_ladder", "safe_area"])
    styles = [e for e in entries if e["asset_type"] == "style"]
    if styles:
        choice = min(styles, key=lambda e: (e["style_source"] != "pptx_style_dna",
                                             e["genre"] != genre, e["entry_id"]))
        key = choice["entry_id"].split(":")[1]
        result.update(source=choice["style_source"], entry_id=choice["entry_id"], label=choice["label"])
        learned = dict(choice.get("palette", {}))
        for k in ("canvas", "background"):
            if k in learned:
                learned["bg"] = learned.pop(k)
        # A prepared project's CSS variables take precedence over learned defaults.
        result["palette"] = (learned | palette) if prep.get("theme") else (palette | learned)
        if choice.get("type_scale_pt") and not prep.get("theme"):
            result["type_ladder"] = dict(unit="pt", **choice["type_scale_pt"])
        if key.startswith("sty_"):
            result["recipe_command"] = f"memoppt recipe --style-id {key}"
    return result


def _count(items):
    return len(items) if isinstance(items, (list, dict)) else 0


def _needs(slide):
    intent = category(slide.get("intent"))
    stage = slide.get("training_stage")
    role = (slide.get("teach") or {}).get("role") or stage
    role = role if role in ROLES else None
    chart, table = slide.get("chart") or {}, slide.get("table") or {}
    if isinstance(table, list):
        table = {"rows": table}
    media = slide.get("media_slots") or []
    media = list(media.values()) if isinstance(media, dict) else list(media)
    if slide.get("media"):
        media.extend(slide["media"] if isinstance(slide["media"], list) else [slide["media"]])
    required = {k for k in ("chart", "table") if slide.get(k) is not None or intent == k}
    if media:
        required.add("media")
    if "chart" in required:
        target = "chart"
    elif "table" in required:
        target = "table"
    elif media and role in ("evidence", "observe"):
        target = "evidence_media"
    elif role == "contrast" and intent == "metrics":
        target = "metrics"
    elif role == "mechanism":
        target = "sequence"
    elif role and intent not in ROLES[role][0]:
        target = ROLES[role][0][0]
    else:
        target = intent
    rows = table.get("rows") or table.get("data") or []
    cols = table.get("columns") or table.get("headers") or (rows[0] if isinstance(rows, list) and rows else [])
    counts = dict(items=_count(slide.get("points") or slide.get("items")),
                  supports=_count(slide.get("supports")), media=len(media),
                  series=_count(chart.get("series")), categories=_count(chart.get("categories")),
                  rows=_count(rows), cols=_count(cols))
    original = bool(media) and (role == "evidence" or any(
        isinstance(m, dict) and m.get("allow_ai_generation") is False for m in media))
    return dict(intent=intent, role=role, target=target, required=required, counts=counts, original=original,
                stage=stage if stage in (*ROLES, "case", "transfer") else None,
                gap=bool(slide.get("evidence_gap")))


def _capacity(entry, need):
    """Mean count agreement across supplied axes. No measurements means neutral fit."""
    cap, actual = entry["capacity"], need["counts"]
    slots = cap["slots"]
    chart = next(iter(cap["charts"]), {})
    table = next((s for s in slots if s["kind"] == "table"), {})
    if chart.get("categories_range") and actual["categories"] > chart["categories_range"][-1]:
        return None
    if actual["rows"] > table.get("body_rows", float("inf")) or actual["cols"] > table.get("cols", float("inf")):
        return None
    wires = entry["wireframe_boxes"]
    items = sum(w["role_tag"] in ("text", "bullets") for w in wires)
    if need["target"] == "sequence":
        items = sum(s.get("steps", 0) for s in slots) or items
    elif need["target"] == "metrics":
        items = sum(s.get("items", 0) for s in slots if s["kind"] == "stat") or items
    elif need["target"] == "compare" and items == 0:
        items = 2
    limits = dict(items=items, media=sum(w["kind"] == "media" for w in wires),
                  categories=chart.get("categories"), series=chart.get("series_count"),
                  rows=table.get("body_rows"), cols=table.get("cols"))
    ratios = [min(actual[k], n) / max(actual[k], n) if n else .5
              for k, n in limits.items() if actual[k]]
    return sum(ratios) / len(ratios) if ratios else 1.


def _score(entry, need, genre):
    kinds = set(entry["components"])
    target, role, required = need["target"], need["role"], need["required"]
    cat = entry["template_category"]
    # Do not invent data or photographs. Hard constraints also apply to alternatives.
    if (kinds & {"media", "chart", "table"}) != required:
        return None
    if cat == target:
        intent = 35
    elif target in entry["compatible_categories"]:
        intent = 29
    elif role and cat in ROLES[role][0]:
        intent = 25
    elif required and required != {"media"}:
        intent = 24
    else:
        return None
    if cat in ("cover", "section") and target not in ("cover", "section"):
        return None
    fit = _capacity(entry, need)
    if fit is None:
        return None
    preferred = {"sequence": "flow", "metrics": "stat", "evidence_media": "media"}.get(target)
    pairing = 15 if not preferred or preferred in kinds else 8
    if role:
        pairing = 5 + 6 * (role in entry["training_roles"]) + 4 * bool(kinds & ROLES[role][1])
    # Adjustments are neutral. Even unanimous feedback shifts at most two points.
    stats = entry.get("pairing_stats", {})
    affinity = (1 + stats.get("adopted", 0) + .5*stats.get("adjusted", 0)) / (2 + stats.get("votes", 0))
    pairing = round(pairing + 4*(affinity-.5), 3)
    learned = entry["origin"] == "learned"
    adopted, replaced = entry.get("adopted", 0), entry.get("replaced", 0)
    history = (adopted + 1) / (adopted + replaced + 2)
    return dict(intent=intent, capacity=round(25*fit, 3), pairing=pairing,
                style=(10 if genre in entry["genres"] else 8) if learned else 8,
                history=round(10*history, 3), verification=VERIFY[entry["verification"]],
                demote=-round(100*entry.get("pref_penalty", 0), 3))


def _continuous(slide, previous, need, previous_slide):
    if not previous or not need["role"] or previous["page_role"] not in ROLES:
        return False
    teach = slide.get("teach") or {}
    prior = previous_slide.get("teach") or {}
    return bool((need["role"] == "contrast" and previous["page_role"] in ("observe", "evidence", "contrast"))
                or slide.get("visual_consistency_override") or teach.get("visual_consistency_override")
                or teach.get("continuous_comparison") or slide.get("continuous_comparison")
                or (teach.get("fixed") and teach["fixed"] == prior.get("fixed"))
                or (teach.get("comparison_group") and teach["comparison_group"] == prior.get("comparison_group")))


def _rank(pool, need, genre, pages, override):
    if override and set(pages[-1]["components"]) & {"chart", "table", "media"} == need["required"]:
        # Keep the previous composition eligible for controlled comparisons, even
        # when the new teaching role would normally change the preferred category.
        need = dict(need, target=pages[-1]["template_category"])
    ranked = []
    for entry in pool:
        breakdown = _score(entry, need, genre)
        if breakdown is not None:
            ranked.append((entry, breakdown))
    ranked.sort(key=lambda pair: (-sum(pair[1].values()), pair[0]["entry_id"]))
    window = list(ranked[:6])
    if override and pages:
        prior_id = pages[-1]["entry_id"]
        if prior_id and all(e["entry_id"] != prior_id for e, _ in window):
            for pair in ranked[6:]:
                if pair[0]["entry_id"] == prior_id:
                    window.append(pair)
                    break
    choices = []
    for entry, breakdown in window:
        same = 0
        for last in reversed(pages[-2:]):
            if last["entry_id"] != entry["entry_id"] and last["skeleton_summary"] != entry["skeleton_summary"]:
                break
            same += 1
        breakdown["rhythm"] = (20 if same else 0) if override else -12*same
        option = {k: entry[k] for k in PUBLIC}
        option["pairing_key"] = pairing_key(entry["template_category"], entry["components"])
        if entry.get("pairing_stats"):
            option["pairing_stats"] = entry["pairing_stats"]
        option.update(score=round(sum(breakdown.values()), 3), score_breakdown=breakdown,
                      selection="reuse" if (breakdown["intent"] == 35 and breakdown["capacity"] == 25
                                            and entry["capacity"]["slot_count"]) else "adapt")
        if entry["entry_id"].startswith("archetype:arc_"):
            option["recipe_command"] = "memoppt recipe --id " + entry["entry_id"].split(":")[1]
        choices.append((option, entry["capacity"]))
    return sorted(choices, key=lambda pair: (-pair[0]["score"], pair[0]["entry_id"]))[:3]


def _page(slide, need, choices, override, area):
    target = need["target"]
    if choices:
        selected, cap = choices[0]
    else:
        components = sorted(need["required"] | {"text"})
        selected = dict(entry_id=None, origin="synthesized", selection="synthesize", template_category=target,
                        label=CATEGORIES[target] + "｜自主编排", skeleton_summary="按实际内容重新分区",
                        pairing_summary="＋".join(NAMES[k] for k in components), components=components,
                        score=None, score_breakdown={})
        selected["pairing_key"] = pairing_key(target, components)
        cap = dict(slot_count=0, slots=[], status="custom_html")
    preserve = [selected["skeleton_summary"], selected["pairing_summary"]]
    if need["role"]:
        preserve.append(ROLES[need["role"]][2])
    if "chart" in need["required"]:
        preserve.append("原生图表为主，保留图种、系列、单位和类别，解读为辅")
    if "table" in need["required"]:
        preserve.append("表格为主，保留全部行列、表头与单位")
    if "flow" in selected["components"]:
        preserve.append("按原顺序展示步骤，指标只作对应步骤的依据")
    elif "stat" in selected["components"]:
        preserve.append("指标与单位、口径成组，说明从属于对应数值")
    if need["counts"]["supports"]:
        preserve.append("逐项绑定本页事实，保留数据来源")
    if need["gap"]:
        preserve.append("保留证据缺口，禁止推测补值")
    if need["original"]:
        selected["allow_ai_generation"] = False
        preserve.append("完整展示原始证据图，禁止生成或裁切")
    if override:
        preserve.append("沿用上页的对照位置、比例和标尺，数据组件优先")
    return dict(selected, page_id=slide["page_id"], intent=need["intent"],
                page_role=need["role"] or need["stage"] or need["intent"], training_stage=need["stage"],
                evidence_gap=need["gap"], visual_consistency_override=override,
                flexible=["安全区内的留白与间距", "无字 SVG 连线和强调", "不改变事实的分行与注释位置"],
                capacity_brief=dict(cap, actual=need["counts"], safe_area_px=area),
                alternatives=[item for item, _ in choices[1:]], fallback="custom_html")


def _save(project, plan):
    # Replace the old plan only after the full JSON was serialized successfully.
    project.mkdir(parents=True, exist_ok=True)
    target = project / "design_plan.json"
    if target.is_symlink():
        raise ValueError("invalid_plan_output")
    if target.exists():
        with target.open("rb") as old:
            if old.read(15) == b"SQLite format 3":
                raise ValueError("invalid_plan_output")
    data = json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False)
    with NamedTemporaryFile(dir=project, delete=False, mode="w", encoding="utf-8", newline="\n") as fh:
        pending = Path(fh.name)
        fh.write(data)
    try:
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)


def recommend_deck(project_dir, payload_path, *, library=None, db=None, mix_genres=False,
                   no_local_store=False, store="auto", snapshot=None, prefs_path=None, scope_id="global"):
    project = Path(project_dir)
    prep = _read(project/"prepare.json") if (project/"prepare.json").is_file() else {}
    payload = _read(payload_path)
    slides = payload["slides"]
    if not isinstance(slides, list) or not slides:
        raise ValueError("expected_slides")
    genre = normalize_genre(payload.get("genre") or prep.get("genre") or "executive_report")
    margins = slot_solver.safe_margins(prep.get("safe_area_px") or derive_theme_and_safe_area()[1])
    area = {k: margins[k[0]] for k in ("top", "right", "bottom", "left")}
    mode = prefs_contract.resolve_store_mode(store, no_local_store)
    if prefs_path and not library and not db:
        mode = "none"
    path = personal_library.library_path(library) if mode == "local" else None
    prefs = prefs_contract.load_prefs_snapshot(prefs_path=prefs_path, db_path=path, store_mode=mode,
                                                scope_id=scope_id)
    catalog = template_catalog.build_catalog(path, db, store=mode, snapshot=snapshot, snapshot_genre=genre,
                                             prefs=prefs, safe_area_px=area)
    entries = [e for e in catalog["entries"] if mix_genres or genre in e["genres"] or "all" in e["genres"]]
    style = _style(prep, entries, genre, area)
    pool = [e for e in entries if e["asset_type"] in ("recipe", "archetype", "personal_layout", "html_template")]
    pages, seen = [], set()
    for i, slide in enumerate(slides):
        pid = slide["page_id"]
        if not isinstance(pid, str) or not pid or re.search(r'[<>:"/\\|?*\x00-\x1f]', pid) or pid in seen:
            raise ValueError("invalid_page_id")
        seen.add(pid)
        need = _needs(slide)
        override = bool(i and _continuous(slide, pages[-1], need, slides[i-1]))
        choices = _rank(pool, need, genre, pages, override)
        page = _page(slide, need, choices, override, area)
        if page["pairing_key"] in catalog["pairing_stats"]:
            page["pairing_stats"] = catalog["pairing_stats"][page["pairing_key"]]
        pages.append(page)
    metrics = dict(slides=len(pages), learned_selected=sum(p["origin"] == "learned" for p in pages),
                   builtin_selected=sum(p["origin"] == "builtin" for p in pages),
                   synthesized=sum(p["selection"] == "synthesize" for p in pages))
    _save(project, dict(schema=SCHEMA, genre=genre, deck_style=style, pages=pages, metrics=metrics))
    return dict(schema=SCHEMA, **metrics)

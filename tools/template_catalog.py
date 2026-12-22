"""Read-only MemoPPT directory, built-in compositions and offline wireframes."""
from collections import Counter, defaultdict
from contextlib import closing
from html import escape
import json
from pathlib import Path
import re
import sqlite3

from _taxonomy import normalize_genre, normalize_intent
import image_store
import personal_library
from prefs_contract import resolve_store_mode
from layout_signature import CATEGORIES, NAMES, PATTERNS, layout_signature, pattern_signature

SCHEMA = "memoppt.catalog/1"
ENTRY = "memoppt.catalog-entry/1"
TRAINING = dict(observe="观察", mechanism="机理", contrast="对照", evidence="证据",
                boundary="边界", action="行动")


def _block(kind, x, y, w, h, frame="none", **props):
    if kind in ("title", "note", "prose"):
        props["variant"], kind = kind, "text"
    return dict(kind=kind, box=[n/100 for n in (x, y, w, h)], props=props, frame=frame)


def _rows(x, w, count, top=20, height=70):
    step = height / count
    return [_block("prose", x, top+i*step, w, step-2, "hairline") for i in range(count)]


def builtin_recipes(*, safe_area_px=None):
    """The first five IDs are the public COMPOSITION_RECIPES contract."""
    b = _block
    header = b("title", 5, 5, 90, 10)
    photo = b("media", 5, 20, 50, 69)
    chart = b("chart", 5, 20, 50, 69, chart_kind="column_grouped", count=5, series_count=2)
    pairs = [b("prose", x, 20, 43, 51, frame) for x, frame in [(5, "solid"), (52, "tint")]]
    specs = [
        ("kpi_strip_plus_table", "table", "四项指标与明细表", "evidence", ["metrics"],
         [header, b("stat", 5, 17, 90, 14, count=4), b("table", 5, 33, 90, 50, rows=5, cols=4),
          b("note", 5, 85, 90, 10, "solid")]),
        ("hybrid_architecture_diagram", "sequence", "架构流程与侧栏解说", "mechanism", [],
         [header, b("flow", 5, 20, 51, 69, count=4), *_rows(59, 36, 3)]),
        ("asymmetric_exhibit_insights", "evidence_media", "实物证据与指标侧栏", "observe evidence", ["metrics"],
         [header, photo, b("stat", 58, 20, 37, 17, count=1), *_rows(58, 37, 3, 40, 50)]),
        ("contrast_compare_plus_kpi", "compare", "方案对照与量化依据", "contrast", ["metrics"],
         [header, *pairs, b("stat", 5, 76, 90, 16, count=3)]),
        ("editorial_verdict_and_actions", "summary", "结论与三项行动", "action", [],
         [header, b("note", 5, 20, 34, 33, "tint"), *_rows(43, 52, 3)]),
        ("cover_focus", "cover", "封面｜左题右图", "", ["section"],
         [b("title", 5, 31, 39, 23), b("note", 5, 58, 39, 9), b("media", 48, 6, 48, 88)]),
        ("chapter_open", "section", "章节｜主题与引图", "observe", ["cover"],
         [b("title", 5, 33, 42, 28), b("media", 51, 8, 44, 84)]),
        ("title_only", "cover", "封面｜主标题与副题", "", ["section"],
         [b("title", 8, 29, 84, 22), b("note", 8, 56, 70, 12)]),
        ("chapter_title", "section", "章节｜眉题与章名", "", ["cover"],
         [b("text", 8, 23, 40, 7, variant="kicker"), b("title", 8, 32, 84, 30)]),
        ("chart_readout", "chart", "分组柱状图与四条解读", "evidence", [],
         [header, chart, *_rows(58, 37, 4)]),
        ("process_steps", "sequence", "五步演进与小结", "mechanism", [],
         [header, b("flow", 5, 20, 90, 49, count=5), b("note", 5, 74, 90, 15, "accent_left")]),
        ("paired_observation", "compare", "控制变量｜双图观察", "observe contrast", ["evidence_media"],
         [header, *(b("media", x, 20, 43, 51) for x in (5, 52)), b("note", 5, 75, 90, 14)]),
        ("boundary_cases", "compare", "适用条件与反例", "boundary contrast", [],
         [header, *pairs, b("note", 5, 75, 90, 14, "accent_left")]),
        ("metric_story", "metrics", "三项指标与解释", "evidence", [],
         [header, b("stat", 5, 21, 90, 22, count=3),
          *(b("prose", x, 48, 28, 39, "tint") for x in (5, 36, 67))]),
        ("observe_detail", "evidence_media", "观察对象与细节提示", "observe", [],
         [header, photo, *_rows(58, 37, 2)]),
        ("action_drill", "summary", "操作演练与验收条件", "action boundary", ["sequence"],
         [header, b("flow", 5, 20, 90, 34, count=3), *_rows(5, 90, 2, 58, 34)]),
    ]
    for key, intent, label, roles, compatible, blocks in specs:
        sig = layout_signature(dict(intent=intent, blocks=[dict(x, id=f"b{i}") for i, x in enumerate(blocks)]),
                               safe_area_px=safe_area_px)
        yield dict(sig, schema=ENTRY, entry_id="builtin:" + key, recipe_id=key, asset_type="recipe",
                   genre="all", genres=["all"], origin="builtin", classification_basis="builtin",
                   label=label, training_roles=roles.split(), compatible_categories=compatible,
                   verification="builtin", visual_consistency_override=intent == "compare")


def _genre(raw):
    try:
        return normalize_genre(raw)
    except (ValueError, AttributeError):
        return "unknown"


def _entry(kind, key, genres, sig, ordinal, verification="unverified"):
    # Preserve only IDs issued by the toolkit. Arbitrary import IDs can be paths or text.
    genres = sorted({_genre(g) for g in genres}) or ["unknown"]
    valid = re.fullmatch(r"(?:arc|pat|layout|sty|imgsty)_[0-9a-f]{8,64}|tpl_[a-z_]{1,8}_[a-z_]{1,8}_[a-f0-9]{8}", str(key))
    token = key if valid else str(ordinal)
    return dict(sig, schema=ENTRY, entry_id=f"{kind}:{token}", origin="learned",
                asset_type=kind, genre=genres[0], genres=genres, verification=verification)


def _archetypes(rows, specs, safe_area_px=None):
    for i, row in enumerate(rows):
        key = row["archetype_id"]
        if key not in specs:
            continue
        asset = specs[key]
        v = row["verification"]
        verification = next((k for k in ("visual_verified", "transfer_verified", "blueprint_trial_passed")
                             if v.get(k)), "unverified")
        entry = _entry("archetype", key, [row["genre"]], layout_signature(asset, safe_area_px=safe_area_px),
                       i, verification)
        if "pref_penalty" in row:
            entry["pref_penalty"] = row["pref_penalty"]
        page = (asset.get("source_ref") or {}).get("page_num")
        if type(page) is int and page > 0:
            entry["source_page"] = page
        entry.update(adopted=row["adopted"], replaced=row["replaced"])
        yield entry


def _patterns(cards):
    pages = defaultdict(set)
    by_id = defaultdict(set)
    for card in cards:
        for source in card["sources"]:
            page = source.get("page_group")
            if not page and source.get("sha256") and source.get("page"):
                page = (source["sha256"], source["page"])
            if page:
                pages[page].add(card["pattern_id"])
                by_id[card["pattern_id"]].add(page)
    kinds = {c["pattern_id"]: c["kind"] for c in cards if c["kind"] in PATTERNS}
    for i, card in enumerate(cards):
        key = card["pattern_id"]
        if key in kinds:
            groups = ([kinds[k] for k in pages[p] if k in kinds] for p in by_id[key])
            yield _entry("pattern", key, [s["genre"] for s in card["sources"]],
                         pattern_signature(card, groups), i)


def _style(key, genre, tone, source, i, tokens=None):
    sig = layout_signature({})
    label = {"dark": "深色", "light": "浅色"}.get(tone, "") + source + "风格"
    sig.update(label=label, skeleton_summary="风格参考", pairing_summary="独立配色")
    sig["style_source"] = "pptx_style_dna" if source == "演示文稿" else "image_styles"
    if tokens:
        palette = tokens.get("palette") or {}
        sig["palette"] = {k: palette[k] for k in ("background", "canvas", "surface", "primary", "accent",
                                                  "accent_2", "text", "muted", "border")
                          if re.fullmatch(r"#[0-9a-fA-F]{6}", str(palette.get(k)))}
        scale = tokens.get("type_scale") or {}
        sig["type_scale_pt"] = {k: v["pt"] for k, v in scale.items()
                                if k in ("title", "subtitle", "body", "caption", "kpi")
                                and isinstance(v, dict) and type(v.get("pt")) in (int, float) and 0 < v["pt"] <= 120}
    return _entry("style", key, [genre], sig, source + str(i))


def _read(path, archive=False, *, prefs=None, safe_area_px=None, stats=None, genre=None):
    if not path or not Path(path).is_file():
        return
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True)) as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if archive:
            if "html_templates" in tables:
                for i, (key, g, intent) in enumerate(con.execute(
                        "SELECT tpl_id,genre,intent FROM html_templates WHERE status='active' ORDER BY tpl_id")):
                    yield _archive(key, g, intent, i)
            return
        if stats is not None and "pairing_outcomes" in tables:
            stats.update(image_store.read_pairing_stats(path, genre=genre, connection=con))
        if "image_archetypes" in tables:
            specs = {}
            rows = image_store.read_archetypes(path, decoded_specs=specs, connection=con, prefs=prefs)
            yield from _archetypes(rows, specs, safe_area_px)
        if "personal_layouts" in tables:
            for i, (key, g, intent, raw) in enumerate(con.execute(
                    "SELECT layout_id,genre,intent,layout FROM personal_layouts WHERE active=1 ORDER BY layout_id")):
                asset = json.loads(raw)
                asset.setdefault("intent", intent)
                yield _entry("personal_layout", key, [g], layout_signature(asset), i)
        if "design_patterns" in tables:
            sources = defaultdict(list)
            if "design_origins" in tables:
                # Only anonymous same-page group numbers cross the query boundary.
                for key, group, genre in con.execute("""
                        SELECT id, CASE WHEN page > 0 AND length(digest) > 0
                                        THEN dense_rank() OVER (ORDER BY digest,page) END, genre
                        FROM design_origins"""):
                    sources[key].append(dict(page_group=group, genre=genre))
            yield from _patterns([dict(json.loads(raw), pattern_id=k, sources=sources[k])
                                  for k, raw in con.execute("SELECT id,spec FROM design_patterns WHERE active=1 ORDER BY id")])
        if "image_styles" in tables:
            columns = {r[1] for r in con.execute("PRAGMA table_info(image_styles)")}
            field = "palette_json" if "palette_json" in columns else "NULL"
            for i, (key, g, tone, raw) in enumerate(con.execute(
                    f"SELECT style_id,genre,tone,{field} FROM image_styles WHERE active=1 ORDER BY style_id")):
                yield _style(key, g, tone, "图片", i, dict(palette=json.loads(raw)) if raw else None)
        if "pptx_style_dna" in tables:
            for i, (k, g, dna) in enumerate(con.execute("SELECT style_id,genre,dna FROM pptx_style_dna WHERE active=1 ORDER BY style_id")):
                tokens = json.loads(dna)
                yield _style(k, g, tokens.get("tone"), "演示文稿", i, tokens)


def _archive(key, genre, intent, i):
    sig = layout_signature(dict(intent=intent))
    sig.update(label="归档模板｜" + CATEGORIES[sig["template_category"]], skeleton_summary="无结构数据",
               pairing_summary="未提取")
    return _entry("html_template", key, [genre], sig, i)

def _counts(entries):
    kinds = Counter(e["asset_type"] for e in entries)
    return dict(learned_templates=sum(kinds[k] for k in ("archetype", "personal_layout", "html_template")),
                learned_patterns=kinds["pattern"], learned_styles=kinds["style"], builtin_recipes=kinds["recipe"],
                by_origin=dict(Counter(e["origin"] for e in entries)),
                by_category=dict(Counter(e["template_category"] for e in entries if e["asset_type"] != "style")),
                total=len(entries))


def build_catalog(library=None, db=None, *, genre=None, intent=None, component=None, training_role=None,
                  origin="all", entry_id=None, no_local_store=False, store="auto", snapshot=None,
                  prefs=None, safe_area_px=None, snapshot_genre=None):
    from design_plan_lint import pairing_key
    stats = {}
    entries = []
    if origin != "builtin":
        if resolve_store_mode(store, no_local_store) != "none":
            entries.extend(_read(personal_library.library_path(library), prefs=prefs, safe_area_px=safe_area_px,
                                 stats=stats, genre=genre or snapshot_genre))
            if db:
                entries.extend(_read(Path(db).expanduser(), archive=True))
        if snapshot:
            # Explicit, content-free blueprint/layout snapshot. Never trust pre-rendered labels or markup.
            doc = json.loads(Path(snapshot).read_text(encoding="utf-8-sig"))
            for i, asset in enumerate(doc.get("assets", [doc])):
                if not asset.get("active", True) or asset.get("status") in ("retired", "inactive"):
                    continue
                if asset.get("schema") in ("memoppt.blueprint/1", "memoppt.blueprint/2") or "nodes" in asset:
                    kind = "personal_layout" if "nodes" in asset else "archetype"
                    g = asset.get("genre") or snapshot_genre
                    ban, penalty = image_store._archetype_rules(
                        prefs, asset.get("archetype_id"), asset.get("archetype"), _genre(g))
                    if ban:
                        continue
                    sig = layout_signature(asset, safe_area_px=safe_area_px)
                    if penalty:
                        sig["pref_penalty"] = penalty
                    entries.append(_entry(kind, "", [g], sig, f"snapshot{i}"))
    if origin != "learned":
        entries.extend(builtin_recipes(safe_area_px=safe_area_px))
    if genre:
        genre = normalize_genre(genre)
    if intent and intent != "unknown":
        intent = normalize_intent(intent)
    entries = [e for e in entries if (not genre or genre in e["genres"] or "all" in e["genres"])
               and (not intent or intent == e["template_category"] or intent in e["compatible_categories"])
               and (not component or component in e["components"])
               and (not training_role or training_role in e["training_roles"])
               and (not entry_id or e["entry_id"] == entry_id)]
    for entry in entries:
        key = pairing_key(entry["template_category"], entry["components"])
        entry["pairing_key"] = key
        if key in stats:
            entry["pairing_stats"] = stats[key]
    return dict(schema=SCHEMA, counts=_counts(entries), entries=entries, pairing_stats=stats)


def prepare_summary(prep, specs, layouts):
    """Reuse prepare's filtered recall, including bans. No second database pass."""
    entries = list(_archetypes(prep["personal_image_archetypes"], specs))
    for i, row in enumerate(layouts):
        entries.append(_entry("personal_layout", row["layout_id"], [row["genre"]], layout_signature(row["layout"]), i))
    entries.extend(_patterns(prep["personal_patterns"]))
    for field, source in (("personal_image_styles", "图片"), ("personal_pptx_styles", "演示文稿")):
        for i, s in enumerate(prep[field]):
            entries.append(_style(s["style_id"], s["genre"], s.get("tone"), source, i))
    for i, t in enumerate(prep["self_built_templates"]):
        entries.append(_archive(t["tpl_id"], prep["genre"], t.get("intent"), i))
    entries.extend(builtin_recipes())
    fields = ("entry_id", "origin", "template_category", "label", "skeleton_summary", "pairing_summary", "training_roles")
    selected = {}
    for e in entries:
        if e["asset_type"] not in ("pattern", "style"):
            selected.setdefault((e["origin"], e["template_category"]), {k: e[k] for k in fields})
    return dict(counts=_counts(entries), featured=list(selected.values()))


def _svg(boxes):
    parts = ['<svg viewBox="0 0 640 360" role="img" aria-label="版式线框">']
    for b in sorted(boxes, key=lambda b: b["kind"] != "group"):
        x, y, w, h = [round(n*d, 1) for n, d in zip(b["box"], (640, 360, 640, 360))]
        kind = b["kind"]
        fill = {"media": "#d0ede6", "chart": "#d0ede6", "stat": "#ffe2bf", "flow": "#dce3ff",
                "group": "none"}.get(kind, "#edf2f7")
        if b["frame"] == "solid" or b["role_tag"] == "title":
            fill = "#a9c2d9"
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" fill="{fill}" stroke="#7591ab"/>')
        if kind == "media":
            parts.append(f'<path d="M{x} {y}l{w} {h}M{x+w} {y}l{-w} {h}" stroke="#69ac9f"/>')
        if kind == "chart":
            for j, fraction in enumerate((.3, .55, .4, .7, .57)):
                parts.append(f'<rect x="{x+w*(.1+.17*j)}" y="{y+h*(.9-fraction)}" width="{w*.1}" height="{h*fraction}" fill="#48988b"/>')
        if kind not in ("group", "chart", "media") and w >= 42 and h >= 18:
            parts.append(f'<text x="{x+w/2}" y="{y+h/2+5}" text-anchor="middle" fill="#23425c" font-size="14">{NAMES[b["role_tag"]]}</text>')
    return "".join(parts) + "</svg>"


def _capacity(cap):
    if not cap["slot_count"]:
        return "未提供槽位预算"
    result = [f'{cap["slot_count"]} 个槽位']
    for c in cap["charts"]:
        if {"series_count", "categories", "categories_range"} <= c.keys():
            bounds = "–".join(map(str, c["categories_range"]))
            result.append(f'{c["series_count"]} 系列 · {c["categories"]} 类（可用 {bounds} 类）')
    ranges = Counter()
    for s in cap["slots"]:
        chars = s.get("chars") or s.get("body_chars") or s.get("title_chars")
        if isinstance(chars, list) and chars:
            ranges[(chars[0], chars[-1])] += 1
        if s.get("max_chars"):
            ranges[(1, s["max_chars"])] += 1
    if ranges:
        (lo, hi), count = ranges.most_common(1)[0]
        result.append(f"{count} 处 {lo}–{hi} 字")
    return " · ".join(result)


def render_catalog_html(catalog):
    origins = dict(learned="个人已学", builtin="内置基础")
    badges = dict(builtin="内置配方", visual_verified="视觉已核验", transfer_verified="迁移已核验",
                  blueprint_trial_passed="试填通过", unverified="未验证")
    html = ["""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>MemoPPT · 版式图鉴</title>
<style>
*{box-sizing:border-box}body{background:#f3f6f9;color:#173451;font:15px/1.6 system-ui;margin:auto;padding:3vw;max-width:1550px}
h1{font-size:36px;margin:0}h2{margin-top:2em;border-bottom:1px solid #bed0df}h3{margin:12px 0 4px}
section{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,325px),1fr));gap:18px}
article{min-width:0;background:white;border:1px solid #d4dfea;border-radius:14px;padding:18px;overflow-wrap:anywhere}
svg{display:block;width:100%;border:1px solid #dde6ef;border-radius:6px;margin-bottom:12px}
button,span{border:0;background:#e2ebf4;color:#285271;padding:5px 10px;border-radius:8px;margin:2px;font:inherit;font-size:13px}
button{cursor:pointer}button[aria-pressed=true]{background:#12695f;color:white}small{color:#337368}
p{color:#455e75;margin:6px 0}nav{margin-top:12px} [hidden]{display:none}
</style><body><small>MEMOPPT / LAYOUT INDEX</small><h1>版式图鉴</h1>"""]
    entries = catalog["entries"]
    totals = catalog["counts"]
    html.append(f'<p>个人模板 {totals["learned_templates"]}　组件 {totals["learned_patterns"]}　'
                f'风格 {totals["learned_styles"]}　内置配方 {totals["builtin_recipes"]}</p>')
    cat_labels = {**CATEGORIES, "style": "视觉风格"}
    for field, labels in (("origin", origins), ("template_category", cat_labels),
                          ("components", NAMES), ("training_roles", TRAINING)):
        html.append(f'<nav data-field="{field}"><button aria-pressed="true" data-v="">全部</button>')
        for key, name in labels.items():
            if field == "template_category":
                present = any((e["asset_type"] == "style") if key == "style"
                              else (e["asset_type"] != "style" and e["template_category"] == key) for e in entries)
            else:
                present = any(key in e[field] if isinstance(e[field], list) else e[field] == key for e in entries)
            if present:
                html.append(f'<button aria-pressed="false" data-v="{key}">{name}</button>')
        html.append("</nav>")
    for origin, title in origins.items():
        for cat, label in cat_labels.items():
            group = sorted(
                (e for e in entries if e["origin"] == origin and (
                    e["asset_type"] == "style" if cat == "style"
                    else e["asset_type"] != "style" and e["template_category"] == cat)),
                key=lambda e: e.get("source_page", 10000),
            )
            if not group:
                continue
            html.append(f'<div><h2>{title} / {label}</h2><section>')
            for e in group:
                roles = e["training_roles"]
                page = f' · 第 {e["source_page"]} 页' if e.get("source_page") else ""
                html.append(f'<article data-origin="{origin}" data-template_category="{cat}" data-components="{" ".join(e["components"])}" data-training_roles="{" ".join(roles)}">')
                if e["wireframe_boxes"]:
                    html.append(_svg(e["wireframe_boxes"]))
                html.append(f'<small>{title} · {label} · {badges[e["verification"]]}{page}</small>')
                html.append(f'<h3>{escape(e["label"])}</h3><p>{escape(e["skeleton_summary"])}</p>')
                html.append(f'<small>{escape(e["entry_id"])}</small><br>')
                html.append("".join(f"<span>{NAMES[k]}</span>" for k in e["components"]))
                html.append(f'<p>{escape(e["pairing_summary"])}</p><p>{_capacity(e["capacity"])}</p>')
                stats = e.get("pairing_stats")
                if stats:
                    html.append(f'<p>独立交付组 {stats["votes"]} · 保留 {stats["adopted"]} · '
                                f'调整 {stats["adjusted"]} · 替换 {stats["replaced"]}</p>')
                html.append("".join(f"<span>教学 · {TRAINING[r]}</span>" for r in roles) + "</article>")
            html.append("</section></div>")
    html.append("""<p id="empty" hidden>没有匹配的条目</p><script>
const all=s=>Array.from(document.querySelectorAll(s));
function filter(){
 for(const card of all('article'))card.hidden=all('nav').some(nav=>{
 const v=nav.querySelector('[aria-pressed=true]').dataset.v;
 return v && !card.dataset[nav.dataset.field].split(' ').includes(v)});
 for(const group of all('div'))group.hidden=!group.querySelector('article:not([hidden])');
 document.getElementById('empty').hidden=!!document.querySelector('article:not([hidden])')
}
for(const b of all('button'))b.onclick=()=>{
 for(const x of b.parentNode.children)x.setAttribute('aria-pressed',x===b);filter()};
filter()</script></body></html>""")
    return "\n".join(html)

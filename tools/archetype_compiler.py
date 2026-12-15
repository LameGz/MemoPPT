"""Validate source-free visual blueprints and reflow new bindings into editable slides."""

from __future__ import annotations

from html import escape
import math
import re
from typing import Any

BLUEPRINT_SCHEMA = "memoppt.blueprint/1"
COMPILER_VERSION = "1.0"
ARCHETYPES = (
    "central_hero_infographic", "split_hero_cards", "kpi_dashboard_grid", "process_comparison",
)
_INTENTS = dict(zip(ARCHETYPES, ("evidence_media", "evidence_media", "metrics", "sequence")))
_CANVAS = {"aspect": "16:9", "width_px": 1280, "height_px": 720}
_PROVENANCE = {
    "origin": "image_host_inferred", "geometry_basis": "host_estimated", "source_content": "excluded",
}
_FORBIDDEN = {
    "text", "content", "body", "title", "subtitle", "ocr", "source_image", "base64",
    "html", "css", "script", "url", "href", "src",
}
_UNSAFE = re.compile(r"https?://|data:|<script|<iframe|<div|javascript:", re.I)
_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
_ROLES = {
    "header", "title", "subtitle", "headline", "hero", "hero_visual", "visual", "image",
    "metrics", "metric", "kpi", "kpi_row", "metric_row", "metrics_row", "metric_strip",
    "cards", "card", "card_row", "cards_row", "card_grid", "card_stack", "callouts", "callout",
    "steps", "step", "process", "process_steps", "comparison", "compare", "columns", "column",
    "explanation", "hero_visual_slot", "evidence", "diagram", "chart", "summary", "takeaway", "banner", "footer", "label",
}
_RELATIONS = ("explains", "evidence", "leads_to", "summarizes", "contrasts")
# Slot name -> (minimum, maximum, default)
_LIMITS = {
    "central_hero_infographic": {"metrics_count": (2, 4, 3), "cards_count": (2, 3, 3), "callout_count": (2, 4, 4)},
    "split_hero_cards": {"cards_count": (2, 4, 3)},
    "kpi_dashboard_grid": {"metrics_count": (2, 4, 3), "cards_count": (2, 3, 2)},
    "process_comparison": {"steps_count": (3, 5, 4), "columns_count": (2, 3, 2)},
}
_COUNTS = {k: k + "_count" for k in ("metrics", "cards", "steps", "columns")}
_COUNTS["callouts"] = "callout_count"


def _check_tree(value, path=()):
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or (k.lower() in _FORBIDDEN and path + (k,) != ("style", "text")):
                raise ValueError("forbidden_blueprint_key")
            _check_tree(v, path + (k,))
    elif isinstance(value, list):
        for v in value:
            _check_tree(v, path + ("[]",))
    elif isinstance(value, str) and _UNSAFE.search(value):
        raise ValueError("forbidden_blueprint_value")


def _only(obj, allowed, code):
    if not isinstance(obj, dict) or obj.keys() - allowed:
        raise ValueError(code)


def _color(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("invalid_style_color")
    return value.upper()


def _contrast(a, b):
    def luminance(hex_color):
        channels = (n / 255 for n in bytes.fromhex(hex_color[1:]))
        linear = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return sum(c * w for c, w in zip(linear, (0.2126, 0.7152, 0.0722)))

    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


def _style(raw):
    required = {"background", "surface", "primary", "accent", "text", "muted"}
    _only(raw, required | {"tone", "accent_2", "ladder"}, "invalid_style")
    if raw.get("tone") not in ("light", "dark") or not required.issubset(raw):
        raise ValueError("invalid_style")
    result = {k: _color(v) for k, v in raw.items() if k not in ("tone", "ladder")}
    result["tone"] = raw["tone"]
    if "ladder" in raw:
        ladder = raw["ladder"]
        if not isinstance(ladder, list) or not 2 <= len(ladder) <= 6:
            raise ValueError("invalid_style_ladder")
        result["ladder"] = [_color(v) for v in ladder]
    if (min(_contrast(result["text"], result[k]) for k in ("background", "surface")) < 4.5
            or _contrast("#FFFFFF", result["primary"]) < 4.5):
        raise ValueError("low_contrast_style")
    return result


def _box(value):
    if not isinstance(value, list) or len(value) != 4 or not all(
        type(v) in (int, float) and 0 <= v <= 1.001 for v in value
    ):
        raise ValueError("invalid_blueprint_box")
    x, y, w, h = value
    if w <= 0 or h <= 0 or x+w > 1.001 or y+h > 1.001:
        raise ValueError("invalid_blueprint_box")
    return list(value)


def _slots(kind, raw):
    limits = _LIMITS[kind]
    _only(raw, set(limits) | {"hero_visual_slot"}, "invalid_slots")
    slots = {}
    for key, (lo, hi, default) in limits.items():
        count = raw.get(key, default)
        if type(count) is not int or not lo <= count <= hi:
            raise ValueError("invalid_slot_capacity: " + key)
        slots[key] = count
    required = kind in ARCHETYPES[:2]
    if "hero_visual_slot" not in raw:
        if required:
            raise ValueError("missing_hero_visual_slot")
        return slots
    hero = raw["hero_visual_slot"]
    _only(hero, {"asset_policy", "framing", "box", "callout_count"}, "invalid_hero_visual_slot")
    if hero.get("asset_policy") != "new_text_free_asset":
        raise ValueError("invalid_asset_policy")
    framing = hero.get("framing", None if required else "center")
    allowed = ("left", "right") if kind == "split_hero_cards" else ("left", "right", "center")
    if framing not in allowed:
        raise ValueError("invalid_hero_framing")
    slot = {"asset_policy": "new_text_free_asset", "framing": framing}
    if "callout_count" in hero:
        count = hero["callout_count"]
        if type(count) is not int or count != slots.get("callout_count"):
            raise ValueError("invalid_hero_callout_count")
        slot["callout_count"] = count
    if "box" in hero:
        slot["box"] = _box(hero["box"])
    slots["hero_visual_slot"] = slot
    return slots


def validate_blueprint(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("schema") != BLUEPRINT_SCHEMA:
        raise ValueError("invalid_blueprint_schema")
    _check_tree(raw)
    _only(raw, {"schema", *_PROVENANCE, "archetype", "canvas", "style", "slots", "regions", "relations"},
          "unknown_blueprint_key")
    kind = raw.get("archetype")
    if kind not in ARCHETYPES:
        raise ValueError("unsupported_archetype")
    if raw.get("canvas", _CANVAS) != _CANVAS:
        raise ValueError("invalid_blueprint_canvas")
    style = _style(raw.get("style"))
    slots = _slots(kind, raw.get("slots", {}))
    if not isinstance(raw.get("regions"), list) or not raw["regions"]:
        raise ValueError("missing_blueprint_regions")
    ids, regions = set(), []
    for r in raw["regions"]:
        _only(r, {"id", "role", "box"}, "invalid_blueprint_region")
        key, role = r.get("id"), r.get("role")
        if not isinstance(key, str) or not _ID.fullmatch(key) or key in ids:
            raise ValueError("invalid_region_id")
        if not isinstance(role, str) or role not in _ROLES:
            raise ValueError("invalid_region_role")
        x, y, w, h = box = _box(r.get("box"))
        for prev in regions:
            a, b, c, d = prev["box"]
            dx = max(0, min(x+w, a+c) - max(x, a))
            dy = max(0, min(y+h, b+d) - max(y, b))
            if dx * dy > (0.02 + 1e-12) * min(w*h, c*d):
                raise ValueError("overlapping_blueprint_regions")
        ids.add(key)
        regions.append({"id": key, "role": role, "box": box})
    relations = raw.get("relations", [])
    if not isinstance(relations, list):
        raise ValueError("invalid_blueprint_relations")
    for rel in relations:
        _only(rel, {"from", "to", "kind"}, "invalid_blueprint_relation")
        a, b = rel.get("from"), rel.get("to")
        if (not isinstance(a, str) or not isinstance(b, str) or a not in ids or b not in ids
                or a == b or rel.get("kind") not in _RELATIONS):
            raise ValueError("invalid_blueprint_relation")
    return {
        "schema": BLUEPRINT_SCHEMA, **_PROVENANCE, "archetype": kind, "canvas": dict(_CANVAS),
        "style": style, "slots": slots, "regions": regions, "relations": [dict(r) for r in relations],
    }


def _plain(value):
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)) or _UNSAFE.search(str(value)):
        raise ValueError("invalid_binding_text")
    return escape(str(value).strip())


def _item(value):
    if isinstance(value, str):
        return {"label": value}
    if not isinstance(value, dict):
        raise ValueError("invalid_binding_item")
    return value


def _position(x, y, w, h):
    return f"position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;"


def _text(role, x, y, w, size, color, markup, weight=400, align="left"):
    if not markup:
        return ""
    return (
        f'<p data-ppt-role="{role}" style="position:absolute;left:{x}px;top:{y}px;width:{w}px;'
        f'font-size:{size}px;line-height:{math.ceil(size*1.35)}px;font-weight:{weight};'
        f'color:{color};text-align:{align}">{markup}</p>'
    )


def _svg(box, drawing, view=None):
    _, _, w, h = box
    view = view or f"0 0 {w} {h}"
    return f'<svg data-ppt="diagram" style="{_position(*box)}" viewBox="{view}">{drawing}</svg>'


def _row(n, x=48, width=1184, gap=20):
    if n:
        w = (width - gap*(n-1)) // n
        for i in range(n):
            yield x + i*(w + gap), w


def _readable(style, surface, key):
    return style[key] if _contrast(style[key], surface) >= 4.5 else style["text"]


class _Slide:
    def __init__(self, bp, bindings, trial, page_id):
        self.style = bp["style"]
        self.hero = bp["slots"].get("hero_visual_slot")
        self.trial = trial
        self.page_id = page_id
        self.fact_ids = []
        self.parts = []
        self.items = {}
        for group, key in _COUNTS.items():
            items = bindings.get(group, [])
            if not isinstance(items, list):
                raise ValueError("invalid_bindings: " + group)
            if len(items) > bp["slots"].get(key, 0):
                raise ValueError("capacity_exceeded: " + group)
            self.items[group] = [_item(i) for i in items]
        s = self.style
        self.colors = s.get("ladder") or [s["accent"], s.get("accent_2", s["primary"]), s["primary"]]
        self.hero_box = (self.hero or {}).get("box") or next(
            (r["box"] for r in bp["regions"] if r["role"] in ("hero", "hero_visual", "hero_visual_slot", "visual", "image")), None
        )
        self.header(bindings)
        footer = [_plain(bindings[k]) for k in ("summary", "takeaway") if bindings.get(k)]
        for (x, w), line in zip(_row(len(footer)), footer):
            self.parts.append(_text("banner", x, 685, w, 16, s["text"], line, 500))

    def header(self, bindings):
        title = bindings.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("missing_title")
        style = self.style
        size = max(28, min(40, int(1140 / max(1, sum(1 if ord(c) > 255 else .61 for c in title)))))
        self.parts.extend([
            _svg((48, 32, 7, 76), f'<rect width="7" height="76" rx="3" fill="{style["accent"]}"/>'),
            _text("title", 75, 21, 1157, size, style["text"], _plain(title), 700),
            _text("subtitle", 76, 80, 1156, 20, _readable(style, style["background"], "muted"),
                  _plain(bindings.get("subtitle"))),
        ])

    def fact(self, item):
        if "fact" not in item:
            return _plain(item.get("value"))
        fid = item["fact"]
        if not isinstance(fid, str) or not _ID.fullmatch(fid):
            raise ValueError("invalid_fact_id")
        if fid not in self.fact_ids:
            self.fact_ids.append(fid)
        unit = _plain(item.get("unit"))
        if unit:
            return f'<span data-fact="{fid}" data-fact-mode="raw"></span><span style="font-size:18px"> {unit}</span>'
        return f'<span data-fact="{fid}"></span>'

    def visual(self, box):
        # A tinted mat keeps the silhouette legible on both canvas tones.
        bg, ink = (bytes.fromhex(self.style[k][1:]) for k in ("background", "text"))
        mat = "#" + "".join(f"{round(a*.84+b*.16):02X}" for a, b in zip(bg, ink))
        self.parts.append(f'<div data-ppt="shape" style="{_position(*box)}background:{mat};border-radius:20px"></div>')
        if not self.trial:
            self.parts.append(f'<img data-asset-slot="{self.page_id}" alt="" style="{_position(*box)}object-fit:contain"/>')
            return
        # Exploded axonometric layers and registration marks. No labels baked into the asset.
        ink, accent = self.style["text"], self.style["accent"]
        layers = []
        for i, color in enumerate(reversed(self.colors[:3])):
            y = 154 - 39*i
            layers.append(
                f'<g transform="translate(0 {y})"><path d="M86 0L230 -57 374 0V12L230 69 86 12Z" fill="{color}"/>'
                f'<path d="M86 0L230 57 374 0M230 57V69" stroke="white" stroke-width="2" fill="none"/>'
                f'<path d="M86 0L230 -57 374 0 230 57Z" fill="white" opacity=".16"/></g>'
            )
        drawing = (
            f'<g fill="none" stroke="{ink}" opacity=".23"><ellipse cx="230" cy="120" rx="211" ry="89"/>'
            '<ellipse cx="230" cy="120" rx="185" ry="77" stroke-dasharray="4 5"/>'
            '<path d="M16 120H444M230 4V236M70 32L390 208M70 208L390 32"/></g>'
            + "".join(layers) +
            f'<g fill="{accent}"><circle cx="19" cy="120" r="6"/><circle cx="441" cy="120" r="6"/></g>'
            '<path d="M180 75L230 55 280 75 230 95Z" stroke="white" stroke-width="3" fill="none"/>'
        )
        self.parts.append(_svg(box, drawing, "0 0 460 240"))

    def metrics(self, large=False):
        data = self.items["metrics"]
        for i, (x, w) in enumerate(_row(len(data))):
            item, s = data[i], self.style
            h = 222 if large else 104
            label = _plain(item.get("label") or item.get("title"))
            self.parts.append(
                f'<section data-ppt="card" data-ppt-name="metric-{i}" style="{_position(x,136,w,h)}'
                f'background:{s["primary"]};border-radius:16px">'
                + _text("label", 22, 16, w-44, 18, "#FFFFFF", label, 500)
                + _text("kpi", 20, 50 if large else 44, w-40, 46 if large and w > 300 else 38,
                        "#FFFFFF", self.fact(item), 700)
                + _text("body", 22, 121 if large else 91, w-44, 16, "#FFFFFF", _plain(item.get("note")) if large else "")
            )
            if large:
                # A family of offset contours is decorative, not a quantitative chart.
                lines = "".join(
                    f'<path d="M0 {62+j} C{w//3} {62+j} {w//2} {12+j} {w} {12+j}" '
                    f'fill="none" stroke="white" stroke-opacity=".46" stroke-width="2"/>'
                    for j in range(0, 23, 7)
                )
                self.parts.append(_svg((0, 134, w, 86), lines))
            self.parts.append('</section>')

    def panel(self, group, i, box, *, stacked=False):
        _, _, w, h = box
        item, style = self.items[group][i], self.style
        surface = style["surface"]
        ink = style["text"]
        color = self.colors[i % len(self.colors)]
        heading = _plain(item.get("heading") or item.get("title") or item.get("label") or item.get("name"))
        body = _plain(item.get("body") or item.get("text") or item.get("description") or item.get("note"))
        value = self.fact(item)
        if value:
            heading = "　".join(filter(None, [heading, value]))
        small = h < 145
        inset = 18 if small else 24
        top = 12 if small else 22
        # The card owns the editable heading and paragraph. Diagrams stay independent.
        self.parts.append(
            f'<section data-ppt="card" data-ppt-name="{group}-{i}" style="{_position(*box)}'
            f'background:{surface};border-radius:16px;padding:{inset}px">'
            + _text("body", inset, top, w-2*inset, 20 if small else 23, ink, heading, 700)
            + _text("body", inset, top+(34 if small else 45), w-2*inset, 16 if small or w < 350 else 18,
                    _readable(style, surface, "muted"), body)
        )
        if h >= 215 or stacked:
            # A node-and-link motif marks the comparison panels.
            cy, radius = (12, 6) if small else (16, 11)
            count = max(2, len(self.items[group]))
            line = f'<path d="M24 {cy}H{w-24}" stroke="{color}" stroke-width="2" opacity=".65"/>'
            for j in range(count):
                cx = 40 + (w-80)*j//(count-1)
                fill = color if j == i else surface
                line += f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="{fill}" stroke="{color}" stroke-width="3"/>'
            self.parts.append(_svg((0, h-(28 if small else 47), w, 2*cy), line))
        else:
            self.parts.append(_svg((0, top+3, 5, 22), f'<rect width="5" height="22" rx="2" fill="{color}"/>'))
        self.parts.append('</section>')

    def lower_row(self, group, y, with_hero=False):
        n = len(self.items[group])
        pos = {"left": 0, "center": n//2, "right": n}[self.hero["framing"]] if with_hero else None
        i = 0
        for j, (x, w) in enumerate(_row(n + int(with_hero))):
            box = (x, y, w, 680-y)
            if j == pos:
                self.visual(box)
            else:
                self.panel(group, i, box)
                i += 1

    def central(self):
        self.metrics()
        y = 258 if self.items["metrics"] else 136
        end = 492 if self.items["cards"] else 680
        side = self.hero["framing"]
        width = max(404, min(520, round(1280*self.hero_box[2]))) if self.hero_box else 468
        hx = {"left": 48, "center": (1280-width)//2, "right": 1232-width}[side]
        self.visual((hx, y, width, end-y))
        if side == "center":
            columns = [(48, hx-68), (hx+width+20, 1212-hx-width)]
        else:
            columns = list(_row(2, 48 if side == "right" else hx+width+20, 1164-width))
        n = len(self.items["callouts"])
        rows = 2 if n > 2 else 1
        h = (end-y-20*(rows-1))//rows
        for i in range(n):
            x, w = columns[i % 2]
            self.panel("callouts", i, (x, y+(i//2)*(h+20), w, h))
        self.lower_row("cards", 512)

    def split(self):
        left = self.hero["framing"] == "left"
        width = max(445, min(640, round(1280*self.hero_box[2]))) if self.hero_box else 560
        self.visual((48 if left else 1232-width, 136, width, 544))
        n = len(self.items["cards"])
        h = (544-(n-1)*20)//max(1, n)
        for i in range(n):
            self.panel("cards", i, (68+width if left else 48, 136+(h+20)*i, 1164-width, h), stacked=True)

    def process(self):
        steps = self.items["steps"]
        positions = list(_row(len(steps)))
        s = self.style
        if positions:
            drawing = f'<path d="M28 50H1156" stroke="{s["muted"]}" stroke-width="2"/>'
            for i, (x, w) in enumerate(positions):
                cx = x-48+w//2
                color = self.colors[i % len(self.colors)]
                drawing += (
                    f'<circle cx="{cx}" cy="50" r="42" fill="{color}" opacity=".15"/>'
                    f'<circle cx="{cx}" cy="50" r="26" fill="{color}"/>'
                    f'<path d="M{cx-6} 39l12 11 -12 11" stroke="white" stroke-width="4" fill="none"/>'
                )
                item = steps[i]
                heading = _plain(item.get("label") or item.get("title") or item.get("heading"))
                body = _plain(item.get("body") or item.get("text") or item.get("note"))
                detail = "　".join(filter(None, [self.fact(item), body]))
                self.parts.extend([
                    _text("body", x, 246, w, 22, s["text"], heading, 700, "center"),
                    _text("body", x, 291, w, 16, _readable(s, s["background"], "muted"), detail, 400, "center"),
                ])
                if len(steps) == 3:
                    self.parts.append(_svg((x, 372, w, 4), f'<rect width="{w}" height="4" rx="2" fill="{color}"/>'))
            self.parts.append(_svg((48, 132, 1184, 100), drawing))
        self.lower_row("columns", 392, bool(self.hero))


def compile_archetype_html(
    blueprint: dict[str, Any], bindings: dict[str, Any], *, page_id: str = "p01",
    archetype_id: str = "arc_preview", trial_mode: bool = False,
    theme_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    bp = validate_blueprint(blueprint)
    if not isinstance(bindings, dict):
        raise ValueError("invalid_bindings")
    if not all(isinstance(v, str) and _ID.fullmatch(v) for v in (page_id, archetype_id)):
        raise ValueError("invalid_slide_id")
    if theme_override is not None:
        if not isinstance(theme_override, dict):
            raise ValueError("invalid_theme_override")
        bp["style"] = _style({**bp["style"], **theme_override})
    kind = bp["archetype"]
    slide = _Slide(bp, bindings, trial_mode, page_id)
    if kind == "central_hero_infographic":
        slide.central()
    elif kind == "split_hero_cards":
        slide.split()
    elif kind == "kpi_dashboard_grid":
        slide.metrics(large=True)
        slide.lower_row("cards", 380, bool(slide.hero))
    else:
        slide.process()
    intent = _INTENTS[kind]
    html = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>'
        f'<meta name="ppt-page-id" content="{page_id}"/>'
        f'<meta name="ppt-intent" content="{intent}"/>'
        f'<meta name="ppt-archetype-id" content="{archetype_id}"/>'
        '<style>*{margin:0;box-sizing:border-box}body{position:relative;width:1280px;height:720px;'
        f'background:{bp["style"]["background"]};font-family:"Microsoft YaHei",Arial,sans-serif'
        '}p{overflow-wrap:anywhere}</style></head><body data-ppt-slide>'
        + "\n".join(slide.parts) + '</body></html>'
    )
    return {
        "html": html, "intent": intent, "needs_image": bool(slide.hero),
        "slot_summary": {k: len(v) for k, v in slide.items.items() if _COUNTS[k] in bp["slots"]},
        "fact_ids": slide.fact_ids,
    }


# Trial fixtures exercise the full declared capacity, including fact references
# on non-metric archetypes. Each dataset stands on its own.
_TRIALS = (
    (
        "short_cn_en", "边缘推理的响应时间", "Edge inference   /   现场测试",
        ("采样", "排队", "推理", "回传", "确认"),
        ("传感器提交任务", "按到达顺序调度", "本地执行模型", "返回检测结果", "记录完成时间"),
        (12, 28, 46, 18, 15), "ms",
    ),
    (
        "long_stress", "跨地域订单处理链路的峰值负载与异常回退策略",
        "Fulfillment review   /   高峰期按区域拆分积压任务，核对库存、物流与客户通知的处理进度",
        ("接收渠道订单", "校验库存快照", "分配履约仓库", "生成配送任务", "核销签收记录"),
        (
            "按渠道合并重复请求，保留原始订单与 API 回执的对应关系。",
            "对照 ERP 核验库存差异，将待确认的批次移入复核队列。",
            "结合仓库负载和运输半径，重新分配延迟订单的履约路径。",
            "比对承运商 SLA 和发运窗口，标记可能超时的跨区任务。",
            "按地区核对签收回单，追踪缺失记录并通知客户服务团队。",
        ),
        (126840, 114590, 105320, 98245, 93420), "单",
    ),
    (
        "cross_domain_transfer", "新能源汽车电池热管理", "EV Thermal Management   /   冬季快充前的温度调节",
        ("电芯测温", "冷板循环", "热泵预热", "阀组分流", "快充就绪"),
        ("比较模组间温差，定位低温区域。", "启动冷却液循环，均衡电芯温度。", "回收电驱余热，降低加热功耗。",
         "协调电池和座舱的热量分配。", "确认电池达到允许快充的温度。"),
        (-12, 3, 16, 21, 25), "℃",
    ),
)


def synthetic_trial_cases(blueprint: dict[str, Any]) -> list[dict[str, Any]]:
    slots = validate_blueprint(blueprint)["slots"]
    cases = []
    for name, title, subtitle, labels, details, values, unit in _TRIALS:
        bindings = {"title": title, "subtitle": subtitle}
        facts = {}
        for group, key in _COUNTS.items():
            if key not in slots:
                continue
            items = []
            for i in range(slots[key]):
                item = {"label": labels[i]}
                if group == "metrics" or (group in ("cards", "steps") and "metrics_count" not in slots):
                    fid = f"F{i+1}"
                    facts[fid] = {"value": values[i], "unit": unit, "source": "synthetic/" + name}
                    item["fact"] = fid
                if group == "callouts":
                    item["body"] = details[i].split("，")[0]
                elif group != "metrics":
                    item["body"] = details[i]
                items.append(item)
            bindings[group] = items
        cases.append({"name": name, "bindings": bindings, "facts": {"facts": facts}})
    return cases

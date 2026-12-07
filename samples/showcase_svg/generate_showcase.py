"""Generate the original showcase SVGs, HTML slides and Chromium renders."""

import json
from html import escape
from math import cos, pi, sin, sqrt
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CYAN = "#51dfef"
LILAC = "#a9aaff"
AMBER = "#ffcb79"
MUTED = "#a5b8d0"
INK = "#edf6ff"
GRID = "#29415d"


def rect(x, y, w, h, fill, stroke="none", radius=8):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}" stroke="{stroke}"/>'


def txt(x, y, label, size=14, color=INK, anchor="start", weight=400):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'text-anchor="{anchor}" font-weight="{weight}">{escape(label)}</text>')


def line(x, y, end_x, end_y, color=GRID, extra=""):
    return f'<path d="M{x} {y} L{end_x} {end_y}" stroke="{color}" fill="none" {extra}/>'


def circle(x, y, r, fill, stroke="none"):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="{stroke}"/>'


def svg(w, h, title, art, name=""):
    diagram = f' data-ppt="diagram" data-ppt-name="{name}"' if name else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" lang="en" role="img" aria-label="{escape(title)}" '
            f'font-family="Aptos, Arial, sans-serif"{diagram}>\n'
            f'{chr(10).join(art)}\n</svg>\n')


def blueprint():
    defs = """<defs>
      <linearGradient id="field" x2="1" y2="1" gradientUnits="objectBoundingBox">
        <stop stop-color="#080f20"/><stop offset="1" stop-color="#192040"/>
      </linearGradient>
      <pattern id="grid" width="24" height="24" patternUnits="userSpaceOnUse">
        <path d="M24 0H0V24" fill="none" stroke="#7792bc" stroke-opacity=".12"/>
      </pattern>
      <marker id="flow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
        <path d="M0 1L9 5 0 9Z" fill="#51dfef"/>
      </marker>
      <marker id="return" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
        <path d="M0 1L9 5 0 9Z" fill="#ffcb79"/>
      </marker></defs>"""
    art = [defs, rect(0, 0, 1280, 720, "url(#field)", radius=0),
           rect(0, 0, 1280, 720, "url(#grid)", radius=0),
           line(48, 45, 83, 45, CYAN, 'stroke-width="3"'),
           txt(95, 50, "AGENT-TO-PPT  /  SYSTEM BLUEPRINT", 14, CYAN, weight=700),
           txt(48, 96, "Template-Free Agent-to-PPT Workflow", 40, weight=700),
           txt(49, 125, "A dual-track compiler with deterministic audits and a human feedback loop", 18, MUTED)]
    stages = [
        (148, "01", "Multi-role prompt & planning", CYAN, [
            ("Consultant Interview", "Audience and decision"),
            ("External Research", "Evidence and provenance"),
            ("Pyramid Outline", "Claims + Number Whitelist"),
            ("Pre-Flight px Budget", "Geometry and density")]),
        (260, "02", "Growing asset & genre knowledge base", LILAC, [
            ("Genre Library", "Bento Grid Patterns"),
            ("Local Semantic Vector Asset Store", "Retrieve relevant original visuals"),
            ("Image Prompt Spec", "Composition and constraints")]),
        (372, "03", "Dual-track hybrid compiler", CYAN, [
            ("HTML 1280×720", "Authoring source"),
            ("Playwright", "html_to_scene"),
            ("scene.json", "Layout + semantics")]),
        (484, "04", "Deterministic audit gate chain", CYAN, [
            ("deck_lint", "Geometry"), ("package_guard", "OOXML structure"), ("text_coverage", "Native text"),
            ("pptx_fonts", "Font mapping"), ("PowerPoint COM + SSIM", "Visual fidelity"),
            ("export_manifest", "Export provenance")]),
        (596, "05", "Human feedback loop", AMBER, [
            ("Human Verdict", "Review the rendered deck"),
            ("Judgment Ledger", "Capture the decision and rationale"),
            ("Rule Baseline & Genre Library", "Fold in approved changes")]),
    ]
    for y, number, title, color, nodes in stages:
        art.extend([rect(48, y, 1142, 99, "#111d34", GRID, 12),
                    rect(63, y + 10, 31, 22, "#243553"),
                    txt(78.5, y + 26, number, 12, color, "middle", 700),
                    txt(105, y + 27, title, 16, color, weight=700)])
        end = 737 if number == "03" else 1173
        gap = 20
        width = (end - 63 - gap * (len(nodes) - 1)) / len(nodes)
        for index, (name, meta) in enumerate(nodes):
            x = 63 + index * (width + gap)
            art.extend([rect(x, y + 39, width, 48, "#192944", "#344967"),
                        txt(x + 11, y + 58, name, 12 if name == "PowerPoint COM + SSIM" else 13, weight=700),
                        txt(x + 11, y + 76, meta, 12, MUTED)])
            if index and number != "02":
                shade = "return" if number == "05" else "flow"
                art.append(line(x - 18, y + 63, x - 4, y + 63,
                                color, f'marker-end="url(#{shade})"'))
    for y in (247, 359, 471, 583):
        art.append(line(620, y + 1, 620, y + 12, CYAN, 'marker-end="url(#flow)"'))
    for y, label, color in [(405, "Track A · Raster", LILAC),
                            (435, "Track B2 · Baked JPEG p:bg + Native DrawingML", CYAN)]:
        art.extend([f'<path d="M737 435 C761 435 754 {y + 12} 782 {y + 12}" fill="none" stroke="{CYAN}" marker-end="url(#flow)"/>',
                    rect(789, y, 384, 24, "#182d4a", "#3b546f", 5),
                    txt(801, y + 17, label, 13, color, weight=700)])
    art.append(f'<path d="M1173 660 C1250 660 1240 613 1240 550 L1240 329 '
               f'C1240 294 1220 280 1194 280" fill="none" stroke="{AMBER}" '
               'stroke-width="2" stroke-dasharray="5 4" marker-end="url(#return)"/>')
    return svg(1280, 720, "Template-Free Agent-to-PPT Workflow and Feedback Loop", art)


def floorplan():
    width, height = 744, 512
    art = [
        rect(0.5, 0.5, width - 1, height - 1, "#101c32", GRID, 16),
        txt(23, 31, "PACKAGE FLOORPLAN", 15, CYAN, weight=700),
        txt(720, 31, "16 TILES  /  4 HBM STACKS", 13, MUTED, "end"),
        rect(23, 51, 698, 406, "#0c1528", "#3e5574", 13),
        rect(171, 63, 402, 378, "#101e35", "#385879", 10),
        rect(182, 116, 380, 263, "none", AMBER, 15),
        rect(196, 76, 352, 30, "#25325a", LILAC, 5),
        txt(372, 96, "L2 SRAM FABRIC · 4 BANK GROUPS", 13, LILAC, "middle", 700),
        rect(196, 392, 352, 35, "#23334e", "#6d91bf", 5),
        txt(372, 414, "PCIe Gen6 / CXL HOST I/O", 14, INK, "middle", 700),
    ]
    tile_w, tile_h = 74, 44
    pitch_x, pitch_y = 89, 60
    columns = [int((width - (3 * pitch_x + tile_w)) / 2) + i * pitch_x for i in range(4)]
    rows = [135 + i * pitch_y for i in range(4)]
    for x in columns:
        center = x + tile_w / 2
        art.append(line(center, 106, center, 392, CYAN, 'stroke-opacity=".65" stroke-width="2"'))
    for y in rows:
        center = y + tile_h / 2
        art.append(line(158, center, 586, center, CYAN, 'stroke-opacity=".7" stroke-width="2"'))
    for row, y in enumerate(rows):
        for col, x in enumerate(columns):
            art.extend([rect(x, y, tile_w, tile_h, "#173654", "#3b80a1", 6),
                        rect(x + 7, y + 8, 3, 27, CYAN, radius=1),
                        txt(x + 18, y + 18, f"NPU {row * 4 + col:02d}", 12, weight=700),
                        txt(x + 18, y + 34, "Tensor", 11, MUTED)])
    for side, x in enumerate((45, 586)):
        for stack in range(2):
            y = rows[stack * 2] - 6
            art.extend([rect(x, y, 113, 97, "#151f3b", "#777fc0", 8),
                        txt(x + 56.5, y + 22, f"HBM3e {side * 2 + stack + 1:02d}", 13, LILAC, "middle", 700)])
            for layer in range(5):
                art.append(rect(x + 15 + layer * 2, y + 32 + layer * 10,
                                83 - layer * 4, 6, "#7c78bc" if layer % 2 == 0 else "#464975", radius=2))
    for x, label, color in [(28, "NoC mesh · bandwidth", CYAN),
                            (260, "Power ring · distribution", AMBER),
                            (518, "HBM3e · memory stacks", LILAC)]:
        art.extend([circle(x + 4, 486, 4, color), txt(x + 16, 491, label, 13, MUTED)])
    return svg(width, height, "AI accelerator SoC floorplan and interconnect topology", art, "soc-floorplan")


CAPABILITIES = [
    ("Template AI", LILAC, [29, 66, 73, 61, 44, 66]),
    ("Pure Raster", "#7fa8df", [94, 25, 26, 76, 43, 54]),
    ("Agent-PPT Hybrid", CYAN, [86, 84, 84, 72, 91, 86]),
]
COMPETITORS = [
    (name, scores[0], scores[1], adoption, color, -1)
    for (name, color, scores), adoption in zip(CAPABILITIES, (31, 20, 40))
] + [
    ("Manual Native", 34, 33, 15, "#839ab6", -1),
    ("Vector Scripting", 62, 57, 12, AMBER, 1),
]


def quadrant():
    x, y, w, h = 64, 65, 619, 372
    art = [rect(.5, .5, 743, 511, "#101c32", GRID, 16),
           txt(23, 32, "COMPETITIVE POSITIONING", 15, CYAN, weight=700),
           txt(721, 32, "ILLUSTRATIVE SCORES", 13, MUTED, "end"),
           rect(x, y, w, h, "#0c172a", GRID, 4),
           rect(x + w / 2, y, w / 2, h / 2, "#122943", radius=4),
           line(x + w / 2, y, x + w / 2, y + h, "#657c9b", 'stroke-dasharray="5 5"'),
           line(x, y + h / 2, x + w, y + h / 2, "#657c9b", 'stroke-dasharray="5 5"'),
           txt(x + 14, y + 22, "EDITABLE FIRST", 12, MUTED, weight=700),
           txt(x + w - 14, y + 22, "HIGH ON BOTH AXES", 12, CYAN, "end", 700),
           txt(x + 14, y + h - 15, "BASIC WORKFLOW", 12, MUTED, weight=700),
           txt(x + w - 14, y + h - 15, "FIDELITY FIRST", 12, MUTED, "end", 700),
           '<g transform="translate(27 251) rotate(-90)">',
           txt(0, 0, "Native editability", 14, INK, "middle", 700), '</g>',
           txt(x + w / 2, 468, "Visual fidelity", 14, INK, "middle", 700),
           txt(64, 491, "Bubble area ∝ illustrative adoption", 13, MUTED)]
    for tick in range(0, 101, 25):
        px = x + tick * w / 100
        py = y + h - tick * h / 100
        art.extend([line(px, y + h, px, y + h + 5, MUTED),
                    txt(px, y + h + 18, str(tick), 11, MUTED, "middle"),
                    line(x - 5, py, x, py, MUTED),
                    txt(x - 9, py + 4, str(tick), 11, MUTED, "end")])
    for label, fidelity, editability, adoption, color, direction in COMPETITORS:
        px, py = x + w * fidelity / 100, y + h * (1 - editability / 100)
        radius = round(4 * sqrt(adoption), 2)
        if label == "Agent-PPT Hybrid":
            art.append(circle(px, py, radius + 7, "none", CYAN))
        art.extend([f'<g fill-opacity=".25">{circle(px, py, radius, color, color)}</g>',
                    circle(px, py, 3, color),
                    txt(px + direction * (radius + 13), py + 5, label, 14, color,
                        "start" if direction == 1 else "end", 700)])
    return svg(744, 512, "Competitive landscape quadrant with adoption bubbles", art, "quadrant-matrix")


def radar():
    axes = ["Fidelity", "Editability", "Reuse", "Speed", "Auditability", "Flexibility"]
    cx, cy, radius = 213, 140, 82

    def point(index, magnitude):
        angle = -pi / 2 + index * pi / 3
        return round(cx + magnitude * cos(angle), 2), round(cy + magnitude * sin(angle), 2)

    def polygon(values, color, opacity):
        coords = " ".join(f"{x},{y}" for x, y in
                          (point(i, radius * value / 100) for i, value in enumerate(values)))
        return (f'<polygon points="{coords}" fill="{color}" fill-opacity="{opacity}" '
                f'stroke="{color}" stroke-width="1.5"/>')

    art = [rect(.5, .5, 427, 290, "#101c32", GRID, 16),
           txt(18, 28, "CAPABILITY RADAR", 15, CYAN, weight=700),
           txt(410, 28, "0–100 SCALE", 12, MUTED, "end")]
    for value in range(25, 101, 25):
        art.append(polygon([value] * 6, GRID, 0))
    for i, label in enumerate(axes):
        art.append(line(cx, cy, *point(i, radius)))
        px, py = point(i, radius + 17)
        art.append(txt(px, py + (4 if i else 0), label, 13, MUTED,
                       ("middle", "start", "start", "middle", "end", "end")[i], 700))
    for label, color, scores in CAPABILITIES:
        art.append(polygon(scores, color, .13))
        for i, score in enumerate(scores):
            art.append(circle(*point(i, radius * score / 100), 2.5, color))
    for x, (label, color, _) in zip((19, 137, 252), CAPABILITIES):
        art.extend([line(x, 267, x + 15, 267, color, 'stroke-width="3"'),
                    txt(x + 21, 271, label, 13, INK)])
    return svg(428, 291, "Six-axis capability radar comparing three approaches", art, "capability-radar")


CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { width: 1280px; height: 720px; overflow: hidden; }
body { font-family: Arial, sans-serif; color: #edf6ff; background: #0b1426; }
main { position: relative; width: 100%; height: 100%; }
.field { position: absolute; inset: 0; background:
  radial-gradient(ellipse at 92% 10%, #25385b 0%, transparent 55%),
  linear-gradient(125deg, #0c1528, #111c32); }
.eyebrow, h1, .subtitle, footer { position: absolute; left: 44px; }
.eyebrow { top: 31px; color: #51dfef; font-size: 14px; font-weight: 700; }
h1 { top: 55px; font-size: 39px; line-height: 1.15; }
.subtitle { top: 109px; font-size: 17px; color: #a5b8d0; }
footer { top: 680px; color: #a5b8d0; font-size: 12px; }
svg[data-ppt="diagram"], .right { position: absolute; top: 150px; }
svg[data-ppt="diagram"] { left: 44px; }
.right, svg[data-ppt-name="capability-radar"] { left: 808px; width: 428px; }
.panel { border: 1px solid #29415d; border-radius: 16px; background: #edf4fa; }
.chart { width: 428px; height: 291px; overflow: hidden; }
.chart svg { display: block; }
.telemetry { position: absolute; top: 462px; width: 203px; height: 200px;
  border-radius: 16px; border: 1px solid #395573; padding: 24px 17px;
  background: radial-gradient(ellipse at 16% 2%, #235675a3, #15223dcc 83%);
  backdrop-filter: blur(12px); }
.telemetry + .telemetry { left: 1033px; }
.telemetry .label { font-size: 14px; font-weight: 700; color: #8eecf7; }
.telemetry .value { margin-top: 15px; font-size: 34px; font-weight: 700; }
.telemetry .detail { margin-top: 12px; font-size: 15px; line-height: 1.35; color: #c1d0e4; }
.insight { top: 455px; height: 118px; padding: 17px 20px;
  border: 1px solid #415777; border-radius: 13px; background: #182b47; }
.insight .label { color: #51dfef; font-size: 14px; font-weight: 700; }
.insight .detail { margin-top: 9px; color: #e3eefc; font-size: 17px; line-height: 1.34; }
.banner { top: 587px; height: 75px; padding: 15px 20px; border-radius: 13px;
  background: #1a4757; color: #edf6ff; font-size: 17px; font-weight: 700; line-height: 1.28; }
"""


def slide(eyebrow, title, subtitle, content, footer):
    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>{escape(title)}</title><style>{CSS}</style></head>
<body><main data-ppt-slide>
<div class="field" data-ppt="bake"></div>
<div class="eyebrow" data-ppt-role="eyebrow" data-ppt-name="eyebrow">{escape(eyebrow)}</div>
<h1 data-ppt-role="title" data-ppt-name="headline">{escape(title)}</h1>
<p class="subtitle" data-ppt-role="subtitle" data-ppt-name="subtitle">{escape(subtitle)}</p>
{content}
<footer data-ppt-role="footer" data-ppt-name="footer">{escape(footer)}</footer>
</main></body></html>
"""


def benchmark():
    series = [
        {"name": "Baseline", "values": [100, 100], "color": "#6980a0"},
        {"name": "Reference SoC", "values": [158, 132], "color": "#147a94"},
    ]
    categories = ["Throughput", "Efficiency"]
    title = "Benchmark index · baseline = 100"
    payload = json.dumps({"type": "column", "title": title, "categories": categories, "series": series})
    art = [txt(214, 27, title, 16, "#172944", "middle", 700)]
    left, bottom, scale = 48, 221, .91
    for tick in range(0, 181, 45):
        y = bottom - tick * scale
        art.extend([line(left, y, 400, y, "#c0cee0"), txt(40, y + 4, str(tick), 11, "#354b66", "end")])
    for index, category in enumerate(categories):
        center = 135 + 176 * index
        for offset, item in zip((-41, 5), series):
            value = item["values"][index]
            bar_height = value * scale
            art.extend([rect(center + offset, bottom - bar_height, 36, bar_height, item["color"], radius=2),
                        txt(center + offset + 18, bottom - bar_height - 6, str(value), 12, "#172944", "middle", 700)])
        art.append(txt(center, 243, category, 13, "#172944", "middle", 700))
    for x, item in zip((112, 219), series):
        art.extend([rect(x, 260, 11, 11, item["color"], radius=2), txt(x + 17, 270, item["name"], 12, "#172944")])
    return (f'<div class="right panel chart" data-ppt="chart" data-ppt-name="benchmark">'
            f'<script type="application/json">{payload}</script>'
            f'{svg(426, 289, title, art)}</div>')


def telemetry(name, label, value, detail):
    return f"""<div class="right telemetry" data-ppt="card" data-ppt-name="{name}">
<div class="label" data-ppt-role="label">{label}</div>
<div class="value" data-ppt-role="kpi">{value}</div>
<div class="detail" data-ppt-role="body">{detail}</div>
</div>"""


def write(path, content):
    path.write_text(content, encoding="utf-8")


def generate():
    soc, matrix, profile = floorplan(), quadrant(), radar()
    write(ROOT / "architecture_blueprint.svg", blueprint())
    write(ROOT / "soc_floorplan.svg", soc)
    combined = [
        rect(0, 0, 1280, 720, "#0b1426", radius=0),
        txt(42, 68, "Competitive Landscape & Capability Radar", 38, weight=700),
        txt(43, 101, "Synthetic scores for comparing presentation production workflows", 17, MUTED),
        f'<g transform="translate(42 135)">{matrix}</g>',
        f'<g transform="translate(810 135)">{profile}</g>',
        rect(810, 449, 428, 198, "#182b47", GRID, 16),
        txt(832, 484, "HOW TO READ THE COMPARISON", 14, CYAN, weight=700),
        txt(832, 520, "The quadrant places workflows by visual fidelity", 16),
        txt(832, 544, "and native editability. Bubble area encodes adoption.", 16),
        txt(832, 586, "The radar adds reuse, speed, auditability and", 16, MUTED),
        txt(832, 610, "flexibility to the same two dimensions.", 16, MUTED),
        txt(43, 682, "Illustrative scores and adoption values", 13, MUTED),
    ]
    write(ROOT / "market_radar_matrix.svg", svg(1280, 720, "Competitive quadrant and capability radar", combined))
    write(ROOT / "html" / "01_soc_architecture.html", slide(
        "HARDWARE  /  SYSTEM ARCHITECTURE", "AI Accelerator SoC Die Floorplan & Interconnect",
        "A 4×4 tensor tile mesh links the shared SRAM fabric, HBM stacks and host I/O.",
        soc + benchmark()
        + telemetry("memory-bandwidth", "MEMORY BANDWIDTH", "4.8 TB/s", "Aggregate HBM3e design target")
        + telemetry("package-power", "PACKAGE POWER", "285 W", "Illustrative package design budget"),
        "Reference design · synthetic benchmark and telemetry"))
    insight = """<div class="right insight" data-ppt="card" data-ppt-name="landscape-insight">
<div class="label" data-ppt-role="label">FIDELITY AND EDITABILITY</div>
<div class="detail" data-ppt-role="body">Pure raster leads on fidelity. The hybrid scores highest for native editability.</div>
</div>
<div class="right banner" data-ppt="banner" data-ppt-role="banner" data-ppt-name="workflow-conclusion">Use the hybrid when presentation fidelity and editable handoff both matter.</div>"""
    write(ROOT / "html" / "02_quadrant_radar.html", slide(
        "STRATEGY  /  WORKFLOW COMPARISON", "Competitive Landscape & Capability Radar",
        "Synthetic scores compare visual fidelity, native editability and four operating capabilities.",
        matrix + profile + insight, "Illustrative scoring · bubble sizes are synthetic adoption values"))


def render():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720}, device_scale_factor=2)
        for name in ("architecture_blueprint", "soc_floorplan", "market_radar_matrix"):
            page.goto((ROOT / f"{name}.svg").as_uri())
            page.evaluate("document.fonts.ready")
            page.locator("svg").first.screenshot(path=ROOT / "renders" / f"{name}.png", omit_background=True)
        browser.close()


if __name__ == "__main__":
    generate()
    render()



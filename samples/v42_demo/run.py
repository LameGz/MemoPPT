"""Offline exercise using only repository fixtures and an isolated test profile.

The simulated consent below applies exclusively to these fixtures. The real
Skill asks the owner for each attachment, feedback operation and new version.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Pt

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from inspect_source import inspect_deck
from pattern_store import choose, try_patterns
from template_fill import compile_layout, measurement_page, trial

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "samples"
TOOLS = ROOT / "tools"
ARCH = SAMPLES / "v35_showcase/html_primary/html_primary_3slides_b2.pptx"
COLUMNS = SAMPLES / "v35_showcase/deck_bp_dark.pptx"
OLD = SAMPLES / "showcase_svg/renders/architecture_blueprint.png"
NEW = SAMPLES / "v35_showcase/html_primary/slide_02_powerpoint.png"
FIXTURES = [
    ARCH,
    COLUMNS,
    SAMPLES / "v35_showcase/deck_executive_q3.pptx",
    SAMPLES / "v35_showcase/deck_consulting_strategy.pptx",
    SAMPLES / "showcase_svg/complex_showcase_b2.pptx",
    *[SAMPLES / f"genres_suite/genres_6_track_{track}.pptx" for track in ("a", "b2")],
    *[SAMPLES / f"sample_track_{track}.pptx" for track in ("a", "b2")],
]


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    return str(path)


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def scan():
    """Use the real admission checks, counting pages rather than summing designs."""
    rows = []
    with measurement_page() as browser:
        for path in FIXTURES:
            deck = inspect_deck(path.read_bytes())
            for slide in deck["slides"]:
                entry = {"deck": path.name, "page": slide["page"]}
                try:
                    layout = compile_layout(slide, deck["canvas"])
                    trial(layout, browser)
                    entry["layout"] = "passed"
                except ValueError as error:
                    entry["layout"] = str(error)
                tested = try_patterns(choose([slide], None), browser)
                entry["modules"] = [m for m, _ in tested if m["status"] == "ready"]
                rows.append(entry)
    return {
        "pages": len(rows),
        "layouts": sum(r["layout"] == "passed" for r in rows),
        "module_pages": sum(bool(r["modules"]) for r in rows),
        "module_only": sum(bool(r["modules"]) and r["layout"] != "passed" for r in rows),
        "sources": rows,
    }


def reference(path):
    """A reference with an editable cover and a separate image, caption and credit."""
    deck = Presentation()
    deck.slide_width, deck.slide_height = 1280 * 9525, 720 * 9525
    cover = deck.slides.add_slide(deck.slide_layouts[6])

    def text(page, box, content, size, bold=False):
        shape = page.shapes.add_textbox(*[x * 9525 for x in box])
        tf = shape.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        run = tf.paragraphs[0].add_run()
        run.text = content
        run.font.name = "Microsoft YaHei"
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = RGBColor.from_string("182848")

    def rule(x, y, w, h):
        shape = cover.shapes.add_shape(1, x * 9525, y * 9525, w * 9525, h * 9525)
        shape.fill.solid()
        shape.fill.fore_color.rgb = RGBColor.from_string("1B56AE")
        shape.line.fill.background()

    text(cover, (54, 62, 1100, 32), "示例公司  /  旧项目", 14, True)
    text(cover, (51, 169, 1170, 97), "旧版封面标题", 43, True)
    text(cover, (54, 292, 1150, 50), "不保留的内部副标题", 17)
    rule(54, 402, 1172, 2)
    for index, label in enumerate(("准备事项", "进度回顾", "安排讨论")):
        left = 54 + index * 400
        rule(left, 402, 60, 7)
        text(cover, (left, 441, 357, 49), label, 19, True)
    image = deck.slides.add_slide(deck.slide_layouts[6])
    text(image, (60, 48, 1080, 56), "旧项目配图", 24, True)
    image.shapes.add_picture(str(OLD), 60 * 9525, 130 * 9525, 720 * 9525, 405 * 9525)
    text(image, (60, 547, 720, 24), "图 1 旧项目架构示意", 13)
    text(image, (60, 577, 720, 20), "来源：旧项目内部资料", 10)
    deck.save(path)


def run(out: Path, native: bool):
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    project = out / "project"
    library = out / "demo-library"
    env = {**os.environ, "MEMOPPT_HOME": str(library), "PYTHONUTF8": "1"}
    env.pop("HERMES_HOME", None)

    def call(name, **params):
        request = {"schema": "memoppt.agent/1", "action": name, "parameters": params}
        r = subprocess.run(
            [sys.executable, str(TOOLS / "agent_harness.py"), "invoke"],
            cwd=out,
            env=env,
            input=json.dumps(request, default=str),
            capture_output=True,
            encoding="utf8",
            timeout=300,
        )
        if r.returncode:
            raise RuntimeError(f"{name} failed {r.returncode}: {r.stdout[:2000]} {r.stderr[:500]}")
        return json.loads(r.stdout)["metrics"]

    report = scan()
    save(out / "sample-review.json", report)
    source = out / "fixture.pptx"
    reference(source)
    for file, pages, genre, scope in [
        (ARCH, "2", "bp", "both"),
        (source, "1,2", "technical", "both"),
        (COLUMNS, "2", "bp", "modules"),
    ]:
        observed = call("inspect", source=file, pages=pages, designs=True)
        result = call(
            "learn",
            source=file,
            pages=pages,
            genre=genre,
            scope=scope,
            sha256=observed["sha256"],
            confirmed=True,
        )
        if file == ARCH:
            assert result["slides"][0]["reason"] == "complex_media"
            assert result["modules"]["added"] == 2
        if file == source:
            assert result["added"] and result["modules"]["added"] == 1
    records = {
        key: {"value": report[key], "unit": "页", "source": "sample-review.json"}
        for key in ("pages", "layouts", "module_pages")
    }
    for code, value, unit in (("original", 13, "磅"), ("edited", 15, "磅"), ("variants", 2, "版")):
        records[code] = dict(value=value, unit=unit, source="run.py · 模拟定稿与另存示例")
    facts = save(out / "facts.json", records)
    call(
        "prepare",
        project=project,
        genre="executive_report",
        mix_genres=True,
        theme="executive_dark",
        facts=facts,
    )
    cover = {
        "page_id": "p01",
        "intent": "cover",
        "slots": {
            "text_01": "MEMOPPT    /    设计学习实测",
            "title": "一页里，哪些设计值得留下？",
            "text_02": "把不同参考稿里的排法放进一页新汇报，再看定稿做了哪些调整。",
            "text_03": "沿用整页",
            "text_04": "组合不同来源的设计",
            "text_05": "记录定稿改动",
        },
    }
    call("fill", project=project, bindings=save(out / "cover.json", cover))
    items = [
        dict(fact=key, label=label, note=note)
        for key, label, note in [
            ("pages", "测试样稿", "来自仓库内的公开示例"),
            ("layouts", "整页可复用", "整页通过长短文案试填"),
            ("module_pages", "局部可复用", "至少有一个模块通过试填"),
        ]
    ]
    main = dict(
        page_id="p02",
        intent="metrics",
        title="整页太复杂，仍然可以学走指标栏",
        modules=[
            dict(kind="metrics", items=items),
            dict(
                kind="figure",
                caption="原稿右下方的三列指标",
                credit="来源 · MemoPPT 硬件架构样稿",
                entity_id="report-kpi",
                asset_id="reference-slide",
                aside=dict(
                    heading="为什么这组数字能单独用？",
                    body="原稿有架构图、产品图和多组说明，整页很难直接换填。但右下方的三列指标很清楚，数值最大，单位小一些，解释排在下方。\n\n这一页把这组排法移到了顶部，换入左图所在样稿集的实测结果。",
                ),
            ),
            dict(kind="takeaway", text="整页和局部两项有重叠。同一页即使有多个可用模块，也只统计一次。"),
        ],
    )
    end = dict(
        page_id="p03",
        intent="compare",
        title="定稿只改图注，应该记住什么？",
        modules=[
            dict(
                kind="metrics",
                items=[
                    dict(label="参考稿的图注", fact="original", note="来自图文排版示例"),
                    dict(label="模拟定稿的图注", fact="edited", note="只调大图注字号"),
                    dict(label="可选版本", fact="variants", note="确认另存后保留原版和新版"),
                ],
            ),
            dict(
                kind="comparison",
                items=[
                    dict(
                        heading="指标和结论继续用",
                        body="定稿保留了这两部分的排法。下次遇到同样数量的指标，它们会优先进入候选。",
                    ),
                    dict(
                        heading="单独记录图注变化",
                        body="如果只把图注字号调大，系统会记录原字号和新字号。改数字或换文案不会被算成换版式。",
                    ),
                    dict(
                        heading="确认后再留一个版本",
                        body="这次调大可能只是为了投影。确认以后也想这样用，才把新字号另存下来。旧版仍然可选。",
                    ),
                ],
            ),
            dict(kind="takeaway", text="是否学习版式、是否调用图库、是否连接知识库，由你分别决定。"),
        ],
    )
    composed = call("compose", project=project, bindings=save(out / "main.json", main), facts=facts)
    assert len({m["sources"][0]["sha256"] for m in composed["modules"]}) == 2
    call("compose", project=project, bindings=save(out / "end.json", end), facts=facts)
    payload = save(
        out / "payload.json",
        dict(
            genre="executive_report",
            slides=[
                dict(page_id="p01", intent="cover"),
                dict(
                    page_id="p02",
                    intent="metrics",
                    media=dict(entity_id="report-kpi", asset_id="reference-slide"),
                ),
                dict(page_id="p03", intent="compare"),
            ],
        ),
    )
    supplied = save(
        out / "images.json",
        dict(
            schema="memoppt.assets/1",
            assets=[
                dict(
                    page_id="p02",
                    entity_id="report-kpi",
                    asset_id="reference-slide",
                    path=str(NEW),
                    sha256=digest(NEW),
                    license="repository-example",
                )
            ],
        ),
    )
    assets = call("resolve", project=project, payload=payload, supplied=supplied)
    delivery = dict(project=project, payload=assets["resolved_payload"], facts=facts)
    preview = call("preview", **delivery, output=out / "MemoPPT.html")
    assert preview["assets_bound"] == 1 and preview["facts_injected"] == 6
    template_pack = call("patterns", export=out / "designs.json")
    summary = {
        "sample_counts": {k: v for k, v in report.items() if k != "sources"},
        "html": preview,
        "design_pack": template_pack,
    }
    if native:
        native_file = out / "MemoPPT.pptx"
        built = call("build", **delivery, html_dir=project / "html", output=native_file)
        assert built["visual_critic_passed"] and built["visual_verified"]
        sm = json.loads(Path(built["slot_map"]).read_bytes())
        assert [s["lineage"] for s in sm["slides"]] == ["filled", "composed", "composed"]
        with ZipFile(native_file) as z:
            images = {sha256(z.read(k)).hexdigest() for k in z.namelist() if k.startswith("ppt/media/")}
        assert digest(NEW) in images and digest(OLD) not in images
        deck = Presentation(native_file)
        captions = [s for s in deck.slides[1].shapes if s.name.endswith("_caption")]
        assert len(captions) == 1
        run = captions[0].text_frame.paragraphs[0].runs[0]
        assert run.font.size.pt == 13
        run.font.size = Pt(15)
        edited = out / "edited-caption.pptx"
        deck.save(edited)
        params = dict(
            generated=native_file,
            final=edited,
            slot_map=built["slot_map"],
            sha256=digest(edited),
            confirmed=True,
        )
        feedback = call("feedback", **params)
        assert feedback["adjusted"] == 1 and feedback["adopted"] == 6
        assert call("feedback", **params)["duplicates"] == 7
        info = dict(delivery=feedback["delivery"], page=2, module=1)
        proposal = call("refine", **info)
        child = call("refine", **info, confirmed=True, sha256=proposal["proposal_sha256"])
        assert child["rules"]["caption_pt"] == 15
        follow = out / "follow-up"
        call("prepare", project=follow, genre="executive_report", theme="executive_dark", mix_genres=True)
        again = call("compose", project=follow, bindings=out / "main.json", facts=facts)
        assert again["modules"][1]["pattern_id"] == child["pattern_id"]
        assert "font-size:15.0pt" in Path(again["html"]).read_text(encoding="utf8")
        summary.update(native=built, feedback=feedback, new_version=child, follow_up="15pt")
    else:
        accepted = call(
            "feedback",
            generated=preview["html"],
            final=preview["html"],
            slot_map=preview["slot_map"],
            sha256=preview["sha256"],
            confirmed=True,
            accepted_as_is=True,
        )
        assert accepted["adopted"] == 7
        summary.update(feedback=accepted)
    raw = (library / "layouts.sqlite").read_bytes()
    for secret in ("旧项目架构示意", "旧项目内部资料", "机柜集群实测", "原稿右下方的三列指标", str(ARCH)):
        assert secret.encode("utf8") not in raw
    save(out / "results.json", summary)
    print(
        json.dumps(
            {
                "output": str(out),
                "counts": summary["sample_counts"],
                "recorded": summary["feedback"]["recorded"],
                "native": native,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="A new directory for this test")
    parser.add_argument("--native", action="store_true", help="Also require the PowerPoint rendering gate")
    args = parser.parse_args()
    run(args.out, args.native)

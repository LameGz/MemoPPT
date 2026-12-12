"""Build and verify the bundled fictional planning example with desktop PowerPoint."""
import argparse
import html
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tools"))
import hermes_ppt as kit
import outline_plan as plan


def authored_html(slide):
    esc = html.escape
    pid = slide["page_id"]
    intent = slide["intent"]
    part = slide.get("part_title", "试点推广")
    items = slide.get("items", [])

    if pid == "adoption" and len(items) >= 3:
        hero = items[0]
        rest = items[1:3]
        hero_fact = hero["metric"]["fact"]
        cards_html = []
        labels = ["REWORK REDUCTION", "SATISFACTION"]
        tags = ["返工工时降幅", "业务方综合评分"]
        for idx, it in enumerate(rest):
            fid = it["metric"]["fact"]
            cards_html.append(
                f'<div class="side-card">'
                f'<div class="kicker">{labels[idx]}</div>'
                f'<div class="side-val"><span data-fact="{esc(fid)}"></span></div>'
                f'<div class="side-head">{tags[idx]}</div>'
                f'<p class="side-body">{esc(it.get("body", ""))}</p>'
                f'</div>'
            )
        return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="ppt-page-id" content="{esc(pid)}"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:1280px;height:720px;background:#F8FAFC;color:#0F172A;font-family:"Microsoft YaHei",sans-serif}}
header{{padding:42px 64px 20px;border-bottom:1px solid #E2E8F0;background:#FFFFFF}}
.eyebrow{{font-size:13px;font-weight:700;letter-spacing:1.4px;color:#0F766E;margin-bottom:8px}}
h1{{font-size:34px;font-weight:800;color:#0F172A;line-height:1.25}}
main{{padding:28px 64px 24px;display:grid;grid-template-columns:1.15fr 1fr;gap:24px;height:492px}}
.hero{{background:#0F3D3E;color:#FFFFFF;border-radius:14px;padding:34px 36px;display:flex;flex-direction:column;justify-content:space-between}}
.hero-kicker{{font-size:13px;font-weight:700;letter-spacing:1.4px;color:#5EEAD4}}
.hero-num{{font-size:88px;font-weight:800;line-height:1.05;color:#FFFFFF;margin:14px 0 10px}}
.hero-head{{font-size:22px;font-weight:700;color:#CCFBF1;margin-bottom:10px}}
.hero-body{{font-size:17px;line-height:1.55;color:#E2E8F0}}
.hero-note{{border-top:1px solid #2A6364;padding-top:16px;font-size:15px;color:#99F6E4;line-height:1.5}}
.right-col{{display:grid;grid-template-rows:1fr 1fr;gap:20px}}
.side-card{{background:#FFFFFF;border:1px solid #CBD5E1;border-left:5px solid #0F766E;border-radius:12px;padding:22px 26px;display:flex;flex-direction:column;justify-content:center}}
.kicker{{font-size:12px;font-weight:700;letter-spacing:1.2px;color:#0F766E;margin-bottom:6px}}
.side-val{{font-size:44px;font-weight:800;color:#0F172A;line-height:1.1;margin-bottom:6px}}
.side-head{{font-size:17px;font-weight:700;color:#1E293B;margin-bottom:4px}}
.side-body{{font-size:15px;color:#475569;line-height:1.45}}
footer{{padding:14px 64px;font-size:14px;color:#64748B;display:flex;justify-content:space-between}}
</style></head><body data-slide-kind="{esc(intent)}">
<header><div class="eyebrow">01 · {esc(part)} · 核心指标</div><h1 data-ppt-role="title">{esc(slide["claim"])}</h1></header>
<main>
  <section class="hero">
    <div>
      <div class="hero-kicker">PRIMARY ADOPTION METRIC</div>
      <div class="hero-num"><span data-fact="{esc(hero_fact)}"></span></div>
      <div class="hero-head">回访团队持续采用率</div>
      <p class="hero-body">{esc(hero.get("body", ""))}</p>
    </div>
    <div class="hero-note">结论核验：三项指标均绑定 facts.json 编号，改数自动回源不手写。</div>
  </section>
  <section class="right-col">{"".join(cards_html)}</section>
</main>
<footer data-ppt-role="footer"><span>运营评审 · {esc(part)}（虚构演示数据）</span><span>04 / 07</span></footer>
</body></html>'''

    lines = []
    for item in items:
        metric = item.get("metric")
        fact = f'<span class="val" data-fact="{esc(metric["fact"])}"></span>' if metric else ""
        text = esc(" ".join(filter(None, [item.get("head"), item.get("body")])))
        lines.append(f'<div class="row">{fact}<p>{text}</p></div>')
    if not lines:
        lines = [f'<div class="row"><p>{esc(slide.get("subtitle", ""))}</p></div>']
    content = "".join(lines)
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="ppt-page-id" content="{esc(pid)}"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:1280px;height:720px;background:#F8FAFC;color:#0F172A;font-family:"Microsoft YaHei",sans-serif}}
header{{padding:44px 64px 20px;background:#FFFFFF;border-bottom:1px solid #E2E8F0}}
h1{{font-size:38px;font-weight:800;color:#0F172A}}
main{{margin:28px 64px;background:#0F3D3E;color:#FFFFFF;border-radius:14px;padding:42px 44px;min-height:430px;display:flex;flex-direction:column;justify-content:center;gap:22px}}
.row{{display:flex;align-items:baseline;gap:24px}}
.val{{font-size:56px;font-weight:800;color:#5EEAD4;white-space:nowrap}}
p{{font-size:26px;line-height:1.5;color:#F1F5F9}}
footer{{padding:8px 64px;font-size:15px;color:#64748B}}
</style></head><body data-slide-kind="{esc(intent)}"><header><h1 data-ppt-role="title">{esc(slide["claim"])}</h1></header>
<main>{content}</main><footer data-ppt-role="footer">运营评审 · {esc(part)}</footer></body></html>'''


def require(report, status="passed"):
    if report["status"] != status:
        raise RuntimeError(json.dumps(report, ensure_ascii=False, indent=2))


def run(project, by, export_dir=None):
    project.mkdir(parents=True, exist_ok=True)
    facts, outline = HERE / "facts.json", HERE / "outline.json"
    require(kit.cmd_prepare(project, "executive_report", facts_path=facts))
    require(plan.run(project, outline, facts))
    draft = kit.cmd_draft(project, project / "payload.json", project / "draft.pptx", facts)
    require(draft, "draft")
    if not by:
        print(f"策划稿已生成，请审阅 {project / 'draft.pptx'}")
        return
    require(kit.cmd_approve(project, outline, facts, by))
    require(kit.cmd_resolve(project, project / "payload.json"))
    hdir = project / "html"
    hdir.mkdir(exist_ok=True)
    for i, s in enumerate(plan.read(project / "payload.json")["slides"], 1):
        (hdir / f"{i:02}.html").write_text(authored_html(s), encoding="utf-8")
    final = kit.cmd_build(
        project,
        project / "payload.resolved.json",
        project / "final.pptx",
        html_dir=hdir,
        engine="html",
        facts_path=facts,
    )
    require(final)
    dest = export_dir or project
    dest.mkdir(parents=True, exist_ok=True)
    summary = {}
    for label, report, work in (
        ("draft", draft, Path(draft["metrics"]["work"]) / "gate"),
        ("final", final, project / "gate_work"),
    ):
        gate = report["gate"]
        metrics = gate["metrics"]
        score = gate["stages"]["visual_diff"]["metrics"]["avg_global_ssim"]
        if metrics["renderer"] != "powerpoint_com" or not metrics["visual_verified"] or score < 0.88:
            raise RuntimeError(f"{label} failed PowerPoint verification")
        summary[label] = dict(
            renderer=metrics["renderer"],
            visual_verified=True,
            avg_global_ssim=score,
            slides=metrics["slides"],
        )
        work = Path(metrics.get("work_dir", work))
        shutil.copy2(work / "rendered" / "rnd_04.png", dest / f"{label}.png")
    (dest / "metrics.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path)
    parser.add_argument("--export-dir", type=Path, help="Optional directory to copy draft.png, final.png and metrics.json")
    parser.add_argument("--by", choices=["waived"], help="Explicit approval for this bundled demo only")
    args = parser.parse_args()
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        parser.error("This desktop PowerPoint demo requires Windows, PowerPoint and pywin32. "
                     "Run 'python -m pip install pywin32' in the current environment.")
    run(args.project or Path(tempfile.mkdtemp(prefix="memoppt_demo_")), args.by, args.export_dir)

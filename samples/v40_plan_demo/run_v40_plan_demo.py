"""Build and verify the bundled fictional planning example with desktop PowerPoint."""
import argparse
import html
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]/"tools"))
import hermes_ppt as kit
import outline_plan as plan


def authored_html(slide):
    esc = html.escape
    lines = []
    for item in slide.get("items", []):
        metric = item.get("metric")
        fact = f'<span data-fact="{esc(metric["fact"])}"></span>' if metric else ""
        text = esc(" ".join(filter(None, [item.get("head"),item.get("body")])))
        lines.append(f'<p>{text}</p>{fact}')
    if not lines:
        lines = [f'<p>{esc(slide.get("subtitle", ""))}</p>']
    content = "".join(lines)
    return f'''<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="ppt-page-id" content="{esc(slide["page_id"])}"><style>
*{{box-sizing:border-box;margin:0}} body{{width:1280px;height:720px;background:white;
color:#143F45;font-family:"Microsoft YaHei",sans-serif}}
header{{padding:48px 72px 24px}} h1{{font-size:44px}} main{{background:#164E52;color:white;margin:12px 48px;
padding:54px 40px;min-height:390px}} p{{font-size:32px;margin-bottom:24px}} main span{{font-size:72px}}
footer{{font-size:18px;margin:24px 72px;color:#375B61}}
</style></head><body data-slide-kind="{esc(slide["intent"])}"><header><h1 data-ppt-role="title">{esc(slide["claim"])}</h1></header>
<main>{content}</main><footer data-ppt-role="footer">运营评审 · {esc(slide.get("part_title","试点推广"))}</footer></body></html>'''


def require(report, status="passed"):
    if report["status"] != status:
        raise RuntimeError(json.dumps(report,ensure_ascii=False,indent=2))


def run(project, by):
    project.mkdir(parents=True,exist_ok=True)
    facts, outline = HERE/"facts.json", HERE/"outline.json"
    require(kit.cmd_prepare(project,"executive_report",facts_path=facts))
    require(plan.run(project,outline,facts))
    draft = kit.cmd_draft(project,project/"payload.json",project/"draft.pptx",facts)
    require(draft,"draft")
    if not by:
        print(f"策划稿已生成，请审阅 {project/'draft.pptx'}")
        return
    require(kit.cmd_approve(project,outline,facts,by))
    require(kit.cmd_resolve(project,project/"payload.json"))
    hdir = project/"html"
    hdir.mkdir(exist_ok=True)
    for i,s in enumerate(plan.read(project/"payload.json")["slides"],1):
        (hdir/f"{i:02}.html").write_text(authored_html(s),encoding="utf-8")
    final = kit.cmd_build(project,project/"payload.resolved.json",project/"final.pptx",html_dir=hdir,engine="html",facts_path=facts)
    require(final)
    summary = {}
    for label,report,work in (("draft",draft,Path(draft["metrics"]["work"])/"gate"),("final",final,project/"gate_work")):
        gate = report["gate"]
        metrics = gate["metrics"]
        score = gate["stages"]["visual_diff"]["metrics"]["avg_global_ssim"]
        if metrics["renderer"] != "powerpoint_com" or not metrics["visual_verified"] or score < .88:
            raise RuntimeError(f"{label} failed PowerPoint verification")
        summary[label] = dict(renderer=metrics["renderer"],visual_verified=True,avg_global_ssim=score,slides=metrics["slides"])
        shutil.copy2(work/"rendered"/"rnd_04.png",project/f"{label}.png")
    (project/"metrics.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project",type=Path)
    parser.add_argument("--by",choices=["waived"],help="Explicit approval for this bundled demo only")
    args = parser.parse_args()
    run(args.project or Path(tempfile.mkdtemp(prefix="memoppt_demo_")),args.by)

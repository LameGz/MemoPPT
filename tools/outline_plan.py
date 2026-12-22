"""Plan validation and deterministic planning artifacts."""
import argparse
import json
import re
import unicodedata
from pathlib import Path
from itertools import combinations, groupby

from _ooxml import make_report, write_json
from _taxonomy import load_taxonomy
from adaptive_render import compute_budget, _normalize_facts_map
import training_plan


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def project_facts(project, facts_path, fallback):
    path = Path(facts_path) if facts_path else Path(project) / "facts.json"
    return _normalize_facts_map(read(path) if facts_path or path.is_file() else fallback)


def required(obj, key):
    value = obj[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing {key}")
    return value


def rows(obj, key, optional=False):
    values = obj.get(key, []) if optional else obj[key]
    if not isinstance(values, list):
        raise ValueError(f"{key} must be an array")
    return values


def budget(value):
    if isinstance(value, str):
        lo, hi = map(int, value.split("-"))
    else:
        lo, hi = value["min"], value["max"]
    if type(lo) != int or type(hi) != int or not 1 <= lo <= hi:
        raise ValueError("invalid page_budget")
    return lo, hi


def normalize_claim(text):
    return "".join(c for c in text if not c.isspace() and not unicodedata.category(c).startswith("P"))


def similarity(a, b):
    def grams(s):
        s = normalize_claim(s).casefold()
        return {s[i:i+2] for i in range(max(1, len(s)-1))}
    x, y = grams(a), grams(b)
    return 2 * len(x & y) / (len(x) + len(y))


def expand(doc):
    required(doc, "governing_thought")
    parts = rows(doc, "parts")
    if not parts:
        raise ValueError("parts empty")
    toc = []
    body = []
    start = 3
    part_ids = set()
    for part in parts:
        pid = required(part, "part_id")
        if pid in part_ids:
            raise ValueError(f"duplicate part_id {pid}")
        part_ids.add(pid)
        title = required(part, "part_title")
        claim = required(part, "part_claim")
        pages = rows(part, "pages")
        if not pages:
            raise ValueError(f"{pid}: no pages")
        toc.append({"head": title, "body": claim, "tag": f"{start}–{start+len(pages)}"})
        if "training" not in doc:
            body.append(dict(page_id=f"section-{pid}", intent="section", claim=claim,
                             subtitle=title, part_id=pid, part_title=title))
        body.extend(dict(page, part_id=pid, part_title=title) for page in pages)
        start += len(pages) + 1
    if "training" in doc:
        return [dict(doc["cover"], intent="cover"), *body, dict(doc["closing"])]
    return [dict(doc["cover"], intent="cover"), dict(page_id="agenda", intent="summary",
            claim="汇报结构与分章结论", items=toc), *body, dict(doc["closing"])]


def inventory(doc):
    return [
        dict(page_id=page["page_id"], part_id=page.get("part_id"), intent=page["intent"],
             claim=page["claim"], supports=page.get("supports", []))
        for page in expand(doc)
    ]


def lint(doc, facts, pages=None, allow_gaps=False, require_training=False):
    problems, warnings = [], []
    used = set()
    gaps = []
    try:
        tax = load_taxonomy()
        if require_training and "training" not in doc:
            raise ValueError("training outline required by prepare --training")
        if doc["genre"] not in tax["genres"]:
            raise ValueError("invalid genre")
        slides = expand(doc)
        lo, hi = budget(pages or doc["page_budget"])
        if not lo <= len(slides) <= hi:
            problems.append(f"page_budget: {len(slides)} outside {lo}-{hi}")
        ids = set()
        for slide in slides:
            pid = required(slide, "page_id")
            if re.search(r'[<>:"/\\|?*\x00-\x1f]', pid) or pid.endswith((" ", ".")):
                raise ValueError(f"page_id cannot be used as a slide filename: {pid}")
            if pid in ids:
                problems.append(f"duplicate page_id {pid}")
            ids.add(pid)
            intent = required(slide, "intent")
            if intent not in tax["intents"]:
                raise ValueError(f"{pid}: invalid intent")
            claim = required(slide, "claim")
            if len(claim) > compute_budget(intent)["budget"]["claim_max_chars"]:
                problems.append(f"{pid}: claim_max_chars")
            if len(claim) < 8 or claim in {"概览", "进展", "市场分析", "总结", "目录", "背景", "概述"}:
                warnings.append(f"{pid}: topic_title_not_claim")
            refs = set(rows(slide, "supports", True))
            sourced = False
            for point in rows(slide, "points", True):
                required(point, "text")
                if "source" in point:
                    required(point, "source")
                    sourced = True
                if "fact" in point and point["fact"] not in refs:
                    problems.append(f"{pid}: point fact outside supports")
            if "media" in slide:
                required(slide["media"], "subject")
            needs = rows(slide, "evidence_gap", True)
            if not all(isinstance(n, str) and n.strip() for n in needs):
                raise ValueError(f"{pid}: invalid evidence_gap")
            gaps.extend(needs)
            if "training" in doc and slide is not slides[0] and intent in ("cover", "section"):
                raise ValueError(f"{pid}: expected a teaching page, not a divider")
            if (pid != "agenda" or "training" in doc) and intent not in {"cover", "section"} and not (refs or sourced or needs):
                problems.append(f"{pid}: unsupported claim")
            if refs - facts.keys():
                problems.append(f"{pid}: unknown facts {sorted(refs-facts.keys())}")
            used.update(refs)
        if "training" in doc:
            training_plan.validate(doc, slides, facts, warnings)
        for a,b in combinations(slides, 2):
            if similarity(a["claim"], b["claim"]) >= .8:
                warnings.append(f"near_duplicate_claims: {a['page_id']} {b['page_id']}")
        for intent, group in groupby(slides, key=lambda s:s["intent"]):
            if len(list(group)) > 2:
                warnings.append(f"intent_streak: {intent}")
        if "training" not in doc and (not 2 <= len(doc["parts"]) <= 5 or any(len(p["pages"]) > 6 for p in doc["parts"])):
            warnings.append("part_size")
        if facts.keys()-used:
            warnings.append(f"unused_facts: {sorted(facts.keys()-used)}")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        problems.append(f"invalid outline: {exc}")
    status = "failed" if problems else "needs_evidence" if gaps and not allow_gaps else "passed"
    return make_report("outline_plan", status, problems=problems, warnings=warnings)


def artifacts(doc):
    slides = expand(doc)
    lines = ["# Storyline", "", "脚本仅检结构，逻辑是否以上统下由人审。", "", doc["governing_thought"]]
    payload = {"genre":doc["genre"], "slides":slides}
    if "training" in doc:
        training_plan.compile_lesson(doc, slides)
        payload["training"] = doc["training"]
        lines = ["# 培训讲师稿", "", "学员　" + doc["training"]["audience"], doc["governing_thought"]]
    queries = []
    for n, s in enumerate(slides, 1):
        if s["intent"] == "section":
            lines.append(f"\n## {s['part_title']} · {s['claim']}")
        refs = s.setdefault("supports", [])
        if "training" in doc:
            lines.extend(["", f"## {n:02}　{s['claim']}", "", s["notes"].replace("\n", "  \n"), ""])
        else:
            lines.append(f"- {s['page_id']} {s['claim']} [{', '.join(refs)}]")
        points = s.get("points", [])
        if points or refs:
            s["items"] = [{"body": p["text"], "metric": {"fact":p["fact"]} if "fact" in p else "",
                           "head":p.get("source","")} for p in points]
            bound = {p.get("fact") for p in points}
            s["items"].extend({"metric":{"fact":ref}} for ref in refs if ref not in bound)
        for need in s.get("evidence_gap", []):
            title = s.get("part_title", "")
            queries.append(dict(page_id=s["page_id"], part_title=title, claim=s["claim"], need=need,
                                search_query=" ".join(filter(None,[title,s["claim"],need]))))
    return "\n".join(lines)+"\n", queries, payload


def run(project, outline, facts=None, pages=None, allow_gaps=False, action="plan"):
    project = Path(project)
    project.mkdir(parents=True, exist_ok=True)
    try:
        doc = read(outline)
    except (ValueError, OSError) as exc:
        return make_report("outline_plan", "failed", problems=[f"invalid outline: {exc}"])
    prepared = read(project/"prepare.json") if (project/"prepare.json").exists() else {}
    fact_map = project_facts(project, facts, prepared.get("facts", {}))
    report = lint(doc, fact_map, pages or prepared.get("outline_rules",{}).get("pages"), allow_gaps,
                  require_training="training_method" in prepared)
    if action == "plan":
        # Re-planning (including unresolved evidence) invalidates earlier approval.
        write_json(project/"plan_pending.json", {"outline_path": str(Path(outline).resolve())})
    if report["status"] == "failed" or action == "lint":
        return report
    story, queries, payload = artifacts(doc)
    report["metrics"].update(slides=len(payload["slides"]), retrieval_queries=len(queries))
    if action in ("plan","storyline"):
        (project/"storyline.md").write_text(story, encoding="utf-8")
        report["metrics"]["storyline"] = str(project/"storyline.md")
        if "training" in doc:
            guide = project / "rehearsal.html"
            guide.write_text(training_plan.rehearsal(payload, fact_map), encoding="utf-8")
            report["metrics"]["rehearsal"] = str(guide)
    if action in ("plan","gaps"):
        report["metrics"]["queries_file"] = str(write_json(project/"retrieval_queries.json", queries))
    if action in ("plan","to-payload") and report["status"] == "passed":
        report["metrics"]["payload"] = str(write_json(project/"payload.json", payload))
    return report


def args_for(parser):
    parser.add_argument("--project", default=".")
    parser.add_argument("--outline", required=True)
    parser.add_argument("--facts")
    parser.add_argument("--pages")
    parser.add_argument("--allow-gaps", action="store_true")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["lint","storyline","gaps","to-payload"])
    args_for(parser)
    report = run(**vars(parser.parse_args()))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit({"passed":0,"needs_evidence":6}.get(report["status"],1))

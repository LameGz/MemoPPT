"""Check approved pages before generating delivery assets."""
import hashlib
import json
from pathlib import Path

from lxml import html
from adaptive_render import compute_budget
from outline_plan import inventory, normalize_claim, read, similarity


def html_page(path):
    dom = html.fromstring(path.read_text(encoding="utf-8"))
    ids = dom.xpath('//meta[@name="ppt-page-id"]/@content')
    titles = dom.xpath('//*[@data-ppt-role="title"]') or dom.xpath('//h1')
    refs = {v.strip() for v in dom.xpath('//*[@data-fact]/@data-fact')}
    for script in dom.xpath('//*[@data-ppt="chart"]//script[@type="application/json"]'):
        try:
            spec = json.loads(script.text or "{}")
        except ValueError:
            continue
        if not isinstance(spec, dict):
            continue
        for series in spec.get("series", []):
            if isinstance(series, dict):
                refs.update(v["fact"] for v in series.get("values", []) if isinstance(v, dict) and "fact" in v)
    return dict(page_id=ids[0] if len(ids)==1 else None,
                claim=titles[0].text_content() if len(titles)==1 else "", supports=refs)


def adaptive_refs(slide):
    """Collect references in render inputs, excluding planning metadata and notes."""
    values = [slide.get(k) for k in ("claim", "subtitle", "verdict_metric")]
    takeaway = slide.get("takeaway")
    values.append(takeaway.get("text") if isinstance(takeaway, dict) else takeaway)
    values.extend((slide.get("highlights") or [])[:3])
    values.extend(a.get("body") for a in (slide.get("agenda") or [])[:3] if isinstance(a, dict))
    for item in slide.get("items") or []:
        if isinstance(item, dict):
            values.extend(item.get(k) for k in ("head", "metric", "body", "delta", "bar_pct"))
            values.extend(item.get("bullets") or [])
    for item in (slide.get("kpi_strip") or [])[:4]:
        values.extend(item.get(k) for k in ("metric", "delta"))
    visual = slide.get("visual") or {}
    for table in (slide.get("lower_table"), visual.get("table") or slide.get("table")):
        for row in (table or {}).get("rows") or []:
            values.extend(row)
    chart = visual.get("chart") or slide.get("chart") or {}
    for series in chart.get("series") or []:
        values.extend(series.get("values") or [])
    return {str(v["fact"]) for v in values if isinstance(v, dict) and "fact" in v}


def ordered_html_files(project, html_dir):
    """Return HTML files in approved plan_lock order when files are named {page_id}.html."""
    src = Path(html_dir)
    if src.is_file():
        return [src]
    files = sorted(src.glob("*.html"))
    lock_path = Path(project) / "plan_lock.json"
    if not files or not lock_path.is_file():
        return files
    try:
        lock = read(lock_path)
        expected_ids = [p["page_id"] for p in lock.get("pages") or []]
        if len(expected_ids) != len(files) or len(set(expected_ids)) != len(expected_ids):
            return files
        by_pid = {}
        for f in files:
            pid = html_page(f).get("page_id")
            if not pid or pid != f.stem or pid in by_pid:
                return files
            by_pid[pid] = f
        if set(by_pid) == set(expected_ids):
            return [by_pid[pid] for pid in expected_ids]
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        return files
    return files


def check(project, payload, html_dir=None, strict=False, outline=None):
    path = Path(project)/"plan_lock.json"
    if (Path(project)/"plan_pending.json").is_file() or (outline and not path.exists()):
        return ["plan_approval_required"], [], []
    if not path.exists():
        return [], [{"code":"no_plan_lock"}], []
    errors, warnings = [], []
    try:
        lock = read(path)
        source = Path(outline or lock["outline_path"])
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != lock["outline_sha256"] or lock.get("invalidated"):
            return ["plan_lock_stale"], [], []
        pages = lock["pages"]
        expected = inventory(json.loads(data))
        if expected != pages:
            return ["plan_lock_stale: page inventory"], [], []
        if html_dir:
            files = ordered_html_files(project, html_dir)
            actual = [html_page(f) for f in files]
        else:
            actual = payload["slides"]
        if [s.get("page_id") for s in actual] != [p["page_id"] for p in pages]:
            errors.append("plan_page_order")
        if html_dir and payload.get("slides") and [s.get("page_id") for s in payload["slides"]] != [p["page_id"] for p in pages]:
            errors.append("plan_payload_page_order")
        for s,p in zip(actual, pages):
            if not html_dir and s.get("intent") != p["intent"]:
                errors.append(f"plan_intent_drift: {p['page_id']}")
            claim = normalize_claim(s.get("claim", "")) if html_dir else s.get("claim", "")
            approved = normalize_claim(p["claim"]) if html_dir else p["claim"]
            if claim != approved and (strict or not html_dir or len(claim)>compute_budget(p["intent"])["budget"]["claim_max_chars"]
                                      or similarity(claim, approved)<.75):
                errors.append(f"plan_claim_drift: {p['page_id']}")
            if not html_dir and s.get("raw_html_file"):
                errors.append(f"plan_unverifiable_html: {p['page_id']}")
            refs = set(p["supports"])
            used = s["supports"] if html_dir else adaptive_refs(s)
            for ref in sorted(refs-used):
                errors.append(f"plan_fact_missing: {p['page_id']} {ref}")
            for ref in sorted(used-refs):
                warnings.append(dict(code="plan_fact_unplanned",page_id=p["page_id"],fact=ref))
        return errors,warnings,pages
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        return [f"plan_lock_stale: {exc}"], [], []

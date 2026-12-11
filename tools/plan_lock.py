"""Check approved pages before generating delivery assets."""
import hashlib
import json
from pathlib import Path

from lxml import html
from adaptive_render import compute_budget
from outline_plan import expand, read, similarity


def html_page(path):
    dom = html.fromstring(path.read_text(encoding="utf-8"))
    ids = dom.xpath('//meta[@name="ppt-page-id"]/@content')
    titles = dom.xpath('//*[@data-ppt-role="title"]') or dom.xpath('//h1')
    refs = set(dom.xpath('//*[@data-fact]/@data-fact'))
    for script in dom.xpath('//script[@type="application/json"]'):
        spec = json.loads(script.text or "{}")
        for series in spec.get("series", []):
            refs.update(v["fact"] for v in series.get("values", []) if isinstance(v, dict) and "fact" in v)
    return dict(page_id=ids[0] if len(ids)==1 else None,
                claim=titles[0].text_content() if len(titles)==1 else "", supports=refs)


def check(project, payload, html_dir=None, strict=False, outline=None):
    path = Path(project)/"plan_lock.json"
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
        expected = [{k:s.get(k, [] if k=="supports" else None) for k in ("page_id","part_id","intent","claim","supports")}
                    for s in expand(json.loads(data))]
        if expected != pages:
            return ["plan_lock_stale: page inventory"], [], []
        actual = [html_page(f) for f in sorted(Path(html_dir).glob("*.html"))] if html_dir else payload["slides"]
        if [s.get("page_id") for s in actual] != [p["page_id"] for p in pages]:
            errors.append("plan_page_order")
        for s,p in zip(actual, pages):
            claim = "".join(s.get("claim","").split())
            approved = "".join(p["claim"].split())
            if claim != approved and (strict or not html_dir or len(claim)>compute_budget(p["intent"])["budget"]["claim_max_chars"]
                                      or similarity(claim, approved)<.75):
                errors.append(f"plan_claim_drift: {p['page_id']}")
            if html_dir:
                refs = set(p["supports"])
                for ref in sorted(refs-s["supports"]):
                    errors.append(f"plan_fact_missing: {p['page_id']} {ref}")
                for ref in sorted(s["supports"]-refs):
                    warnings.append(dict(code="plan_fact_unplanned",page_id=p["page_id"],fact=ref))
        return errors,warnings,pages
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        return [f"plan_lock_stale: {exc}"], [], []

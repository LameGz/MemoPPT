"""A self-contained, offline HTML deliverable for verified fills and compositions."""

from __future__ import annotations

from base64 import b64encode
from hashlib import sha256
import html
from html.parser import HTMLParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml import html as lxml_html
from deck_lint import _extract_fact_numbers, _load_allowed_numbers
from html_fact_inject import inject_html_dir
from _ooxml import write_json
from personal_library import check_fills
from plan_lock import check, ordered_html_files


_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-src 'self' about:; script-src 'unsafe-inline'">
<title>MemoPPT</title><style>
*{box-sizing:border-box}body{margin:0;background:#e9edf0}
main{width:min(100%,1328px);margin:auto;padding:24px;display:grid;gap:24px}
section{position:relative;aspect-ratio:16/9;overflow:hidden;background:white;box-shadow:0 2px 10px #15253718}
iframe{width:1280px;height:720px;transform-origin:top left;border:0}
@media(max-width:720px){main{padding:8px;gap:8px}}
@page{size:1280px 720px;margin:0}
@media print{main{width:1280px;padding:0;display:block}section{break-after:page;box-shadow:none}
section:last-child{break-after:auto}iframe{transform:none!important}}
</style></head><body><main>"""
_END = """</main><script>
const size=new ResizeObserver(entries=>{
  for(const e of entries)e.target.firstElementChild.style.transform='scale('+e.contentRect.width/1280+')';
});
for(const el of document.querySelectorAll('section'))size.observe(el);
</script></body></html>"""


def _assets(payload):
    assets = {}
    for i, slide in enumerate(payload.get("slides", []), 1):
        pid = slide.get("page_id") or f"p{i:02d}"
        media = slide.get("media")
        if not media or not media.get("resolved_path"):
            continue
        if media.get("_resolve_verified") is not True or pid in assets:
            raise ValueError("unverified_preview_image")
        assets[pid] = dict(
            id=media["asset_id"],
            entity_id=media.get("entity_id"),
            path=media["resolved_path"],
            sha256=media["sha256"],
        )
    return assets


def _inline(asset):
    file = Path(asset["path"])
    raw = file.read_bytes()
    if sha256(raw).hexdigest() != asset["sha256"]:
        raise ValueError("preview_image_changed")
    mime = {".jpeg": "jpeg", ".jpg": "jpeg", ".png": "png", ".webp": "webp"}.get(file.suffix.lower())
    if not mime:
        raise ValueError("unsupported_preview_image")
    return dict(id=asset["id"], path=f"data:image/{mime};base64," + b64encode(raw).decode("ascii"))


def _verify_preview_facts(doc: str, out_name: str, fact_lock: dict) -> None:
    allowed, ignore_roles, ignore_years = _load_allowed_numbers(fact_lock)
    by_source = fact_lock.get("numbers_by_source") or {}
    page_allowed = (
        _load_allowed_numbers({"allowed_numbers": by_source[out_name]})[0]
        if out_name in by_source
        else allowed
    )
    dom = lxml_html.fromstring(doc)
    for el in dom.xpath("//body//*"):
        if el.tag in ("style", "script", "noscript"):
            continue
        role = (el.get("data-ppt-role") or "").strip().lower()
        if role in ignore_roles:
            continue
        # Only check direct text of non-exempt nodes (skip descendants of exempt ancestors)
        if any((anc.get("data-ppt-role") or "").strip().lower() in ignore_roles for anc in el.iterancestors()):
            continue
        chunks = [t for t in (el.text, el.tail) if t and t.strip()]
        for chunk in chunks:
            for tok in _extract_fact_numbers(chunk, ignore_years=ignore_years):
                if tok not in page_allowed:
                    raise ValueError(f"ungrounded_preview_number: {out_name} {tok}")


def preview(project, facts, payload_path, output, force=False):
    pdir = Path(project)
    source = pdir / "html"
    target = Path(output) if output else pdir / "preview.html"
    if target.suffix.lower() != ".html" or target.resolve().parent == source.resolve():
        raise ValueError("preview_requires_separate_html_output")
    if target.exists() and not force:
        raise ValueError("preview_exists")
    payload = json.loads(Path(payload_path).read_bytes()) if payload_path else {"slides": []}
    errors, warnings, _ = check(pdir, payload, source)
    if errors:
        raise ValueError(", ".join(errors))
    assets = _assets(payload)
    fills = check_fills(pdir, source, assets, facts)
    if not fills or set(fills) != {p.name for p in source.glob("*.html")}:
        raise ValueError("preview_requires_unchanged_generated_pages")
    embedded = {r["page_id"]: _inline(assets[r["page_id"]]) for r in fills.values() if r["needs_image"]}
    frames, rows = [], []
    ordered = ordered_html_files(pdir, source)
    with TemporaryDirectory(prefix="memoppt-preview-") as folder:
        result = inject_html_dir(source, folder, facts_path=facts, resolved_assets=embedded, ordered_files=ordered)
        if result["status"] != "passed":
            raise ValueError("preview_injection_failed")
        stats = result["metrics"]
        fl_path = stats.get("fact_lock")
        fact_lock = json.loads(Path(fl_path).read_text(encoding="utf-8")) if fl_path and Path(fl_path).is_file() else None
        source_map = stats.get("source_map") or {f.name: f.name for f in ordered}
        for index, (out_name, orig_name) in enumerate(source_map.items(), 1):
            doc = (Path(stats["html_dir"]) / out_name).read_text(encoding="utf8")
            if fact_lock is not None:
                _verify_preview_facts(doc, out_name, fact_lock)
            receipt = fills[orig_name]
            rows.append(
                dict(
                    page_num=index,
                    page_id=receipt["page_id"],
                    template_id=receipt["layout_id"],
                    profile=receipt.get("profile"),
                    lineage="composed" if receipt.get("modules") else "filled",
                    modules=receipt.get("modules", []),
                )
            )
            frames.append(
                f'<section><iframe sandbox title="第 {index} 页" srcdoc="{html.escape(doc, quote=True)}"></iframe></section>'
            )
    data = (_PAGE + "".join(frames) + _END).encode()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb" if force else "xb") as out:
        out.write(data)
    digest = sha256(data).hexdigest()
    prep_meta = {}
    prep_file = pdir / "prepare.json"
    if prep_file.is_file():
        try:
            loaded = json.loads(prep_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prep_meta = loaded
        except Exception:
            prep_meta = {}
    delivery_group_id = str(prep_meta.get("delivery_group_id") or "")
    if not delivery_group_id:
        delivery_group_id = sha256(str(pdir.resolve()).encode("utf-8")).hexdigest()[:16]
    manifest = write_json(
        pdir / "preview_maps" / (digest + ".json"),
        dict(
            output_sha256=digest,
            engine="html-preview",
            genre=payload.get("genre") or prep_meta.get("genre"),
            delivery_group_id=delivery_group_id,
            slides=rows,
        ),
    )
    return dict(
        html=str(target.resolve()),
        sha256=digest,
        slot_map=str(manifest.resolve()),
        slides=len(frames),
        visual_verified=False,
        assets_bound=stats["assets_bound"],
        facts_injected=stats["facts_injected"],
        plan_warnings=warnings,
    )


class _Inspect(HTMLParser):
    def __init__(self, doc):
        super().__init__()
        self.frames, self.names, self.meta = [], [], {}
        self.feed(doc)
        self.close()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "iframe" and "srcdoc" in fields:
            self.frames.append(fields["srcdoc"])
        if tag == "meta":
            self.meta[fields.get("name")] = fields.get("content")
        if fields.get("data-ppt-name"):
            self.names.append(fields["data-ppt-name"])


def accepted_pages(data, rows, active, patterns):
    """Only a separately accepted, unchanged HTML delivery can count. Never run it."""
    from pattern_feedback import verified_parts

    frames = _Inspect(data.decode("utf8")).frames
    if not frames or len(frames) != len(rows):
        raise ValueError("invalid_preview_map")
    outcomes, modules, pages = [], [], set()
    for i, (row, frame) in enumerate(zip(rows, frames), 1):
        doc = _Inspect(frame)
        tid = doc.meta.get("ppt-template-id")
        if (
            not tid
            or row["page_num"] != i
            or tid != row.get("template_id")
            or doc.meta.get("ppt-page-id") != row.get("page_id")
        ):
            raise ValueError("invalid_preview_identity")
        if row.get("lineage") == "composed":
            parts = verified_parts(
                row, dict(page=i, nodes=[dict(name=f"s{i:02d}/" + n) for n in doc.names])
            )
            if not parts:
                raise ValueError("invalid_preview_modules")
            for part in parts:
                pid = part["pattern_id"]
                if pid in patterns and patterns[pid]["kind"] == part["kind"]:
                    pages.add(i)
                    modules.append(
                        dict(
                            page=i,
                            index=part["index"],
                            pattern_id=pid,
                            kind=part["kind"],
                            outcome="adopted",
                            changes=[],
                        )
                    )
        elif row.get("lineage") == "filled" and tid in active:
            outcomes.append((i, "adopted"))
    return outcomes, modules, len(pages)

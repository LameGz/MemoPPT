#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-hallucination fact & verified-asset injector for LLM-authored HTML+SVG slides (v3.6 P2/P3).

Allows the primary LLM HTML+SVG authoring engine to enjoy the exact same
zero-number-hallucination and asset-provenance guarantees as adaptive_render:
  - `<span data-fact="F12"></span>` (or any element with `data-fact="F12"`) is
    populated deterministically from `facts.json` (formatted display+unit, or
    raw value when `data-fact-mode="raw"`, or value+unit split into
    `<span class="num">...</span><span class="unit">...</span>` when
    `data-fact-mode="split"`!).
  - `<script type="application/json">` chart blocks inside `[data-ppt="chart"]`
    resolve `{"fact": "F12"}` into real floats and forbid ungrounded literal
    chart values when `--facts` is active (and safely escape `</script>`).
  - `<img data-asset-slot="p03">` (or `src="{{asset:p03}}"`) binds verified
    snapshot paths from `hermes_ppt resolve` / `selections.json`.
  - Auto-emits `fact_lock.json` whenever `--facts` is supplied so downstream
    `deck_lint.py` catches any stray hand-typed numbers anywhere on the slide.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    write_json,
)

# Match <tag ... data-fact="F12" ...>optional inner text</tag>
_DATA_FACT_TAG_RE = re.compile(
    r'(<(?P<tag>[a-zA-Z0-9_-]+)(?P<attrs>[^>]*\bdata-fact=["\'](?P<fid>[^"\']+)["\'][^>]*)>)(?P<inner>.*?)(</(?P=tag)>)',
    re.DOTALL,
)
_FACT_MODE_RE = re.compile(r'\bdata-fact-mode=["\']([^"\']+)["\']')
_CHART_SCRIPT_RE = re.compile(
    r'(<script\s+type=["\']application/json["\']\s*>)(.*?)(</script>)',
    re.DOTALL | re.IGNORECASE,
)
_IMG_SLOT_RE = re.compile(
    r'<img\b(?P<attrs>[^>]*\bdata-asset-slot=["\'](?P<slot>[^"\']+)["\'][^>]*)/?>',
    re.IGNORECASE,
)


def _normalize_facts(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        if "facts" in raw:
            return _normalize_facts(raw["facts"])
        return dict(raw)
    if isinstance(raw, list):
        return {str(it["id"]): it for it in raw if isinstance(it, dict) and it.get("id")}
    return {}


def _format_fact(fid: str, rec: Any, mode: str, used: set[str]) -> str:
    if isinstance(rec, dict):
        disp_raw = rec.get("display")
        val_raw = rec.get("value")
        unit = str(rec.get("unit") or "")
        val_str = "" if val_raw is None else str(val_raw).strip()
        if val_str != "":
            used.add(val_str)
        if disp_raw is not None and str(disp_raw) != "":
            full_text = str(disp_raw)
        elif val_str != "":
            full_text = f"{val_str}{unit}" if (unit and not val_str.endswith(unit)) else val_str
        else:
            full_text = ""
        if full_text:
            used.add(full_text)
        if mode == "raw":
            return html.escape(val_str, quote=True)
        if mode == "split" and unit and val_str != "":
            return f'<span class="fact-num">{html.escape(val_str, quote=True)}</span><span class="fact-unit">{html.escape(unit, quote=True)}</span>'
        return html.escape(full_text, quote=True)
    txt = "" if rec is None else str(rec)
    if txt:
        used.add(txt)
    return html.escape(txt, quote=True)


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")


def inject_html_dir(
    html_dir: str | Path,
    out_dir: str | Path,
    *,
    facts_path: str | Path | None = None,
    resolved_assets: dict[str, dict[str, str]] | None = None,
    tokens_css_path: str | Path | None = None,
) -> dict[str, Any]:
    src = Path(html_dir)
    if src.is_file():
        files = [src]
        src_root = src.parent
    elif src.is_dir():
        files = sorted(p for p in src.glob("*.html") if p.is_file())
        src_root = src
    else:
        return make_report("html_fact_inject", "error", problems=[f"HTML input not found: {src}"])

    if not files:
        return make_report("html_fact_inject", "failed", problems=[f"no .html files found in {src}"])

    facts: dict[str, Any] = {}
    facts_supplied = False
    if facts_path and Path(facts_path).is_file():
        facts_supplied = True
        facts = _normalize_facts(json.loads(Path(facts_path).read_text(encoding="utf-8")))

    out = Path(out_dir)
    out_html_dir = out / "html"
    out_html_dir.mkdir(parents=True, exist_ok=True)
    # Copy tokens.css alongside output HTMLs if provided so <link rel="stylesheet" href="tokens.css"> resolves cleanly
    if tokens_css_path and Path(tokens_css_path).is_file():
        (out_html_dir / "tokens.css").write_text(Path(tokens_css_path).read_text(encoding="utf-8"), encoding="utf-8")
    elif (src_root / "tokens.css").is_file():
        (out_html_dir / "tokens.css").write_text((src_root / "tokens.css").read_text(encoding="utf-8"), encoding="utf-8")

    errors: list[str] = []
    used_fact_numbers: set[str] = set()
    facts_injected = 0
    charts_resolved = 0
    assets_bound = 0
    resolved_assets = resolved_assets or {}

    for hf in files:
        text = hf.read_text(encoding="utf-8")

        # 1. Inject <tag data-fact="Fxx">...</tag>
        def _repl_fact(m: re.Match[str]) -> str:
            nonlocal facts_injected
            fid = m.group("fid").strip()
            attrs = m.group("attrs")
            if fid not in facts:
                errors.append(f"{hf.name}: unknown data-fact={fid!r}")
                return f"{m.group(1)}[MISSING:{fid}]{m.group(6)}"
            mm = _FACT_MODE_RE.search(attrs)
            mode = mm.group(1).strip().lower() if mm else "display"
            formatted = _format_fact(fid, facts[fid], mode, used_fact_numbers)
            facts_injected += 1
            return f"{m.group(1)}{formatted}{m.group(6)}"

        text = _DATA_FACT_TAG_RE.sub(_repl_fact, text)

        # 2. Resolve {"fact": "Fxx"} inside native chart JSON scripts
        def _repl_chart(m: re.Match[str]) -> str:
            nonlocal charts_resolved
            raw_body = m.group(2).strip()
            try:
                obj = json.loads(raw_body)
            except Exception as exc:
                errors.append(f"{hf.name}: invalid chart JSON script: {exc}")
                return m.group(0)
            if isinstance(obj, dict) and isinstance(obj.get("series"), list):
                for s_idx, ser in enumerate(obj["series"]):
                    if not isinstance(ser, dict) or not isinstance(ser.get("values"), list):
                        continue
                    new_vals: list[Any] = []
                    for v in ser["values"]:
                        if isinstance(v, dict) and "fact" in v:
                            fid = str(v["fact"])
                            if fid not in facts:
                                errors.append(f"{hf.name}: chart series[{s_idx}] unknown fact {fid!r}")
                                continue
                            _format_fact(fid, facts[fid], "display", used_fact_numbers)
                            rec = facts[fid]
                            raw_num = rec.get("value") if isinstance(rec, dict) else rec
                            try:
                                new_vals.append(float(str(raw_num).strip().replace(",", "").rstrip("%％")))
                            except (TypeError, ValueError):
                                errors.append(f"{hf.name}: chart fact {fid!r} has non-numeric value {raw_num!r}")
                        else:
                            if facts_supplied:
                                errors.append(
                                    f"{hf.name}: chart series[{s_idx}] literal value {v!r} forbidden when --facts active; use {{\"fact\": \"Fxx\"}}"
                                )
                            new_vals.append(v)
                    ser["values"] = new_vals
                charts_resolved += 1
            return f"{m.group(1)}{_safe_json_for_script(obj)}{m.group(3)}"

        text = _CHART_SCRIPT_RE.sub(_repl_chart, text)

        # 3. Bind verified asset slots <img data-asset-slot="p03" ...>
        if resolved_assets:
            def _repl_img(m: re.Match[str]) -> str:
                nonlocal assets_bound
                slot = m.group("slot").strip()
                if slot not in resolved_assets:
                    return m.group(0)
                info = resolved_assets[slot]
                attrs = m.group("attrs")
                # Replace or add src (as file:/// URI for cross-platform Playwright/html_to_scene safety) and data-asset-id
                raw_p = str(info["path"])
                src_uri = raw_p if raw_p.startswith(("file://", "data:")) else Path(raw_p).resolve().as_uri()
                src_val = html.escape(src_uri, quote=True)
                aid_val = html.escape(info["id"], quote=True)
                if re.search(r'\bsrc=["\'][^"\']*["\']', attrs):
                    attrs = re.sub(r'\bsrc=["\'][^"\']*["\']', lambda _: f'src="{src_val}"', attrs)
                else:
                    attrs = f'{attrs} src="{src_val}"'
                if re.search(r'\bdata-asset-id=["\'][^"\']*["\']', attrs):
                    attrs = re.sub(r'\bdata-asset-id=["\'][^"\']*["\']', lambda _: f'data-asset-id="{aid_val}"', attrs)
                else:
                    attrs = f'{attrs} data-asset-id="{aid_val}"'
                assets_bound += 1
                return f"<img{attrs} />"

            text = _IMG_SLOT_RE.sub(_repl_img, text)

        (out_html_dir / hf.name).write_text(text, encoding="utf-8")

    # Always emit fact_lock.json when --facts is supplied (never silent bypass!)
    fact_lock_path = out / "fact_lock.json"
    emit_lock = facts_supplied or bool(used_fact_numbers)
    if emit_lock:
        write_json(
            fact_lock_path,
            {
                "allowed_numbers": sorted(used_fact_numbers),
                "ignore_roles": ["footer", "eyebrow", "label"],
                "ignore_years": True,
            },
        )

    status = "passed" if not errors else "failed"
    return make_report(
        "html_fact_inject",
        status,
        problems=errors,
        metrics={
            "slides_processed": len(files),
            "html_dir": str(out_html_dir),
            "facts_injected": facts_injected,
            "charts_resolved": charts_resolved,
            "assets_bound": assets_bound,
            "fact_lock": str(fact_lock_path) if emit_lock else None,
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("html_dir", help="Directory of authored HTML slides")
    ap.add_argument("-o", "--out-dir", required=True, help="Output work dir (writes html/ + fact_lock.json)")
    ap.add_argument("--facts", help="Path to facts.json")
    ap.add_argument("--tokens-css", help="Optional tokens.css to copy alongside injected HTMLs")
    args = ap.parse_args()

    try:
        report = inject_html_dir(args.html_dir, args.out_dir, facts_path=args.facts, tokens_css_path=args.tokens_css)
    except Exception as exc:
        report = make_report("html_fact_inject", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] == "passed":
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()

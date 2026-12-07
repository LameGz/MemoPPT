#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backward-compatible wrapper for v1 `fix_ea_fonts.py` -> v2 `pptx_fonts.py`.

Preserves the v1 CLI (`fix_ea_fonts.py <pptx> --map fonts.json`) while routing
through the hardened v2 implementation (XSD ordering, tables, bare runs, page
bounds validation, safe temp cleanup).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import EXIT_ERROR, EXIT_FAILED, EXIT_PASSED, make_report  # noqa: E402
from pptx_fonts import apply_fonts  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pptx", help="Target .pptx path")
    ap.add_argument("--map", required=True, help="JSON mapping page -> {shape_name|*: font}")
    ap.add_argument("-o", "--output", help="Optional output path (defaults to in-place for v1 compatibility)")
    ap.add_argument("--sync-latin", action="store_true", help="Also set a:latin to match a:ea")
    args = ap.parse_args()

    try:
        mapping = json.loads(Path(args.map).read_text(encoding="utf-8"))
        out = args.output or args.pptx
        report = apply_fonts(args.pptx, out, mapping=mapping, sync_latin=args.sync_latin)
    except Exception as exc:
        report = make_report("fix_ea_fonts", "error", problems=[str(exc)])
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

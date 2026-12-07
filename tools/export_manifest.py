#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tamper-evident export manifest (write / verify).

Records SHA-256 hashes of:
  - HTML slide sources (from scene.json)
  - scene.json and baked background images
  - fonts.json (if used)
  - exported PPTX archive + per-slide dependency-closure visual fingerprints
  - kit version

`verify` fails if ANY source changed without re-exporting OR if the PPTX was
hand-edited outside the pipeline.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    KIT_VERSION,
    make_report,
    ordered_slides,
    slide_fingerprints,
    write_json,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _pptx_state(pptx_path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(pptx_path, "r") as z:
        slides, errs = ordered_slides(z)
        if errs:
            raise ValueError(f"cannot read pptx slides: {errs}")
        fps = slide_fingerprints(z, slides)
    return {
        "sha256": _sha256_file(pptx_path),
        "slides": len(slides),
        "slide_fingerprints": {str(i): fp for i, fp in enumerate(fps, 1)},
    }


def write_manifest(
    manifest_path: str | Path,
    pptx_path: str | Path,
    scene_path: str | Path | None = None,
    html_dir: str | Path | None = None,
    fonts_path: str | Path | None = None,
) -> dict[str, Any]:
    p_pptx = Path(pptx_path)
    if not p_pptx.is_file():
        return make_report("export_manifest", "error", problems=[f"pptx not found: {p_pptx}"])

    manifest: dict[str, Any] = {
        "schema_version": KIT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "pptx_path": str(p_pptx.resolve()),
        "pptx": _pptx_state(p_pptx),
        "sources": {},
        "backgrounds": {},
    }

    if scene_path:
        p_scene = Path(scene_path)
        work_dir = p_scene.parent
        manifest["scene_path"] = str(p_scene.resolve())
        manifest["scene_sha256"] = _sha256_file(p_scene)
        scene = json.loads(p_scene.read_text(encoding="utf-8"))
        for slide in scene.get("slides", []):
            bg_rel = slide.get("background", {}).get("path")
            if bg_rel and (work_dir / bg_rel).is_file():
                manifest["backgrounds"][bg_rel] = _sha256_file(work_dir / bg_rel)
            if html_dir and slide.get("source_html"):
                hp = Path(html_dir) / slide["source_html"]
                if hp.is_file():
                    manifest["sources"][slide["source_html"]] = _sha256_file(hp)
            elif slide.get("source_html") and slide.get("source_sha256"):
                manifest["sources"][slide["source_html"]] = slide["source_sha256"]

    if fonts_path:
        p_fonts = Path(fonts_path)
        manifest["fonts_path"] = str(p_fonts.resolve())
        manifest["fonts_sha256"] = _sha256_file(p_fonts)

    out = write_json(manifest_path, manifest)
    return make_report(
        "export_manifest",
        "passed",
        metrics={
            "action": "write",
            "manifest": str(out),
            "pptx_sha256": manifest["pptx"]["sha256"],
            "slides": manifest["pptx"]["slides"],
        },
    )


def verify_manifest(manifest_path: str | Path, html_dir: str | Path | None = None) -> dict[str, Any]:
    mfile = Path(manifest_path)
    if not mfile.is_file():
        return make_report("export_manifest", "error", problems=[f"manifest not found: {mfile}"])
    manifest = json.loads(mfile.read_text(encoding="utf-8"))
    problems: list[str] = []

    p_pptx = Path(manifest["pptx_path"])
    if not p_pptx.is_file():
        problems.append(f"pptx missing: {p_pptx}")
    else:
        cur = _pptx_state(p_pptx)
        if cur["sha256"] != manifest["pptx"]["sha256"]:
            changed_slides = [
                k for k, v in manifest["pptx"]["slide_fingerprints"].items()
                if cur["slide_fingerprints"].get(k) != v
            ]
            problems.append(
                f"PPTX modified outside pipeline (sha256 mismatch; changed slides: {changed_slides or 'package metadata'})"
            )

    if manifest.get("scene_path"):
        p_scene = Path(manifest["scene_path"])
        if not p_scene.is_file():
            problems.append(f"scene.json missing: {p_scene}")
        elif _sha256_file(p_scene) != manifest.get("scene_sha256"):
            problems.append("scene.json modified after export (stale PPTX; re-export required)")
        work_dir = p_scene.parent
        for bg_rel, expected_sha in manifest.get("backgrounds", {}).items():
            bp = work_dir / bg_rel
            if not bp.is_file() or _sha256_file(bp) != expected_sha:
                problems.append(f"background asset changed or missing: {bg_rel}")

    if html_dir:
        hdir = Path(html_dir)
        for name, expected_sha in manifest.get("sources", {}).items():
            hp = hdir / name
            if not hp.is_file() or _sha256_file(hp) != expected_sha:
                problems.append(f"HTML source changed without re-export: {name}")

    if manifest.get("fonts_path"):
        pf = Path(manifest["fonts_path"])
        if not pf.is_file() or _sha256_file(pf) != manifest.get("fonts_sha256"):
            problems.append(f"fonts.json changed without re-export: {pf}")

    status = "passed" if not problems else "failed"
    return make_report(
        "export_manifest",
        status,
        problems=problems,
        metrics={"action": "verify", "manifest": str(mfile)},
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    w = sub.add_parser("write", help="Write tamper-evident manifest")
    w.add_argument("--manifest", required=True)
    w.add_argument("--pptx", required=True)
    w.add_argument("--scene")
    w.add_argument("--html-dir")
    w.add_argument("--fonts")

    v = sub.add_parser("verify", help="Verify manifest against files on disk")
    v.add_argument("--manifest", required=True)
    v.add_argument("--html-dir")

    args = ap.parse_args()
    try:
        if args.cmd == "write":
            report = write_manifest(args.manifest, args.pptx, args.scene, args.html_dir, args.fonts)
        else:
            report = verify_manifest(args.manifest, args.html_dir)
    except Exception as exc:
        report = make_report("export_manifest", "error", problems=[str(exc)])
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

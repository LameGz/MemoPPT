#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render PPTX slides to PNG for visual verification.

Renderer priority:
  1. Windows PowerPoint COM (`win32com.client.DispatchEx('PowerPoint.Application')`)
     - Only Microsoft PowerPoint provides production verification. WPS may
       register the same ProgID and report the same name, so check the app path.
  2. LibreOffice fallback (`soffice --headless --convert-to pdf` -> PyMuPDF PNG)
     - Smoke test ONLY (`smoke_only: true`); cannot pass the production visual gate.
  3. If neither is available, exits with `status: "skipped"` (exit 0 with
     `--allow-skip`, else exit 1).

Exit codes: 0=passed (or skipped with --allow-skip), 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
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


def _com_renderer(app_path: str) -> str:
    """Classify the actual COM application, not its compatibility name or ProgID."""
    if app_path:
        folder = Path(app_path)
        if (folder / "wpp.exe").is_file():
            return "wps_com"
        if (folder / "POWERPNT.EXE").is_file():
            return "powerpoint_com"
    return "unknown_com"


def _render_via_powerpoint_com(
    pptx_path: Path,
    out_dir: Path,
    width: int = 1920,
    height: int = 1080,
    embed_fonts_out: Path | None = None,
) -> tuple[str, list[str]]:
    """Scope all COM proxies to one process, including their teardown."""
    if sys.platform != "win32":
        raise RuntimeError("PowerPoint COM requires Windows")
    cmd = [sys.executable, str(Path(__file__).resolve()), "--com-worker", str(pptx_path.resolve()),
           "-o", str(out_dir.resolve()), "--width", str(width), "--height", str(height)]
    if embed_fonts_out is not None:
        cmd.extend(["--embed-fonts", str(embed_fonts_out.resolve())])
    result = subprocess.run(cmd, capture_output=True, timeout=300,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(f"COM worker exited {result.returncode}: " +
                           result.stderr.decode(errors="replace")[-500:])
    receipt = json.loads(result.stdout)
    count = receipt["count"]
    paths = [out_dir / f"rnd_{i:02d}.png" for i in range(1, count+1)]
    if not paths or any(not p.is_file() or not p.stat().st_size for p in paths):
        raise RuntimeError("incomplete PowerPoint export")
    return receipt["renderer"], [str(p) for p in paths]


def _export_powerpoint(
    pptx_path: Path,
    out_dir: Path,
    width: int = 1920,
    height: int = 1080,
    embed_fonts_out: Path | None = None,
) -> tuple[str, list[str]]:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    app = None
    pres = None
    renderer = "unknown_com"
    exported: list[str] = []
    try:
        try:
            app = win32com.client.DispatchEx("PowerPoint.Application")
        except pythoncom.com_error as power_error:
            # Some WPS installations leave a stale PowerPoint alias registered. Try the
            # native presentation server only on activation failure, never on file errors.
            try:
                app = win32com.client.DispatchEx("KWPP.Application")
            except pythoncom.com_error:
                raise power_error from None
        renderer = _com_renderer(app.Path)
        # Open read-only without forcing a visible foreground window
        pres = app.Presentations.Open(str(pptx_path.resolve()), True, False, False)
        if embed_fonts_out is not None:
            embed_fonts_out.parent.mkdir(parents=True, exist_ok=True)
            # ppSaveAsOpenXMLPresentation = 24, EmbedTrueTypeFonts = True
            pres.SaveAs(str(embed_fonts_out.resolve()), 24, True)
        for idx in range(1, pres.Slides.Count + 1):
            slide = pres.Slides(idx)
            target = out_dir / f"rnd_{idx:02d}.png"
            slide.Export(str(target.resolve()), "PNG", width, height)
            exported.append(str(target))
    finally:
        # Release slide and presentation proxies before closing the COM apartment.
        # Dangling proxies can trigger RPC_E_DISCONNECTED on repeated exports.
        slide = None
        if pres is not None:
            try:
                pres.Close()
            except Exception:
                pass
            pres = None
        if app is not None:
            try:
                # PowerPoint can share its application with a user's open deck.
                if renderer == "powerpoint_com" and app.Presentations.Count == 0:
                    app.Quit()
            except Exception:
                pass
            app = None
        pythoncom.CoUninitialize()
    return renderer, exported


def _render_via_libreoffice(pptx_path: Path, out_dir: Path, width: int = 1920) -> list[str]:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise FileNotFoundError("soffice/libreoffice not found on PATH")
    from _pdf_compat import fitz

    exported: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ppt_lo_") as tmp:
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            tmp,
            str(pptx_path.resolve()),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            raise RuntimeError(f"soffice failed ({res.returncode}): {res.stderr.strip()}")
        pdf_path = Path(tmp) / (pptx_path.stem + ".pdf")
        if not pdf_path.is_file():
            raise FileNotFoundError(f"soffice did not produce {pdf_path.name}")
        doc = fitz.open(str(pdf_path))
        try:
            for idx, page in enumerate(doc, 1):
                zoom = width / max(1.0, page.rect.width)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                target = out_dir / f"rnd_{idx:02d}.png"
                pix.save(str(target))
                exported.append(str(target))
        finally:
            doc.close()
    return exported


def render_pptx(
    pptx_path: str | Path,
    out_dir: str | Path,
    width: int = 1920,
    height: int = 1080,
    prefer: str = "auto",
    embed_fonts_out: str | Path | None = None,
    allow_skip: bool = False,
) -> dict[str, Any]:
    src = Path(pptx_path)
    dst = Path(out_dir)
    if not src.is_file():
        return make_report("render_pptx", "error", problems=[f"file not found: {src}"])
    dst.mkdir(parents=True, exist_ok=True)

    errors: list[str] = []

    if prefer in ("auto", "com"):
        try:
            renderer, files = _render_via_powerpoint_com(
                src,
                dst,
                width=width,
                height=height,
                embed_fonts_out=Path(embed_fonts_out) if embed_fonts_out else None,
            )
            smoke = renderer != "powerpoint_com"
            return make_report(
                "render_pptx",
                "passed",
                warnings=[{"code": f"{renderer}_smoke_only",
                           "reason": "Microsoft PowerPoint was not verified for this COM export."}] if smoke else [],
                metrics={
                    "renderer": renderer,
                    "smoke_only": smoke,
                    "slides_rendered": len(files),
                    "output_dir": str(dst),
                },
                rendered_files=files,
            )
        except Exception as exc:
            errors.append(f"powerpoint_com unavailable: {exc}")
            if prefer == "com":
                return make_report("render_pptx", "failed", problems=errors)

    if prefer in ("auto", "libreoffice"):
        try:
            files = _render_via_libreoffice(src, dst, width=width)
            return make_report(
                "render_pptx",
                "passed",
                warnings=[{
                    "code": "libreoffice_smoke_only",
                    "reason": "rendered via LibreOffice fallback; smoke test only and cannot pass production visual gate",
                }],
                metrics={
                    "renderer": "libreoffice",
                    "smoke_only": True,
                    "slides_rendered": len(files),
                    "output_dir": str(dst),
                },
                rendered_files=files,
            )
        except Exception as exc:
            errors.append(f"libreoffice unavailable: {exc}")

    if allow_skip:
        return make_report(
            "render_pptx",
            "skipped",
            warnings=[{"code": "no_renderer_available", "details": errors}],
            metrics={"renderer": "none", "smoke_only": True, "slides_rendered": 0},
        )
    return make_report("render_pptx", "failed", problems=errors)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pptx", help="Path to .pptx")
    ap.add_argument("-o", "--out-dir", required=True, help="Output directory for rnd_XX.png")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--prefer", choices=("auto", "com", "libreoffice"), default="auto")
    ap.add_argument("--embed-fonts", help="Optional path to save a copy with embedded TrueType fonts (COM only)")
    ap.add_argument("--allow-skip", action="store_true", help="Exit 0 with status=skipped if no renderer is installed")
    ap.add_argument("--report", help="Optional JSON report path")
    ap.add_argument("--com-worker", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.com_worker:
        renderer, files = _export_powerpoint(Path(args.pptx), Path(args.out_dir), args.width, args.height,
                                             Path(args.embed_fonts) if args.embed_fonts else None)
        print(json.dumps({"renderer": renderer, "count": len(files)}))
        return

    try:
        report = render_pptx(
            args.pptx,
            args.out_dir,
            width=args.width,
            height=args.height,
            prefer=args.prefer,
            embed_fonts_out=args.embed_fonts,
            allow_skip=args.allow_skip,
        )
    except Exception as exc:
        report = make_report("render_pptx", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    if args.report:
        write_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] in ("passed", "skipped"):
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()

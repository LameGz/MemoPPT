#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stdlib-first environment & workspace diagnostics for MemoPPT (`memoppt doctor`).

Runs safely even when third-party dependencies (Pillow, lxml, python-pptx,
Playwright, NumPy) are missing, broken, or shadowed by PYTHONPATH.

Distinguishes clearly between:
  - can_author          (can author/compile HTML slides locally)
  - can_compile_pptx    (can run HTML -> scene -> PPTX pipeline)
  - can_smoke_render    (can render PPTX via PowerPoint COM, WPS COM, or LibreOffice)
  - can_formally_verify (Microsoft PowerPoint COM available for exit-0 verification)

By default, redacts user home prefixes and raw PYTHONPATH values to avoid
leaking local usernames/paths when hosts forward diagnostics. Pass `--verbose`
only when full local paths are needed interactively.

Exit codes: 0=passed (ready to author/compile), 1=failed (missing required deps), 2=error.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SCHEMA = "memoppt.doctor/1"
KIT_VERSION = "5.3.0"

_REQUIRED_MODULES: tuple[tuple[str, str], ...] = (
    ("PIL", "Pillow"),
    ("lxml", "lxml"),
    ("pptx", "python-pptx"),
    ("playwright", "playwright"),
    ("numpy", "numpy"),
)
_OPTIONAL_MODULES: tuple[tuple[str, str], ...] = (
    ("matplotlib", "matplotlib"),
    ("fitz", "PyMuPDF"),
)
_CJK_FONT_HINTS: tuple[str, ...] = (
    "msyh",
    "simhei",
    "simsun",
    "deng",
    "yahei",
    "pingfang",
    "hiragino",
    "notosanscjk",
    "notoserifcjk",
    "sourcehanserif",
    "sourcehansans",
    "wqy",
    "kaiti",
    "fangsong",
)


def _path_under(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def _redact_path(raw: str | Path | None, *, verbose: bool = False) -> str | None:
    if raw is None:
        return None
    p = Path(raw)
    if verbose:
        return str(p)
    try:
        resolved = p.resolve()
    except OSError:
        resolved = p
    for tag, root in (
        ("<python_prefix>", Path(sys.prefix)),
        ("<python_base>", Path(getattr(sys, "base_prefix", sys.prefix))),
        ("<home>", Path.home()),
    ):
        try:
            rel = resolved.relative_to(root.resolve())
            return f"{tag}/{rel.as_posix()}"
        except (OSError, ValueError):
            continue
    return f"<external>/{p.name}"


_QUOTED_ABS_RE = re.compile(
    r"""(['"])((?:[A-Za-z]:[\\/]|/(?:Users|home|opt|var|tmp|private|srv|mnt|root|etc|usr|Library)/)[^'"]+)\1"""
)
_WIN_ABS_RE = re.compile(r"[A-Za-z]:[\\/][^\s'\",;)]+")
_POSIX_ABS_RE = re.compile(
    r"(?<![A-Za-z0-9_])/(?:Users|home|opt|var|tmp|private|srv|mnt|root|etc|usr|Library)/[^\s'\",;)]+"
)


def _redact_text(text: str, *, verbose: bool = False) -> str:
    if verbose or not text:
        return text
    out = text
    for tag, root in (
        ("<python_prefix>", str(Path(sys.prefix).resolve())),
        ("<python_base>", str(Path(getattr(sys, "base_prefix", sys.prefix)).resolve())),
        ("<home>", str(Path.home().resolve())),
    ):
        if root:
            for variant in (root, root.replace("\\", "/")):
                out = re.sub(re.escape(variant), tag, out, flags=re.I if sys.platform == "win32" else 0)
    out = _QUOTED_ABS_RE.sub(lambda m: f"{m.group(1)}<path>/{Path(m.group(2)).name}{m.group(1)}", out)
    out = _WIN_ABS_RE.sub(lambda m: f"<path>/{Path(m.group(0)).name}", out)
    out = _POSIX_ABS_RE.sub(lambda m: f"<path>/{Path(m.group(0)).name}", out)
    return out


def _redact_project_report(report: dict[str, Any], *, verbose: bool = False) -> dict[str, Any]:
    if verbose:
        return report
    out = json.loads(json.dumps(report))
    if isinstance(out.get("project_dir"), str):
        out["project_dir"] = _redact_path(out["project_dir"], verbose=False)
    arts = out.get("artifacts")
    if isinstance(arts, dict):
        redacted_arts: dict[str, Any] = {}
        for k, v in arts.items():
            if isinstance(v, str):
                redacted_arts[k] = _redact_path(v, verbose=False)
            elif isinstance(v, list):
                redacted_arts[k] = [_redact_path(x, verbose=False) if isinstance(x, str) else x for x in v]
            else:
                redacted_arts[k] = v
        out["artifacts"] = redacted_arts
    return out


def _probe_module(mod_name: str, dist_label: str, *, verbose: bool = False) -> dict[str, Any]:
    info: dict[str, Any] = {
        "module": mod_name,
        "package": dist_label,
        "ok": False,
        "version": None,
        "origin": None,
        "shadowed": False,
        "error": None,
    }
    try:
        mod = importlib.import_module(mod_name)
    except Exception as exc:
        info["error"] = _redact_text(f"{type(exc).__name__}: {exc}", verbose=verbose)
        return info

    info["ok"] = True
    info["version"] = getattr(mod, "__version__", None)
    origin = getattr(mod, "__file__", None)
    if origin:
        p_orig = Path(origin)
        prefixes = [Path(p) for p in {sys.prefix, sys.base_prefix} if p]
        if prefixes and not any(_path_under(p_orig, p) for p in prefixes):
            info["shadowed"] = True
        info["origin"] = _redact_path(p_orig, verbose=verbose)
    return info


def _find_cached_chromium() -> str | None:
    roots: list[Path] = []
    env_p = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env_p and env_p != "0":
        roots.append(Path(env_p))
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            roots.append(Path(local_app) / "ms-playwright")
    elif sys.platform == "darwin":
        roots.append(Path.home() / "Library" / "Caches" / "ms-playwright")
    else:
        roots.append(Path.home() / ".cache" / "ms-playwright")

    exe_names = ("chrome.exe", "headless_shell.exe") if sys.platform == "win32" else ("chrome", "headless_shell")
    for root in roots:
        if not root.is_dir():
            continue
        for folder in sorted(root.glob("chromium*"), reverse=True):
            for name in exe_names:
                for hit in folder.rglob(name):
                    if hit.is_file():
                        return str(hit)
    return None


def _probe_chromium(playwright_ok: bool, *, skip_launch: bool = False, verbose: bool = False) -> dict[str, Any]:
    if not playwright_ok:
        return {
            "checked": False,
            "ok": False,
            "executable": None,
            "error": "playwright_not_installed",
        }
    if skip_launch:
        exe = _find_cached_chromium()
        return {
            "checked": True,
            "launch_tested": False,
            "ok": bool(exe),
            "executable": _redact_path(exe, verbose=verbose),
            "error": None if exe else "chromium_executable_missing",
        }

    code = (
        "import json; from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    exe = p.chromium.executable_path\n"
        "    b = p.chromium.launch(headless=True)\n"
        "    ver = b.version\n"
        "    b.close()\n"
        "    print(json.dumps({'ok': True, 'version': ver, 'executable': exe}))\n"
    )
    try:
        kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 25}
        if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        res = subprocess.run([sys.executable, "-c", code], **kwargs)
        if res.returncode == 0 and res.stdout.strip():
            parsed = json.loads(res.stdout.strip().splitlines()[-1])
            return {
                "checked": True,
                "launch_tested": True,
                "ok": bool(parsed.get("ok")),
                "version": parsed.get("version"),
                "executable": _redact_path(parsed.get("executable"), verbose=verbose),
                "error": None,
            }
        err = (res.stderr or res.stdout or f"exit {res.returncode}").strip()[-400:]
        return {
            "checked": True,
            "launch_tested": True,
            "ok": False,
            "executable": None,
            "error": err,
        }
    except Exception as exc:
        return {
            "checked": True,
            "launch_tested": True,
            "ok": False,
            "executable": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _classify_com_exe(server_cmd: str) -> tuple[str, str | None]:
    raw = (server_cmd or "").strip()
    if not raw:
        return "unknown_com", None
    exe_str = raw
    if raw.startswith('"'):
        end = raw.find('"', 1)
        if end > 1:
            exe_str = raw[1:end]
    else:
        lower = raw.lower()
        idx = lower.find(".exe")
        if idx != -1:
            exe_str = raw[: idx + 4]
    exe_path = Path(exe_str)
    name = exe_path.name.lower()
    if name == "powerpnt.exe" or (exe_path.parent / "POWERPNT.EXE").is_file():
        return "powerpoint_com", str(exe_path)
    if name == "wpp.exe" or (exe_path.parent / "wpp.exe").is_file():
        return "wps_com", str(exe_path)
    return "unknown_com", str(exe_path)


def _probe_windows_com_registry(*, verbose: bool = False) -> dict[str, Any]:
    """Read-only Windows Registry lookup for PowerPoint/WPS COM servers (zero popup)."""
    result: dict[str, Any] = {
        "progid_found": None,
        "renderer": None,
        "server_exe": None,
        "exists": False,
    }
    if sys.platform != "win32":
        return result
    try:
        import winreg
    except ImportError:
        return result

    for progid in ("PowerPoint.Application", "KWPP.Application"):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"{progid}\\CLSID") as k:
                clsid, _ = winreg.QueryValueEx(k, "")
        except OSError:
            continue
        for subkey in (f"CLSID\\{clsid}\\LocalServer32", f"WOW6432Node\\CLSID\\{clsid}\\LocalServer32"):
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, subkey) as k2:
                    server, _ = winreg.QueryValueEx(k2, "")
            except OSError:
                continue
            renderer, exe = _classify_com_exe(str(server))
            exists = bool(exe and Path(exe).is_file())
            candidate = {
                "progid_found": progid,
                "renderer": renderer,
                "server_exe": _redact_path(exe, verbose=verbose),
                "exists": exists,
            }
            if renderer == "powerpoint_com" and exists:
                return candidate
            if exists and not result["exists"]:
                result = candidate
                break
            if not result["progid_found"]:
                result = candidate
    return result


def _probe_office(fitz_ok: bool, *, verbose: bool = False) -> dict[str, Any]:
    win32com_info = (
        _probe_module("win32com.client", "pywin32", verbose=verbose)
        if sys.platform == "win32"
        else {"ok": False}
    )
    com_reg = _probe_windows_com_registry(verbose=verbose) if sys.platform == "win32" else {}
    soffice = shutil.which("soffice") or shutil.which("libreoffice")

    formal_renderer: str | None = None
    smoke_renderer: str | None = None
    notes: list[str] = []

    if sys.platform == "win32":
        reg_kind = com_reg.get("renderer")
        reg_exists = bool(com_reg.get("exists"))
        if reg_kind == "powerpoint_com" and reg_exists:
            if win32com_info.get("ok"):
                formal_renderer = "powerpoint_com"
            else:
                notes.append("Microsoft PowerPoint detected in registry, but pywin32 (win32com) is not installed.")
        elif reg_kind == "wps_com" and reg_exists:
            if win32com_info.get("ok"):
                smoke_renderer = "wps_com"
                notes.append("WPS Presentation COM detected; supports smoke visual checks (exit 3), not formal PowerPoint verification (exit 0).")
            else:
                notes.append("WPS Presentation detected in registry, but pywin32 (win32com) is not installed.")

    if soffice:
        if fitz_ok:
            if smoke_renderer is None:
                smoke_renderer = "libreoffice"
            if formal_renderer is None and smoke_renderer == "libreoffice":
                notes.append("LibreOffice + PyMuPDF detected; supports smoke visual checks (exit 3), not formal PowerPoint verification (exit 0).")
        else:
            notes.append("LibreOffice found on PATH, but PyMuPDF (fitz) is missing for PDF-to-PNG rendering.")

    if formal_renderer is None and smoke_renderer is None:
        notes.append("No desktop PPTX renderer available; builds require --allow-render-skip (exit 4 passed_unverified).")

    return {
        "pywin32_ok": bool(win32com_info.get("ok")),
        "com_registry": com_reg if sys.platform == "win32" else None,
        "libreoffice_found": bool(soffice),
        **({"libreoffice_path": soffice} if verbose and soffice else {}),
        "formal_renderer": formal_renderer,
        "smoke_renderer": smoke_renderer,
        "can_formally_verify": formal_renderer == "powerpoint_com",
        "can_smoke_render": formal_renderer == "powerpoint_com" or smoke_renderer is not None,
        "notes": notes,
    }


def _probe_cjk_fonts() -> dict[str, Any]:
    candidates: list[Path] = []
    if sys.platform == "win32":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        candidates.append(Path(windir) / "Fonts")
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            candidates.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")
    elif sys.platform == "darwin":
        candidates.extend([
            Path("/System/Library/Fonts"),
            Path("/Library/Fonts"),
            Path.home() / "Library" / "Fonts",
        ])
    else:
        candidates.extend([
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".local" / "share" / "fonts",
            Path.home() / ".fonts",
        ])

    found: list[str] = []
    seen: set[str] = set()
    for root in candidates:
        if not root.is_dir():
            continue
        try:
            for entry in root.rglob("*"):
                if not entry.is_file():
                    continue
                if entry.suffix.lower() not in (".ttf", ".ttc", ".otf"):
                    continue
                low = entry.stem.lower()
                if any(h in low for h in _CJK_FONT_HINTS):
                    if low not in seen:
                        seen.add(low)
                        found.append(entry.name)
                    if len(found) >= 12:
                        break
        except OSError:
            continue
        if len(found) >= 12:
            break

    return {
        "ok": len(found) > 0,
        "sample_count": len(found),
        "samples": sorted(found)[:8],
    }


def run_doctor(
    *,
    project: str | Path | None = None,
    skip_browser: bool = False,
    verbose: bool = False,
) -> dict[str, Any]:
    """Run stdlib-first environment & optional project readiness diagnostics."""
    py_ver = sys.version_info
    py_ok = (py_ver.major, py_ver.minor) >= (3, 10)
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    pythonpath = os.environ.get("PYTHONPATH")
    pythonhome = os.environ.get("PYTHONHOME")
    pythonpath_entries = [p for p in (pythonpath or "").split(os.pathsep) if p]

    required = {name: _probe_module(name, label, verbose=verbose) for name, label in _REQUIRED_MODULES}
    optional = {name: _probe_module(name, label, verbose=verbose) for name, label in _OPTIONAL_MODULES}
    chromium = _probe_chromium(required["playwright"]["ok"], skip_launch=skip_browser, verbose=verbose)
    office = _probe_office(optional["fitz"]["ok"], verbose=verbose)
    fonts = _probe_cjk_fonts()

    problems: list[str] = []
    warnings: list[dict[str, Any]] = []
    blockers: list[str] = []
    limitations: list[str] = []

    if not py_ok:
        msg = f"Python 3.10+ required; current is {platform.python_version()}"
        problems.append(msg)
        blockers.append("python_version_too_old")

    if pythonpath:
        warn: dict[str, Any] = {
            "code": "pythonpath_set",
            "reason": "PYTHONPATH is set in environment; may shadow venv packages such as Pillow/NumPy.",
            "entry_count": len(pythonpath_entries),
        }
        if verbose:
            warn["value"] = pythonpath
        warnings.append(warn)
    if pythonhome:
        warnings.append({
            "code": "pythonhome_set",
            "reason": "PYTHONHOME is set in environment; may destabilize isolated venv imports.",
        })

    for mod_name, info in required.items():
        if not info["ok"]:
            problems.append(f"required dependency failed to import: {info['package']} ({mod_name}): {info['error']}")
            blockers.append(f"missing_or_broken_{mod_name.lower()}")
        elif info["shadowed"]:
            warnings.append({
                "code": f"shadowed_package_{mod_name.lower()}",
                "reason": f"{mod_name} imported from outside active Python prefix ({info['origin']})",
            })

    for mod_name, info in optional.items():
        if info["ok"] and info["shadowed"]:
            warnings.append({
                "code": f"shadowed_package_{mod_name.lower()}",
                "reason": f"{mod_name} imported from outside active Python prefix ({info['origin']})",
            })

    if required["playwright"]["ok"] and not chromium["ok"]:
        problems.append(f"Playwright Chromium unavailable: {chromium['error']}")
        blockers.append("chromium_unavailable")

    if not fonts["ok"]:
        warnings.append({
            "code": "no_cjk_fonts_detected",
            "reason": "No common CJK fonts detected in standard OS font directories; Chinese text layout may fall back.",
        })

    if not office["can_formally_verify"]:
        if office["can_smoke_render"]:
            limitations.append(
                f"formal_powerpoint_unavailable: only {office['smoke_renderer']} smoke rendering is available (exit 3); formal exit-0 verification requires Microsoft PowerPoint on Windows."
            )
        else:
            limitations.append(
                "no_desktop_renderer_available: builds must use --allow-render-skip (exit 4 passed_unverified)."
            )

    project_report: dict[str, Any] | None = None
    if project is not None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from delivery_state import inspect_project

        project_report = _redact_project_report(inspect_project(project), verbose=verbose)
        for b in project_report.get("blockers", []):
            if b not in blockers:
                blockers.append(b)
        for lim in project_report.get("limitations", []):
            if lim not in limitations:
                limitations.append(lim)

    can_compile = py_ok and all(m["ok"] for m in required.values()) and chromium["ok"]
    can_author = can_compile

    if not can_compile:
        status = "failed"
        next_action = "fix_python_environment"
    elif project_report is not None:
        status = "passed"
        next_action = project_report.get("next_action", "ready")
    else:
        status = "passed"
        next_action = "ready_to_author" if office["can_formally_verify"] else "ready_to_author_draft_only"

    py_meta: dict[str, Any] = {
        "version": platform.python_version(),
        "in_venv": in_venv,
        "platform": sys.platform,
        "pythonpath_set": bool(pythonpath),
        "pythonpath_entry_count": len(pythonpath_entries),
        "executable": _redact_path(sys.executable, verbose=verbose),
    }
    if verbose:
        py_meta["prefix"] = sys.prefix
        py_meta["base_prefix"] = getattr(sys, "base_prefix", sys.prefix)

    return {
        "schema": SCHEMA,
        "tool": "doctor",
        "version": KIT_VERSION,
        "status": status,
        "problems": problems,
        "warnings": warnings,
        "blockers": blockers,
        "limitations": limitations,
        "requires_user": False,
        "next_action": next_action,
        "artifacts": project_report.get("artifacts", {}) if project_report else {},
        "metrics": {
            "can_author": can_author,
            "can_compile_pptx": can_compile,
            "can_smoke_render": office["can_smoke_render"],
            "can_formally_verify": office["can_formally_verify"],
            "formal_renderer": office["formal_renderer"],
            "smoke_renderer": office["smoke_renderer"],
            "python": py_meta,
            "dependencies": {
                "required": required,
                "optional": optional,
            },
            "chromium": chromium,
            "office": office,
            "cjk_fonts": fonts,
            **({"project": project_report} if project_report is not None else {}),
        },
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", help="Optional MemoPPT project directory to inspect delivery readiness")
    ap.add_argument("--skip-browser", action="store_true", help="Check Chromium executable path without launching a browser")
    ap.add_argument("--verbose", action="store_true", help="Include full local paths (disabled by default to avoid username leaks)")
    args = ap.parse_args(argv)
    try:
        report = run_doctor(project=args.project, skip_browser=args.skip_browser, verbose=args.verbose)
    except Exception as exc:
        report = {
            "schema": SCHEMA,
            "tool": "doctor",
            "version": KIT_VERSION,
            "status": "error",
            "problems": [f"{type(exc).__name__}: {exc}"],
            "warnings": [],
            "blockers": ["doctor_runtime_error"],
            "limitations": [],
            "requires_user": False,
            "next_action": "inspect_error",
            "artifacts": {},
            "metrics": {},
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(2)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()

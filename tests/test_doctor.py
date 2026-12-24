#!/usr/bin/env python3
"""Tests for stdlib-first tools/doctor.py."""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import doctor  # noqa: E402


def test_classify_com_exe_distinguishes_powerpoint_wps_and_unknown():
    assert doctor._classify_com_exe(r'"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE" /automation')[0] == "powerpoint_com"
    assert doctor._classify_com_exe(r'"C:\Users\u\AppData\Local\Kingsoft\WPS Office\12.1\office6\wpp.exe" /automation')[0] == "wps_com"
    assert doctor._classify_com_exe(r'C:\Custom\slides.exe')[0] == "unknown_com"


def test_doctor_handles_broken_pil_and_numpy_without_crashing(monkeypatch):
    real_import = importlib.import_module

    def fake_import_pil(name, package=None):
        if name == "PIL":
            raise ImportError("simulated broken Pillow DLL")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import_pil)
    rep = doctor.run_doctor(skip_browser=True)
    assert rep["schema"] == "memoppt.doctor/1"
    assert rep["version"] == "5.3.0"
    assert rep["status"] == "failed"
    assert rep["metrics"]["can_compile_pptx"] is False
    assert "missing_or_broken_pil" in rep["blockers"]
    assert rep["next_action"] == "fix_python_environment"

    def fake_import_numpy(name, package=None):
        if name == "numpy":
            raise ImportError("simulated broken NumPy")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import_numpy)
    rep_np = doctor.run_doctor(skip_browser=True)
    assert rep_np["status"] == "failed"
    assert rep_np["metrics"]["can_compile_pptx"] is False
    assert "missing_or_broken_numpy" in rep_np["blockers"]


def test_doctor_flags_pythonpath_shadowing_and_redacts_by_default(monkeypatch, tmp_path):
    fake_pil = types.ModuleType("PIL")
    fake_pil.__version__ = "10.0.0"
    fake_file = tmp_path / "external_site" / "PIL" / "__init__.py"
    fake_file.parent.mkdir(parents=True)
    fake_file.write_text("", encoding="utf-8")
    fake_pil.__file__ = str(fake_file)

    real_import = importlib.import_module

    def fake_import(name, package=None):
        if name == "PIL":
            return fake_pil
        return real_import(name, package)

    secret_dir = str(tmp_path / "external_site")
    monkeypatch.setenv("PYTHONPATH", secret_dir)
    monkeypatch.setattr(importlib, "import_module", fake_import)

    rep = doctor.run_doctor(project=tmp_path / "secret_proj", skip_browser=True, verbose=False)
    warn_codes = {w["code"] for w in rep["warnings"]}
    assert "pythonpath_set" in warn_codes
    assert "shadowed_package_pil" in warn_codes
    # Default mode must not leak raw PYTHONPATH, project path, or full local home prefix
    raw_json = json.dumps(rep, ensure_ascii=False)
    assert secret_dir not in raw_json
    assert str(Path.home()) not in raw_json
    assert str(tmp_path / "secret_proj") not in raw_json

    rep_v = doctor.run_doctor(project=tmp_path / "secret_proj", skip_browser=True, verbose=True)
    assert any(w.get("value") == secret_dir for w in rep_v["warnings"])

    # Verify _redact_text catches Windows forward-slash, spaces in quoted paths, and /opt/ paths
    msg = (
        "Failed loading 'C:/Users/alice/My Docs/pil.dll' and "
        '"C:\\Program Files\\Vendor\\lib.dll" and /opt/custom/site/numpy.so'
    )
    redacted = doctor._redact_text(msg, verbose=False)
    assert "alice" not in redacted
    assert "Program Files" not in redacted
    assert "/opt/custom" not in redacted
    assert "pil.dll" in redacted and "lib.dll" in redacted and "numpy.so" in redacted


def test_doctor_cli_with_project_reports_unbuilt_state(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    res = subprocess.run(
        [sys.executable, str(TOOLS / "doctor.py"), "--project", str(proj), "--skip-browser"],
        capture_output=True,
        text=True,
        check=False,
    )
    data = json.loads(res.stdout)
    assert data["schema"] == "memoppt.doctor/1"
    assert "project" in data["metrics"]
    assert data["metrics"]["project"]["built"] is False
    assert data["metrics"]["project"]["next_action"] == "build"
    assert "not_built_manifest_missing" in data["blockers"]


def test_agent_harness_doctor_runs_without_importing_hermes_and_capabilities_support_workflows(tmp_path):
    # 1. Verify doctor works via agent_harness even when PIL is broken/shadowed by PYTHONPATH
    poison = tmp_path / "poison_site"
    poison.mkdir()
    (poison / "PIL.py").write_text('raise ImportError("broken shadowed PIL")\n', encoding="utf-8")
    env = dict(**__import__("os").environ)
    env["PYTHONPATH"] = str(poison)
    res = subprocess.run(
        [sys.executable, str(TOOLS / "agent_harness.py"), "doctor", "--skip-browser"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert res.returncode == 1
    data = json.loads(res.stdout)
    assert data["schema"] == "memoppt.doctor/1"
    assert "missing_or_broken_pil" in data["blockers"]
    assert any(w["code"] == "pythonpath_set" for w in data["warnings"])

    # 1b. Verify doctor --help & finalize --help also stay stdlib-only with broken PIL
    help_res = subprocess.run(
        [sys.executable, str(TOOLS / "agent_harness.py"), "doctor", "--help"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert help_res.returncode == 0
    assert "memoppt doctor" in help_res.stdout

    # 2. Verify progressive capabilities --workflow, --action, and invalid --workflow JSON error
    cap_create = subprocess.run(
        [sys.executable, str(TOOLS / "agent_harness.py"), "capabilities", "--workflow", "create"],
        capture_output=True,
        text=True,
        check=True,
    )
    d_create = json.loads(cap_create.stdout)
    assert d_create["version"] == "5.3.0"
    assert d_create["metrics"]["workflow"] == "create"
    assert "build" in d_create["metrics"]["actions"]
    assert "finalize" in d_create["metrics"]["actions"]
    assert "learn-image" not in d_create["metrics"]["actions"]

    cap_one = subprocess.run(
        [sys.executable, str(TOOLS / "agent_harness.py"), "capabilities", "--action", "finalize"],
        capture_output=True,
        text=True,
        check=True,
    )
    d_one = json.loads(cap_one.stdout)
    assert list(d_one["metrics"]["actions"].keys()) == ["finalize"]

    cap_bad = subprocess.run(
        [sys.executable, str(TOOLS / "agent_harness.py"), "capabilities", "--workflow", "bogus"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cap_bad.returncode == 2
    assert not cap_bad.stderr
    assert json.loads(cap_bad.stdout)["problems"] == ["invalid_workflow"]


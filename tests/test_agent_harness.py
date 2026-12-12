"""Two fresh hosts share an opt-in library via ordinary JSON, without a desktop service."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "tools/agent_harness.py"
SCHEMA = "memoppt.agent/1"
SOURCE = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"


def cli(cwd, *argv, request=None, code=0, user=None):
    env = os.environ.copy()
    env.pop("HERMES_HOME", None)
    env.pop("MEMOPPT_HOME", None)
    if user:
        env["MEMOPPT_HOME"] = str(user)
    raw = json.dumps(request, ensure_ascii=False) if isinstance(request, dict) else request
    result = subprocess.run(
        [sys.executable, str(ENTRY), *argv],
        cwd=cwd,
        input=raw,
        env=env,
        capture_output=True,
        encoding="utf8",
        timeout=70,
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    assert result.stdout and not result.stderr, result.stderr
    return json.loads(result.stdout)


def req(action, **kwargs):
    return dict(schema=SCHEMA, action=action, parameters=kwargs)


def test_discovery_and_conventional_help(tmp_path):
    rep = cli(tmp_path, "capabilities")
    assert rep["schema"] == SCHEMA and rep["action"] == "capabilities" and rep["exit_code"] == 0
    actions = rep["metrics"]["actions"]
    assert {
        "learn",
        "inspect",
        "patterns",
        "prepare",
        "fill",
        "compose",
        "preview",
        "resolve",
        "build",
        "feedback",
        "refine",
        "import-patterns",
    } <= actions.keys()
    assert "mark-final" not in actions
    assert "source" in actions["learn"]["required"]
    assert actions["learn"]["properties"]["confirmed"]["type"] == "boolean"
    assert "confirmed" in actions["learn"]["required"]
    assert actions["learn"]["properties"]["confirmed"]["const"] is True
    assert "confirmed" not in actions["refine"]["required"]
    assert actions["refine"]["then"]["required"] == ["sha256"]
    assert actions["learn"]["properties"]["scope"]["enum"] == ["layouts", "modules", "both"]
    assert actions["refine"]["properties"]["module"]["type"] == "integer"
    assert cli(tmp_path, "patterns")["metrics"]["patterns"] == []
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "request_data",
    [
        "{",
        "[]",
        '{"schema":"x","schema":"x"}',
        req("disabled"),
        req("learn", source="--confirmed", confirmed="false"),
        req("feedback", confirmed=1),
        req("patterns", confirmed="yes"),
        req("refine", module=True),
        req("learn", source="abc", pages="1", genre="bp", sha256="a" * 64, scope="archive"),
        req("patterns", foo=True),
        {"schema": "future", "action": "patterns", "parameters": {}},
        req("prepare", project="--confirmed"),
    ],
)
def test_invalid_requests_fail_as_one_report(tmp_path, request_data):
    rep = cli(tmp_path, "invoke", request=request_data, code=2, user=tmp_path / "user")
    assert rep["exit_code"] == 2 and rep["problems"] and rep["schema"] == SCHEMA
    assert not list(tmp_path.iterdir())


def test_process_restart_and_profile_isolation(tmp_path):
    a, b = tmp_path / "甲", tmp_path / "乙"
    request = req("inspect", source=str(SOURCE), pages="2", designs=True)
    inspected = cli(tmp_path, "invoke", "-", request=request, user=a)["metrics"]
    pid = inspected["slides"][0]["designs"][0]["pattern_id"]
    assert not a.exists()
    args = dict(
        source=str(SOURCE),
        pages="2",
        genre="bp",
        sha256=hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        scope="modules",
        patterns=pid,
    )
    denied = cli(tmp_path, "invoke", request=req("learn", **args, confirmed=False), code=2, user=a)
    assert "confirmation" in str(denied["problems"]) and not a.exists()
    message = tmp_path / "确认.json"
    message.write_text(json.dumps(req("learn", **args, confirmed=True)), encoding="utf-8-sig")
    saved = cli(tmp_path, "invoke", str(message), user=a)
    assert saved["metrics"]["modules"]["added"] == 1
    assert not cli(tmp_path, "invoke", request=req("patterns"), user=b)["metrics"]["patterns"]
    assert not b.exists()
    result = cli(tmp_path, "invoke", request=req("patterns"), user=a)
    assert result["metrics"]["patterns"][0]["pattern_id"] == pid
    assert not (a / "library.sqlite").exists()


def test_no_hermes_no_pptx_learn_compose_accept_and_recall(tmp_path):
    profile = tmp_path / "home"

    def run(action, code=0, **kwargs):
        result = cli(tmp_path, "invoke", request=req(action, **kwargs), user=profile, code=code)
        return result["metrics"]

    rule = {
        "schema": "memoppt.patterns/1",
        "patterns": [
            {
                "kind": "comparison",
                "rules": {
                    "count": 2,
                    "gap": 14,
                    "gutter": 36,
                    "heading_pt": 19,
                    "body_pt": 13,
                    "align": "left",
                },
            }
        ],
    }
    pack = tmp_path / "compare.json"
    pack.write_text(json.dumps(rule), encoding="utf8")
    run(
        "import-patterns",
        source=str(pack),
        genre="bp",
        sha256=hashlib.sha256(pack.read_bytes()).hexdigest(),
        confirmed=True,
    )
    project = tmp_path / "example"
    run("prepare", project=str(project), genre="bp")
    bindings = project / "bindings.json"
    bindings.write_text(
        json.dumps(
            dict(
                page_id="p01",
                intent="compare",
                title="Choose a route",
                modules=[
                    dict(
                        kind="comparison",
                        items=[
                            dict(heading="A", body="Secret option one"),
                            dict(heading="B", body="Secret option two"),
                        ],
                    )
                ],
            )
        ),
        encoding="utf8",
    )
    run("compose", project=str(project), bindings=str(bindings))
    report = run("preview", project=str(project))
    args = dict(
        generated=report["html"],
        final=report["html"],
        sha256=report["sha256"],
        slot_map=report["slot_map"],
        confirmed=True,
    )
    run("feedback", **args, code=2)
    assert run("feedback", **args, accepted_as_is=True)["adopted"] == 1
    assert run("feedback", **args, accepted_as_is=True)["duplicates"] == 1
    assert run("patterns")["patterns"][0]["adopted"] == 1
    assert b"Secret option" not in (profile / "layouts.sqlite").read_bytes()
    assert not list(tmp_path.rglob("*.pptx"))
    data = json.loads(Path(report["slot_map"]).read_text(encoding="utf8"))
    data["slides"][0]["template_id"] = "mix_" + "b" * 24
    Path(report["slot_map"]).write_text(json.dumps(data), encoding="utf8")
    run("feedback", **args, accepted_as_is=True, code=2)

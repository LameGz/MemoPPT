"""v5.1 anti-omission: strict per-kind props whitelist, omitted_elements accounting, audit-blueprint CLI."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageDraw
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import block_graph
import image_learn

ENTRY = ROOT / "tools/agent_harness.py"
REAL_BLUEPRINTS = Path(
    r"C:\Users\gongz\.t3\userdata\providers\antigravity\ac0a3dfd6dddb20962cecff6ee5fe65e19d3923be20e52c5ab52ff877f7e4c32"
    r"\antigravity-acp\brain\2ba0dcdc-f922-4a1d-95b7-02e7cac3e177\scratch\v51_pkg_review\MemoPPT_5.1\07_试填输入"
)
STYLE = {"tone": "light", "background": "#FFFFFF", "surface": "#FFFFFF", "primary": "#6425A4",
         "accent": "#007877", "text": "#111111", "muted": "#444444"}


def graph(blocks, **extra):
    return {"schema": block_graph.SCHEMA_V2, "source_content": "excluded", "style": dict(STYLE),
            "blocks": blocks, "relations": [], **extra}


def two(kind, props, **block):
    return graph([
        {"id": "a", "kind": kind, "box": [.05, .05, .40, .40], "props": props, **block},
        {"id": "b", "kind": "text", "box": [.55, .55, .40, .40], "props": {"variant": "prose"}},
    ])


def note_graph(boxes):
    return graph([{"id": f"b{i:02}", "kind": "text", "box": box, "frame": "solid", "props": {"variant": "note"}}
                  for i, box in enumerate(boxes, 1)])


def render(path, bp, extra=()):
    img = Image.new("RGB", (1280, 720), "white")
    draw = ImageDraw.Draw(img)
    for b in bp["blocks"]:
        x, y, w, h = b["box"]
        draw.rectangle((round(x*1280), round(y*720), round((x+w)*1280)-1, round((y+h)*720)-1),
                       fill=bp["style"][b.get("accent_role", "primary")])
    for x, y, w, h in extra:
        draw.rectangle((round(x*1280), round(y*720), round((x+w)*1280)-1, round((y+h)*720)-1), fill="#222222")
    img.save(path)
    return path


# --- Strict props whitelist -------------------------------------------------------------------------

@pytest.mark.parametrize("kind,props", [
    ("chart", {"chart_kind": "column_grouped", "stacked": True}),
    ("chart", {"chart_kind": "line_series", "sparkline": True}),
    ("chart", {"chart_kind": "bar_grouped", "combo": True}),
    ("chart", {"chart_kind": "vbar_trend", "trend_band": 0.5}),
    ("chart", {"chart_kind": "hbar_compare", "breakpoints": [1]}),
    ("text", {"variant": "prose", "unknown_xyz": 1}),
    ("stat", {"count": 3, "made_up_key": True}),
    ("table", {"rows": 3, "cols": 3, "stacked": True}),
    ("flow", {"steps": 3, "sparkline": True}),
    ("group", {"combinator": "grid", "bars": "ratio"}),
])
def test_unsupported_props_rejected(kind, props):
    bad = sorted(set(props) - block_graph.ALLOWED_PROPS_BY_KIND[kind] - block_graph.ALLOWED_PROPS_COMMON)
    with pytest.raises(ValueError, match=rf"unsupported_block_prop: {kind}\.{','.join(bad)}$"):
        block_graph.validate_block_graph(two(kind, props))


def test_strict_props_can_be_disabled_explicitly():
    bp = two("chart", {"chart_kind": "column_grouped", "stacked": True})
    out = block_graph.validate_block_graph(bp, strict_props=False)
    assert out["blocks"][0]["props"]["stacked"] is True
    with pytest.raises(ValueError, match="unsupported_block_prop"):
        block_graph._validate_block(bp["blocks"][0])
    assert block_graph._validate_block(bp["blocks"][0], strict_props=False)["id"] == "a"


def test_every_block_kind_has_a_whitelist():
    assert set(block_graph.ALLOWED_PROPS_BY_KIND) == set(block_graph.BLOCK_KINDS)
    for banned in ("stacked", "combo", "breakpoints", "made_up_key", "trend_band"):
        assert banned not in block_graph.ALLOWED_PROPS_COMMON
        assert all(banned not in keys for keys in block_graph.ALLOWED_PROPS_BY_KIND.values())


@pytest.mark.parametrize("kind,props,frame", [
    ("text", {"variant": "note", "borderless": True, "radius_px": 6}, "elevated"),
    ("text", {"variant": "bullets", "header_above_rule": True, "body_fill": "tint", "icon_kind": "chart"}, "ruled"),
    ("text", {"variant": "bullets", "inline_lead": True, "bullet_style": "inline_lead", "align": "left"}, "none"),
    ("text", {"variant": "title", "subtitle_compact": True, "title_weight": 800, "size": 36,
              "title_color_role": "primary", "subtitle_color_role": "muted"}, "none"),
    ("text", {"variant": "nav_strip", "count": 4, "active_index": 1}, "none"),
    ("text", {"variant": "prose", "compact_frame": True, "min_height_px": 60, "native_frame": True,
              "rule_top": False, "rule_bottom": True, "border_role": "accent", "heading_color_role": "accent"},
     "hairline"),
    ("chart", {"chart_kind": "column_grouped", "chart_style": "consulting", "legend": "bottom",
               "number_format": "0.0", "series_count": 2, "count": 4, "data_labels": True, "data_label_bold": True,
               "data_label_size_pt": 9, "gap_width": 80, "overlap": 0, "gridlines": False, "value_axis": False},
     "none"),
    ("table", {"rows": 4, "cols": 3, "col_ratios": [0.2, 0.4, 0.4]}, "none"),
    ("table", {"rows": 4, "cols": 2, "col_weights": [1, 2]}, "none"),
    ("stat", {"count": 3, "direction": "row", "bars": "ratio", "emphasis_index": 1, "cell_frame": "tint",
              "align": "center"}, "none"),
    ("flow", {"steps": 4, "lanes": 1, "direction": "row", "icons": ["chip", "bolt"], "divider": "line",
              "node": "circle"}, "none"),
    ("media", {"asset_policy": "new_text_free_asset", "pedestal": "orbit", "overlay_tags": 2,
               "overlay_tag_count": 2, "tag_positions": [[0.1, 0.1]]}, "none"),
    ("icon", {"icon_kind": "target", "icon_color_role": "accent", "layout": "inline"}, "none"),
    ("group", {"combinator": "grid", "cols": 2, "count": 4, "divider": "none"}, "hairline"),
    ("free_svg", {"motif": "rings", "viewbox": "0 0 100 100"}, "none"),
])
def test_supported_consulting_props_accepted(kind, props, frame):
    out = block_graph.validate_block_graph(two(kind, props, frame=frame))
    for key, val in props.items():
        assert out["blocks"][0]["props"][key] == val


MIRRORED_REAL_PROPS = graph([
    {"id": "title", "kind": "text", "box": [.04, .03, .92, .10],
     "props": {"variant": "title", "subtitle_compact": True, "title_color_role": "primary"}},
    {"id": "nav", "kind": "text", "box": [.04, .14, .92, .05], "props": {"variant": "nav_strip", "count": 4,
                                                                          "active_index": 0}},
    {"id": "col", "kind": "text", "box": [.04, .21, .28, .40], "frame": "ruled",
     "props": {"variant": "bullets", "header_above_rule": True, "body_fill": "tint", "icon_kind": "chart"}},
    {"id": "kpi", "kind": "stat", "box": [.36, .21, .28, .18], "props": {"align": "center", "count": 3,
                                                                          "direction": "row"}},
    {"id": "trend", "kind": "chart", "box": [.68, .21, .28, .40],
     "props": {"chart_kind": "column_grouped", "chart_style": "consulting", "count": 4, "data_labels": True,
               "gap_width": 60, "gridlines": False, "number_format": "0.0", "series_count": 2,
               "value_axis": False}},
    {"id": "grid", "kind": "table", "box": [.36, .42, .28, .19], "props": {"cols": 3, "rows": 4}},
    {"id": "steps", "kind": "flow", "box": [.04, .66, .92, .28], "props": {"icons": ["chip", "bolt"], "steps": 4}},
])


def test_mirrored_real_benchmark_props_pass_strict():
    out = block_graph.validate_block_graph(MIRRORED_REAL_PROPS, strict_props=True)
    assert len(out["blocks"]) == 7 and "omitted_elements" not in out


REAL_FILES = sorted(REAL_BLUEPRINTS.glob("*/*blueprint.json")) if REAL_BLUEPRINTS.is_dir() else []


@pytest.mark.skipif(not REAL_FILES, reason="real benchmark blueprints not present on this machine")
def test_all_real_benchmark_blueprints_pass_strict_props():
    dirs = {p.parent.name for p in REAL_FILES}
    assert len(dirs) == 8
    for path in REAL_FILES:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        out = block_graph.validate_block_graph(raw, strict_props=True)
        assert out["blocks"], path.parent.name


# --- omitted_elements -----------------------------------------------------------------------------

OMITTED = [
    {"id": "o_spark", "kind": "sparkline", "box": [.70, .80, .20, .10], "parent": "b", "importance": "critical",
     "reason": "unsupported_chart", "status": "omitted"},
    {"id": "o_target", "kind": "target_line", "box": [.05, .30, .40, .02], "importance": "minor",
     "reason": "unsupported_primitive", "status": "approximated"},
    {"id": "o_logo", "kind": "logo", "box": [.90, .01, .08, .05], "importance": "decorative", "reason": "logo",
     "status": "ignored"},
]


def test_omitted_elements_roundtrip_and_defaults():
    bp = two("text", {"variant": "prose"})
    plain = block_graph.validate_block_graph(bp)
    assert "omitted_elements" not in plain
    assert "omitted_elements" not in block_graph.validate_block_graph({**bp, "omitted_elements": []})
    out = block_graph.validate_block_graph({**bp, "omitted_elements": OMITTED})
    assert out["omitted_elements"] == OMITTED
    assert block_graph.validate_block_graph(out) == out
    minimal = block_graph.validate_block_graph(
        {**bp, "omitted_elements": [{"id": "w1", "kind": "watermark", "box": [.4, .4, .2, .1],
                                     "reason": "watermark"}]})
    assert minimal["omitted_elements"] == [{"id": "w1", "kind": "watermark", "box": [.4, .4, .2, .1],
                                            "importance": "minor", "reason": "watermark", "status": "omitted"}]
    for imp in block_graph.OMISSION_IMPORTANCES:
        for reason in block_graph.OMISSION_REASONS:
            for status in block_graph.OMISSION_STATUSES:
                item = {"id": "x", "kind": "k", "box": [.1, .1, .1, .1], "importance": imp, "reason": reason,
                        "status": status}
                assert block_graph.validate_block_graph({**bp, "omitted_elements": [item]})["omitted_elements"]


@pytest.mark.parametrize("patch,code", [
    ({"note": "x"}, "unknown_omitted_field"),
    ({"label": "x"}, "unknown_omitted_field"),
    ({"reason": "lazy"}, "invalid_omitted_reason"),
    ({"reason": None}, "invalid_omitted_reason"),
    ({"status": "dropped"}, "invalid_omitted_status"),
    ({"importance": "huge"}, "invalid_omitted_importance"),
    ({"parent": "ghost"}, "invalid_omitted_parent"),
    ({"id": "bad id"}, "invalid_omitted_id"),
    ({"kind": "has space"}, "invalid_omitted_kind"),
    ({"kind": "a" * 49}, "invalid_omitted_kind"),
    ({"box": [.9, .9, .5, .5]}, "invalid_block_box"),
    ({"text": "Revenue 2024"}, "forbidden_block_graph_key"),
    ({"kind": "https://evil.example"}, "forbidden_block_graph_value"),
    ({"kind": "javascript:alert"}, "forbidden_block_graph_value"),
])
def test_omitted_elements_rejections(patch, code):
    item = {**copy.deepcopy(OMITTED[0]), **patch}
    with pytest.raises(ValueError, match=code):
        block_graph.validate_block_graph({**two("text", {"variant": "prose"}), "omitted_elements": [item]})


def test_omitted_elements_list_level_rejections():
    bp = two("text", {"variant": "prose"})
    with pytest.raises(ValueError, match="duplicate_omitted_id: o_spark"):
        block_graph.validate_block_graph({**bp, "omitted_elements": [OMITTED[0], OMITTED[0]]})
    with pytest.raises(ValueError, match="invalid_omitted_elements"):
        block_graph.validate_block_graph({**bp, "omitted_elements": {"id": "x"}})
    many = [{"id": f"o{i}", "kind": "k", "box": [.1, .1, .1, .1], "reason": "decorative"} for i in range(33)]
    with pytest.raises(ValueError, match="invalid_omitted_elements"):
        block_graph.validate_block_graph({**bp, "omitted_elements": many})
    with pytest.raises(ValueError, match="invalid_omitted_element"):
        block_graph.validate_block_graph({**bp, "omitted_elements": ["sparkline"]})


# --- learn-image completeness vs trial reliability --------------------------------------------------

def test_learning_completeness_fallback_when_audit_unavailable(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "blueprint_audit", None)
    clean = block_graph.validate_block_graph({**two("text", {"variant": "prose"}), "omitted_elements": OMITTED})
    rep = image_learn._learning_completeness(tmp_path / "missing.png", clean)
    assert rep["status"] == "partial_explicit" and rep["audit_error"] == "audit_unavailable"
    assert (rep["omitted_count"], rep["omitted_critical_count"], rep["ignored_count"]) == (2, 1, 1)
    plain = image_learn._learning_completeness(tmp_path / "missing.png",
                                               block_graph.validate_block_graph(two("text", {"variant": "prose"})))
    assert plain["status"] == "unaudited" and plain["omitted_critical_count"] == 0


def test_learn_image_separates_completeness_and_critical_omission_blocks_fidelity(tmp_path):
    bp = note_graph([[.04+.48*i, .03+.24*j, .44, .20] for i in range(2) for j in range(4)])
    bp["blocks"][0]["accent_role"] = "accent"
    spark = [.455, .40, .03, .10]
    bp["omitted_elements"] = [{"id": "o_spark", "kind": "sparkline", "box": spark, "importance": "critical",
                               "reason": "unsupported_chart", "status": "omitted"}]
    path = tmp_path / "bp.json"
    path.write_text(json.dumps(bp), encoding="utf-8")
    source = render(tmp_path / "ref.png", bp, extra=[spark])
    lib = tmp_path / "preview.sqlite"
    preview = image_learn.learn_image_cmd(lib, source, "technical", blueprint_path=path)
    ver = preview["verification"]
    comp, trial = preview["learning_completeness"], preview["trial_reliability"]
    assert comp == ver["learning_completeness"] and trial == ver["trial_reliability"]
    assert comp["status"] == "partial_explicit", comp
    assert comp["omitted_critical_count"] == 1 and comp["omitted_count"] == 1
    assert set(comp) >= {"unaccounted_outer_count", "unaccounted_intra_count", "ignored_count", "finding_detectors"}
    assert set(trial) == {"blueprint_trial_passed", "visual_verified", "transfer_verified", "topology_score"}
    assert trial["blueprint_trial_passed"] is True and ver["blueprint_trial_passed"] is True
    assert ver["reference_fidelity"] is False
    assert preview["status"] == "preview" and preview["requires_confirmation"] and not lib.exists()
    saved = image_learn.learn_image_cmd(lib, source, "technical", blueprint_path=path, scope="archetype",
                                        confirmed=True, sha256_digest=image_learn.learn_image_cmd(
                                            lib, source, "technical", blueprint_path=path,
                                            scope="archetype")["proposal_sha256"])
    assert saved["status"] == "saved" and saved["verification"]["reference_fidelity"] is False
    assert saved["verification"]["learning_completeness"]["status"] == "partial_explicit"


# --- audit-blueprint CLI ---------------------------------------------------------------------------

def cli(cwd, *argv, request=None, code=0):
    env = {k: v for k, v in os.environ.items() if k not in ("HERMES_HOME", "MEMOPPT_HOME")}
    result = subprocess.run([sys.executable, str(ENTRY), *argv], cwd=cwd, input=request, env=env,
                            capture_output=True, encoding="utf8", timeout=120)
    assert result.returncode == code, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def test_audit_blueprint_capabilities_registration(tmp_path):
    spec = cli(tmp_path, "capabilities")["metrics"]["actions"]["audit-blueprint"]
    assert set(spec["required"]) == {"image", "blueprint"}
    assert set(spec["properties"]) == {"image", "blueprint", "overlay_out"}


def test_audit_blueprint_cli_and_invoke(tmp_path):
    bp = note_graph([[.05, .10, .40, .30], [.55, .10, .40, .30]])
    bp["omitted_elements"] = [{"id": "o_logo", "kind": "logo", "box": [.40, .70, .20, .15],
                               "importance": "decorative", "reason": "logo", "status": "ignored"}]
    bp_path = tmp_path / "bp.json"
    bp_path.write_text(json.dumps(bp), encoding="utf-8")
    img = render(tmp_path / "ref.png", bp, extra=[[.45, .74, .10, .08]])
    overlay = tmp_path / "audit.png"
    rep = cli(tmp_path, "audit-blueprint", str(img), "--blueprint", str(bp_path), "--overlay-out", str(overlay))
    assert rep["status"] == "passed"
    metrics = rep["metrics"]
    assert metrics["schema"] == "memoppt.blueprint-audit/1"
    assert len(metrics["source_sha256"]) == 64 and metrics["metrics"]["ignored_count"] == 1
    assert metrics["completeness_status"] in ("complete", "partial_explicit", "needs_review")
    assert overlay.is_file()

    request = json.dumps({"schema": "memoppt.agent/1", "action": "audit-blueprint",
                          "parameters": {"image": str(img), "blueprint": str(bp_path)}})
    inv = cli(tmp_path, "invoke", request=request)
    assert inv["action"] == "audit-blueprint" and inv["exit_code"] == 0
    assert inv["metrics"]["source_sha256"] == metrics["source_sha256"]

    bad = json.loads(bp_path.read_text(encoding="utf-8"))
    bad["blocks"][0]["props"]["stacked"] = True
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps(bad), encoding="utf-8")
    err = cli(tmp_path, "audit-blueprint", str(img), "--blueprint", str(bad_path), code=2)
    assert err["status"] == "error" and "unsupported_block_prop: text.stacked" in err["problems"][0]
    missing = cli(tmp_path, "audit-blueprint", str(img), "--blueprint", str(tmp_path / "nope.json"), code=2)
    assert "blueprint_not_found" in missing["problems"][0]


def test_audit_blueprint_cmd_direct(tmp_path):
    bp = note_graph([[.05, .10, .40, .30], [.55, .10, .40, .30]])
    bp_path = tmp_path / "bp.json"
    bp_path.write_text(json.dumps(bp), encoding="utf-8")
    img = render(tmp_path / "ref.png", bp)
    rep = image_learn.audit_blueprint_cmd(img, bp_path)
    assert rep["schema"] == "memoppt.blueprint-audit/1" and len(rep["source_sha256"]) == 64
    with pytest.raises(ValueError, match="image_not_found"):
        image_learn.audit_blueprint_cmd(tmp_path / "none.png", bp_path)
    v1 = tmp_path / "v1.json"
    v1.write_text(json.dumps({"schema": "memoppt.blueprint/1"}), encoding="utf-8")
    with pytest.raises(ValueError, match="audit_requires_blueprint_v2"):
        image_learn.audit_blueprint_cmd(img, v1)

"""Consent and portability checks at the public CLI boundary."""

import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

ROOT = Path(__file__).resolve().parents[1]

ARCH = ROOT / "samples/v35_showcase/html_primary/html_primary_3slides_b2.pptx"


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def test_inspect_then_select_one_design_from_rejected_page(commands, tmp_path):
    home = tmp_path / "user-a"
    result = commands("inspect", ARCH, "--pages", "2", "--designs")
    assert result["sha256"] == sha(ARCH) and len(result["slides"]) == 1
    designs = result["slides"][0]["designs"]
    assert result["slides"][0]["whole_page"] == {"status": "skipped", "reason": "complex_media"}
    band = next(d for d in designs if d["kind"] == "metrics")
    assert not home.exists()
    args = [
        "learn",
        ARCH,
        "--pages",
        "2",
        "--genre",
        "bp",
        "--scope",
        "modules",
        "--patterns",
        band["pattern_id"],
        "--sha256",
        sha(ARCH),
    ]
    commands(*args, code=2)
    commands(*args, "--confirmed", "--pages", "3", code=2)
    commands(*args, "--confirmed", "--sha256", "0" * 64, code=2)
    assert not home.exists()
    saved = commands(*args, "--confirmed")
    assert saved["added"] == 0 and saved["modules"]["added"] == 1
    assert saved["modules"]["results"][0]["trial_fills"] == 2
    assert commands(*args, "--confirmed")["modules"]["duplicates"] == 1
    (card,) = commands("patterns")["patterns"]
    assert card["pattern_id"] == band["pattern_id"] and card["adopted"] == 0
    assert card["sources"] == [{"page": 2, "sha256": sha(ARCH), "genre": "bp", "origin": "pptx"}]
    assert not (home / "events.jsonl").exists()
    raw = (home / "layouts.sqlite").read_bytes()
    for token in [str(ARCH), "机柜集群实测", "NEBULA", "image3.png", "spec-strip", "ppt/media", "6.4ms"]:
        assert token.encode() not in raw


def test_readonly_inspection_explains_a_raster_only_slide(commands, tmp_path):
    report = commands("inspect", ROOT / "samples/sample_track_a.pptx", "--pages", "1", "--designs")
    slide = report["slides"][0]
    assert slide["whole_page"] == {"status": "skipped", "reason": "no_editable_text"}
    assert slide["designs"] == [] and slide["module_review"] == "no_editable_text"
    assert not (tmp_path / "user-a").exists()


def test_whole_and_local_have_distinct_results(commands, tmp_path):
    learned = commands(
        "learn",
        ARCH,
        "--pages",
        "2",
        "--genre",
        "bp",
        "--sha256",
        sha(ARCH),
        "--scope",
        "both",
        "--confirmed",
    )
    assert learned["skipped"] == 1 and learned["slides"][0]["reason"] == "complex_media"
    assert learned["modules"]["added"] == 2
    project = tmp_path / "work"
    prep = commands("prepare", "--project", project, "--genre", "executive_report", "--mix-genres")
    assert prep["personal_patterns"] == 2
    doc = json.loads((project / "prepare.json").read_text(encoding="utf8"))
    assert not doc["personal_layouts"]
    assert {p["kind"] for p in doc["personal_patterns"]} == {"metrics", "takeaway"}
    key = doc["personal_patterns"][0]["pattern_id"]
    commands("patterns", "--retire", key, code=2)
    assert not commands("patterns", "--retire", key, "--confirmed")["active"]
    assert len(commands("patterns")["patterns"]) == 1
    assert (
        commands(
            "learn",
            ARCH,
            "--pages",
            "2",
            "--genre",
            "bp",
            "--scope",
            "modules",
            "--sha256",
            sha(ARCH),
            "--confirmed",
        )["modules"]["added"]
        == 0
    )
    assert key not in {p["pattern_id"] for p in commands("patterns")["patterns"]}


def test_no_implicit_library_and_portable_definition_round_trip(commands, tmp_path, monkeypatch):
    source = tmp_path / "shared.json"
    source.write_text(
        json.dumps(
            {
                "schema": "memoppt.patterns/1",
                "patterns": [
                    {
                        "kind": "figure",
                        "rules": {
                            "aspect": 1.6,
                            "caption_gap": 10,
                            "credit_gap": 4,
                            "caption_pt": 13,
                            "credit_pt": 10,
                            "align": "left",
                        },
                    }
                ],
            }
        ),
        encoding="utf8",
    )
    args = ["import-patterns", source, "--genre", "technical", "--sha256", sha(source)]
    commands(*args, code=2)
    assert not (tmp_path / "user-a").exists()
    assert commands(*args, "--confirmed")["added"] == 1
    first = commands("patterns")["patterns"][0]
    exported = tmp_path / "portable.json"
    commands("patterns", "--export", exported)
    text = exported.read_text(encoding="utf8")
    assert "sources" not in text and "shared.json" not in text and "workspace" not in text
    assert sha(source) not in text
    monkeypatch.setenv("MEMOPPT_HOME", str(tmp_path / "user-b"))
    assert commands("patterns")["patterns"] == []
    assert not (tmp_path / "user-b").exists()
    imported = commands(
        "import-patterns", exported, "--genre", "bp", "--sha256", sha(exported), "--confirmed"
    )
    assert imported["added"] == 1
    second = commands("patterns")["patterns"][0]
    assert second["pattern_id"] == first["pattern_id"]
    assert second["sources"][0]["origin"] == "definition"
    assert second["sources"][0]["page"] is None
    monkeypatch.delenv("MEMOPPT_HOME")
    assert commands("patterns")["patterns"] == []
    commands(*args, "--confirmed", code=2)


@pytest.mark.parametrize(
    "bad",
    [
        {"caption_gap": -42},
        {"credit_pt": True},
        {"script": "PRIVATE"},
        {"caption_pt": float("nan")},
        {"align": "<html>"},
    ],
)
def test_reject_entire_pack_on_invalid_measurements(commands, tmp_path, bad):
    f = tmp_path / "invalid.json"
    rules = {
        "aspect": 1.6,
        "caption_gap": 10,
        "credit_gap": 4,
        "caption_pt": 13,
        "credit_pt": 10,
        "align": "left",
    }
    f.write_text(
        json.dumps(
            {
                "schema": "memoppt.patterns/1",
                "patterns": [
                    {"kind": "figure", "rules": rules},
                    {"kind": "figure", "rules": {**rules, **bad}},
                ],
            }
        )
    )
    commands("import-patterns", f, "--genre", "bp", "--sha256", sha(f), "--confirmed", code=2)
    assert not (tmp_path / "user-a").exists()


def test_old_profile_is_read_only_until_learning(commands, tmp_path):
    file = tmp_path / "old.sqlite"
    with sqlite3.connect(file) as con:
        con.execute(
            "CREATE TABLE personal_layouts(layout_id TEXT PRIMARY KEY, genre TEXT, intent TEXT, layout TEXT, active INTEGER)"
        )
    before = sha(file)
    assert commands("patterns", "--library", file)["patterns"] == []
    assert sha(file) == before


def test_same_pattern_in_two_accounts_does_not_mix_projects_or_feedback(commands, tmp_path, monkeypatch):
    commands(
        "learn",
        ARCH,
        "--pages",
        "2",
        "--scope",
        "modules",
        "--genre",
        "bp",
        "--sha256",
        sha(ARCH),
        "--confirmed",
    )
    project = tmp_path / "project"
    commands("prepare", "--project", project, "--genre", "bp")
    binding = tmp_path / "section.json"
    binding.write_text(
        json.dumps(
            dict(
                title="Action",
                page_id="p01",
                intent="summary",
                modules=[dict(kind="takeaway", text="Check again.")],
            )
        )
    )
    args = ["compose", "--project", project, "--bindings", binding]
    commands(*args)
    original = commands("preview", "--project", project)
    pack = tmp_path / "patterns.json"
    commands("patterns", "--export", pack)
    monkeypatch.setenv("MEMOPPT_HOME", str(tmp_path / "user-b"))
    commands("import-patterns", pack, "--genre", "bp", "--sha256", sha(pack), "--confirmed")
    assert "profile" in str(commands(*args, "--force-overwrite", code=2))
    result = commands(
        "feedback",
        "--generated",
        original["html"],
        "--final",
        original["html"],
        "--sha256",
        original["sha256"],
        "--slot-map",
        original["slot_map"],
        "--accepted-as-is",
        "--confirmed",
        code=2,
    )
    assert "profile" in str(result)
    assert not any(p["adopted"] for p in commands("patterns")["patterns"])

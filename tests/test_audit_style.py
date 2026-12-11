import json
from pathlib import Path
import sys

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Pt

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"tools"), str(ROOT/"tests")]
from hermes_ppt import cmd_mark_final, cmd_prepare
from library_db import rebuild_from_events
from make_fixtures import make_base_pptx
from style_profile import learn


def test_style_learn_prepare_and_confirmed_update_boundary(tmp_path):
    src = make_base_pptx(tmp_path/"reference.pptx")
    prs = Presentation(src)
    shape = prs.slides[0].shapes[0]
    shape.name = "s01/title-1"
    shape.text_frame.paragraphs[0].runs[0].font.size = Pt(30)
    prs.save(src)
    lib = tmp_path/"lib"
    doc = learn(src, "Quarterly", lib)["profile"]
    assert doc["palette"]["accent"]["value"]
    assert doc["type_scale_px"]["title"]["value"] == 40
    assert doc["type_scale_px"]["kpi"]["value"] is None
    assert doc["type_scale_px"]["title"]["pages"] == [1]
    profile_path = lib/"styles"/(doc["id"]+".json")
    original = profile_path.read_bytes()
    db = lib/"library.sqlite"
    events = lib/"events.jsonl"
    project = tmp_path/"project"
    cmd_prepare(project, "bp", db, style=doc["id"])
    css = (project/"tokens.css").read_text(encoding="utf-8")
    assert "--ppt-fs-title: 40px" in css
    assert "--ppt-accent: " + doc["palette"]["accent"]["value"] in css
    # Derived soft tint must re-blend to the learned accent (never remain default cold blue #DBEAFE)
    if doc["palette"]["accent"]["value"].upper() != "#2563EB":
        assert "--ppt-accent-soft: #DBEAFE" not in css
    run = shape.text_frame.paragraphs[0].runs[0]
    run.font.name = "Courier New"
    run.font.color.rgb = RGBColor(180, 83, 9)
    final = tmp_path/"final.pptx"
    prs.save(final)
    report = cmd_mark_final(src, final, "bp", db, events)
    assert report["proposed_style_updates"]
    assert profile_path.read_bytes() == original
    profile_path.unlink()
    rebuild_from_events(db, events)
    assert json.loads(profile_path.read_text(encoding="utf-8")) == doc

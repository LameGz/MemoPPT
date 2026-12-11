from itertools import combinations
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from template_store import structure_fingerprint, structure_similarity


def test_showcase_structures_distinguish_layouts_and_ignore_copy():
    demo = runpy.run_path(str(ROOT / "samples/v35_showcase/run_v35_html_primary_demo.py"))
    slides = [html for key, html in demo.items() if key.startswith("SLIDE_") and key.endswith("_HTML")]
    assert len(slides) == 3
    for a, b in combinations(map(structure_fingerprint, slides), 2):
        assert structure_similarity(a, b) < 0.5
    original = slides[0]
    updated = original.replace("单季营业收入", "成本").replace("F1", "F99")
    assert updated != original
    assert structure_similarity(structure_fingerprint(original), structure_fingerprint(updated)) >= 0.9

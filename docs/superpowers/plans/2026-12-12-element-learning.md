# MemoPPT element learning implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal** — Learn selected PPTX pages with consent, then reuse their layout with different content in a fresh project.

**Architecture** — Keep the original element inventory in memory unless a project review file is requested. Compile supported shapes into a separate, versioned SQLite layout store. Feed bound HTML back through the existing approval, evidence, quality and export gates.

**Tech stack** — Python, OOXML, SQLite, Playwright and the portable Hermes Skill.

### Task 1 — Inspect the source
- [x] Check object counts, grouped coordinates, inherited styles and text runs in `tests/test_element_inventory.py`. Implement in `tools/element_inventory.py`.
- [x] Exercise captions, units and ambiguous footers in `tests/test_layout_relations.py`. Implement in `tools/layout_relations.py`.
- [x] Verify embedded, wrapped and missing vectors in `tests/test_svg_inventory.py`. Update `tools/svg_inventory.py` and `tools/html_to_scene.py`.

### Task 2 — Learn and reuse
- [x] Test refusal, changed input, page selection, privacy, deduplication and isolation in `tests/test_personal_learning.py`. Add commands in `tools/hermes_ppt.py` and storage in `tools/personal_library.py`.
- [x] Validate two trial fills and slot binding in `tools/template_fill.py`. Build a fresh PPTX and check its contents and recorded origin.
- [x] Compare edited runs in `tools/element_diff.py`. Count feedback only once per delivered page.

### Task 3 — Ship
- [x] Document separate choices for layouts, photos, knowledge and feedback in `SKILL.md` and `docs/element-learning.md`.
- [x] Run `python -m pytest -q`, check a real handoff, run `git diff --check` and verify the published commit.

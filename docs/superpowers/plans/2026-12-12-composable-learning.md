# MemoPPT composable learning implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — Learn a useful part of a complex page, combine it with a different source and track each part after editing.

**Architecture** — Run local analysis on the existing in-memory inventory before the full-page classifier. Store measured role and geometry rules only. Feed parameterized HTML through the original compiler and match the exported names to a delivery manifest.

**Tech stack** — Python 3.10+, SQLite, Playwright, python-pptx and the existing PowerPoint visual gate.

### 1. Recognize independent designs

- [ ] In `tests/test_design_patterns.py`, inspect the public hardware example and assert that the second page yields a three-column indicator band, a smaller unit and a separate conclusion even when full-page admission fails. Include a raster-only counterexample.
- [ ] Run `python -m pytest -q tests/test_design_patterns.py` and verify a missing capability failure.
- [ ] Add `tools/design_patterns.py` with allowlisted pattern definitions. Derive ratios, spacing and alignments from specific nodes and attach reason, requirements and review notes. Do not carry source text into these definitions.
- [ ] Rerun the same command. Confirm the following invariant and commit the extractor with its tests.

```python
assert [p["kind"] for p in patterns].count("metrics") == 1
assert "NEBULA" not in json.dumps(patterns).upper()
```

### 2. Keep a portable library

- [ ] Cover refusal, selected pages, immutable IDs, de-duplication, clean exports, independent profiles and disabled versions in `tests/test_pattern_store.py`. Run `python -m pytest -q tests/test_pattern_store.py` before and after implementation.
- [ ] Extend `tools/personal_library.py` and add `tools/pattern_store.py`. Keep the existing tables, use a separate source index and never reactivate a retired pattern on import. Validate new definitions before simulating short and long role bindings.
- [ ] Test a separate process without HERMES_HOME. Its empty profile must stay empty until consent. Commit the storage changes.

```python
assert not library_path.exists()
assert learned["added"] == 1 and replayed["duplicates"] == 1
```

### 3. Compose and verify

- [ ] In `tests/test_composition.py`, combine a metrics band, image with credit, and a conclusion. Check mixed origins, slot identity, sizing and failure on overflow, mismatched facts or wrong media. Run `python -m pytest -q tests/test_composition.py` for red and green checks.
- [ ] Add `tools/composition.py`, and extend `tools/hermes_ppt.py` and `tools/template_fill.py`. Render using project tokens. Keep bound content under the project. Require a trusted asset handoff. Record only successfully exported module objects.
- [ ] Exercise the existing approval checks. Confirm the page order, fact lock and PowerPoint text coverage. Commit the compiler changes.

```python
assert len({part["pattern_id"] for part in delivered["modules"]}) >= 2
assert delivered["lineage"] == "composed"
```

### 4. Attribute feedback

- [ ] In `tests/test_pattern_feedback.py` modify one caption, one number, and one layout in independent copies of a delivery. Verify no automatic credit for a copied tag or mismatched deck. Run `python -m pytest -q tests/test_pattern_feedback.py` before and after implementation.
- [ ] Add `tools/pattern_feedback.py` using verified slide identity and known output shape names. Extend `tools/layout_feedback.py` to handle mixed deliveries. De-duplicate on delivery, page and module. Keep old versions available.
- [ ] Reopen the library from a fresh project and verify the effect of feedback. Commit the change.

```python
assert replay["recorded"] == 0
assert replay["duplicates"] == feedback["recorded"]
```

### 5. Package and exercise the generic harness

- [ ] Test command discovery, JSON requests, malformed input, boolean consent and independent host calls in `tests/test_agent_harness.py`. Run `python -m pytest -q tests/test_agent_harness.py` for red and green checks.
- [ ] Add `tools/agent_harness.py` and document portable invocation in `SKILL.md` and `docs/portable-learning.md`. Preserve the legacy script and expose the neutral entry point in `pyproject.toml`.
- [ ] Run `python -m pytest -q`, build and exercise a wheel, repeat discovery in isolated host profiles, and check the native deliverable with the installed PowerPoint renderer. Commit only source, fixtures and documentation. Check the resulting Git tree.

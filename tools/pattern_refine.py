"""Preview a measured adjustment, then save a separate immutable version on consent."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from design_patterns import definition
from pattern_render import rendered_sizes, trial
from pattern_store import has_patterns, initialize, put, validated
from template_fill import measurement_page


def _propose(parent, changes):
    rules = parent["rules"].copy()
    targets = {}
    for change in changes:
        field = change["field"]
        target = change["after"]
        if field not in rules or targets.setdefault(field, target) != target:
            raise ValueError("ambiguous_field_changes")
        rules[field] = target
    if not targets:
        raise ValueError("no_reusable_measurements")
    if "unit_pt" in targets:
        # The renderer scales the source unit with the value. Preserve the
        # edited visible size when the original number needed enlarging.
        value_pt = rendered_sizes("metrics", rules)["value_pt"]
        rules["unit_pt"] = targets["unit_pt"] * rules["value_pt"] / value_pt
    elif parent["kind"] == "metrics" and "value_pt" in targets and rules.get("unit_pt"):
        # Preserve the previously rendered unit size when only value_pt changed.
        prev_unit = rendered_sizes("metrics", parent["rules"])["unit_pt"]
        new_value = rendered_sizes("metrics", rules)["value_pt"]
        if prev_unit and new_value:
            rules["unit_pt"] = prev_unit * rules["value_pt"] / new_value
    child = definition(parent["kind"], rules)
    if child["pattern_id"] == parent["pattern_id"]:
        raise ValueError("unchanged_pattern")
    # Avoid silently recording preferences that the renderer would clamp away.
    r = child["rules"]
    rendered = {**r, **rendered_sizes(child["kind"], r)}
    if any(abs(rendered[k] - v) > 0.01 for k, v in targets.items()):
        raise ValueError("adjustment_outside_render_limits")
    return child


def _preview(conn, delivery, page, module):
    if not has_patterns(conn):
        raise ValueError("missing_patterns")
    result = conn.execute(
        """
        SELECT p.spec,o.changes FROM design_outcomes o JOIN design_patterns p ON o.id=p.id
        WHERE p.active=1 AND o.delivery=? AND o.page=? AND o.module=? AND o.outcome='adjusted'""",
        (delivery, page, module),
    ).fetchone()
    if not result:
        raise ValueError("no_adjustment_for_module")
    parent = validated(json.loads(result[0]))
    changes = json.loads(result[1])
    child = _propose(parent, changes)
    genres = [
        g
        for (g,) in conn.execute(
            "SELECT DISTINCT genre FROM design_origins WHERE id=? ORDER BY genre", (parent["pattern_id"],)
        )
    ]
    if not genres:
        raise ValueError("missing_pattern_origin")
    proposal = dict(
        delivery=delivery,
        page=page,
        module=module,
        kind=child["kind"],
        changes=changes,
        parent_id=parent["pattern_id"],
        pattern_id=child["pattern_id"],
        genres=genres,
        rules=child["rules"],
    )
    digest = sha256(json.dumps(proposal, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {**proposal, "proposal_sha256": digest}, child


def commit_derived_pattern(path, child, parent_id, genres, digest, origin="refinement", verify_fn=None):
    """Shared two-pass trial-fill + transactional commit for single-delivery refine & cross-deck insights."""
    if not genres:
        raise ValueError("missing_pattern_origin")
    with measurement_page() as browser:
        trial(child, browser)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if verify_fn is not None:
            verify_fn(conn)
        initialize(conn)
        statuses = [put(conn, child, digest, 0, g, origin) for g in genres]
        if "retired" in statuses:
            raise ValueError("proposed_version_retired")
        conn.execute(
            "INSERT OR IGNORE INTO design_versions VALUES(?,?,?)",
            (child["pattern_id"], parent_id, digest),
        )
    return "added" if "added" in statuses else "duplicate"


def refine(path, delivery, page, module, confirmed=False, digest=None):
    if not path or not path.is_file():
        raise ValueError("missing_pattern_library")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        proposal, child = _preview(conn, delivery, page, module)
    if confirmed is not True:
        return {**proposal, "status": "preview"}
    if digest != proposal["proposal_sha256"]:
        raise ValueError("proposal_confirmation_mismatch")

    def _recheck(conn):
        if _preview(conn, delivery, page, module)[0] != proposal:
            raise ValueError("proposal_changed")

    status = commit_derived_pattern(
        path, child, proposal["parent_id"], proposal["genres"], digest, origin="refinement", verify_fn=_recheck
    )
    return {**proposal, "status": status, "trial_fills": 2}

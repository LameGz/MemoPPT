"""Preview a measured adjustment, then save a separate immutable version on consent."""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from design_patterns import definition
from pattern_render import _metric_dimensions, trial
from pattern_store import has_patterns, initialize, put, validated
from template_fill import measurement_page


def _propose(parent,changes):
    rules=parent["rules"].copy()
    targets={}
    for change in changes:
        field=change["field"]
        target=change["after"]
        if field not in rules or targets.setdefault(field,target)!=target:
            raise ValueError("ambiguous_field_changes")
        rules[field]=target
    if not targets:
        raise ValueError("no_reusable_measurements")
    if "unit_pt" in targets:
        # The renderer scales the source unit with the value. Preserve the
        # edited visible size when the original number needed enlarging.
        value_pt=_metric_dimensions(rules)[0]
        rules["unit_pt"]=targets["unit_pt"]*rules["value_pt"]/value_pt
    child=definition(parent["kind"],rules)
    if child["pattern_id"]==parent["pattern_id"]:
        raise ValueError("unchanged_pattern")
    # Avoid silently recording preferences that the renderer would clamp away.
    r=child["rules"]
    if child["kind"]=="metrics":
        value,unit,label,note,_,_=_metric_dimensions(r)
        rendered=dict(value_pt=value,unit_pt=unit,label_pt=label,note_pt=note)
    else:
        rendered=r.copy()
        if child["kind"]=="figure":
            rendered["caption_pt"]=max(10.5,min(20,r["caption_pt"]))
            rendered["credit_pt"]=max(9,min(rendered["caption_pt"],r["credit_pt"]))
        elif child["kind"]=="takeaway":
            rendered["text_pt"]=max(12,min(23,r["text_pt"]))
        elif child["kind"]=="comparison":
            rendered["heading_pt"]=max(15,min(28,r["heading_pt"]))
            rendered["body_pt"]=max(11,min(20,rendered["heading_pt"]-1,r["body_pt"]))
    if any(abs(rendered[k]-v)>.01 for k,v in targets.items()):
        raise ValueError("adjustment_outside_render_limits")
    return child


def _preview(conn,delivery,page,module):
    if not has_patterns(conn):
        raise ValueError("missing_patterns")
    result=conn.execute("""
        SELECT p.spec,o.changes FROM design_outcomes o JOIN design_patterns p ON o.id=p.id
        WHERE p.active=1 AND o.delivery=? AND o.page=? AND o.module=? AND o.outcome='adjusted'""",
        (delivery,page,module)).fetchone()
    if not result:
        raise ValueError("no_adjustment_for_module")
    parent=validated(json.loads(result[0]))
    changes=json.loads(result[1])
    child=_propose(parent,changes)
    genres=[g for (g,) in conn.execute("SELECT DISTINCT genre FROM design_origins WHERE id=? ORDER BY genre",
                                      (parent["pattern_id"],))]
    if not genres:
        raise ValueError("missing_pattern_origin")
    proposal=dict(delivery=delivery,page=page,module=module,kind=child["kind"],changes=changes,
                  parent_id=parent["pattern_id"],pattern_id=child["pattern_id"],genres=genres,rules=child["rules"])
    digest=sha256(json.dumps(proposal,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {**proposal,"proposal_sha256":digest},child


def refine(path,delivery,page,module,confirmed=False,digest=None):
    if not path or not path.is_file():
        raise ValueError("missing_pattern_library")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as conn:
        proposal,child=_preview(conn,delivery,page,module)
    if confirmed is not True:
        return {**proposal,"status":"preview"}
    if digest!=proposal["proposal_sha256"]:
        raise ValueError("proposal_confirmation_mismatch")
    with measurement_page() as browser:
        trial(child,browser)
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True)) as conn,conn:
        conn.execute("BEGIN IMMEDIATE")
        if _preview(conn,delivery,page,module)[0]!=proposal:
            raise ValueError("proposal_changed")
        initialize(conn)
        statuses=[put(conn,child,digest,0,g,"refinement") for g in proposal["genres"]]
        if "retired" in statuses:
            raise ValueError("proposed_version_retired")
        conn.execute("INSERT OR IGNORE INTO design_versions VALUES(?,?,?)",
                     (child["pattern_id"],proposal["parent_id"],digest))
    return {**proposal,"status":"added" if "added" in statuses else "duplicate","trial_fills":2}

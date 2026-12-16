"""Cross-deck preference aggregator (read-only insights + explicit confirmed apply).

Strict guarantees:
- One independent delivery (delivery_group_id) = at most one vote per rule/field.
- Zero LLM calls; 100% deterministic over structured local ledgers.
- Zero raw source text, slide titles, client names, or file paths in proposals.
- Preview (`analyze`) is strictly read-only and never creates or mutates any DB.
- Applying any proposal requires explicit `confirmed=True` + exact `proposal_sha256`
  match and re-validates evidence inside the transaction.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any

from _taxonomy import normalize_genre
import pattern_refine
import pattern_store

ALLOWED_NUMERIC_FIELDS = frozenset({
    "value_pt", "unit_pt", "label_pt", "note_pt",
    "heading_pt", "body_pt", "caption_pt", "credit_pt",
    "caption_gap", "credit_gap", "text_pt",
})


def _proposal_digest(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k not in ("proposal_id", "proposal_sha256", "status")}
    return sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _cluster_targets(values: list[float], field: str) -> list[list[float]]:
    tol = 2.0 if field.endswith("_gap") else 0.5
    clusters: list[list[float]] = []
    for v in sorted(values):
        if clusters and abs(v - clusters[-1][0]) <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    clusters.sort(key=lambda c: (-len(c), c[0]))
    return clusters


def _modal_value(cluster: list[float]) -> float:
    counts = Counter(round(v, 2) for v in cluster)
    return counts.most_common(1)[0][0]


def _load_delivery_context(conn: sqlite3.Connection) -> dict[str, tuple[str, str | None]]:
    has_ctx = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery_context'").fetchone())
    if not has_ctx:
        return {}
    return {
        row[0]: (row[1], row[2])
        for row in conn.execute("SELECT delivery, delivery_group_id, genre FROM delivery_context WHERE confirmed=1")
    }


def _collect_pattern_insights(
    conn: sqlite3.Connection,
    ctx_map: dict[str, tuple[str, str | None]],
    genre_filter: str | None,
    kind_filter: str | None,
) -> list[dict[str, Any]]:
    if not pattern_store.has_patterns(conn):
        return []
    active_pats: dict[str, dict[str, Any]] = {}
    for key, spec in conn.execute("SELECT id, spec FROM design_patterns WHERE active=1"):
        active_pats[key] = pattern_store.validated(json.loads(spec))

    origins: dict[str, set[str]] = defaultdict(set)
    for key, g in conn.execute("SELECT DISTINCT id, genre FROM design_origins"):
        origins[key].add(g)

    # Map each delivery_group_id + genre + pattern_id to one consolidated delivery vote
    # Pattern-level vote for retirement: per (genre, pattern_id, group_id) -> set of outcomes
    retire_votes: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    # Field-level vote for numeric refinement: per (genre, pattern_id, field, group_id) -> list of (before, after)
    field_votes: dict[tuple[str, str, str], dict[str, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
    # Also track unchanged/adopted deliveries per (genre, pattern_id)
    unchanged_groups: dict[tuple[str, str], set[str]] = defaultdict(set)

    for delivery, _page, _mod, pid, outcome, raw_changes in conn.execute(
        "SELECT delivery, page, module, id, outcome, changes FROM design_outcomes"
    ):
        pat = active_pats.get(pid)
        if not pat:
            continue
        if kind_filter and pat["kind"] != kind_filter:
            continue
        if delivery in ctx_map:
            group_id, d_genre = ctx_map[delivery]
        else:
            group_id = delivery
            orig_genres = origins.get(pid, set())
            d_genre = next(iter(orig_genres)) if len(orig_genres) == 1 else None
        if not d_genre:
            continue
        if genre_filter and d_genre != genre_filter:
            continue

        retire_votes[(d_genre, pid)][group_id].add(outcome)
        if outcome == "adopted":
            unchanged_groups[(d_genre, pid)].add(group_id)
        elif outcome == "adjusted":
            for ch in json.loads(raw_changes or "[]"):
                field = ch.get("field")
                before, after = ch.get("before"), ch.get("after")
                if (
                    field in ALLOWED_NUMERIC_FIELDS
                    and isinstance(before, (int, float))
                    and isinstance(after, (int, float))
                ):
                    field_votes[(d_genre, pid, field)][group_id].append((float(before), float(after)))

    proposals: list[dict[str, Any]] = []

    # 1. Numeric refinement proposals
    for (g, pid, field), by_group in sorted(field_votes.items()):
        pat = active_pats[pid]
        tol = 2.0 if field.endswith("_gap") else 0.5
        clean_targets: list[tuple[str, float, float]] = []
        ambiguous = 0
        for gid, pairs in by_group.items():
            afters = [a for _, a in pairs]
            if max(afters) - min(afters) > tol:
                ambiguous += 1
            else:
                clean_targets.append((gid, pairs[0][0], _modal_value(afters)))

        if not clean_targets:
            continue
        clusters = _cluster_targets([a for _, _, a in clean_targets], field)
        best = clusters[0]
        target_val = _modal_value(best)
        support = len(best)
        # Check opposite-direction or competing clusters
        before_val = _modal_value([b for _, b, _ in clean_targets])
        best_dir = 1 if target_val > before_val else (-1 if target_val < before_val else 0)
        opposition = len(clean_targets) - support
        has_opposite = any(
            (1 if a > b else (-1 if a < b else 0)) == -best_dir
            for _, b, a in clean_targets
            if best_dir != 0
        )
        unchanged = len(unchanged_groups.get((g, pid), set()) - set(by_group))
        indep = len(clean_targets) + ambiguous + unchanged

        # Validate proposed child via pattern_refine._propose
        try:
            child = pattern_refine._propose(pat, [{"field": field, "before": before_val, "after": target_val}])
        except ValueError:
            continue
        # Skip if identical derived pattern is already active
        if child["pattern_id"] in active_pats:
            continue

        ratio = support / max(1, support + opposition + ambiguous)
        if has_opposite or (len(clusters) > 1 and ratio < 0.80):
            status = "conflict"
        elif support >= 3 and ratio >= 0.80:
            status = "requires_confirmation"
        else:
            status = "insufficient_evidence"

        prop = {
            "type": "refine_pattern",
            "scope": {"genre": g, "kind": pat["kind"]},
            "target": {"pattern_id": pid, "field": field},
            "change": {"before": round(before_val, 2), "after": round(target_val, 2)},
            "derived_pattern_id": child["pattern_id"],
            "derived_rules": child["rules"],
            "evidence": {
                "independent_deliveries": indep,
                "support": support,
                "opposition": opposition,
                "unchanged": unchanged,
                "ambiguous": ambiguous,
            },
            "status": status,
            "action": "create_derived_pattern",
        }
        digest = _proposal_digest(prop)
        prop["proposal_sha256"] = digest
        prop["proposal_id"] = "ins_" + digest[:10]
        proposals.append(prop)

    # 2. Pattern retirement proposals (strict: >=5 independent deliveries, >=4 & >=80% replaced)
    for (g, pid), by_group in sorted(retire_votes.items()):
        pat = active_pats[pid]
        indep = len(by_group)
        replaced = sum(1 for outs in by_group.values() if "replaced" in outs and "adopted" not in outs)
        adopted = sum(1 for outs in by_group.values() if "adopted" in outs)
        if replaced < 3:
            continue
        ratio = replaced / max(1, indep)
        if indep >= 5 and replaced >= 4 and ratio >= 0.80 and adopted == 0:
            status = "requires_confirmation"
        elif adopted > 0 and replaced >= 3:
            status = "conflict"
        else:
            status = "insufficient_evidence"
        prop = {
            "type": "retire_pattern",
            "scope": {"genre": g, "kind": pat["kind"]},
            "target": {"pattern_id": pid},
            "evidence": {
                "independent_deliveries": indep,
                "replaced": replaced,
                "adopted": adopted,
                "replace_ratio": round(ratio, 3),
            },
            "status": status,
            "action": "retire_pattern",
        }
        digest = _proposal_digest(prop)
        prop["proposal_sha256"] = digest
        prop["proposal_id"] = "ins_" + digest[:10]
        proposals.append(prop)

    return proposals


def _collect_layout_retirements(
    conn: sqlite3.Connection,
    ctx_map: dict[str, tuple[str, str | None]],
    genre_filter: str | None,
) -> list[dict[str, Any]]:
    has_layouts = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_layouts'").fetchone())
    has_out = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_outcomes'").fetchone())
    if not (has_layouts and has_out):
        return []
    active_layouts = {
        row[0]: (row[1], row[2])
        for row in conn.execute("SELECT layout_id, genre, intent FROM personal_layouts WHERE active=1")
    }
    votes: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for delivery, _page, lid, outcome in conn.execute("SELECT delivery, page, layout_id, outcome FROM personal_outcomes"):
        if lid not in active_layouts:
            continue
        l_genre, _l_intent = active_layouts[lid]
        group_id, d_genre = ctx_map.get(delivery, (delivery, l_genre))
        eff_genre = d_genre or l_genre
        if genre_filter and eff_genre != genre_filter:
            continue
        votes[(eff_genre, lid)][group_id].add(outcome)

    proposals: list[dict[str, Any]] = []
    for (g, lid), by_group in sorted(votes.items()):
        indep = len(by_group)
        replaced = sum(1 for outs in by_group.values() if "replaced" in outs and "adopted" not in outs)
        adopted = sum(1 for outs in by_group.values() if "adopted" in outs)
        if replaced < 3:
            continue
        ratio = replaced / max(1, indep)
        if indep >= 5 and replaced >= 4 and ratio >= 0.80 and adopted == 0:
            status = "requires_confirmation"
        elif adopted > 0 and replaced >= 3:
            status = "conflict"
        else:
            status = "insufficient_evidence"
        prop = {
            "type": "retire_layout",
            "scope": {"genre": g, "intent": active_layouts[lid][1]},
            "target": {"layout_id": lid},
            "evidence": {
                "independent_deliveries": indep,
                "replaced": replaced,
                "adopted": adopted,
                "replace_ratio": round(ratio, 3),
            },
            "status": status,
            "action": "retire_layout",
        }
        digest = _proposal_digest(prop)
        prop["proposal_sha256"] = digest
        prop["proposal_id"] = "ins_" + digest[:10]
        proposals.append(prop)
    return proposals


def _collect_outline_insights(
    archive_db: Path | None,
    genre_filter: str | None,
) -> list[dict[str, Any]]:
    if not archive_db or not archive_db.is_file():
        return []
    with closing(sqlite3.connect(archive_db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='outline_outcomes'").fetchone():
            return []
        rows = conn.execute("SELECT generated, finalized, signals FROM outline_outcomes").fetchall()

    # Aggregate sanitized structural signals: 1 vote per generated deck (delivery_group_id)
    by_key: dict[tuple[str, str, str, str], set[str]] = defaultdict(set)
    genre_decks: dict[str, set[str]] = defaultdict(set)
    for gen_sha, _fin_sha, raw_sig in rows:
        sigs = json.loads(raw_sig or "[]")
        if not isinstance(sigs, list):
            continue
        seen_in_group: set[tuple[str, str, str, str, str]] = set()
        for sig in sigs:
            if not isinstance(sig, dict):
                continue
            g = sig.get("genre")
            kind = sig.get("kind")
            intent = sig.get("intent")
            if not (g and kind in ("slide_moved", "slide_deleted") and intent):
                continue
            if genre_filter and g != genre_filter:
                continue
            gid = str(sig.get("delivery_group_id") or gen_sha)
            genre_decks[g].add(gid)
            direction = str(sig.get("direction") or ("deleted" if kind == "slide_deleted" else ""))
            if not direction:
                continue
            k = (g, kind, intent, direction)
            gk = (gid, *k)
            if gk not in seen_in_group:
                seen_in_group.add(gk)
                by_key[k].add(gid)

    proposals: list[dict[str, Any]] = []
    for (g, kind, intent, direction), decks in sorted(by_key.items()):
        support = len(decks)
        if support < 2:
            continue
        total_g = max(support, len(genre_decks[g]))
        # Check opposite move direction conflict
        opp_dir = "later" if direction == "earlier" else ("earlier" if direction == "later" else None)
        opp_cnt = len(by_key.get((g, kind, intent, opp_dir), set())) if opp_dir else 0
        ratio = support / max(1, support + opp_cnt)
        if opp_cnt > 0 and ratio < 0.80:
            status = "conflict"
        elif support >= 3 and ratio >= 0.80:
            status = "requires_confirmation"
        else:
            status = "insufficient_evidence"

        if kind == "slide_moved":
            dir_zh = "提前" if direction == "earlier" else "延后"
            summary = f"在 {g} 中，{intent} 页连续 {support} 份独立终稿被{dir_zh}，建议在策划阶段按此顺序安排"
        else:
            summary = f"在 {g} 中，{intent} 页连续 {support} 份独立终稿被删除，建议策划阶段先确认保留必要性"

        prop = {
            "type": "outline_ruling",
            "scope": {"genre": g, "page_type": "deck_outline"},
            "target": {"kind": kind, "intent": intent, "direction": direction},
            "rule_summary": summary,
            "evidence": {
                "independent_deliveries": total_g,
                "support": support,
                "opposition": opp_cnt,
            },
            "status": status,
            "action": "record_deck_outline_judgment",
        }
        digest = _proposal_digest(prop)
        prop["proposal_sha256"] = digest
        prop["proposal_id"] = "ins_" + digest[:10]
        proposals.append(prop)
    return proposals


def analyze(
    library: Path | str | None,
    *,
    genre: str | None = None,
    kind: str | None = None,
    archive_db: Path | str | None = None,
) -> dict[str, Any]:
    """Strictly read-only cross-deck insight analysis. Never creates or modifies any DB."""
    g_norm = normalize_genre(genre, strict=True) if (genre or "").strip() else None
    proposals: list[dict[str, Any]] = []
    lib_p = Path(library).resolve() if library else None
    if lib_p and lib_p.is_file():
        with closing(sqlite3.connect(lib_p.as_uri() + "?mode=ro", uri=True)) as conn:
            ctx_map = _load_delivery_context(conn)
            proposals.extend(_collect_pattern_insights(conn, ctx_map, g_norm, kind))
            if not kind:
                proposals.extend(_collect_layout_retirements(conn, ctx_map, g_norm))
    if not kind and archive_db:
        proposals.extend(_collect_outline_insights(Path(archive_db), g_norm))

    return {
        "proposals": proposals,
        "actionable": sum(p["status"] == "requires_confirmation" for p in proposals),
        "conflicts": sum(p["status"] == "conflict" for p in proposals),
        "insufficient": sum(p["status"] == "insufficient_evidence" for p in proposals),
    }


def apply_insight(
    library: Path | str | None,
    proposal_id: str,
    *,
    sha256_digest: str | None = None,
    confirmed: bool = False,
    genre: str | None = None,
    kind: str | None = None,
    archive_db: Path | str | None = None,
    judgments_path: Path | str | None = None,
) -> dict[str, Any]:
    """Explicitly confirm and apply one actionable proposal by ID + proposal_sha256."""
    if confirmed is not True:
        raise ValueError("insight_confirmation_required")
    if not sha256_digest:
        raise ValueError("proposal_sha256_required")
    report = analyze(library, genre=genre, kind=kind, archive_db=archive_db)
    match = next((p for p in report["proposals"] if p["proposal_id"] == proposal_id), None)
    if match is None:
        raise ValueError("unknown_insight_proposal")
    if match["proposal_sha256"] != sha256_digest:
        raise ValueError("proposal_confirmation_mismatch")
    if match["status"] != "requires_confirmation":
        raise ValueError(f"proposal_not_actionable: {match['status']}")

    lib_p = Path(library).resolve() if library else None
    ptype = match["type"]

    if ptype == "refine_pattern":
        if not lib_p or not lib_p.is_file():
            raise ValueError("missing_pattern_library")
        from design_patterns import definition
        child = definition(match["scope"]["kind"], match["derived_rules"])

        g_norm = normalize_genre(genre, strict=True) if (genre or "").strip() else None

        def _recheck(conn):
            fresh = _collect_pattern_insights(conn, _load_delivery_context(conn), g_norm, kind)
            same = next((p for p in fresh if p["proposal_id"] == proposal_id), None)
            if not same or same["proposal_sha256"] != sha256_digest or same["status"] != "requires_confirmation":
                raise ValueError("proposal_changed")

        st = pattern_refine.commit_derived_pattern(
            lib_p,
            child,
            match["target"]["pattern_id"],
            [match["scope"]["genre"]],
            sha256_digest,
            origin="insight",
            verify_fn=_recheck,
        )
        return {**match, "status": "applied", "result": st, "trial_fills": 2}

    if ptype == "retire_pattern":
        if not lib_p or not lib_p.is_file():
            raise ValueError("missing_pattern_library")
        res = pattern_store.catalog(lib_p, retire=match["target"]["pattern_id"], confirmed=True)
        return {**match, "status": "applied", "result": res}

    if ptype == "retire_layout":
        if not lib_p or not lib_p.is_file():
            raise ValueError("missing_layout_library")
        import personal_library
        res = personal_library.layout_info(lib_p, match["target"]["layout_id"], retire=True, confirmed=True)
        return {**match, "status": "applied", "result": res}

    if ptype == "outline_ruling":
        if not judgments_path:
            raise ValueError("judgments_path_required_for_outline_ruling")
        from judgment_store import record_judgment
        rec = record_judgment(
            judgments_path,
            match["scope"]["genre"],
            "deck_outline",
            match["rule_summary"],
            applies_when=match["target"],
            source_ref={"proposal_id": proposal_id, "proposal_sha256": sha256_digest, "evidence": match["evidence"]},
        )
        if rec["status"] != "passed":
            raise ValueError("; ".join(rec.get("problems") or ["record_judgment_failed"]))
        return {**match, "status": "applied", "result": rec["metrics"]}

    raise ValueError("unsupported_proposal_type")


def analyze_edit_events(events, *, scope_id="global", source="external", revision="r1"):
    """Reduce event envelopes or flattened rows without reading a local store."""
    from statistics import median
    from edit_events import token
    from prefs_contract import clamp_value, validate_prefs

    votes = defaultdict(lambda: defaultdict(set))
    for batch in ([events] if isinstance(events, dict) else events):
        if batch.get("scope_id", scope_id) != scope_id:
            continue
        for row in batch.get("events", [batch]):
            group = batch.get("delivery_group_id") or row.get("delivery_group_id")
            grade = row.get("confidence")
            if not group or row.get("is_repair") or grade not in ("A", "B"):
                continue
            if row.get("scope_id", scope_id) != scope_id:
                continue
            signal = row.get("signal")
            if signal in ("adopted", "adjusted", "slide_deleted", "replaced"):
                kind, target, effect = "archetype", row.get("archetype_id"), "demote"
                value = {"adopted": -1, "adjusted": 0}.get(signal, 1)
            elif signal in ("text_shortened", "font_shift"):
                kind, target = "role", row.get("role")
                effect = "font_shift" if signal == "font_shift" else "max_chars"
                value = row.get("after", row.get("after_val"))
                if effect == "font_shift":
                    value -= row.get("before", row.get("before_val"))
            elif signal in ("media_enlarged", "table_enlarged", "block_deleted"):
                kind, target = "block_kind", row.get("block_kind")
                effect = "avoid_block" if signal == "block_deleted" else "min_area"
                value = 1 if effect == "avoid_block" else row.get("after", row.get("after_val"))
            else:
                continue
            if target:
                key = kind, token(target), effect, ""
                votes[key][group].add((grade, value))

    rules = []
    for (kind, target, effect, genre), grouped in sorted(votes.items()):
        values = []
        for evidence in grouped.values():
            if len(grouped) == 1 and all(g == "B" for g, _ in evidence):
                continue
            observations = {v for _, v in evidence}
            # A contradictory adoption takes precedence within a delivery.
            values.append(min(observations) if effect == "demote" and -1 in observations
                          else median(observations))
        if not values:
            continue
        if effect in ("font_shift", "demote"):
            direction = -1 if effect == "font_shift" and median(values) < 0 else 1
            supporting = [v for v in values if direction*v > 0]
            contra = sum(direction*v < 0 for v in values)
        else:
            supporting, contra = values, 0
        support = len(supporting)
        if not support:
            continue
        status = "active" if support >= 3 and support >= .8*len(values) and not contra else "hint"
        value = median(supporting)
        if effect == "demote":
            value = min(.25, .05 * support)
            if len(values) >= 5 and support >= 4 and not contra:
                status, effect, value = "banned", "ban", 1
        identity = "|".join((scope_id, genre, kind, target, effect))
        rules.append(dict(rule_id="rule_" + sha256(identity.encode()).hexdigest()[:12],
                          scope=scope_id, genre=genre, target_kind=kind, target=target,
                          effect=effect, value=clamp_value(effect, value),
                          support=support, contra=contra, status=status))
    rules.sort(key=lambda rule: rule["rule_id"])
    canonical = json.dumps(rules, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    result = dict(schema="memoppt.prefs/1", source=source, scope_id=scope_id,
                  revision=revision, proposal_sha256=sha256(canonical.encode()).hexdigest(), rules=rules)
    validate_prefs(result)
    return result

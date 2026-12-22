"""Isolated personal storage for image-learned styles and layout archetypes (v4.4).

Strict guarantees:
- Stored in dedicated SQLite tables (`image_styles`, `image_archetypes`,
  `image_verifications`, `image_outcomes`) completely isolated from OOXML-measured
  `personal_layouts` and `design_patterns`.
- NEVER stores reference image bytes, source paths, OCR text, or original slide text.
- Preserves explicit `origin` (`image_pixel_measured` / `image_host_inferred`) and
  `geometry_basis` (`pixel_measured` / `host_estimated`) permanently — never promotes
  image-inferred blueprints to OOXML-measured status.
- Read paths open SQLite read-only (`?mode=ro`) and never create missing DB files.
"""
from __future__ import annotations

from contextlib import closing, nullcontext
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from _taxonomy import normalize_genre
import block_graph
import prefs_contract


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def initialize(con: sqlite3.Connection) -> None:
    for sql in (
        """CREATE TABLE IF NOT EXISTS image_styles (
           style_id TEXT PRIMARY KEY,
           genre TEXT NOT NULL,
           origin TEXT NOT NULL,
           geometry_basis TEXT NOT NULL,
           tone TEXT NOT NULL,
           palette_json TEXT NOT NULL,
           source_digest TEXT NOT NULL,
           active INTEGER NOT NULL DEFAULT 1,
           created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS image_archetypes (
           archetype_id TEXT PRIMARY KEY,
           genre TEXT NOT NULL,
           archetype TEXT NOT NULL,
           origin TEXT NOT NULL,
           geometry_basis TEXT NOT NULL,
           spec_json TEXT NOT NULL,
           verification_json TEXT NOT NULL,
           source_digest TEXT NOT NULL,
           compiler_version TEXT NOT NULL,
           active INTEGER NOT NULL DEFAULT 1,
           created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS image_verifications (
           verification_id TEXT PRIMARY KEY,
           archetype_id TEXT NOT NULL,
           blueprint_sha256 TEXT NOT NULL,
           source_digest TEXT NOT NULL,
           reference_fidelity INTEGER NOT NULL,
           transfer_verified INTEGER NOT NULL,
           visual_verified INTEGER NOT NULL,
           details_json TEXT NOT NULL,
           created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""",
        """CREATE TABLE IF NOT EXISTS image_outcomes (
           delivery TEXT NOT NULL,
           page INTEGER NOT NULL,
           archetype_id TEXT NOT NULL,
           outcome TEXT NOT NULL,
           PRIMARY KEY (delivery, page)
        )""",
        # v5.2 learned-edit signals: opaque ids, enums and numbers only (never slide text).
        """CREATE TABLE IF NOT EXISTS edit_signals (
           event_id TEXT PRIMARY KEY,
           delivery_sha TEXT,
           delivery_group_id TEXT,
           scope_id TEXT,
           genre TEXT,
           archetype_id TEXT,
           block_id TEXT,
           block_kind TEXT,
           role TEXT,
           signal TEXT,
           field TEXT,
           before_val REAL,
           after_val REAL,
           delta_ratio REAL,
           bucket TEXT,
           confidence TEXT,
           is_repair INTEGER,
           created_at TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS edit_rules (
           rule_id TEXT PRIMARY KEY,
           scope_id TEXT,
           genre TEXT,
           target_kind TEXT,
           target TEXT,
           effect TEXT,
           value REAL,
           support INTEGER,
           contra INTEGER,
           status TEXT,
           updated_at TEXT
        )""",
    ):
        con.execute(sql)


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    return bool(
        con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    )


def save_style(
    path: Path | str,
    *,
    genre: str,
    tone: str,
    palette: dict[str, Any],
    source_digest: str,
    origin: str = "image_pixel_measured",
    geometry_basis: str = "pixel_measured",
) -> dict[str, Any]:
    if not path:
        raise ValueError("missing_layout_library")
    canon_genre = normalize_genre(genre, strict=True)
    if tone not in ("light", "dark"):
        raise ValueError("invalid_style_tone")
    if origin not in ("image_pixel_measured", "image_host_inferred"):
        raise ValueError("invalid_image_origin")
    if geometry_basis not in ("pixel_measured", "host_estimated"):
        raise ValueError("invalid_geometry_basis")

    clean_palette = {
        k: palette[k]
        for k in ("background", "surface", "primary", "accent", "accent_2", "text", "muted", "ladder")
        if k in palette and palette[k]
    }
    payload = _canonical_json({"genre": canon_genre, "tone": tone, "palette": clean_palette})
    style_id = "imgsty_" + sha256(payload.encode("utf-8")).hexdigest()[:12]

    lib = Path(path)
    lib.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(lib)) as con, con:
        initialize(con)
        existing = con.execute(
            "SELECT active FROM image_styles WHERE style_id=?", (style_id,)
        ).fetchone()
        if existing is not None:
            status = "retired" if not existing[0] else "duplicate"
        else:
            con.execute(
                """INSERT INTO image_styles
                   (style_id, genre, origin, geometry_basis, tone, palette_json, source_digest, active)
                   VALUES (?,?,?,?,?,?,?,1)""",
                (
                    style_id,
                    canon_genre,
                    origin,
                    geometry_basis,
                    tone,
                    _canonical_json(clean_palette),
                    source_digest,
                ),
            )
            status = "added"
    return {
        "style_id": style_id,
        "genre": canon_genre,
        "tone": tone,
        "origin": origin,
        "geometry_basis": geometry_basis,
        "status": status,
    }


def clean_source_ref(ref: dict[str, Any]) -> dict[str, Any]:
    """Only opaque tags and a page number may accompany a reference."""
    validate = getattr(block_graph, "_validate_source_ref", None)
    if validate is not None:
        return validate(ref)
    # Same contract for installations with the v5.0 graph validator.
    if not isinstance(ref, dict) or not {"doc_tag", "page_num"} <= set(ref) <= {"doc_tag", "page_num", "purpose"}:
        raise ValueError("invalid_source_ref")
    for key in ("doc_tag", "purpose"):
        if key in ref and (not isinstance(ref[key], str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", ref[key])
                           or ".." in ref[key]):
            raise ValueError("invalid_source_ref")
    if type(ref["page_num"]) is not int or not 1 <= ref["page_num"] <= 2000:
        raise ValueError("invalid_source_ref")
    return dict(ref)


def _normalize_verification_summary(
    raw: dict[str, Any],
    *,
    compiler_version: str | None = None,
) -> dict[str, Any]:
    """Normalize persisted or incoming verification summary.

    Legacy v4.4.0 rows recorded ``reference_fidelity=True`` to mean the blueprint
    passed trial fills without pixel-comparing against the reference image.
    Migrate those rows on read/write to ``blueprint_trial_passed`` + ``reference_fidelity=False``.
    """
    has_explicit_trial = "blueprint_trial_passed" in raw
    if has_explicit_trial:
        blueprint_trial_passed = bool(raw.get("blueprint_trial_passed"))
        reference_fidelity = bool(raw.get("reference_fidelity", False))
    else:
        blueprint_trial_passed = bool(raw.get("transfer_verified") or raw.get("reference_fidelity"))
        reference_fidelity = False
    summary = {
        "blueprint_trial_passed": blueprint_trial_passed,
        "reference_fidelity": reference_fidelity,
        "transfer_verified": bool(raw.get("transfer_verified")),
        "visual_verified": bool(raw.get("visual_verified", False)),
        "reference_alignment_score": raw.get("reference_alignment_score"),
        "brand_color_preserved": raw.get("brand_color_preserved"),
        "trial_shrunk_blocks": int(raw.get("trial_shrunk_blocks") or 0),
        "trial_cases_passed": int(raw.get("trial_cases_passed", 0)),
        "trial_cases_total": int(raw.get("trial_cases_total", 0)),
        "compiler_version": str(
            compiler_version if compiler_version is not None else raw.get("compiler_version", "")
        ),
    }
    if "source_ref" in raw:
        summary["source_ref"] = clean_source_ref(raw["source_ref"])
    if "topology_score" in raw:
        summary["topology_score"] = raw["topology_score"]
    return summary


def save_archetype(
    path: Path | str,
    *,
    genre: str,
    blueprint: dict[str, Any],
    verification: dict[str, Any],
    source_digest: str,
    compiler_version: str = "1.0",
    origin: str = "image_host_inferred",
    geometry_basis: str = "host_estimated",
) -> dict[str, Any]:
    if not path:
        raise ValueError("missing_layout_library")
    canon_genre = normalize_genre(genre, strict=True)
    if origin not in ("image_host_inferred", "ooxml_measured"):
        raise ValueError("invalid_archetype_origin")
    if geometry_basis not in ("host_estimated", "ooxml_measured"):
        raise ValueError("invalid_geometry_basis")
    if origin == "image_host_inferred" and geometry_basis != "host_estimated":
        raise ValueError("image_origin_cannot_claim_ooxml_geometry")

    clean_bp = dict(blueprint)
    if "source_ref" in clean_bp:
        clean_bp["source_ref"] = clean_source_ref(clean_bp["source_ref"])
        verification = {**verification, "source_ref": clean_bp["source_ref"]}
    clean_bp["origin"] = origin
    clean_bp["geometry_basis"] = geometry_basis
    clean_bp["source_content"] = "excluded"
    schema = str(clean_bp.get("schema") or "memoppt.blueprint/1")
    if schema == "memoppt.blueprint/2":
        arch_name = str(clean_bp.get("archetype_hint") or "block_graph")
    else:
        arch_name = str(clean_bp["archetype"])

    spec_str = _canonical_json(clean_bp)
    bp_sha = sha256(spec_str.encode("utf-8")).hexdigest()
    archetype_id = "arc_" + sha256(f"{canon_genre}:{bp_sha}".encode("utf-8")).hexdigest()[:12]

    ver_summary = _normalize_verification_summary(verification, compiler_version=str(compiler_version))
    ver_id = "ver_" + sha256(
        f"{archetype_id}:{bp_sha}:{source_digest}:{_canonical_json(ver_summary)}".encode("utf-8")
    ).hexdigest()[:12]

    lib = Path(path)
    lib.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(lib)) as con, con:
        initialize(con)
        existing = con.execute(
            "SELECT active, verification_json FROM image_archetypes WHERE archetype_id=?",
            (archetype_id,),
        ).fetchone()
        if existing is not None:
            status = "retired" if not existing[0] else "duplicate"
            if existing[0]:
                con.execute(
                    "UPDATE image_archetypes SET verification_json=?, compiler_version=? WHERE archetype_id=?",
                    (_canonical_json(ver_summary), str(compiler_version), archetype_id),
                )
        else:
            con.execute(
                """INSERT INTO image_archetypes
                   (archetype_id, genre, archetype, origin, geometry_basis, spec_json,
                    verification_json, source_digest, compiler_version, active)
                   VALUES (?,?,?,?,?,?,?,?,?,1)""",
                (
                    archetype_id,
                    canon_genre,
                    arch_name,
                    origin,
                    geometry_basis,
                    spec_str,
                    _canonical_json(ver_summary),
                    source_digest,
                    str(compiler_version),
                ),
            )
            status = "added"
        con.execute(
            """INSERT OR IGNORE INTO image_verifications
               (verification_id, archetype_id, blueprint_sha256, source_digest,
                reference_fidelity, transfer_verified, visual_verified, details_json)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                ver_id,
                archetype_id,
                bp_sha,
                source_digest,
                int(ver_summary["reference_fidelity"]),
                int(ver_summary["transfer_verified"]),
                int(ver_summary["visual_verified"]),
                _canonical_json({**verification, **ver_summary}),
            ),
        )
    return {
        "archetype_id": archetype_id,
        "verification_id": ver_id,
        "blueprint_sha256": bp_sha,
        "schema": schema,
        "genre": canon_genre,
        "archetype": arch_name,
        "origin": origin,
        "geometry_basis": geometry_basis,
        "status": status,
        "verification": ver_summary,
    }


def read_styles(
    path: Path | str | None,
    genre: str | None = None,
    *,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    if not path or not Path(path).is_file():
        return []
    g_norm = normalize_genre(genre, strict=True) if (genre or "").strip() else None
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as con:
        if not _has_table(con, "image_styles"):
            return []
        rows = con.execute(
            """SELECT style_id, genre, origin, geometry_basis, tone, palette_json, active
               FROM image_styles
               WHERE (? OR active=1) AND (? IS NULL OR genre=?)
               ORDER BY style_id""",
            (int(include_inactive), g_norm, g_norm),
        ).fetchall()
    return [
        {
            "style_id": sid,
            "genre": g,
            "origin": orig,
            "geometry_basis": gbasis,
            "tone": tone,
            "palette": json.loads(pjson),
            "active": bool(act),
        }
        for sid, g, orig, gbasis, tone, pjson, act in rows
    ]


class ArchetypeList(list):
    """``read_archetypes`` result; ``excluded_by_rule`` lists archetypes filtered by banned prefs rules."""

    excluded_by_rule: list[dict[str, Any]]

    def __init__(self, items=(), excluded_by_rule=None):
        super().__init__(items)
        self.excluded_by_rule = list(excluded_by_rule or [])


_DEMOTE_CAP = 0.15


def _archetype_rules(prefs: dict[str, Any] | None, aid: str, arch: str, genre: str | None):
    if not prefs:
        return None, 0.0
    targets = (aid, arch)
    banned = [r for r in prefs_contract.rules_for(prefs, target_kind="archetype", targets=targets,
                                                  status=("active", "banned"), genre=genre)
              if r["status"] == "banned" or r["effect"] == "ban"]
    if banned:
        return banned[0], 0.0
    demote = sum(r["value"] for r in prefs_contract.rules_for(prefs, target_kind="archetype", targets=targets,
                                                              genre=genre, effects=("demote",)))
    return None, min(_DEMOTE_CAP, float(demote))


def read_archetypes(
    path: Path | str | None,
    genre: str | None = None,
    *,
    archetype: str | None = None,
    include_inactive: bool = False,
    prefs: dict[str, Any] | None = None,
    decoded_specs: dict | None = None,
    connection: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Recall stored archetypes ranked by outcome score.

    ``prefs`` (``memoppt.prefs/1``) applies active ``demote`` rules (total penalty capped at 0.15) and
    drops archetypes hit by a ``ban`` / ``banned`` rule (reported in ``result.excluded_by_rule``).
    """
    if prefs:
        prefs = prefs_contract.validate_prefs(prefs)
    if not path or not Path(path).is_file():
        return ArchetypeList()
    g_norm = normalize_genre(genre, strict=True) if (genre or "").strip() else None
    reader = nullcontext(connection) if connection is not None else closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True))
    with reader as con:
        if not _has_table(con, "image_archetypes"):
            return ArchetypeList()
        outcomes: dict[str, tuple[int, int]] = {}
        if _has_table(con, "image_outcomes"):
            for aid, ad, rep in con.execute(
                """SELECT archetype_id,
                          COUNT(CASE WHEN outcome='adopted' THEN 1 END),
                          COUNT(CASE WHEN outcome='replaced' THEN 1 END)
                   FROM image_outcomes GROUP BY archetype_id"""
            ):
                outcomes[aid] = (ad, rep)
        rows = con.execute(
            """SELECT archetype_id, genre, archetype, origin, geometry_basis,
                      spec_json, verification_json, compiler_version, active
               FROM image_archetypes
               WHERE (? OR active=1)
                 AND (? IS NULL OR genre=?)
                 AND (? IS NULL OR archetype=?)""",
            (int(include_inactive), g_norm, g_norm, archetype, archetype),
        ).fetchall()

    items: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for aid, g, arch, orig, gbasis, spec_s, ver_s, cver, act in rows:
        ban_rule, penalty = _archetype_rules(prefs, aid, arch, g)
        if ban_rule is not None:
            excluded.append({"archetype_id": aid, "excluded_by_rule": ban_rule["rule_id"],
                             "prefs_sha256": prefs["prefs_sha256"]})
            continue
        adopted, replaced = outcomes.get(aid, (0, 0))
        spec = json.loads(spec_s)
        if decoded_specs is not None:
            decoded_specs[aid] = spec
        schema = spec.get("schema", "memoppt.blueprint/1")
        entry = {
            "archetype_id": aid,
            "schema": schema,
            "genre": g,
            "archetype": arch,
            "origin": orig,
            "geometry_basis": gbasis,
            "slots": spec.get("slots", {}),
            "style": spec.get("style", {}),
            "verification": _normalize_verification_summary(json.loads(ver_s), compiler_version=cver),
            "compiler_version": cver,
            "adopted": adopted,
            "replaced": replaced,
            "active": bool(act),
        }
        if schema == "memoppt.blueprint/2":
            entry["block_count"] = len(spec.get("blocks", []))
            entry["relation_count"] = len(spec.get("relations", []))
        if prefs:
            entry["pref_penalty"] = round(penalty, 4)
        items.append(entry)
    items.sort(
        key=lambda c: (
            -((1 + c["adopted"]) / (2 + c["adopted"] + c["replaced"]) - c.get("pref_penalty", 0.0)),
            -c["adopted"],
            c["archetype_id"],
        )
    )
    return ArchetypeList(items, excluded)


def get_archetype(
    path: Path | str | None,
    archetype_id: str,
    *,
    include_inactive: bool = False,
) -> dict[str, Any]:
    if not path or not Path(path).is_file():
        raise ValueError("missing_layout_library")
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as con:
        if not _has_table(con, "image_archetypes"):
            raise ValueError("unknown_archetype")
        row = con.execute(
            """SELECT archetype_id, genre, archetype, origin, geometry_basis,
                      spec_json, verification_json, compiler_version, active
               FROM image_archetypes WHERE archetype_id=?""",
            (archetype_id,),
        ).fetchone()
    if not row:
        raise ValueError("unknown_archetype")
    if not row[8] and not include_inactive:
        raise ValueError("archetype_retired")
    bp_obj = json.loads(row[5])
    return {
        "archetype_id": row[0],
        "schema": bp_obj.get("schema", "memoppt.blueprint/1"),
        "genre": row[1],
        "archetype": row[2],
        "origin": row[3],
        "geometry_basis": row[4],
        "blueprint": bp_obj,
        "verification": _normalize_verification_summary(json.loads(row[6]), compiler_version=row[7]),
        "compiler_version": row[7],
        "active": bool(row[8]),
    }


def catalog_archetypes(
    path: Path | str | None,
    *,
    genre: str | None = None,
    archetype: str | None = None,
    retire: str | None = None,
    restore: str | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    if retire and restore:
        raise ValueError("cannot_retire_and_restore_together")
    if retire:
        if confirmed is not True or not path or not Path(path).is_file():
            raise ValueError("retirement_requires_confirmation_and_library")
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True)) as con, con:
            if (
                not _has_table(con, "image_archetypes")
                or not con.execute("UPDATE image_archetypes SET active=0 WHERE archetype_id=?", (retire,)).rowcount
            ):
                raise ValueError("unknown_archetype")
        return {"archetype_id": retire, "active": False}
    if restore:
        if confirmed is not True or not path or not Path(path).is_file():
            raise ValueError("restore_requires_confirmation_and_library")
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True)) as con, con:
            if (
                not _has_table(con, "image_archetypes")
                or not con.execute("UPDATE image_archetypes SET active=1 WHERE archetype_id=?", (restore,)).rowcount
            ):
                raise ValueError("unknown_archetype")
        return {"archetype_id": restore, "active": True}
    return {
        "image_archetypes": read_archetypes(path, genre=genre, archetype=archetype),
        "image_styles": read_styles(path, genre=genre),
    }


def record_image_outcome(
    path: Path | str,
    *,
    delivery: str,
    page: int,
    archetype_id: str,
    outcome: str,
) -> None:
    if outcome not in ("adopted", "adjusted", "replaced"):
        raise ValueError("invalid_image_outcome")
    lib = Path(path)
    with closing(sqlite3.connect(lib)) as con, con:
        initialize(con)
        con.execute(
            "INSERT OR REPLACE INTO image_outcomes (delivery, page, archetype_id, outcome) VALUES (?,?,?,?)",
            (delivery, int(page), archetype_id, outcome),
        )


# ---------------------------------------------------------------------------
# v5.2 learned edits: edit_signals -> edit_rules -> memoppt.prefs/1
# ---------------------------------------------------------------------------

def record_pairing_outcomes(db_path, slots, events, *, confirmed):
    """Internal feedback step after delivery verification and trusted page matching."""
    from design_plan_lint import SELECTIONS, entry_token, pairing_key
    from layout_signature import CATEGORIES

    if confirmed is not True:
        raise ValueError("confirmation_required")
    verified = {p["page_num"]: p for p in slots["slides"]
                if (p.get("realized") or {}).get("verified") is True}
    if not verified:
        return []
    genre = normalize_genre(slots.get("genre") or "executive_report")
    delivery = _sig_token(events["delivery_sha"])
    group = _sig_token(slots.get("delivery_group_id") or delivery)
    rows = []
    for event in events["events"]:
        page = events["delivery_pages"].get(event["page_uid"])
        outcome = _PAGE_OUTCOMES.get(event["signal"])
        if (page not in verified or not outcome or event.get("is_repair")
                or event.get("confidence") not in ("A", "B")):
            continue
        row = verified[page]
        selected, actual = row["selected"], row["realized"]
        cat, key = selected["template_category"], actual["pairing_key"]
        entry = entry_token(selected.get("entry_id"))
        strategy = selected["selection"]
        measured = set(actual["components"])
        planned = set(selected.get("pairing_key", "").partition(":")[2].split("+"))
        measured -= {"icon", "free_svg"} - planned
        if (cat not in CATEGORIES or strategy not in SELECTIONS or (not entry and strategy != "synthesize")
                or actual["status"] not in ("matched", "adapted")
                or key != pairing_key(cat, measured) or key.endswith(":")):
            continue
        rows.append((delivery, group, page, genre, cat, key, entry, strategy, outcome))
    accepted = []
    if rows:
        with closing(sqlite3.connect(db_path)) as con, con:
            con.execute("""CREATE TABLE IF NOT EXISTS pairing_outcomes(
                delivery TEXT NOT NULL, delivery_group_id TEXT NOT NULL, page INTEGER NOT NULL,
                genre TEXT NOT NULL, template_category TEXT NOT NULL, pairing_key TEXT NOT NULL,
                entry_id TEXT, selection TEXT NOT NULL, outcome TEXT NOT NULL,
                PRIMARY KEY(delivery,page))""")
            for row in rows:
                if con.execute("INSERT OR IGNORE INTO pairing_outcomes VALUES(?,?,?,?,?,?,?,?,?)", row).rowcount:
                    accepted.append(dict(page=row[2], pairing_key=row[5], outcome=row[-1]))
    return accepted


def read_pairing_stats(db_path, genre=None, *, connection=None):
    """Count a composition once per independent group, conservatively resolving mixed outcomes."""
    from design_plan_lint import pairing_key
    from layout_signature import CATEGORIES
    if connection is None and (not db_path or not Path(db_path).is_file()):
        return {}
    reader = nullcontext(connection) if connection is not None else closing(
        sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True))
    with reader as con:
        if not _has_table(con, "pairing_outcomes"):
            return {}
        g = normalize_genre(genre) if genre else None
        rows = con.execute("""
            WITH votes AS (
                SELECT pairing_key,delivery_group_id,
                       MIN(CASE outcome WHEN 'adopted' THEN 2 WHEN 'adjusted' THEN 1 ELSE 0 END) AS vote
                FROM pairing_outcomes WHERE (? IS NULL OR genre=?)
                GROUP BY pairing_key,delivery_group_id
            )
            SELECT pairing_key, SUM(vote=2), SUM(vote=1), SUM(vote=0)
            FROM votes GROUP BY pairing_key ORDER BY pairing_key""", (g, g))
        stats = {}
        for key, adopted, adjusted, replaced in rows:
            cat, _, kinds = key.partition(":")
            if cat in CATEGORIES and kinds and key == pairing_key(cat, kinds.split("+")):
                stats[key] = dict(adopted=adopted, adjusted=adjusted, replaced=replaced,
                                  votes=adopted+adjusted+replaced)
        return stats


_SIG_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{0,64}")
_PAGE_OUTCOMES = {"adopted": "adopted", "adjusted": "adjusted", "replaced": "replaced", "slide_deleted": "replaced"}
# signal -> (target_kind, effect, direction)
_SIGNAL_EFFECTS: dict[str, tuple[str, str, int]] = {
    "text_shortened": ("role", "max_chars", -1),
    "text_lengthened": ("role", "max_chars", 1),
    "font_down": ("role", "font_shift", -1),
    "font_up": ("role", "font_shift", 1),
    "block_shrunk": ("role", "budget_scale", -1),
    "block_enlarged": ("role", "budget_scale", 1),
    "block_deleted": ("block_kind", "avoid_block", 1),
    "block_restored": ("block_kind", "avoid_block", -1),
    "media_enlarged": ("block_kind", "min_area", 1),
    "media_shrunk": ("block_kind", "min_area", -1),
    "replaced": ("archetype", "demote", 1),
    "slide_deleted": ("archetype", "demote", 1),
    "adopted": ("archetype", "demote", -1),
}
_RELAX_ONLY = ("demote", "avoid_block", "min_area")  # rules that only exist in their positive direction
_SIGNAL_COLS = ("event_id", "delivery_sha", "delivery_group_id", "scope_id", "genre", "archetype_id", "block_id",
                "block_kind", "role", "signal", "field", "before_val", "after_val", "delta_ratio", "bucket",
                "confidence", "is_repair", "created_at")


def _sig_token(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("invalid_edit_event_token")
    s = str(value)
    if not _SIG_TOKEN.fullmatch(s) or ".." in s:
        raise ValueError("invalid_edit_event_token")
    return s


def _sig_num(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value in (
            float("inf"), float("-inf")):
        raise ValueError("invalid_edit_event_value")
    return float(value)


def _normalize_signal(ev: dict[str, Any], top: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(ev, dict):
        raise ValueError("invalid_edit_event")
    pick = lambda k, *alts: next((src[x] for src in (ev, top) for x in (k, *alts) if src.get(x) is not None), None)  # noqa: E731
    delivery_sha = _sig_token(pick("delivery_sha", "delivery"))
    row = {
        "delivery_sha": delivery_sha,
        "delivery_group_id": _sig_token(pick("delivery_group_id"), delivery_sha),
        "scope_id": _sig_token(pick("scope_id"), "global") or "global",
        "genre": _sig_token(pick("genre")),
        "archetype_id": _sig_token(pick("archetype_id")),
        "block_id": _sig_token(ev.get("block_id")),
        "block_kind": _sig_token(ev.get("block_kind")),
        "role": _sig_token(ev.get("role")),
        "signal": _sig_token(ev.get("signal")),
        "field": _sig_token(ev.get("field")),
        "before_val": _sig_num(ev.get("before_val", ev.get("before"))),
        "after_val": _sig_num(ev.get("after_val", ev.get("after"))),
        "delta_ratio": _sig_num(ev.get("delta_ratio")),
        "bucket": _sig_token(ev.get("bucket")),
        "confidence": _sig_token(ev.get("confidence")),
        "is_repair": int(bool(ev.get("is_repair"))),
        "created_at": ev["created_at"] if isinstance(ev.get("created_at"), str)
        and re.fullmatch(r"[0-9T:.+Z -]{4,40}", ev["created_at"]) else None,
    }
    if row["delta_ratio"] is None and row["before_val"] and row["after_val"] is not None:
        row["delta_ratio"] = round((row["after_val"] - row["before_val"]) / row["before_val"], 6)
    page = ev.get("page", ev.get("page_num"))
    row["_page"] = page if type(page) is int and page >= 1 else None
    eid = ev.get("event_id")
    if eid is None:
        eid = "ev_" + sha256(_canonical_json({k: row[k] for k in _SIGNAL_COLS if k not in ("event_id", "created_at")}
                                             | {"page": row["_page"]}).encode("utf-8")).hexdigest()[:20]
    row["event_id"] = _sig_token(eid)
    if not row["event_id"]:
        raise ValueError("invalid_edit_event_id")
    return row


def _classify(row: dict[str, Any]) -> tuple[str, str, str, int] | None:
    """Map a stored signal to ``(target_kind, target, effect, direction)`` (``None`` = no rule vote)."""
    spec = _SIGNAL_EFFECTS.get(row["signal"])
    if spec is None:
        delta = (row["after_val"] - row["before_val"]) if None not in (row["after_val"], row["before_val"]) \
            else row["delta_ratio"]
        field = row["field"].lower()
        if not delta:
            return None
        direction = 1 if delta > 0 else -1
        if "char" in field or "len" in field:
            spec = ("role", "max_chars", direction)
        elif "font" in field:
            spec = ("role", "font_shift", direction)
        elif "area" in field and row["block_kind"] == "media":
            spec = ("block_kind", "min_area", direction)
        elif field in ("w", "h", "width", "height", "size", "box", "scale"):
            spec = ("role", "budget_scale", direction)
        else:
            return None
    kind, effect, direction = spec
    target = {"role": row["role"] or row["block_kind"], "block_kind": row["block_kind"],
              "archetype": row["archetype_id"]}[kind]
    return (kind, target, effect, direction) if target else None


def _rule_value(effect: str, rows: list[dict[str, Any]], support: int) -> float | None:
    def med(vals):
        vals = sorted(v for v in vals if v is not None)
        return None if not vals else (vals[len(vals) // 2] if len(vals) % 2 else (vals[len(vals) // 2 - 1]
                                                                                  + vals[len(vals) // 2]) / 2)
    if effect == "max_chars":
        return med(r["after_val"] for r in rows)
    if effect == "font_shift":
        return med((r["after_val"] - r["before_val"]) if None not in (r["after_val"], r["before_val"]) else None
                   for r in rows)
    if effect == "budget_scale":
        return med((r["after_val"] / r["before_val"]) if r["before_val"] and r["after_val"] is not None
                   else (1 + r["delta_ratio"] if r["delta_ratio"] is not None else None) for r in rows)
    if effect == "min_area":
        return med(r["after_val"] for r in rows)
    if effect == "demote":
        return min(0.25, 0.05 * support)
    return 1.0


def _rule_id(scope: str, genre: str, kind: str, target: str, effect: str) -> str:
    return "rule_" + sha256(f"{scope}|{genre}|{kind}|{target}|{effect}".encode("utf-8")).hexdigest()[:12]


def _aggregate_rules(rows: list[dict[str, Any]], banned: set[str], confirmed_ban: bool) -> list[dict[str, Any]]:
    """1 vote per ``delivery_group_id``; >=3 agreeing groups, >=80% consistency and 0 contra -> active."""
    votes: dict[tuple, dict[str, list[dict[str, Any]]]] = {}
    for r in rows:
        if r["is_repair"]:
            continue
        cls = _classify(r)
        if cls is None:
            continue
        kind, target, effect, direction = cls
        votes.setdefault((r["scope_id"], "", kind, target, effect), {}).setdefault(
            r["delivery_group_id"] or r["delivery_sha"], []).append({**r, "_dir": direction})
    rules = []
    for (scope, genre, kind, target, effect), groups in sorted(votes.items()):
        signs = {}
        for gid, evs in groups.items():
            s = sum(e["_dir"] for e in evs)
            if s:
                signs[gid] = 1 if s > 0 else -1
        pos = [g for g, s in signs.items() if s > 0]
        neg = [g for g, s in signs.items() if s < 0]
        if not pos and not neg:
            continue
        dominant = 1 if len(pos) >= len(neg) else -1
        agree, against = (pos, neg) if dominant > 0 else (neg, pos)
        if dominant < 0 and effect in _RELAX_ONLY:
            continue
        support, contra = len(agree), len(against)
        used = [e for g in agree for e in groups[g] if e["_dir"] == dominant]
        value = _rule_value(effect, used, support)
        if value is None:
            continue
        rid = _rule_id(scope, genre, kind, target, effect)
        active = support >= 3 and support / (support + contra) >= 0.8 and contra == 0
        status = "active" if active else "hint"
        rule = {"rule_id": rid, "scope": scope, "genre": genre, "target_kind": kind, "target": target,
                "effect": effect, "value": prefs_contract.clamp_value(effect, value), "support": support,
                "contra": contra, "status": status}
        if kind == "archetype" and (rid in banned or (confirmed_ban and active)):
            rule.update(effect="ban", value=1, status="banned")
        rules.append(rule)
    return rules


def _proposal_sha(rules: list[dict[str, Any]]) -> str:
    return sha256(_canonical_json(sorted(rules, key=lambda r: r["rule_id"])).encode("utf-8")).hexdigest()


def _read_rules(con: sqlite3.Connection, scope_id: str, genre: str | None = None) -> list[dict[str, Any]]:
    if not _has_table(con, "edit_rules"):
        return []
    rows = con.execute(
        """SELECT rule_id, scope_id, genre, target_kind, target, effect, value, support, contra, status
           FROM edit_rules WHERE scope_id=? AND (genre='' OR ? IS NULL OR genre=?) ORDER BY rule_id""",
        (scope_id, genre, genre)).fetchall()
    return [{"rule_id": rid, "scope": sc, "genre": g or "", "target_kind": tk, "target": t, "effect": e,
             "value": prefs_contract.clamp_value(e, v), "support": int(s or 0), "contra": int(c or 0),
             "status": st} for rid, sc, g, tk, t, e, v, s, c, st in rows]


def ingest_edit_events(db_path: Path | str, edit_events_payload: dict[str, Any] | list[dict[str, Any]], *,
                       confirmed_ban: bool = False) -> dict[str, Any]:
    """Idempotently store numeric edit signals, wire page outcomes and re-aggregate ``edit_rules``.

    ``edit_events_payload`` is ``{"delivery_sha", "delivery_group_id", "scope_id", "genre", "archetype_id",
    "events": [...]}`` (top-level values are per-event defaults) or a bare event list. Each event carries
    opaque tokens (``event_id``, ``block_id``, ``block_kind``, ``role``, ``signal``, ``field``, ``bucket``,
    ``confidence``, optional ``page``) and numbers (``before_val``/``after_val``/``delta_ratio``). No text is
    ever persisted. delivery_pages maps verified edit-map UIDs to original 1-based pages.
    ``is_repair`` events are stored but never vote. ``confirmed_ban`` turns active archetype
    demotions into ``banned`` rules.
    """
    if not db_path:
        raise ValueError("missing_layout_library")
    if isinstance(edit_events_payload, list):
        top, events = {}, edit_events_payload
    elif isinstance(edit_events_payload, dict) and isinstance(edit_events_payload.get("events", []), list):
        top, events = edit_events_payload, edit_events_payload.get("events", [])
    else:
        raise ValueError("invalid_edit_events_payload")
    rows = [_normalize_signal(ev, top) for ev in events]
    pages = top.get("delivery_pages", {})
    for row, event in zip(rows, events):
        if event.get("page_uid") and (pages or row["_page"] is None):
            page = pages.get(event["page_uid"])
            row["_page"] = page if type(page) is int and page > 0 else None
    outcomes = 0
    lib = Path(db_path)
    lib.parent.mkdir(parents=True, exist_ok=True)
    placeholders = ",".join("?" * len(_SIGNAL_COLS))
    new_rows = []
    with closing(sqlite3.connect(lib)) as con, con:
        initialize(con)
        for row in rows:
            cur = con.execute(f"INSERT OR IGNORE INTO edit_signals ({','.join(_SIGNAL_COLS)}) VALUES ({placeholders})",
                              tuple(row[c] for c in _SIGNAL_COLS))
            if cur.rowcount:
                new_rows.append(row)
        # Commit events and their votes together. A failed vote must be retryable.
        for row in new_rows:
            outcome = _PAGE_OUTCOMES.get(row["signal"])
            if (outcome and row["_page"] and row["archetype_id"] and not row["is_repair"]
                    and row["confidence"] not in ("C", "D")):
                delivery = row["delivery_sha"] or _sig_token(top.get("delivery_id")) or row["delivery_group_id"]
                con.execute("INSERT OR REPLACE INTO image_outcomes(delivery,page,archetype_id,outcome) VALUES(?,?,?,?)",
                            (delivery, row["_page"], row["archetype_id"], outcome))
                outcomes += 1
        all_rows = [{k: ("" if v is None and k not in ("before_val", "after_val", "delta_ratio") else v)
                     for k, v in zip(_SIGNAL_COLS, r)}
                    for r in con.execute(f"SELECT {','.join(_SIGNAL_COLS)} FROM edit_signals ORDER BY event_id")]
        banned = {rid for (rid,) in con.execute("SELECT rule_id FROM edit_rules WHERE status='banned'")}
        rules = _aggregate_rules(all_rows, banned, confirmed_ban)
        con.execute("DELETE FROM edit_rules")
        con.executemany(
            """INSERT INTO edit_rules (rule_id, scope_id, genre, target_kind, target, effect, value, support, contra,
               status, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)""",
            [(r["rule_id"], r["scope"], r["genre"], r["target_kind"], r["target"], r["effect"], r["value"],
              r["support"], r["contra"], r["status"]) for r in rules])
    scopes = sorted({r["scope_id"] for r in rows}) or ["global"]
    scoped = [r for r in rules if r["scope"] in scopes]
    return {
        "inserted": len(new_rows),
        "duplicates": len(rows) - len(new_rows),
        "outcomes_recorded": outcomes,
        "scopes": scopes,
        "rules": scoped,
        "active": sum(r["status"] == "active" for r in scoped),
        "hint": sum(r["status"] == "hint" for r in scoped),
        "banned": sum(r["status"] == "banned" for r in scoped),
        "proposal_sha256": _proposal_sha(scoped),
    }


def export_prefs_snapshot(db_path: Path | str | None, *, scope_id: str = "global",
                          genre: str | None = None) -> dict[str, Any]:
    """Read-only ``memoppt.prefs/1`` export of one scope's rules (other scopes are never returned)."""
    if not db_path or not Path(db_path).is_file():
        return prefs_contract.empty_prefs(source="local", scope_id=scope_id)
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as con:
        rules = _read_rules(con, scope_id, genre or None)
        groups = con.execute("SELECT COUNT(DISTINCT delivery_group_id) FROM edit_signals WHERE scope_id=?",
                             (scope_id,)).fetchone()[0] if _has_table(con, "edit_signals") else 0
    return prefs_contract.validate_prefs({
        "schema": prefs_contract.PREFS_SCHEMA, "source": "local", "scope_id": scope_id, "revision": f"r{groups}",
        "proposal_sha256": _proposal_sha(rules) if rules else "", "rules": rules})


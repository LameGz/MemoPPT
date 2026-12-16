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

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from _taxonomy import normalize_genre
import block_graph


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


def read_archetypes(
    path: Path | str | None,
    genre: str | None = None,
    *,
    archetype: str | None = None,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    if not path or not Path(path).is_file():
        return []
    g_norm = normalize_genre(genre, strict=True) if (genre or "").strip() else None
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as con:
        if not _has_table(con, "image_archetypes"):
            return []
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
    for aid, g, arch, orig, gbasis, spec_s, ver_s, cver, act in rows:
        adopted, replaced = outcomes.get(aid, (0, 0))
        spec = json.loads(spec_s)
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
        items.append(entry)
    items.sort(
        key=lambda c: (
            -((1 + c["adopted"]) / (2 + c["adopted"] + c["replaced"])),
            -c["adopted"],
            c["archetype_id"],
        )
    )
    return items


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

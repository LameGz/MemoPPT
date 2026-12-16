#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified Hermes PPT & Asset Library (single library.sqlite WAL + events.jsonl, v3.5 M0/M2/M3).

Converges archive decks, curated exemplar pages, local assets, CJK-bigram FTS5,
trusted-source entity bindings, non-destructive dHash burst folding, and
slot-cropped contact sheets into ONE lightweight SQLite file (zero daemons).

Source-of-truth contract:
  - Human decisions (entity confirmations, curated rulings, finalized decks) live
    in append-only `events.jsonl`.
  - `library.sqlite` is a fast rebuildable index/view with WAL + busy_timeout.
  - Per-deck deliveries export an immutable `assets.json` snapshot.

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import ctypes
import fnmatch
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import unicodedata
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    ordered_slides,
    slide_fingerprints,
    write_json,
)
from _taxonomy import (  # noqa: E402
    intent_to_archetype,
    normalize_genre,
    normalize_intent,
    trusted_entity_sources,
)
from ref_ingest import dissect_pptx  # noqa: E402

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_WIN_CLOUD_PLACEHOLDER_MASK = 0x00400000 | 0x00001000  # RECALL_ON_DATA_ACCESS | OFFLINE


def _is_cloud_placeholder(path: Path) -> bool:
    """Skip Windows OneDrive / cloud-only files so scanning never triggers massive downloads."""
    if os.name != "nt":
        return False
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs == -1:
            return False
        return bool(attrs & _WIN_CLOUD_PLACEHOLDER_MASK)
    except Exception:
        return False


def _cjk_bigram_text(text: str) -> str:
    """Build NFKC-normalized English tokens + CJK 2-grams so SQLite FTS5 unicode61 matches 2-char Chinese words."""
    low = unicodedata.normalize("NFKC", text or "").lower()
    tokens: list[str] = []
    for w in re.findall(r"[a-z0-9_.-]+", low):
        tokens.append(w)
    for run in re.findall(r"[\u3400-\u9fff]+", low):
        if len(run) == 1:
            tokens.append(run)
        else:
            for i in range(len(run) - 1):
                tokens.append(run[i : i + 2])
    return " ".join(tokens)


def _parse_aspect_ratio(aspect: str) -> float:
    s = str(aspect or "").strip()
    if ":" in s:
        a, b = s.split(":", 1)
        return float(a) / max(1e-6, float(b))
    if "/" in s:
        a, b = s.split("/", 1)
        return float(a) / max(1e-6, float(b))
    return max(1e-6, float(s))


def _compute_color_hist(im: Image.Image) -> str:
    """Compact 8x4x4 HSV color histogram (128 floats) to guard burst folding against color-variant products."""
    hsv = np.asarray(im.convert("HSV").resize((64, 64), Image.Resampling.BILINEAR), dtype=np.uint16)
    h_bin = (hsv[:, :, 0] * 8) // 256
    s_bin = (hsv[:, :, 1] * 4) // 256
    v_bin = (hsv[:, :, 2] * 4) // 256
    idx = (h_bin * 16 + s_bin * 4 + v_bin).ravel()
    hist = np.bincount(idx, minlength=128).astype(np.float64)
    total = hist.sum()
    if total > 0:
        hist /= total
    return json.dumps([round(float(x), 5) for x in hist])


def _bhattacharyya_dist(hist_a_json: str | None, hist_b_json: str | None) -> float:
    if not hist_a_json or not hist_b_json:
        return 1.0
    try:
        a = np.asarray(json.loads(hist_a_json), dtype=np.float64)
        b = np.asarray(json.loads(hist_b_json), dtype=np.float64)
        bc = float(np.sum(np.sqrt(np.maximum(0.0, a * b))))
        bc = min(1.0, max(1e-12, bc))
        return round(-math.log(bc), 4)
    except Exception:
        return 1.0


def _load_cjk_font(size: int = 14) -> ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyh.ttf",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    ]
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _compute_dhash(im: Image.Image) -> str:
    """Compute 64-bit difference hash on an EXIF-transposed image."""
    g = im.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    arr = np.asarray(g, dtype=np.int16)
    bits = (arr[:, 1:] > arr[:, :-1]).flatten()
    val = 0
    for b in bits:
        val = (val << 1) | int(bool(b))
    return f"{val:016x}"


def _hamming_hex(a: str, b: str) -> int:
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count()
    except Exception:
        return 64


def _compute_sharpness(im: Image.Image) -> float:
    """Deterministic full-res sharpness score (Laplacian variance proxy) so VLM doesn't guess blur from thumbnails."""
    gray = np.asarray(im.convert("L"), dtype=np.float32)
    if gray.shape[0] < 4 or gray.shape[1] < 4:
        return 0.0
    lap = (
        gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:]
        - 4.0 * gray[1:-1, 1:-1]
    )
    return round(float(np.var(lap)), 2)


def _extract_exif_meta(im: Image.Image) -> tuple[str | None, str | None]:
    try:
        ex = im.getexif()
        dt = ex.get(36867) or ex.get(306)  # DateTimeOriginal / DateTime
        model = ex.get(272)  # Model
        return (str(dt).strip() if dt else None), (str(model).strip() if model else None)
    except Exception:
        return None, None


def _parse_exif_ts(dt_str: str | None) -> float | None:
    if not dt_str:
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(dt_str[:19], fmt).timestamp()
        except ValueError:
            continue
    return None


def _open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS outline_outcomes (generated TEXT, finalized TEXT, signals TEXT, PRIMARY KEY(generated,finalized));
        CREATE TABLE IF NOT EXISTS assets (
            sha256 TEXT PRIMARY KEY,
            root_alias TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            abs_path TEXT NOT NULL,
            ext TEXT NOT NULL,
            width INTEGER NOT NULL,
            height INTEGER NOT NULL,
            aspect_ratio REAL,
            dhash TEXT,
            exif_datetime TEXT,
            camera_model TEXT,
            blur_score REAL DEFAULT 0.0,
            description TEXT DEFAULT '',
            vlm_description TEXT DEFAULT '',
            cjk_bigrams TEXT DEFAULT '',
            color_hist TEXT DEFAULT '',
            license TEXT DEFAULT 'unknown',
            subject_type TEXT DEFAULT 'real_world_entity',
            burst_group_id TEXT
        );
        CREATE TABLE IF NOT EXISTS asset_entities (
            sha256 TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            source TEXT NOT NULL,
            confidence REAL DEFAULT 1.0,
            evidence TEXT DEFAULT '',
            PRIMARY KEY (sha256, entity_id, source)
        );
        CREATE TABLE IF NOT EXISTS asset_sources (
            sha256 TEXT NOT NULL,
            deck_sha256 TEXT NOT NULL,
            page_num INTEGER NOT NULL,
            PRIMARY KEY (sha256, deck_sha256, page_num)
        );
        CREATE TABLE IF NOT EXISTS asset_feedback_decisions (
            decision_id TEXT PRIMARY KEY
        );
        CREATE TABLE IF NOT EXISTS asset_feedback (
            sha256 TEXT NOT NULL,
            context_key TEXT NOT NULL,
            picked_count INTEGER NOT NULL DEFAULT 0,
            rejected_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (sha256, context_key)
        );
        CREATE TABLE IF NOT EXISTS asset_scopes (
            sha256 TEXT NOT NULL,
            scope TEXT NOT NULL,
            PRIMARY KEY (sha256, scope)
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS assets_fts USING fts5(
            sha256 UNINDEXED,
            rel_path,
            description,
            cjk_bigrams,
            entity_names
        );
        CREATE TABLE IF NOT EXISTS archive_decks (
            deck_sha256 TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            genre TEXT NOT NULL,
            source_kind TEXT NOT NULL,
            source_path TEXT NOT NULL,
            theme_tokens_json TEXT NOT NULL,
            parent_deck_sha TEXT
        );
        CREATE TABLE IF NOT EXISTS archive_pages (
            slide_uid TEXT PRIMARY KEY,
            deck_sha256 TEXT NOT NULL,
            page_num INTEGER NOT NULL,
            intent TEXT NOT NULL,
            archetype TEXT NOT NULL,
            params_json TEXT NOT NULL,
            reference_only INTEGER NOT NULL DEFAULT 0,
            slide_fingerprint TEXT
        );
        """
    )
    # Safe schema migration for older v3.5 DBs missing vlm_description / color_hist
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(assets)").fetchall()}
    if "vlm_description" not in cols:
        conn.execute("ALTER TABLE assets ADD COLUMN vlm_description TEXT DEFAULT ''")
    if "color_hist" not in cols:
        conn.execute("ALTER TABLE assets ADD COLUMN color_hist TEXT DEFAULT ''")
    return conn


def _append_event(events_path: Path, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    events_path.parent.mkdir(parents=True, exist_ok=True)
    ev = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "type": event_type,
        **payload,
    }
    with events_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return ev


def _load_entities_config(entities_path: str | Path | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not entities_path or not Path(entities_path).is_file():
        return [], []
    doc = json.loads(Path(entities_path).read_text(encoding="utf-8"))
    if isinstance(doc, dict):
        return list(doc.get("entities") or []), list(doc.get("path_rules") or [])
    return list(doc or []), []


def _match_registry_entities(
    text: str,
    registry: list[dict[str, Any]],
    *,
    allow_short_numeric: bool = False,
) -> list[tuple[str, str]]:
    """Match NFKC text against entities.json respecting explicit `not` exclusions and blocking short numeric traps (IMG_3721)."""
    low = unicodedata.normalize("NFKC", text or "").lower()
    hits: list[tuple[str, str]] = []
    for ent in registry:
        eid = str(ent.get("id") or "")
        if not eid:
            continue
        excluded = False
        for neg in ent.get("not") or []:
            nlow = unicodedata.normalize("NFKC", str(neg)).lower()
            if nlow and re.search(rf"(?<![a-z0-9]){re.escape(nlow)}(?![a-z0-9])", low):
                excluded = True
                break
        if excluded:
            continue
        for nm in ent.get("names") or []:
            nlow = unicodedata.normalize("NFKC", str(nm)).lower().strip()
            if not nlow:
                continue
            # Reject bare <=4-digit numeric aliases (e.g. "3721") from fuzzy filename/context binding (IMG_3721 trap!)
            if not allow_short_numeric and nlow.isdigit() and len(nlow) <= 4:
                continue
            if re.search(r"[a-z0-9]", nlow) and not re.search(r"[\u3400-\u9fff]", nlow):
                matched = bool(re.search(rf"(?<![a-z0-9]){re.escape(nlow)}(?![a-z0-9])", low))
            else:
                matched = nlow in low
            if matched:
                hits.append((eid, nm))
                break
    return hits


def _sync_asset_fts(conn: sqlite3.Connection, sha256: str) -> None:
    row = conn.execute("SELECT rel_path, description, vlm_description, cjk_bigrams FROM assets WHERE sha256 = ?", (sha256,)).fetchone()
    if not row:
        return
    ents = [r["entity_id"] for r in conn.execute("SELECT DISTINCT entity_id FROM asset_entities WHERE sha256 = ?", (sha256,))]
    combined_desc = " ".join(x for x in (row["description"], row["vlm_description"]) if x).strip()
    conn.execute("DELETE FROM assets_fts WHERE sha256 = ?", (sha256,))
    conn.execute(
        "INSERT INTO assets_fts (sha256, rel_path, description, cjk_bigrams, entity_names) VALUES (?, ?, ?, ?, ?)",
        (sha256, row["rel_path"], combined_desc, row["cjk_bigrams"], " ".join(ents)),
    )


def tag_asset_scope(db_path: str | Path, sha256_hex: str, scope: str) -> None:
    """Associate an indexed asset with an access-control scope (e.g. 'client:acme' or 'brand_shared')."""
    if not scope or not scope.strip():
        raise ValueError("invalid_asset_scope")
    conn = _open_db(Path(db_path))
    try:
        conn.execute(
            "INSERT OR IGNORE INTO asset_scopes (sha256, scope) VALUES (?, ?)",
            (str(sha256_hex), scope.strip()),
        )
        conn.commit()
    finally:
        conn.close()


def ingest_assets_dir(
    db_path: str | Path,
    root_dir: str | Path,
    root_alias: str = "default",
    entities_path: str | Path | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    rpath = Path(root_dir).resolve()
    if not rpath.exists():
        return make_report("library_db", "error", problems=[f"asset root not found: {rpath}"])
    registry, path_rules = _load_entities_config(entities_path)
    conn = _open_db(Path(db_path))
    ingested = 0
    skipped_cloud = 0
    burst_folded = 0

    try:
        files = [rpath] if rpath.is_file() else sorted(p for p in rpath.rglob("*") if p.is_file())
        for f in files:
            if f.suffix.lower() not in IMAGE_EXTS:
                continue
            if _is_cloud_placeholder(f):
                skipped_cloud += 1
                continue
            raw = f.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            rel = str(f.relative_to(rpath)).replace("\\", "/") if rpath.is_dir() else f.name

            try:
                with Image.open(io.BytesIO(raw)) as raw_im:
                    dt_str, cam = _extract_exif_meta(raw_im)
                    im = ImageOps.exif_transpose(raw_im)
                    w, h = im.size
                    dhash = _compute_dhash(im)
                    sharp = _compute_sharpness(im)
                    color_hist = _compute_color_hist(im)
            except Exception:
                continue

            # Non-destructive burst fold: ONLY if dHash<=6 AND same camera AND EXIF time<=10s AND HSV hist dist<=0.15!
            burst_gid = sha[:12]
            ts_cur = _parse_exif_ts(dt_str)
            if cam and ts_cur is not None:
                cands = conn.execute(
                    "SELECT sha256, dhash, exif_datetime, color_hist, burst_group_id FROM assets WHERE camera_model = ? AND sha256 != ?",
                    (cam, sha),
                ).fetchall()
                for c in cands:
                    ts_other = _parse_exif_ts(c["exif_datetime"])
                    if (
                        ts_other is not None
                        and abs(ts_cur - ts_other) <= 10.0
                        and _hamming_hex(dhash, c["dhash"]) <= 6
                        and _bhattacharyya_dist(color_hist, c["color_hist"]) <= 0.15
                    ):
                        burst_gid = c["burst_group_id"] or c["sha256"][:12]
                        burst_folded += 1
                        break

            bigrams = _cjk_bigram_text(f"{root_alias} {rel}")
            conn.execute(
                """
                INSERT INTO assets (sha256, root_alias, rel_path, abs_path, ext, width, height, aspect_ratio,
                                    dhash, exif_datetime, camera_model, blur_score, cjk_bigrams, color_hist, burst_group_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sha256) DO UPDATE SET
                    abs_path=excluded.abs_path, rel_path=excluded.rel_path, color_hist=excluded.color_hist,
                    cjk_bigrams=CASE WHEN assets.description='' THEN excluded.cjk_bigrams ELSE assets.cjk_bigrams END
                """,
                (sha, root_alias, rel, str(f), f.suffix.lower(), w, h, round(w / max(1, h), 3),
                 dhash, dt_str, cam, sharp, bigrams, color_hist, burst_gid),
            )

            # 1) Trusted `path_rule` ONLY from explicit user-configured path_rules globs OR parent directory names
            rel_full = f"{root_alias}/{rel}"
            for pr in path_rules:
                pat = str(pr.get("glob") or "").replace("\\", "/")
                eid = str(pr.get("entity") or "")
                if pat and eid and (fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel_full, pat)):
                    conn.execute(
                        "INSERT OR REPLACE INTO asset_entities (sha256, entity_id, source, confidence, evidence) VALUES (?, ?, 'path_rule', 0.95, ?)",
                        (sha, eid, f"path_rule glob {pat!r} matched {rel}"),
                    )
            parent_dirs = str(Path(rel).parent).replace("\\", "/")
            if parent_dirs and parent_dirs != ".":
                for eid, matched_nm in _match_registry_entities(parent_dirs, registry, allow_short_numeric=False):
                    conn.execute(
                        "INSERT OR REPLACE INTO asset_entities (sha256, entity_id, source, confidence, evidence) VALUES (?, ?, 'path_rule', 0.9, ?)",
                        (sha, eid, f"directory matched {matched_nm!r} in {parent_dirs}"),
                    )
            # 2) Bare filename heuristic matches are untrusted soft recall (`source='filename'`), NEVER hard trusted!
            for eid, matched_nm in _match_registry_entities(Path(rel).stem, registry, allow_short_numeric=False):
                conn.execute(
                    "INSERT OR IGNORE INTO asset_entities (sha256, entity_id, source, confidence, evidence) VALUES (?, ?, 'filename', 0.6, ?)",
                    (sha, eid, f"filename soft match {matched_nm!r} in {Path(rel).name}"),
                )
            _sync_asset_fts(conn, sha)
            if scope and scope.strip():
                conn.execute(
                    "INSERT OR IGNORE INTO asset_scopes (sha256, scope) VALUES (?, ?)",
                    (sha, scope.strip()),
                )
            ingested += 1
        conn.commit()
    finally:
        conn.close()

    return make_report(
        "library_db",
        "passed",
        metrics={
            "action": "ingest-assets",
            "ingested": ingested,
            "skipped_cloud_placeholders": skipped_cloud,
            "burst_folded": burst_folded,
        },
    )


def ingest_pptx_archive(
    db_path: str | Path,
    pptx_path: str | Path,
    genre: str,
    curate_pages: list[int] | None = None,
    entities_path: str | Path | None = None,
    source_kind: str = "external_ref",
    parent_deck_sha: str | None = None,
    exclude_trust_upgrade_shas: set[str] | None = None,
) -> dict[str, Any]:
    """Ingest a PPTX into archive_decks, extract ppt/media/* with slide-title pptx_context into assets,
    and optionally map curated exemplar pages into archetype parameter space."""
    canon_genre = normalize_genre(genre, strict=True)
    p = Path(pptx_path).resolve()
    rep = dissect_pptx(p)
    if rep["status"] != "passed":
        return make_report("library_db", "failed", problems=rep["problems"])
    prof = rep["profile"]
    deck_sha = prof["source_sha256"]
    registry, _ = _load_entities_config(entities_path)

    # Derive Theme DNA tokens
    thm = prof.get("declared_identity", {}).get("theme", {})
    theme_tokens = {
        "color_scheme": thm.get("color_scheme") or {},
        "font_scheme": thm.get("font_scheme") or {},
        "observed_fonts_ea": prof.get("observed_identity", {}).get("top_ea_fonts", [])[:3],
        "font_size_ladder_pt": prof.get("observed_identity", {}).get("font_size_ladder_pt", [])[:6],
    }

    dbp = Path(db_path)
    media_out_dir = dbp.parent / "extracted_media"
    media_out_dir.mkdir(parents=True, exist_ok=True)
    conn = _open_db(dbp)
    media_ingested = 0
    curated_saved = 0

    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO archive_decks
                (deck_sha256, title, genre, source_kind, source_path, theme_tokens_json, parent_deck_sha)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (deck_sha, p.stem, canon_genre, source_kind, str(p), json.dumps(theme_tokens, ensure_ascii=False), parent_deck_sha),
        )

        with zipfile.ZipFile(p, "r") as z:
            slides_list, _ = ordered_slides(z)
            fps = slide_fingerprints(z, slides_list)
            fp_by_page = {i: fp for i, fp in enumerate(fps, 1)}
            z_names = set(z.namelist())

            for sl in prof.get("slides", []):
                pnum = int(sl["page"])
                # Collect human-authored slide title strictly from title placeholder OR largest-font text shape (NEVER deck filename!)
                text_layers = [
                    ly for ly in sl.get("visual_layers", [])
                    if ly.get("kind") == "text_shape" and (ly.get("full_text") or ly.get("text_preview"))
                ]
                title_layers = [ly for ly in text_layers if ly.get("placeholder") in ("title", "ctrTitle")]
                if title_layers:
                    primary_title = " ".join(str(ly.get("full_text") or ly.get("text_preview") or "") for ly in title_layers).strip()
                elif text_layers:
                    best_ly = max(text_layers, key=lambda ly: max(ly.get("font_sizes_pt") or [0.0]))
                    primary_title = str(best_ly.get("full_text") or best_ly.get("text_preview") or "").strip()
                else:
                    primary_title = ""
                slide_texts = [
                    str(ly.get("full_text") or ly.get("text_preview") or "")
                    for ly in sl.get("visual_layers", [])
                    if ly.get("text_preview")
                ]
                ctx_text = " ".join(slide_texts[:4]).strip()
                # Match entities ONLY against slide primary_title; if >=2 entities on one slide (comparison), skip hard binding!
                title_ent_hits = _match_registry_entities(primary_title, registry, allow_short_numeric=False)
                if len({eid for eid, _ in title_ent_hits}) > 1:
                    title_ent_hits = []

                # Unpack slide media into library assets with trusted `pptx_context` source (including grouped pics!)
                if not sl.get("raster_slide_only"):
                    for ly in sl.get("visual_layers", []):
                        if ly.get("kind") != "pic":
                            continue
                        # Skip full-canvas baked slide backgrounds (Track B2 atmosphere layers, cover wallpapers)
                        # so they never pollute the foreground photo library!
                        ly_name = str(ly.get("name") or "").lower()
                        ly_bbox = ly.get("bbox")
                        if ly_name.startswith("background") or (
                            isinstance(ly_bbox, list) and len(ly_bbox) == 4
                            and float(ly_bbox[2]) >= 0.92 and float(ly_bbox[3]) >= 0.92
                        ):
                            continue
                        mpath = ly.get("media")
                        if not mpath or mpath not in z_names:
                            continue
                        ext = Path(mpath).suffix.lower()
                        if ext not in IMAGE_EXTS:
                            continue
                        raw = z.read(mpath)
                        msha = hashlib.sha256(raw).hexdigest()
                        try:
                            with Image.open(io.BytesIO(raw)) as im:
                                w, h = im.size
                                if w < 120 or h < 120:
                                    continue
                                dhash = _compute_dhash(im)
                                sharp = _compute_sharpness(im)
                                chist = _compute_color_hist(im)
                        except Exception:
                            continue
                        dst = media_out_dir / f"{msha[:12]}{ext}"
                        if not dst.is_file():
                            dst.write_bytes(raw)
                        bigrams = _cjk_bigram_text(f"{primary_title} {ctx_text}")
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO assets
                                (sha256, root_alias, rel_path, abs_path, ext, width, height, aspect_ratio,
                                 dhash, blur_score, description, cjk_bigrams, color_hist, license, burst_group_id)
                            VALUES (?, 'pptx_context', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'internal_deck', ?)
                            """,
                            (msha, f"{p.stem}/p{pnum}_{dst.name}", str(dst), ext, w, h, round(w / max(1, h), 3),
                             dhash, sharp, ctx_text[:300], bigrams, chist, msha[:12]),
                        )
                        conn.execute(
                            "INSERT OR IGNORE INTO asset_sources (sha256, deck_sha256, page_num) VALUES (?, ?, ?)",
                            (msha, deck_sha, pnum),
                        )
                        # Anti-trust-laundering: NEVER upgrade an image that came from our own generated deck into
                        # trusted `pptx_context` during mark-final! Only NEW images added/swapped by boss earn pptx_context.
                        skip_shas = exclude_trust_upgrade_shas or set()
                        if msha not in skip_shas and msha[:16] not in skip_shas:
                            for eid, matched_nm in title_ent_hits:
                                conn.execute(
                                    "INSERT OR REPLACE INTO asset_entities (sha256, entity_id, source, confidence, evidence) VALUES (?, ?, 'pptx_context', 0.92, ?)",
                                    (msha, eid, f"{p.name}:p{pnum} title matched {matched_nm!r}"),
                                )
                        _sync_asset_fts(conn, msha)
                        media_ingested += 1

                # Save curated exemplar pages mapped to archetype parameter space!
                if curate_pages and pnum in curate_pages:
                    raw_pt = sl.get("inferred_page_type", "generic_content")
                    is_ref_only = 1 if sl.get("raster_slide_only") else 0
                    try:
                        canon_intent = normalize_intent(raw_pt, strict=True)
                        arch, var = intent_to_archetype(canon_intent)
                    except ValueError:
                        canon_intent, arch, var = "metrics", "metrics", "kpi_row"
                        is_ref_only = 1

                    params: dict[str, Any] = {"variant": var}
                    if arch == "evidence_media":
                        for ly in sl.get("visual_layers", []):
                            if ly.get("kind") == "pic" and ly.get("bbox"):
                                params["media_ratio"] = round(float(ly["bbox"][2]), 2)
                                params["media_side"] = "left" if float(ly["bbox"][0]) < 0.4 else "right"
                                break

                    suid = f"{deck_sha[:16]}:{pnum}"
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO archive_pages
                            (slide_uid, deck_sha256, page_num, intent, archetype, params_json, reference_only, slide_fingerprint)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (suid, deck_sha, pnum, canon_intent, arch, json.dumps(params, ensure_ascii=False), is_ref_only, fp_by_page.get(pnum)),
                    )
                    curated_saved += 1
        conn.commit()
    finally:
        conn.close()

    return make_report(
        "library_db",
        "passed",
        metrics={
            "action": "ingest-pptx",
            "deck_sha256": deck_sha,
            "genre": canon_genre,
            "pptx_context_media_ingested": media_ingested,
            "curated_pages_saved": curated_saved,
        },
    )


def asset_feedback_context(
    *,
    entity_id: str | None = None,
    genre: str | None = None,
    query: str | None = None,
    raw_context_key: str | None = None,
) -> dict[str, Any]:
    """Build deterministic single-scope write_key and hierarchical read_keys for asset feedback."""
    ent = str(entity_id or "").strip()
    if len(ent) > 128:
        raise ValueError("entity_id exceeds 128 characters")
    canon_genre = normalize_genre(str(genre), strict=True) if (genre or "").strip() else ""
    norm_q = _cjk_bigram_text(str(query or "")).strip()
    if len(norm_q) > 128:
        norm_q = norm_q[:128].strip()
    raw_ck = str(raw_context_key or "").strip()
    if len(raw_ck) > 128:
        raise ValueError("context_key exceeds 128 characters")

    if raw_ck:
        write_key = raw_ck
        write_scope = (
            "entity" if raw_ck.startswith("e:") else
            "genre" if raw_ck.startswith("g:") else
            "query" if raw_ck.startswith("q:") else
            "global" if raw_ck == "*" else "legacy"
        )
    elif ent:
        write_key = f"e:{ent}"
        write_scope = "entity"
    elif norm_q:
        write_key = f"q:{norm_q}"
        write_scope = "query"
    elif canon_genre:
        write_key = f"g:{canon_genre}"
        write_scope = "genre"
    else:
        write_key = "*"
        write_scope = "global"

    scopes: dict[str, list[str]] = {}
    if ent:
        scopes["entity"] = [f"e:{ent}", ent]
    if canon_genre:
        scopes["genre"] = [f"g:{canon_genre}"]
    if norm_q:
        q_keys = [f"q:{norm_q}"]
        legacy_q = norm_q[:60]
        if legacy_q and legacy_q not in q_keys:
            q_keys.append(legacy_q)
        scopes["query"] = q_keys
    scopes["global"] = ["*"]

    read_keys = list(dict.fromkeys(k for ks in scopes.values() for k in ks))
    return {
        "entity_id": ent or None,
        "genre": canon_genre or None,
        "write_key": write_key,
        "write_scope": write_scope,
        "read_keys": read_keys,
        "scope_keys": scopes,
    }


def query_assets_db(
    db_path: str | Path,
    query: str = "",
    require_entity: str | None = None,
    aspect: str | None = None,
    min_width: int = 0,
    min_height: int = 0,
    min_blur_score: float = 0.0,
    used_shas: set[str] | None = None,
    top_k: int = 6,
    genre: str | None = None,
    scope: str | None = None,
    allow_scopes: list[str] | None = None,
) -> dict[str, Any]:
    """Trusted-source hard entity filter + CJK bigram FTS5 soft recall + sharpness/aspect ranking."""
    if not (query or "").strip() and not (require_entity or "").strip():
        return make_report(
            "library_db",
            "missing_asset",
            metrics={"action": "query-assets", "candidates_found": 0, "reason": "empty query and require_entity"},
            candidates=[],
        )

    conn = _open_db(Path(db_path))
    trusted = trusted_entity_sources()
    used_shas = used_shas or set()
    target_aspect = _parse_aspect_ratio(aspect) if aspect else None
    rejected_missing_file = 0
    rejected_blurry = 0

    try:
        # 1. Hard entity filter ONLY on trusted sources (vlm/visual_knn/filename NEVER pass!)
        allowed_shas: set[str] | None = None
        if require_entity:
            placeholders = ",".join("?" for _ in trusted)
            rows = conn.execute(
                f"SELECT DISTINCT sha256 FROM asset_entities WHERE entity_id = ? AND source IN ({placeholders})",
                [require_entity, *sorted(trusted)],
            ).fetchall()
            allowed_shas = {r["sha256"] for r in rows}
            if not allowed_shas:
                return make_report(
                    "library_db",
                    "missing_asset",
                    metrics={"action": "query-assets", "require_entity": require_entity, "candidates_found": 0},
                    candidates=[],
                )

        # 2. Optional CJK-bigram FTS5 soft recall
        fts_ranks: dict[str, int] = {}
        if query.strip():
            q_terms = _cjk_bigram_text(query).split()
            if q_terms:
                fts_q = " OR ".join(f'"{t}"' for t in dict.fromkeys(q_terms))
                rows = conn.execute(
                    "SELECT sha256 FROM assets_fts WHERE assets_fts MATCH ? ORDER BY bm25(assets_fts) LIMIT 60",
                    (fts_q,),
                ).fetchall()
                for rank_idx, r in enumerate(rows):
                    fts_ranks[r["sha256"]] = rank_idx

        # 3. Fetch candidate rows & collapse burst_group_id (keep sharpest best-aspect rep, non-destructive!)
        if scope and scope.strip():
            valid_scopes = sorted({scope.strip(), "brand_shared", *(s.strip() for s in (allow_scopes or []) if s and s.strip())})
            sph = ",".join("?" for _ in valid_scopes)
            srows = conn.execute(
                f"SELECT DISTINCT sha256 FROM asset_scopes WHERE scope IN ({sph})",
                valid_scopes,
            ).fetchall()
            scoped_shas = {r["sha256"] for r in srows}
            if allowed_shas is not None:
                allowed_shas = allowed_shas & scoped_shas
            else:
                allowed_shas = scoped_shas
            if not allowed_shas:
                return make_report(
                    "library_db",
                    "missing_asset",
                    metrics={"action": "query-assets", "scope": scope.strip(), "candidates_found": 0},
                    candidates=[],
                )
        if allowed_shas is not None:
            if fts_ranks and not require_entity:
                matched = allowed_shas & set(fts_ranks)
                if not matched:
                    rows = []
                else:
                    ph = ",".join("?" for _ in matched)
                    rows = conn.execute(f"SELECT * FROM assets WHERE sha256 IN ({ph})", list(matched)).fetchall()
            else:
                ph = ",".join("?" for _ in allowed_shas)
                rows = conn.execute(f"SELECT * FROM assets WHERE sha256 IN ({ph})", list(allowed_shas)).fetchall()
        elif fts_ranks:
            ph = ",".join("?" for _ in fts_ranks)
            rows = conn.execute(f"SELECT * FROM assets WHERE sha256 IN ({ph})", list(fts_ranks)).fetchall()
        else:
            rows = []

        # Load hierarchical bounded feedback ranking signals (ONLY adjusts score, NEVER upgrades entity trust!)
        fb_ctx = asset_feedback_context(entity_id=require_entity, genre=genre, query=query)
        fb_ctx_keys = fb_ctx["read_keys"]
        fb_deltas: dict[str, float] = {}
        fb_scopes_map: dict[str, list[str]] = {}
        if fb_ctx_keys:
            fph = ",".join("?" for _ in fb_ctx_keys)
            fb_rows = conn.execute(
                f"SELECT sha256, context_key, picked_count, rejected_count FROM asset_feedback WHERE context_key IN ({fph})",
                fb_ctx_keys,
            ).fetchall()
            key_to_scope: dict[str, str] = {}
            for sc_name in ("entity", "genre", "query", "global"):
                for k in fb_ctx["scope_keys"].get(sc_name, []):
                    key_to_scope.setdefault(k, sc_name)
            per_sha_scope: dict[str, dict[str, list[float]]] = {}
            for fr in fb_rows:
                sc_name = key_to_scope.get(fr["context_key"])
                if not sc_name:
                    continue
                bucket = per_sha_scope.setdefault(fr["sha256"], {}).setdefault(sc_name, [0.0, 0.0])
                bucket[0] += float(fr["picked_count"] or 0)
                bucket[1] += float(fr["rejected_count"] or 0)
            scope_cfg = {
                "entity": (1.0, -24.0, 12.0),
                "genre": (0.5, -12.0, 6.0),
                "query": (0.5, -12.0, 6.0),
                "global": (0.25, -6.0, 3.0),
            }
            for sha_k, sc_dict in per_sha_scope.items():
                total_d = 0.0
                ent_d = 0.0
                active_scopes: list[str] = []
                for sc_name in ("entity", "genre", "query", "global"):
                    if sc_name not in sc_dict:
                        continue
                    pc, rc = sc_dict[sc_name]
                    weight, lo, hi = scope_cfg[sc_name]
                    raw_d = (pc * 4.0 - rc * 12.0) * weight
                    clamped = max(lo, min(hi, raw_d))
                    if abs(clamped) > 1e-6:
                        active_scopes.append(sc_name)
                    if sc_name == "entity":
                        ent_d = clamped
                    total_d += clamped
                # An explicit negative signal on the requested entity cannot be flipped positive by lower scopes
                if ent_d < 0.0 and total_d > 0.0:
                    total_d = 0.0
                fb_deltas[sha_k] = max(-24.0, min(12.0, total_d))
                fb_scopes_map[sha_k] = active_scopes

        scored: list[tuple[float, dict[str, Any]]] = []
        seen_burst: set[str] = set()
        for r in rows:
            # Skip stale/deleted files so contact sheet numbering NEVER drifts from candidates!
            if not Path(r["abs_path"]).is_file():
                rejected_missing_file += 1
                continue
            if (min_width and r["width"] < min_width) or (min_height and r["height"] < min_height):
                continue
            if min_blur_score > 0.0 and float(r["blur_score"] or 0.0) < min_blur_score:
                rejected_blurry += 1
                continue
            score = 50.0
            if r["sha256"] in fts_ranks:
                score += max(0.0, 30.0 - fts_ranks[r["sha256"]] * 1.5)
            elif query.strip() and allowed_shas is None:
                continue
            if target_aspect and r["aspect_ratio"]:
                score += max(0.0, 15.0 - abs(float(r["aspect_ratio"]) - target_aspect) * 12.0)
            score += min(10.0, float(r["blur_score"] or 0.0) / 80.0)
            fb_d = fb_deltas.get(r["sha256"], 0.0)
            score += fb_d
            if r["sha256"] in used_shas:
                score -= 25.0  # Demote already-used asset within same deck
            item_d = dict(r)
            item_d["entity_verified"] = allowed_shas is not None
            item_d["feedback_delta"] = round(fb_d, 2)
            item_d["feedback_scopes"] = fb_scopes_map.get(r["sha256"], [])
            scored.append((score, item_d))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        final_cands: list[dict[str, Any]] = []
        for sc, item in scored:
            bg = item.get("burst_group_id") or item["sha256"]
            if bg in seen_burst:
                continue
            seen_burst.add(bg)
            item["score"] = round(sc, 2)
            final_cands.append(item)
            if len(final_cands) >= top_k:
                break
    finally:
        conn.close()

    status = "passed" if final_cands else "missing_asset"
    return make_report(
        "library_db",
        status,
        metrics={
            "action": "query-assets",
            "candidates_found": len(final_cands),
            "require_entity": require_entity,
            "rejected_missing_file": rejected_missing_file,
            "rejected_blurry": rejected_blurry,
        },
        candidates=final_cands,
    )


def build_contact_sheet(
    image_paths: list[str | Path],
    out_path: str | Path,
    aspect: str = "4:3",
    cols: int = 3,
    title_banner: str = "Pick #1..#N or #0 = ALL UNSUITABLE",
) -> dict[str, Any]:
    """Render slot-cropped contact sheet with CJK-capable header strip (#1..#N) + explicit #0 reject option.
    Preserves strict 1:1 index correspondence with image_paths (missing files draw #k [MISSING], never renumbered!)."""
    target_ratio = _parse_aspect_ratio(aspect)
    cell_w = 360 if cols <= 3 else 220
    cell_h = int(round(cell_w / target_ratio))
    hdr_h = 30
    pad = 12
    banner_h = 40

    all_imgs = [Path(p) for p in image_paths]
    n = len(all_imgs)
    rows = max(1, (n + cols - 1) // cols)
    total_w = cols * (cell_w + pad) + pad
    total_h = banner_h + rows * (cell_h + hdr_h + pad) + pad

    font_banner = _load_cjk_font(15)
    font_label = _load_cjk_font(13)

    canvas = Image.new("RGB", (total_w, total_h), (24, 30, 42))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, total_w, banner_h], fill=(15, 23, 42))
    draw.text((pad, 10), f"[#0 = REJECT ALL]  {title_banner}", fill=(248, 250, 252), font=font_banner)

    index_map: list[dict[str, Any]] = []
    for idx, ipath in enumerate(all_imgs, 1):
        r_i = (idx - 1) // cols
        c_i = (idx - 1) % cols
        x0 = pad + c_i * (cell_w + pad)
        y0 = banner_h + pad + r_i * (cell_h + hdr_h + pad)
        exists = ipath.is_file()
        index_map.append({"pick": idx, "path": str(ipath), "exists": exists})
        draw.rectangle([x0, y0, x0 + cell_w, y0 + hdr_h], fill=(30, 58, 138) if exists else (127, 29, 29))
        if not exists:
            draw.rectangle([x0, y0 + hdr_h, x0 + cell_w, y0 + hdr_h + cell_h], fill=(45, 20, 24))
            draw.text((x0 + 6, y0 + 6), f"#{idx}  [MISSING] {ipath.name[:18]}", fill=(254, 202, 202), font=font_label)
            continue
        try:
            with Image.open(ipath) as raw_im:
                im = ImageOps.exif_transpose(raw_im).convert("RGB")
                ow, oh = im.size
                fitted = ImageOps.fit(im, (cell_w, cell_h), method=Image.Resampling.LANCZOS)
            canvas.paste(fitted, (x0, y0 + hdr_h))
            draw.text((x0 + 6, y0 + 6), f"#{idx}  {ow}x{oh}  {ipath.name[:20]}", fill=(255, 255, 255), font=font_label)
        except Exception:
            draw.text((x0 + 6, y0 + 6), f"#{idx}  [UNREADABLE]", fill=(255, 120, 120), font=font_label)

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dst, format="PNG")
    return make_report(
        "library_db",
        "passed",
        metrics={"action": "contact-sheet", "candidates": n, "aspect": aspect, "output": str(dst)},
        index_map=index_map,
    )


def confirm_entity(
    db_path: str | Path,
    events_path: str | Path,
    entity_id: str,
    shas: list[str],
    evidence: str = "user batch confirmation",
) -> dict[str, Any]:
    conn = _open_db(Path(db_path))
    updated = 0
    missing_shas: list[str] = []
    try:
        for sha in shas:
            exists = conn.execute("SELECT 1 FROM assets WHERE sha256 = ?", (sha,)).fetchone()
            if not exists:
                missing_shas.append(sha)
                continue
            conn.execute(
                "INSERT OR REPLACE INTO asset_entities (sha256, entity_id, source, confidence, evidence) VALUES (?, ?, 'user', 1.0, ?)",
                (sha, entity_id, evidence),
            )
            _sync_asset_fts(conn, sha)
            _append_event(Path(events_path), "entity_confirmed", {"sha256": sha, "entity_id": entity_id, "evidence": evidence})
            updated += 1
        conn.commit()
    finally:
        conn.close()
    if missing_shas:
        return make_report(
            "library_db",
            "failed",
            problems=[f"unknown asset sha256(s): {', '.join(missing_shas)}"],
            metrics={"action": "confirm-entity", "entity_id": entity_id, "confirmed": updated},
        )
    return make_report("library_db", "passed", metrics={"action": "confirm-entity", "entity_id": entity_id, "confirmed": updated})


def tag_batch_vlm(
    db_path: str | Path,
    tags_json_path: str | Path,
) -> dict[str, Any]:
    """Ingest soft VLM descriptions produced by an out-of-band batch script / Hermes cron no-agent job.
    Preserves human-authored `description` (e.g. pptx_context slide titles) and APPENDS VLM bigrams."""
    items = json.loads(Path(tags_json_path).read_text(encoding="utf-8"))
    if isinstance(items, dict):
        items = items.get("tags", [])
    conn = _open_db(Path(db_path))
    updated = 0
    try:
        for it in items:
            sha = str(it.get("sha256") or "")
            desc = str(it.get("description") or "").strip()
            if not sha or not desc:
                continue
            row = conn.execute("SELECT root_alias, rel_path, description, cjk_bigrams FROM assets WHERE sha256 = ?", (sha,)).fetchone()
            if not row:
                continue
            new_bg = _cjk_bigram_text(desc)
            existing_bg = str(row["cjk_bigrams"] or "")
            merged_tokens = list(dict.fromkeys((existing_bg.split() + new_bg.split())))
            conn.execute(
                "UPDATE assets SET vlm_description = ?, cjk_bigrams = ? WHERE sha256 = ?",
                (desc, " ".join(merged_tokens), sha),
            )
            for soft_ent in it.get("suggested_entities") or []:
                conn.execute(
                    "INSERT OR REPLACE INTO asset_entities (sha256, entity_id, source, confidence, evidence) VALUES (?, ?, 'vlm', 0.5, 'batch vlm soft tag')",
                    (sha, str(soft_ent)),
                )
            _sync_asset_fts(conn, sha)
            updated += 1
        conn.commit()
    finally:
        conn.close()
    return make_report("library_db", "passed", metrics={"action": "tag-batch", "updated": updated})


def _apply_asset_feedback(conn, sha, context, outcome, decision_id):
    """Count one human choice once across retries and event replays."""
    if decision_id:
        inserted = conn.execute(
            "INSERT OR IGNORE INTO asset_feedback_decisions (decision_id) VALUES (?)", (decision_id,)
        )
        if not inserted.rowcount:
            return False
    conn.execute(
        """
        INSERT INTO asset_feedback (sha256, context_key, picked_count, rejected_count)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(sha256, context_key) DO UPDATE SET
            picked_count = asset_feedback.picked_count + excluded.picked_count,
            rejected_count = asset_feedback.rejected_count + excluded.rejected_count
        """,
        (sha, context, int(outcome == "picked"), int(outcome == "rejected")),
    )
    return True


def record_asset_feedback(
    db_path: str | Path,
    events_path: str | Path | None,
    sha256: str,
    context_key: str | None = None,
    outcome: str = "picked",
    *,
    entity_id: str | None = None,
    genre: str | None = None,
    query: str | None = None,
    log_event: bool = True,
    decision_id: str | None = None,
) -> dict[str, Any]:
    """Record contact-sheet pick (#1..#N), rejection (#0), or boss swap as a ranking-only feedback signal.
    NEVER upgrades entity trust or auto-binding."""
    if outcome not in ("picked", "rejected"):
        return make_report("library_db", "failed", problems=[f"outcome must be picked|rejected, got {outcome!r}"])
    ctx = asset_feedback_context(
        entity_id=entity_id,
        genre=genre,
        query=query,
        raw_context_key=context_key if not (entity_id or genre or query) else None,
    )
    ck = ctx["write_key"]
    conn = _open_db(Path(db_path))
    try:
        recorded = _apply_asset_feedback(conn, sha256, ck, outcome, decision_id)
        conn.commit()
    finally:
        conn.close()
    if recorded and log_event and events_path is not None:
        ev_type = "asset_picked" if outcome == "picked" else "asset_rejected"
        _append_event(Path(events_path), ev_type, {"sha256": sha256, "context_key": ck, "decision_id": decision_id})
    return make_report("library_db", "passed", metrics={"action": "record-feedback", "sha256": sha256,
                       "context_key": ck, "scope": ctx["write_scope"], "outcome": outcome, "recorded": recorded})


def query_archive_exemplars(
    db_path: str | Path,
    genre: str,
    intent: str | None = None,
    top_k: int = 3,
) -> dict[str, Any]:
    canon_genre = normalize_genre(genre, strict=True)
    canon_intent = normalize_intent(intent, strict=True) if intent else None
    conn = _open_db(Path(db_path))
    try:
        if canon_intent:
            rows = conn.execute(
                """
                SELECT p.*, d.title, d.genre, d.source_kind, d.theme_tokens_json
                FROM archive_pages p JOIN archive_decks d ON p.deck_sha256 = d.deck_sha256
                WHERE d.genre = ? AND p.intent = ? AND p.reference_only = 0
                ORDER BY CASE WHEN d.source_kind='boss_approved' THEN 0 ELSE 1 END, p.rowid DESC
                LIMIT ?
                """,
                (canon_genre, canon_intent, top_k),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT p.*, d.title, d.genre, d.source_kind, d.theme_tokens_json
                FROM archive_pages p JOIN archive_decks d ON p.deck_sha256 = d.deck_sha256
                WHERE d.genre = ? AND p.reference_only = 0
                ORDER BY CASE WHEN d.source_kind='boss_approved' THEN 0 ELSE 1 END, p.rowid DESC
                LIMIT ?
                """,
                (canon_genre, top_k),
            ).fetchall()
        exemplars = [
            {
                "slide_uid": r["slide_uid"],
                "deck_title": r["title"],
                "page_num": r["page_num"],
                "intent": r["intent"],
                "archetype": r["archetype"],
                "params": json.loads(r["params_json"]),
            }
            for r in rows
        ]
    finally:
        conn.close()
    return make_report(
        "library_db",
        "passed",
        metrics={"action": "query-archive", "genre": canon_genre, "intent": canon_intent, "exemplars_found": len(exemplars)},
        exemplars=exemplars,
    )


def forget_deck(
    db_path: str | Path,
    events_path: str | Path | None,
    deck_sha256: str,
    *,
    log_event: bool = True,
) -> dict[str, Any]:
    """Full cascade-delete of a deck: archive_decks, archive_pages, asset_sources, orphaned pptx_context
    asset_entities/assets/assets_fts, and extracted_media files on disk."""
    dbp = Path(db_path)
    media_root = (dbp.parent / "extracted_media").resolve()
    conn = _open_db(dbp)
    assets_deleted = 0
    files_unlinked = 0
    try:
        affected_shas = [
            r["sha256"]
            for r in conn.execute("SELECT DISTINCT sha256 FROM asset_sources WHERE deck_sha256 = ?", (deck_sha256,)).fetchall()
        ]
        conn.execute("DELETE FROM asset_sources WHERE deck_sha256 = ?", (deck_sha256,))
        p_del = conn.execute("DELETE FROM archive_pages WHERE deck_sha256 = ?", (deck_sha256,)).rowcount
        d_del = conn.execute("DELETE FROM archive_decks WHERE deck_sha256 = ?", (deck_sha256,)).rowcount

        for sha in affected_shas:
            still_ref = conn.execute("SELECT 1 FROM asset_sources WHERE sha256 = ? LIMIT 1", (sha,)).fetchone()
            if still_ref:
                continue
            conn.execute("DELETE FROM asset_entities WHERE sha256 = ? AND source = 'pptx_context'", (sha,))
            arow = conn.execute("SELECT root_alias, abs_path FROM assets WHERE sha256 = ?", (sha,)).fetchone()
            if arow and arow["root_alias"] == "pptx_context":
                conn.execute("DELETE FROM asset_entities WHERE sha256 = ?", (sha,))
                conn.execute("DELETE FROM assets_fts WHERE sha256 = ?", (sha,))
                conn.execute("DELETE FROM assets WHERE sha256 = ?", (sha,))
                assets_deleted += 1
                try:
                    fp = Path(arow["abs_path"]).resolve()
                    fp.relative_to(media_root)
                    if fp.is_file():
                        fp.unlink(missing_ok=True)
                        files_unlinked += 1
                except Exception:
                    pass
            else:
                _sync_asset_fts(conn, sha)
        conn.commit()
    finally:
        conn.close()

    if d_del == 0 and p_del == 0 and not affected_shas:
        return make_report(
            "library_db",
            "failed",
            problems=[f"deck_sha256 not found: {deck_sha256}"],
            metrics={"action": "forget-deck", "decks_deleted": 0, "pages_deleted": 0, "assets_deleted": 0},
        )
    if log_event and events_path is not None:
        _append_event(Path(events_path), "deck_deleted", {"deck_sha256": deck_sha256})
    return make_report(
        "library_db",
        "passed",
        metrics={
            "action": "forget-deck",
            "decks_deleted": d_del,
            "pages_deleted": p_del,
            "assets_deleted": assets_deleted,
            "files_unlinked": files_unlinked,
        },
    )


def index_outline_outcome(conn, event):
    conn.execute("INSERT OR REPLACE INTO outline_outcomes VALUES (?,?,?)",
                 (event["generated_sha256"],event["finalized_sha256"],json.dumps(event["signals"], ensure_ascii=False)))


def record_outline_outcome(db, events, payload):
    event = _append_event(Path(events), "outline_outcome", payload)
    conn = _open_db(Path(db))
    try:
        index_outline_outcome(conn, event)
        conn.commit()
    finally:
        conn.close()


def rebuild_from_events(db_path: str | Path, events_path: str | Path) -> dict[str, Any]:
    """Replay human decision events (entity_confirmed, asset_picked/rejected, template_*, deck_deleted) from events.jsonl."""
    ep = Path(events_path)
    if not ep.is_file():
        return make_report("library_db", "failed", problems=[f"events.jsonl not found: {ep}"])
    conn = _open_db(Path(db_path))
    replayed_confirms = 0
    replayed_feedback = 0
    replayed_templates = 0
    replayed_deletes = 0
    try:
        conn.execute("DELETE FROM outline_outcomes")
        conn.execute("DELETE FROM asset_feedback")
        conn.execute("DELETE FROM asset_feedback_decisions")
        from template_store import _ensure_template_table
        _ensure_template_table(conn)
        conn.execute("DELETE FROM html_templates")
        lines = [ln.strip() for ln in ep.read_text(encoding="utf-8").splitlines() if ln.strip()]
        for ln in lines:
            ev = json.loads(ln)
            et = ev.get("type")
            if et == "entity_confirmed":
                sha = str(ev.get("sha256") or "")
                eid = str(ev.get("entity_id") or "")
                if sha and eid and conn.execute("SELECT 1 FROM assets WHERE sha256 = ?", (sha,)).fetchone():
                    conn.execute(
                        "INSERT OR REPLACE INTO asset_entities (sha256, entity_id, source, confidence, evidence) VALUES (?, ?, 'user', 1.0, ?)",
                        (sha, eid, str(ev.get("evidence") or "replayed from events.jsonl")),
                    )
                    _sync_asset_fts(conn, sha)
                    replayed_confirms += 1
            elif et in ("asset_picked", "asset_rejected"):
                sha = str(ev.get("sha256") or "")
                ck = str(ev.get("context_key") or "*")
                if sha:
                    outcome = "picked" if et == "asset_picked" else "rejected"
                    replayed_feedback += int(_apply_asset_feedback(conn, sha, ck, outcome, ev.get("decision_id")))
            elif et == "outline_outcome":
                index_outline_outcome(conn, ev)
            elif et == "style_profile_saved":
                from style_profile import index_profile, profile_path
                profile = ev["profile"]
                index_profile(conn, profile)
                write_json(profile_path(Path(db_path).parent, profile["id"]), profile)
            elif et == "template_saved":
                tid = str(ev.get("tpl_id") or "")
                hpath = str(ev.get("html_path") or "")
                if tid and hpath and Path(hpath).is_file():
                    conn.execute(
                        """
                        INSERT INTO html_templates
                            (tpl_id, name, genre, intent, html_path, preview_path, fact_slots_json, asset_slots_json,
                             source_deck_sha, kept_count, edited_count, status, created_at, structure_fp)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'active', ?, ?)
                        ON CONFLICT(tpl_id) DO UPDATE SET
                            kept_count = html_templates.kept_count + excluded.kept_count,
                            name=excluded.name, html_path=excluded.html_path, structure_fp=excluded.structure_fp,
                            preview_path=COALESCE(NULLIF(excluded.preview_path,''),html_templates.preview_path),
                            fact_slots_json=excluded.fact_slots_json, asset_slots_json=excluded.asset_slots_json,
                            source_deck_sha=excluded.source_deck_sha,
                            status = 'active'
                        """,
                        (
                            tid,
                            str(ev.get("name") or tid),
                            str(ev.get("genre") or "executive_report"),
                            str(ev.get("intent") or "metrics"),
                            hpath,
                            str(ev.get("preview_path") or ""),
                            json.dumps(ev.get("fact_slots") or [], ensure_ascii=False),
                            json.dumps(ev.get("asset_slots") or [], ensure_ascii=False),
                            str(ev.get("source_deck_sha") or ""),
                            int(ev.get("initial_kept", 1)),
                            str(ev.get("ts") or ""),
                            json.dumps(ev["structure_fp"]) if "structure_fp" in ev else None,
                        ),
                    )
                    replayed_templates += 1
            elif et == "template_outcome":
                tid = str(ev.get("tpl_id") or "")
                col = "kept_count" if ev.get("kept", True) else "edited_count"
                if tid:
                    conn.execute(f"UPDATE html_templates SET {col} = {col} + 1 WHERE tpl_id = ?", (tid,))
            elif et == "template_retired":
                tid = str(ev.get("tpl_id") or "")
                if tid:
                    conn.execute("UPDATE html_templates SET status = 'retired' WHERE tpl_id = ?", (tid,))
        conn.commit()
    finally:
        conn.close()

    for ln in [x.strip() for x in ep.read_text(encoding="utf-8").splitlines() if x.strip()]:
        ev = json.loads(ln)
        if ev.get("type") == "deck_deleted" and ev.get("deck_sha256"):
            res = forget_deck(db_path, None, str(ev["deck_sha256"]), log_event=False)
            if res["status"] == "passed":
                replayed_deletes += 1

    return make_report(
        "library_db",
        "passed",
        metrics={
            "action": "rebuild",
            "replayed_entity_confirms": replayed_confirms,
            "replayed_feedback": replayed_feedback,
            "replayed_templates": replayed_templates,
            "replayed_deck_deletes": replayed_deletes,
        },
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ia = sub.add_parser("ingest-assets", help="Scan local photo folder into library.sqlite")
    p_ia.add_argument("--db", required=True)
    p_ia.add_argument("--root", required=True)
    p_ia.add_argument("--alias", default="default")
    p_ia.add_argument("--entities", help="Optional entities.json registry")

    p_ip = sub.add_parser("ingest-pptx", help="Ingest PPTX Theme DNA, pptx_context media, and optional curated pages")
    p_ip.add_argument("--db", required=True)
    p_ip.add_argument("pptx")
    p_ip.add_argument("--genre", required=True)
    p_ip.add_argument("--curate-pages", help="Comma-separated 1-based page numbers to save as exemplars")
    p_ip.add_argument("--entities", help="Optional entities.json registry")
    p_ip.add_argument("--source-kind", default="external_ref")

    p_qa = sub.add_parser("query-assets", help="Entity-first + CJK-bigram FTS5 asset query")
    p_qa.add_argument("--db", required=True)
    p_qa.add_argument("--query", default="")
    p_qa.add_argument("--require-entity")
    p_qa.add_argument("--aspect")
    p_qa.add_argument("--min-width", type=int, default=0)
    p_qa.add_argument("--min-height", type=int, default=0)
    p_qa.add_argument("--min-blur", type=float, default=0.0)
    p_qa.add_argument("--top", type=int, default=6)

    p_cs = sub.add_parser("contact-sheet", help="Build slot-cropped numbered contact sheet with #0 reject")
    p_cs.add_argument("--images", required=True, help="Comma-separated image paths")
    p_cs.add_argument("-o", "--output", required=True)
    p_cs.add_argument("--aspect", default="4:3")
    p_cs.add_argument("--cols", type=int, default=3)

    p_ce = sub.add_parser("confirm-entity", help="Record user-certified entity binding into events.jsonl + library.sqlite")
    p_ce.add_argument("--db", required=True)
    p_ce.add_argument("--events", required=True)
    p_ce.add_argument("--entity", required=True)
    p_ce.add_argument("--shas", required=True, help="Comma-separated asset SHA-256s")

    p_tb = sub.add_parser("tag-batch", help="Load out-of-band VLM soft tags JSON into library.sqlite")
    p_tb.add_argument("--db", required=True)
    p_tb.add_argument("tags_json")

    p_qr = sub.add_parser("query-archive", help="Recall curated archetype exemplars by genre & intent")
    p_qr.add_argument("--db", required=True)
    p_qr.add_argument("--genre", required=True)
    p_qr.add_argument("--intent")
    p_qr.add_argument("--top", type=int, default=3)

    p_fg = sub.add_parser("forget-deck", help="Cascade-delete an archived deck + its orphaned pptx_context media")
    p_fg.add_argument("--db", required=True)
    p_fg.add_argument("--events", required=True)
    p_fg.add_argument("--deck-sha", required=True)

    p_rb = sub.add_parser("rebuild", help="Replay entity_confirmed, feedback, template & deck_deleted events from events.jsonl")
    p_rb.add_argument("--db", required=True)
    p_rb.add_argument("--events", required=True)

    p_fb = sub.add_parser("record-feedback", help="Record bounded picked/rejected ranking signal for an asset")
    p_fb.add_argument("--db", required=True)
    p_fb.add_argument("--events")
    p_fb.add_argument("--sha", required=True)
    p_fb.add_argument("--context", default="*")
    p_fb.add_argument("--outcome", choices=("picked", "rejected"), required=True)

    args = ap.parse_args()
    try:
        if args.cmd == "ingest-assets":
            report = ingest_assets_dir(args.db, args.root, root_alias=args.alias, entities_path=args.entities)
        elif args.cmd == "ingest-pptx":
            cpages = [int(x.strip()) for x in args.curate_pages.split(",") if x.strip()] if args.curate_pages else None
            report = ingest_pptx_archive(args.db, args.pptx, args.genre, curate_pages=cpages, entities_path=args.entities, source_kind=args.source_kind)
        elif args.cmd == "query-assets":
            report = query_assets_db(
                args.db, query=args.query, require_entity=args.require_entity, aspect=args.aspect,
                min_width=args.min_width, min_height=args.min_height, min_blur_score=args.min_blur, top_k=args.top,
            )
        elif args.cmd == "contact-sheet":
            imgs = [x.strip() for x in args.images.split(",") if x.strip()]
            report = build_contact_sheet(imgs, args.output, aspect=args.aspect, cols=args.cols)
        elif args.cmd == "confirm-entity":
            shas = [x.strip() for x in args.shas.split(",") if x.strip()]
            report = confirm_entity(args.db, args.events, args.entity, shas)
        elif args.cmd == "tag-batch":
            report = tag_batch_vlm(args.db, args.tags_json)
        elif args.cmd == "query-archive":
            report = query_archive_exemplars(args.db, args.genre, intent=args.intent, top_k=args.top)
        elif args.cmd == "rebuild":
            report = rebuild_from_events(args.db, args.events)
        elif args.cmd == "record-feedback":
            report = record_asset_feedback(args.db, args.events, args.sha, args.context, outcome=args.outcome)
        else:
            report = forget_deck(args.db, args.events, args.deck_sha)
    except Exception as exc:
        report = make_report("library_db", "error", problems=[str(exc)])
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(EXIT_ERROR)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] in ("passed", "missing_asset"):
        raise SystemExit(EXIT_PASSED)
    if report["status"] == "error":
        raise SystemExit(EXIT_ERROR)
    raise SystemExit(EXIT_FAILED)


if __name__ == "__main__":
    main()

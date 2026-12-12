#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local-first asset discovery, entity-anchored ranking, and provenance gate (v3).

Designed for Hermes Agent with zero background daemons and zero cloud lock-in:
  index   Lazily scan local asset folders into a SHA-256 cached JSON index
  search  Find existing local images (and optional PDF figures) using hard
          entity/model filtering BEFORE aspect-ratio & pixel ranking; returns
          honest `missing_asset` on miss (never hallucinating real-world photos)
  verify  Enforce `assets.json` provenance DAG (blocks AI-generated real-world
          entities, requires `parent_sha256` on derived edits, checks SHA & size)

Exit codes: 0=passed, 1=failed, 2=error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import (  # noqa: E402
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_PASSED,
    make_report,
    write_json,
)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".svg"}
DEFAULT_ICONS_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"
VALID_ASSET_KINDS = {"supplied", "pdf_crop", "icon", "derived", "generated"}
VALID_SUBJECT_TYPES = {"real_world_entity", "conceptual_diagram"}

# Compact bidirectional Chinese <-> English concept aliases so Chinese queries match English filenames/icons
CONCEPT_ALIASES: dict[str, tuple[str, ...]] = {
    "芯片": ("chip", "soc", "die", "silicon", "processor"),
    "封装": ("package", "packaging", "cowos", "substrate", "cross-section"),
    "截面": ("cross-section", "section", "cutaway", "profile"),
    "算力": ("gpu", "compute", "cluster", "server", "cpu"),
    "工厂": ("factory", "fab", "plant", "manufacturing"),
    "产线": ("line", "production", "assembly", "factory"),
    "团队": ("team", "portrait", "people", "staff"),
    "产品": ("product", "device", "hardware", "unit"),
    "架构": ("architecture", "arch", "topology", "diagram"),
    "安全": ("security", "shield", "lock", "guard"),
    "增长": ("growth", "trend", "chart", "revenue"),
    "数据": ("data", "analytics", "database", "metric"),
    "雷达": ("radar", "spider", "quadrant"),
    "实验": ("experiment", "lab", "microscope", "result"),
}


def _expand_tokens(text: str) -> set[str]:
    low = (text or "").lower()
    raw_words = [t for t in re.split(r"[\s_\-/.,;:()（）【】\[\]、，]+", low) if t]
    tokens: set[str] = set(raw_words)
    # Extract CJK runs and 2-char CJK n-grams for substring matching
    for run in re.findall(r"[\u4e00-\u9fff]+", low):
        tokens.add(run)
        if len(run) >= 2:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    # Expand known bidirectional concept aliases
    expanded = set(tokens)
    for zh, en_tuple in CONCEPT_ALIASES.items():
        if zh in low or any(e in tokens for e in en_tuple):
            expanded.add(zh)
            expanded.update(en_tuple)
    return expanded


def _matches_required_anchor(term: str, blob_low: str, item_tokens: set[str]) -> bool:
    """Word/token-boundary match for ASCII alphanumeric anchors (so 'A10' never matches 'A100')."""
    t = term.strip().lower()
    if not t:
        return True
    if re.search(r"[a-z0-9]", t) and not re.search(r"[\u4e00-\u9fff]", t):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", blob_low))
    return (t in blob_low) or (t in item_tokens)


def _parse_aspect(aspect_str: str | None) -> float | None:
    if not aspect_str:
        return None
    s = aspect_str.strip()
    if ":" in s:
        a, b = s.split(":", 1)
        return float(a) / max(1e-6, float(b))
    return float(s)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_image_dims(path: Path) -> tuple[int, int]:
    if path.suffix.lower() == ".svg":
        return 0, 0
    try:
        with Image.open(path) as im:
            return int(im.size[0]), int(im.size[1])
    except Exception:
        return 0, 0


def _load_sidecar_meta(img_path: Path, dir_tags_cache: dict[Path, dict[str, Any]]) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    parent = img_path.parent
    if parent not in dir_tags_cache:
        tags_file = parent / "tags.json"
        if tags_file.is_file():
            try:
                dir_tags_cache[parent] = json.loads(tags_file.read_text(encoding="utf-8"))
            except Exception:
                dir_tags_cache[parent] = {}
        else:
            dir_tags_cache[parent] = {}
    dir_map = dir_tags_cache[parent]
    if img_path.name in dir_map and isinstance(dir_map[img_path.name], dict):
        meta.update(dir_map[img_path.name])
    sidecar = img_path.with_suffix(img_path.suffix + ".meta.json")
    alt_sidecar = img_path.with_suffix(".meta.json")
    for sc in (alt_sidecar, sidecar):
        if sc.is_file():
            try:
                meta.update(json.loads(sc.read_text(encoding="utf-8")))
            except Exception:
                pass
    return meta


def build_asset_index(
    roots: list[str | Path],
    index_path: str | Path | None = None,
) -> dict[str, Any]:
    existing_by_path: dict[str, dict[str, Any]] = {}
    if index_path and Path(index_path).is_file():
        try:
            old = json.loads(Path(index_path).read_text(encoding="utf-8"))
            for item in old.get("items", []):
                existing_by_path[item.get("path", "")] = item
        except Exception:
            pass

    items: list[dict[str, Any]] = []
    dir_tags_cache: dict[Path, dict[str, Any]] = {}
    reused_cache = 0

    for root in roots:
        rpath = Path(root).resolve()
        if not rpath.exists():
            continue
        files = [rpath] if rpath.is_file() else sorted(p for p in rpath.rglob("*") if p.is_file())
        for f in files:
            if f.suffix.lower() not in IMAGE_EXTS:
                continue
            stat = f.stat()
            abs_str = str(f)
            prev = existing_by_path.get(abs_str)
            meta = _load_sidecar_meta(f, dir_tags_cache)
            meta_sig = hashlib.sha256(json.dumps(meta, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest() if meta else ""
            if (
                prev
                and prev.get("mtime_ns") == stat.st_mtime_ns
                and prev.get("size_bytes") == stat.st_size
                and prev.get("meta_sig", "") == meta_sig
            ):
                items.append(prev)
                reused_cache += 1
                continue

            w, h = _read_image_dims(f)
            sha = _file_sha256(f)
            rel_label = str(f.relative_to(rpath)) if rpath.is_dir() else f.name
            aliases = meta.get("aliases") or []
            if isinstance(aliases, str):
                aliases = [aliases]
            search_blob = " ".join(
                [
                    rel_label,
                    str(meta.get("entity") or ""),
                    str(meta.get("description") or ""),
                    " ".join(str(a) for a in aliases),
                ]
            ).strip()
            items.append({
                "path": abs_str,
                "name": f.name,
                "rel_path": rel_label.replace("\\", "/"),
                "ext": f.suffix.lower(),
                "sha256": sha,
                "size_bytes": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
                "meta_sig": meta_sig,
                "width": w,
                "height": h,
                "aspect_ratio": round(w / h, 3) if w > 0 and h > 0 else None,
                "entity": meta.get("entity"),
                "subject_type": meta.get("subject_type", "real_world_entity"),
                "license": meta.get("license", "unknown"),
                "aliases": aliases,
                "description": meta.get("description", ""),
                "search_blob": search_blob,
            })

    index_doc = {
        "roots": [str(Path(r).resolve()) for r in roots],
        "count": len(items),
        "items": items,
    }
    if index_path:
        write_json(index_path, index_doc)

    return make_report(
        "asset_find",
        "passed",
        metrics={
            "action": "index",
            "total_indexed": len(items),
            "cache_hits": reused_cache,
            "index_path": str(index_path) if index_path else None,
        },
        index=index_doc,
    )


def search_assets(
    query: str,
    roots: list[str | Path] | None = None,
    index_path: str | Path | None = None,
    require_terms: list[str] | None = None,
    aspect: str | None = None,
    min_width: int = 0,
    min_height: int = 0,
    top_k: int = 3,
    subject_type: str = "real_world_entity",
    pdf_path: str | Path | None = None,
) -> dict[str, Any]:
    if index_path and Path(index_path).is_file():
        index_doc = json.loads(Path(index_path).read_text(encoding="utf-8"))
        items = index_doc.get("items", [])
    elif roots:
        items = build_asset_index(roots, index_path=index_path)["index"]["items"]
    else:
        items = []

    req = [t.strip().lower() for t in (require_terms or []) if t.strip()]
    q_tokens = _expand_tokens(query)
    target_aspect = _parse_aspect(aspect)

    scored: list[tuple[float, dict[str, Any]]] = []
    rejected_entity = 0
    rejected_size = 0

    for item in items:
        blob_low = str(item.get("search_blob") or item.get("name") or "").lower()
        item_tokens = _expand_tokens(blob_low)

        # HARD FILTER 1: required entity/model anchors MUST match with token boundaries (A10 != A100!)
        if req and not all(_matches_required_anchor(r, blob_low, item_tokens) for r in req):
            rejected_entity += 1
            continue

        # HARD FILTER 2: minimum resolution for raster assets
        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        is_svg = item.get("ext") == ".svg"
        if not is_svg and ((min_width and w < min_width) or (min_height and h < min_height)):
            rejected_size += 1
            continue

        # Token relevance score
        overlap = q_tokens & item_tokens
        if not overlap and not req:
            continue
        exact_hits = sum(1 for tok in re.split(r"[\s,，/]+", query.lower()) if tok and tok in blob_low)
        token_score = len(overlap) * 10.0 + exact_hits * 25.0

        # Aspect ratio closeness bonus (only breaks ties / refines matched entities)
        aspect_bonus = 0.0
        if target_aspect and item.get("aspect_ratio"):
            diff = abs(float(item["aspect_ratio"]) - target_aspect)
            aspect_bonus = max(0.0, 15.0 - diff * 12.0)

        # Mild resolution bonus (capped so resolution NEVER overrides relevance)
        px_bonus = min(8.0, (w * h) / (1920.0 * 1080.0) * 5.0) if (w and h) else (4.0 if is_svg else 0.0)
        total_score = round(token_score + aspect_bonus + px_bonus, 2)

        scored.append((
            total_score,
            {
                "source_kind": "icon" if is_svg else "supplied",
                "path": item["path"],
                "rel_path": item.get("rel_path", item["name"]),
                "sha256": item.get("sha256"),
                "width": w,
                "height": h,
                "aspect_ratio": item.get("aspect_ratio"),
                "license": item.get("license", "unknown"),
                "entity": item.get("entity"),
                "matched_tokens": sorted(overlap)[:10],
                "score": total_score,
            },
        ))

    # Optional Tier-2 PDF figure caption search in the same unified call
    pdf_candidates: list[dict[str, Any]] = []
    if pdf_path and Path(pdf_path).is_file():
        try:
            from pdf_figure import index_pdf_figures

            pdf_rep = index_pdf_figures(pdf_path)
            for fig in pdf_rep.get("figures", []):
                cap_low = str(fig.get("caption") or "").lower()
                cap_tokens = _expand_tokens(cap_low)
                if req and not all(_matches_required_anchor(r, cap_low, cap_tokens) for r in req):
                    continue
                ov = q_tokens & cap_tokens
                if ov or req:
                    pdf_candidates.append({
                        "source_kind": "pdf_figure_candidate",
                        "pdf_path": str(Path(pdf_path).resolve()),
                        "page": fig["page"],
                        "figure_label": fig.get("label"),
                        "caption": fig.get("caption"),
                        "caption_bbox": fig.get("bbox"),
                        "matched_tokens": sorted(ov)[:10],
                        "next_step": f"Run pdf_figure.py preview/crop on page {fig['page']} to extract 300 DPI PNG",
                    })
        except Exception:
            pass

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_local = [c for _, c in scored[:top_k]]
    has_hit = bool(top_local or pdf_candidates)
    status = "passed" if has_hit else "missing_asset"
    allow_gen = (not has_hit) and (subject_type != "real_world_entity")

    warnings: list[dict[str, Any]] = []
    if not has_hit:
        warnings.append({
            "code": "asset_not_found",
            "subject_type": subject_type,
            "allow_ai_generation": allow_gen,
            "reason": (
                "real-world entity image not found; ask user to supply a real photo (do NOT fabricate with AI)"
                if subject_type == "real_world_entity"
                else "no local conceptual diagram found; AI diagram generation permitted if labeled"
            ),
        })

    return make_report(
        "asset_find",
        status,
        warnings=warnings,
        metrics={
            "action": "search",
            "query": query,
            "require_terms": req,
            "candidates_found": len(top_local),
            "pdf_candidates_found": len(pdf_candidates),
            "filtered_out_entity": rejected_entity,
            "filtered_out_size": rejected_size,
            "allow_ai_generation": allow_gen,
        },
        candidates=top_local,
        pdf_candidates=pdf_candidates[:top_k],
    )


def verify_assets_manifest(
    manifest_path: str | Path,
    scene_path: str | Path | None = None,
) -> dict[str, Any]:
    """Enforce provenance DAG, anti-fabrication policy, and scene <img> reconciliation."""
    mp = Path(manifest_path)
    if not mp.is_file():
        return make_report("asset_provenance", "error", problems=[f"assets manifest not found: {mp}"])
    doc = json.loads(mp.read_text(encoding="utf-8"))
    entries = doc.get("assets") if isinstance(doc, dict) else doc
    if not isinstance(entries, list):
        return make_report("asset_provenance", "error", problems=["assets.json must contain an 'assets' list"])

    problems: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    base_dir = mp.parent

    registered_ids: dict[str, str | None] = {}
    registered_shas: set[str] = set()

    for idx, item in enumerate(entries):
        aid = str(item.get("id") or f"asset-{idx + 1}")
        kind = str(item.get("kind") or "").lower()
        subj = str(item.get("subject_type") or "real_world_entity").lower()

        if kind not in VALID_ASSET_KINDS:
            problems.append({"code": "invalid_asset_kind", "asset_id": aid, "kind": kind})
        if subj not in VALID_SUBJECT_TYPES:
            problems.append({"code": "invalid_subject_type", "asset_id": aid, "subject_type": subj})

        # IRON RULE: real-world entities MUST NEVER be generated from scratch
        if subj == "real_world_entity" and kind == "generated":
            problems.append({
                "code": "fabricated_real_world_entity",
                "asset_id": aid,
                "reason": "real-world entity (product/person/site/experiment) cannot have kind='generated'; supply real photo or use kind='derived' with parent_sha256",
            })

        # Non-generated entries must declare a real backing file and SHA-256
        rel_p = item.get("path")
        declared_sha = item.get("sha256")
        if kind in ("supplied", "pdf_crop", "icon", "derived"):
            if not rel_p:
                problems.append({"code": "asset_missing_path", "asset_id": aid, "kind": kind})
            if not declared_sha:
                problems.append({"code": "asset_missing_sha256", "asset_id": aid, "kind": kind})

        # Derived assets must declare parent_sha256
        if kind == "derived" and not item.get("parent_sha256"):
            problems.append({
                "code": "derived_missing_parent_sha256",
                "asset_id": aid,
                "reason": "derived/edited image must record parent_sha256 of the base real photo",
            })

        # File existence & SHA verification
        actual_sha = None
        if rel_p:
            p = Path(rel_p)
            if not p.is_absolute():
                p = (base_dir / p).resolve()
            if not p.is_file():
                problems.append({"code": "asset_file_missing", "asset_id": aid, "path": rel_p})
            else:
                actual_sha = _file_sha256(p)
                if declared_sha and declared_sha != actual_sha:
                    problems.append({
                        "code": "asset_sha_mismatch",
                        "asset_id": aid,
                        "expected": str(declared_sha)[:16],
                        "actual": actual_sha[:16],
                    })
                w, h = _read_image_dims(p)
                is_full = bool(item.get("full_bleed"))
                min_w, min_h = (1920, 1080) if is_full else (400, 300)
                if w > 0 and h > 0 and (w < min_w or h < min_h):
                    warnings.append({
                        "code": "low_effective_resolution",
                        "asset_id": aid,
                        "size": [w, h],
                        "recommended_min": [min_w, min_h],
                    })

        fingerprint = actual_sha or declared_sha
        if aid in registered_ids and registered_ids[aid] != fingerprint:
            problems.append({"code": "conflicting_asset_id", "asset_id": aid})
        registered_ids[aid] = fingerprint
        if actual_sha:
            registered_shas.add(actual_sha)
        if declared_sha:
            registered_shas.add(str(declared_sha))

        if str(item.get("license") or "unknown").lower() == "unknown":
            warnings.append({"code": "unknown_license", "asset_id": aid})

    # Second pass: verify derived parent_sha256 points to a real registered entry in the DAG
    for idx, item in enumerate(entries):
        if str(item.get("kind") or "").lower() == "derived" and item.get("parent_sha256"):
            psha = str(item["parent_sha256"])
            if psha not in registered_shas:
                problems.append({
                    "code": "derived_unknown_parent_sha256",
                    "asset_id": item.get("id") or f"asset-{idx + 1}",
                    "parent_sha256": psha[:16],
                    "reason": "derived parent_sha256 does not match any registered base asset in assets.json",
                })

    # Third pass: reconcile EVERY <img> in scene.json against assets.json (close bypass!)
    scene_images_checked = 0
    if scene_path and Path(scene_path).is_file():
        scene = json.loads(Path(scene_path).read_text(encoding="utf-8"))
        for slide in scene.get("slides", []):
            pnum = slide.get("page", 0)
            for el in slide.get("elements", []):
                if el.get("kind") != "image":
                    continue
                scene_images_checked += 1
                aid = el.get("asset_id")
                sha = el.get("sha256")
                orig_sha = el.get("original_sha256")
                # Conversion to a PPT-compatible format can change the embedded bytes.
                source_sha = orig_sha or sha
                matched = source_sha and (
                    registered_ids.get(str(aid)) == source_sha if aid else source_sha in registered_shas
                )
                if not matched:
                    problems.append({
                        "code": "unregistered_image",
                        "page": pnum,
                        "element": el.get("id"),
                        "asset_id": aid,
                        "sha256": (orig_sha or sha or "")[:16],
                        "reason": "image source sha256 must match its asset_id, or a registered file for an anonymous image",
                    })

    status = "passed" if not problems else "failed"
    return make_report(
        "asset_provenance",
        status,
        problems=problems,
        warnings=warnings,
        metrics={
            "assets_checked": len(entries),
            "scene_images_reconciled": scene_images_checked,
            "problems": len(problems),
            "warnings": len(warnings),
        },
    )


def search_icons(
    query: str,
    icons_dir: str | Path | None = None,
    top_k: int = 5,
    include_svg: bool = False,
) -> dict[str, Any]:
    """Search offline SVG icons using bidirectional Chinese <-> English concept aliases."""
    idir = Path(icons_dir) if icons_dir else DEFAULT_ICONS_DIR
    if not idir.is_dir():
        return make_report("asset_find", "error", problems=[f"icons directory not found: {idir}"])
    res = search_assets(
        query=query,
        roots=[idir],
        top_k=top_k,
        subject_type="conceptual_diagram",
    )
    svg_only = [c for c in res.get("candidates", []) if str(c.get("path", "")).lower().endswith(".svg")]
    if include_svg:
        for item in svg_only:
            try:
                item["svg_markup"] = Path(item["path"]).read_text(encoding="utf-8").strip()
            except Exception:
                pass
    status = "passed" if svg_only else "missing_asset"
    return make_report(
        "asset_find",
        status,
        metrics={
            "action": "icon-search",
            "query": query,
            "icons_dir": str(idir),
            "icons_found": len(svg_only),
        },
        icons=svg_only,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_idx = sub.add_parser("index", help="Build or refresh local asset JSON index")
    p_idx.add_argument("--roots", required=True, help="Comma-separated local asset folders")
    p_idx.add_argument("-o", "--index", required=True, help="Output index JSON path")

    p_src = sub.add_parser("search", help="Search existing assets (entity-first ranking)")
    p_src.add_argument("--query", required=True)
    p_src.add_argument("--roots", help="Comma-separated local asset folders")
    p_src.add_argument("--index", help="Prebuilt index JSON path")
    p_src.add_argument("--require", default="", help="Comma-separated mandatory entity/model anchor terms")
    p_src.add_argument("--aspect", help="Target aspect ratio, e.g. 4:3 or 16:9")
    p_src.add_argument("--min-width", type=int, default=0)
    p_src.add_argument("--min-height", type=int, default=0)
    p_src.add_argument("--top", type=int, default=3)
    p_src.add_argument("--subject-type", choices=sorted(VALID_SUBJECT_TYPES), default="real_world_entity")
    p_src.add_argument("--pdf", help="Optional source PDF to search figure captions simultaneously")

    p_ico = sub.add_parser("icon-search", help="Search offline SVG icons with Chinese/English concept aliases")
    p_ico.add_argument("--query", required=True)
    p_ico.add_argument("--icons-dir", help="Optional custom SVG icons folder (defaults to built-in assets/icons)")
    p_ico.add_argument("--top", type=int, default=5)
    p_ico.add_argument("--include-svg", action="store_true", help="Include inline <svg> markup in output")

    p_ver = sub.add_parser("verify", help="Verify assets.json provenance ledger")
    p_ver.add_argument("manifest", help="Path to assets.json")
    p_ver.add_argument("--scene", help="Optional scene.json to reconcile every <img> against assets.json")

    args = ap.parse_args()
    try:
        if args.cmd == "index":
            roots = [r.strip() for r in args.roots.split(",") if r.strip()]
            report = build_asset_index(roots, index_path=args.index)
        elif args.cmd == "search":
            roots = [r.strip() for r in (args.roots or "").split(",") if r.strip()] or None
            req = [r.strip() for r in args.require.split(",") if r.strip()]
            report = search_assets(
                query=args.query,
                roots=roots,
                index_path=args.index,
                require_terms=req,
                aspect=args.aspect,
                min_width=args.min_width,
                min_height=args.min_height,
                top_k=args.top,
                subject_type=args.subject_type,
                pdf_path=args.pdf,
            )
        elif args.cmd == "icon-search":
            report = search_icons(
                query=args.query,
                icons_dir=args.icons_dir,
                top_k=args.top,
                include_svg=args.include_svg,
            )
        else:
            report = verify_assets_manifest(args.manifest, scene_path=args.scene)
    except Exception as exc:
        report = make_report("asset_find", "error", problems=[str(exc)])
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

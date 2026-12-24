#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified workspace delivery state, evidence invalidation, and honest finalization.

Stdlib-only so `status --project`, `doctor --project`, and `finalize` remain
usable even when optional or third-party dependencies are broken.

Separates clearly:
  - built             (PPTX exists and matches manifest.json)
  - source_current    (raw HTML, facts, tokens, payload, design_plan, assets,
                       slot_map, injected HTML, scene, backgrounds, and PPTX all match)
  - slot_map_current  (slot_map.json exists, matches built PPTX digest, slide count,
                       and recorded snapshot digest)
  - content_verified  (gate matches built PPTX digest AND extract, asset_provenance,
                       deck_lint, emit, package_guard, text_coverage, and blocking
                       design_plan obligations all passed)
  - visual_verified   (gate matches built PPTX digest AND render_pptx ran Microsoft
                       PowerPoint COM with smoke_only=false AND visual_diff passed)
  - smoke_rendered    (gate matches built PPTX digest AND render_pptx + visual_diff
                       passed on fallback smoke renderer -> exit 3)
  - review_current    (contact sheets / review_index.json exist inside the active
                       gate work_dir for the current slide count and current sources)
  - delivery_ready    (built & source_current & content_verified & visual_verified)
  - draft_ready       (built & source_current & content_verified)
  - complete          (explicitly finalized at formal or draft_accepted tier while current)

`--accept-draft` NEVER fakes PowerPoint verification and NEVER waives missing
builds, stale/missing source snapshots, tampered slot_map, manual PPTX edits,
or content/fact/package/provenance/blocking-plan failures.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = "memoppt.delivery-state/1"
SNAPSHOT_SCHEMA = "memoppt.source-snapshot/1"
FINALIZED_SCHEMA = "memoppt.finalized/1"
KIT_VERSION = "5.3.0"

_BLOCKING_DESIGN_FINDINGS = frozenset({
    "page_alignment",
    "invalid_required_components",
    "missing_chart",
    "missing_table",
    "missing_media",
    "original_media_unverified",
})


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _as_list(val: Any) -> list[Any]:
    return val if isinstance(val, list) else []


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_json(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _rel_posix(target: Path, base: Path) -> str:
    try:
        return Path(os.path.relpath(target.resolve(), base.resolve())).as_posix()
    except ValueError:
        return target.name


def _resolve_rel(stored: str, base: Path) -> Path:
    p = Path(stored)
    if p.is_absolute():
        return p
    return (base / p).resolve()


def _read_json_safe(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, None
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(obj, dict):
            return None, f"expected JSON object in {path.name}"
        return obj, None
    except Exception as exc:
        return None, f"invalid JSON in {path.name}: {exc}"


def _count_pptx_slides(pptx_path: Path) -> int | None:
    try:
        with zipfile.ZipFile(pptx_path, "r") as zf:
            return sum(
                1 for name in zf.namelist()
                if name.startswith("ppt/slides/slide") and name.endswith(".xml")
            )
    except Exception:
        return None


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def _collect_asset_files(assets_path: Path, project_dir: Path) -> dict[str, str]:
    """Hash local media files referenced by an assets.json manifest."""
    out: dict[str, str] = {}
    obj, _ = _read_json_safe(assets_path)
    if not obj:
        return out
    for item in _as_list(obj.get("assets")):
        if not isinstance(item, dict):
            continue
        raw_p = item.get("path")
        if not isinstance(raw_p, str) or not raw_p.strip():
            continue
        resolved = _resolve_rel(raw_p, assets_path.parent)
        key = _rel_posix(resolved, project_dir)
        if resolved.is_file():
            out[key] = _sha256_file(resolved)
        else:
            out[key] = "MISSING"
    return out


def capture_source_snapshot(
    project_dir: str | Path,
    *,
    html_dir: str | Path | None = None,
    facts_path: str | Path | None = None,
    payload_path: str | Path | None = None,
    design_plan_path: str | Path | None = None,
    assets_path: str | Path | None = None,
    tokens_path: str | Path | None = None,
    base_pptx: str | Path | None = None,
) -> dict[str, Any]:
    """Build a portable snapshot of all raw authoring inputs for a project."""
    pdir = Path(project_dir).resolve()
    files: dict[str, str] = {}
    html_files: dict[str, str] = {}
    asset_files: dict[str, str] = {}

    resolved_html: Path | None = None
    if html_dir is not None:
        resolved_html = Path(html_dir).resolve()
    else:
        for cand in (pdir / "html", pdir / "slides_html"):
            if cand.is_dir():
                resolved_html = cand.resolve()
                break

    html_dir_rel: str | None = None
    if resolved_html is not None:
        if resolved_html.is_file():
            html_dir_rel = _rel_posix(resolved_html.parent, pdir)
            html_files[resolved_html.name] = _sha256_file(resolved_html)
        elif resolved_html.is_dir():
            html_dir_rel = _rel_posix(resolved_html, pdir)
            for hf in sorted(resolved_html.glob("*.html")):
                html_files[hf.name] = _sha256_file(hf)

    tracked_singletons: list[tuple[str, Path | None]] = [
        ("facts", Path(facts_path).resolve() if facts_path else (pdir / "facts.json")),
        ("tokens", Path(tokens_path).resolve() if tokens_path else (pdir / "tokens.css")),
        ("payload", Path(payload_path).resolve() if payload_path else (pdir / "payload.json")),
        ("design_plan", Path(design_plan_path).resolve() if design_plan_path else (pdir / "design_plan.json")),
        ("assets_manifest", Path(assets_path).resolve() if assets_path else (pdir / "assets.json")),
        ("base_pptx", Path(base_pptx).resolve() if base_pptx else None),
    ]
    tracked_paths: dict[str, str] = {}
    for label, fp in tracked_singletons:
        if fp is not None and fp.is_file():
            rel = _rel_posix(fp, pdir)
            tracked_paths[label] = rel
            files[label] = _sha256_file(fp)
            if label == "assets_manifest":
                asset_files.update(_collect_asset_files(fp, pdir))

    # Also capture any loose files under project/assets/ so shared asset edits invalidate reviews.
    shared_assets_dir = pdir / "assets"
    if shared_assets_dir.is_dir():
        for af in sorted(shared_assets_dir.rglob("*")):
            if af.is_file():
                rel = _rel_posix(af, pdir)
                asset_files.setdefault(rel, _sha256_file(af))

    body = {
        "schema": SNAPSHOT_SCHEMA,
        "html_dir": html_dir_rel,
        "html_files": html_files,
        "tracked_paths": tracked_paths,
        "files": files,
        "asset_files": asset_files,
    }
    body["snapshot_sha256"] = _sha256_json(body)
    return body


def write_source_snapshot(
    project_dir: str | Path,
    *,
    html_dir: str | Path | None = None,
    facts_path: str | Path | None = None,
    payload_path: str | Path | None = None,
    design_plan_path: str | Path | None = None,
    assets_path: str | Path | None = None,
    tokens_path: str | Path | None = None,
    base_pptx: str | Path | None = None,
    pptx_sha256: str | None = None,
    slot_map_path: str | Path | None = None,
    pre_snapshot: dict[str, Any] | None = None,
) -> Path:
    """Persist portable source_snapshot.json.

    When `pre_snapshot` (captured BEFORE compilation) is supplied, raw source
    HTML/facts/tokens/payload/design_plan hashes are preserved from before build
    so edits made mid-build are immediately detected as stale.
    """
    pdir = Path(project_dir).resolve()
    if pre_snapshot is not None:
        snap = json.loads(json.dumps(pre_snapshot))
        snap.pop("snapshot_sha256", None)
        snap.pop("generated_at", None)
        snap.pop("pptx_sha256", None)
        # Always refresh build-emitted assets.json (and its referenced delivery_assets/)
        # so replacing an image on rebuild does not keep the prior build's assets.json hash.
        ap = Path(assets_path).resolve() if assets_path else (pdir / "assets.json")
        if ap.is_file():
            snap.setdefault("tracked_paths", {})["assets_manifest"] = _rel_posix(ap, pdir)
            snap.setdefault("files", {})["assets_manifest"] = _sha256_file(ap)
            # Keep pre-build loose files under project/assets/ and replace manifest-referenced assets
            fresh_assets = {
                k: v for k, v in _as_dict(snap.get("asset_files")).items()
                if k.startswith("assets/")
            }
            fresh_assets.update(_collect_asset_files(ap, pdir))
            snap["asset_files"] = fresh_assets
        # Also record auto-generated tokens.css if it didn't exist before build
        tp = Path(tokens_path).resolve() if tokens_path else (pdir / "tokens.css")
        if tp.is_file() and "tokens" not in snap.get("files", {}):
            snap.setdefault("tracked_paths", {})["tokens"] = _rel_posix(tp, pdir)
            snap.setdefault("files", {})["tokens"] = _sha256_file(tp)
    else:
        snap = capture_source_snapshot(
            pdir,
            html_dir=html_dir,
            facts_path=facts_path,
            payload_path=payload_path,
            design_plan_path=design_plan_path,
            assets_path=assets_path,
            tokens_path=tokens_path,
            base_pptx=base_pptx,
        )
        snap.pop("snapshot_sha256", None)

    sm = Path(slot_map_path).resolve() if slot_map_path else (pdir / "slot_map.json")
    if sm.is_file():
        snap["slot_map_sha256"] = _sha256_file(sm)

    snap["snapshot_sha256"] = _sha256_json(snap)
    snap["generated_at"] = datetime.now(timezone.utc).isoformat()
    if pptx_sha256:
        snap["pptx_sha256"] = pptx_sha256
    return _write_json_atomic(pdir / "gate_work" / "audit" / "source_snapshot.json", snap)


def _compare_source_snapshot(pdir: Path, recorded: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    rec_html_dir = recorded.get("html_dir")
    rec_html_files = _as_dict(recorded.get("html_files"))
    if isinstance(rec_html_dir, str) and rec_html_dir and rec_html_files:
        hdir = _resolve_rel(rec_html_dir, pdir)
        if not hdir.is_dir():
            reasons.append(f"raw_html_dir_missing: {rec_html_dir}")
        else:
            current_names = {p.name for p in hdir.glob("*.html")}
            for name, expected_sha in sorted(rec_html_files.items()):
                fp = hdir / name
                if not fp.is_file():
                    reasons.append(f"raw_html_missing: {name}")
                elif _sha256_file(fp) != expected_sha:
                    reasons.append(f"raw_html_changed: {name}")
            for name in sorted(current_names - set(rec_html_files.keys())):
                reasons.append(f"raw_html_added: {name}")

    tracked_paths = _as_dict(recorded.get("tracked_paths"))
    rec_files = _as_dict(recorded.get("files"))
    for label, expected_sha in sorted(rec_files.items()):
        rel = tracked_paths.get(label)
        if not isinstance(rel, str) or not rel:
            continue
        fp = _resolve_rel(rel, pdir)
        if not fp.is_file():
            reasons.append(f"source_{label}_missing: {rel}")
        elif _sha256_file(fp) != expected_sha:
            reasons.append(f"source_{label}_changed: {rel}")

    rec_assets = _as_dict(recorded.get("asset_files"))
    for rel, expected_sha in sorted(rec_assets.items()):
        fp = _resolve_rel(rel, pdir)
        if expected_sha == "MISSING":
            if fp.is_file():
                reasons.append(f"asset_added: {rel}")
        elif not fp.is_file():
            reasons.append(f"asset_missing: {rel}")
        elif _sha256_file(fp) != expected_sha:
            reasons.append(f"asset_changed: {rel}")

    shared_assets_dir = pdir / "assets"
    if shared_assets_dir.is_dir():
        for af in sorted(shared_assets_dir.rglob("*")):
            if af.is_file():
                rel = _rel_posix(af, pdir)
                if rel not in rec_assets:
                    reasons.append(f"asset_added: {rel}")

    return reasons


def _verify_manifest_inline(
    manifest_path: Path, manifest: dict[str, Any]
) -> tuple[bool, Path | None, str | None, int | None, Path | None, list[str]]:
    """Stdlib-only manifest freshness check (defensive against malformed nested types)."""
    mdir = manifest_path.parent
    stale: list[str] = []
    pptx_rel = manifest.get("pptx_path")
    pptx_info = _as_dict(manifest.get("pptx"))
    expected_pptx_sha = pptx_info.get("sha256") if isinstance(pptx_info.get("sha256"), str) else None
    raw_slides = pptx_info.get("slides")
    expected_slides = raw_slides if type(raw_slides) is int and raw_slides > 0 else None

    if not isinstance(pptx_rel, str) or not pptx_rel.strip() or not expected_pptx_sha or expected_slides is None:
        stale.append("manifest_malformed_pptx_entry")
        return False, None, None, None, None, stale

    pptx_path = _resolve_rel(pptx_rel, mdir)
    if not pptx_path.is_file():
        stale.append(f"pptx_missing: {pptx_rel}")
        return False, pptx_path, None, expected_slides, None, stale

    actual_pptx_sha = _sha256_file(pptx_path)
    if actual_pptx_sha != expected_pptx_sha:
        stale.append("pptx_modified_outside_pipeline")
    if not zipfile.is_zipfile(pptx_path):
        stale.append("pptx_invalid_zip")
    else:
        actual_slide_cnt = _count_pptx_slides(pptx_path)
        if actual_slide_cnt is not None and actual_slide_cnt != expected_slides:
            stale.append(f"pptx_slide_count_mismatch:{actual_slide_cnt}!={expected_slides}")

    scene_path_resolved: Path | None = None
    scene_rel = manifest.get("scene_path")
    if isinstance(scene_rel, str) and scene_rel:
        p_scene = _resolve_rel(scene_rel, mdir)
        scene_path_resolved = p_scene
        if not p_scene.is_file():
            stale.append(f"scene_missing: {scene_rel}")
        else:
            if manifest.get("scene_sha256") and _sha256_file(p_scene) != manifest["scene_sha256"]:
                stale.append("scene_modified_after_export")
            wdir = p_scene.parent
            for bg_rel, expected_sha in _as_dict(manifest.get("backgrounds")).items():
                bp = wdir / bg_rel
                if not bp.is_file() or _sha256_file(bp) != expected_sha:
                    stale.append(f"background_changed_or_missing: {bg_rel}")

    sources = _as_dict(manifest.get("sources"))
    html_dir_rel = manifest.get("html_dir")
    if sources:
        if not isinstance(html_dir_rel, str) or not html_dir_rel:
            stale.append("manifest_missing_html_dir")
        else:
            hdir = _resolve_rel(html_dir_rel, mdir)
            if not hdir.is_dir():
                stale.append(f"rendered_html_dir_missing: {html_dir_rel}")
            else:
                for name, expected_sha in sorted(sources.items()):
                    hp = hdir / name
                    if not hp.is_file() or _sha256_file(hp) != expected_sha:
                        stale.append(f"rendered_html_changed: {name}")

    fonts_rel = manifest.get("fonts_path")
    if isinstance(fonts_rel, str) and fonts_rel:
        pf = _resolve_rel(fonts_rel, mdir)
        if not pf.is_file() or _sha256_file(pf) != manifest.get("fonts_sha256"):
            stale.append(f"fonts_changed_or_missing: {fonts_rel}")

    return True, pptx_path, actual_pptx_sha, expected_slides, scene_path_resolved, stale


def _scene_has_images(scene_path: Path | None) -> bool:
    if scene_path is None or not scene_path.is_file():
        return False
    obj, _ = _read_json_safe(scene_path)
    if not obj:
        return False
    for slide in _as_list(obj.get("slides")):
        if not isinstance(slide, dict):
            continue
        for el in _as_list(slide.get("elements")):
            if isinstance(el, dict) and el.get("kind") == "image":
                return True
    return False


def _gate_matches_pptx(gate: dict[str, Any] | None, pptx_sha: str | None) -> tuple[bool, list[str]]:
    if not gate:
        return False, ["gate_report_missing"]
    if not pptx_sha:
        return False, ["pptx_sha_missing"]
    stages = _as_dict(gate.get("stages"))
    em = _as_dict(stages.get("export_manifest"))
    em_metrics = _as_dict(em.get("metrics"))
    gate_sha = em_metrics.get("pptx_sha256")
    if em.get("status") != "passed" or not isinstance(gate_sha, str) or gate_sha != pptx_sha:
        return False, ["gate_export_manifest_sha_mismatch"]
    return True, []


def _check_content_verified(
    gate: dict[str, Any] | None,
    *,
    pdir: Path,
    pptx_sha: str | None,
    expected_slides: int | None,
    slot_map: dict[str, Any] | None,
    snapshot: dict[str, Any] | None,
    scene_path: Path | None,
) -> tuple[bool, list[str]]:
    if not gate:
        return False, ["gate_report_missing"]
    reasons: list[str] = []
    matches_pptx, match_reasons = _gate_matches_pptx(gate, pptx_sha)
    if not matches_pptx:
        reasons.extend(match_reasons)

    if gate.get("status") not in ("passed", "passed_smoke", "passed_unverified"):
        reasons.append(f"gate_status_{gate.get('status') or 'unknown'}")

    stages = _as_dict(gate.get("stages"))
    for stage_name in ("html_to_scene", "deck_lint", "scene_to_pptx", "pptx_package_guard", "pptx_text_coverage"):
        st = _as_dict(stages.get(stage_name))
        if st.get("status") != "passed":
            reasons.append(f"stage_{stage_name}_not_passed")

    # asset_provenance is mandatory whenever assets.json, generated_asset_shas, or scene images exist.
    needs_provenance = (
        (pdir / "assets.json").is_file()
        or bool(_as_list(_as_dict(slot_map).get("generated_asset_shas")))
        or _scene_has_images(scene_path)
        or "asset_provenance" in stages
    )
    if needs_provenance:
        ap = _as_dict(stages.get("asset_provenance"))
        if not ap:
            reasons.append("stage_asset_provenance_missing")
        elif ap.get("status") != "passed":
            reasons.append("stage_asset_provenance_not_passed")

    # design_plan_lint is mandatory whenever design_plan.json exists or was tracked in snapshot.
    snap_files = _as_dict(_as_dict(snapshot).get("files"))
    needs_design_plan_lint = (
        (pdir / "design_plan.json").is_file()
        or "design_plan" in snap_files
        or "design_plan_lint" in stages
    )
    if needs_design_plan_lint:
        dpl = _as_dict(stages.get("design_plan_lint"))
        if not dpl:
            reasons.append("stage_design_plan_lint_missing")
        else:
            dpl_metrics = _as_dict(dpl.get("metrics"))
            dpl_pages = dpl_metrics.get("pages")
            b_status = dpl_metrics.get("blocking_status")
            if b_status == "failed":
                reasons.append("design_plan_blocking_obligations_failed")
            elif (
                b_status != "passed"
                or not isinstance(dpl_pages, list)
                or not dpl_pages
                or (expected_slides is not None and len(dpl_pages) != expected_slides)
            ):
                reasons.append("design_plan_lint_malformed_or_failed")
            if isinstance(dpl_pages, list):
                for page in dpl_pages:
                    if not isinstance(page, dict):
                        reasons.append("design_plan_malformed_page")
                        continue
                    raw_bf = page.get("blocking_findings")
                    if raw_bf is None:
                        raw_f = page.get("findings")
                        if not isinstance(raw_f, list):
                            reasons.append("design_plan_malformed_findings")
                            continue
                        b_findings = [f for f in raw_f if f in _BLOCKING_DESIGN_FINDINGS]
                    elif isinstance(raw_bf, list):
                        b_findings = raw_bf
                    else:
                        reasons.append("design_plan_malformed_blocking_findings")
                        continue
                    if b_findings:
                        reasons.append(f"design_plan_blocking_{page.get('page_id', 'page')}:{','.join(map(str, b_findings))}")

    return len(reasons) == 0, reasons


def _check_visual_stages(
    gate: dict[str, Any] | None,
    *,
    gate_matches: bool,
    expected_slides: int | None,
) -> tuple[bool, bool, str]:
    """Verify visual_verified and smoke_rendered from actual stage evidence, not just top-level flags."""
    if not gate or not gate_matches:
        return False, False, "none"
    stages = _as_dict(gate.get("stages"))
    metrics = _as_dict(gate.get("metrics"))
    st_render = _as_dict(stages.get("render_pptx"))
    st_render_m = _as_dict(st_render.get("metrics"))
    st_diff = _as_dict(stages.get("visual_diff"))

    renderer = str(st_render_m.get("renderer") or metrics.get("renderer") or "none")
    slides_rendered = st_render_m.get("slides_rendered")
    slides_ok = (
        type(slides_rendered) is int
        and slides_rendered > 0
        and type(expected_slides) is int
        and slides_rendered == expected_slides
    )

    visual_verified = bool(
        gate.get("status") == "passed"
        and metrics.get("visual_verified") is True
        and st_render.get("status") == "passed"
        and st_render_m.get("renderer") == "powerpoint_com"
        and st_render_m.get("smoke_only") is False
        and slides_ok
        and st_diff.get("status") == "passed"
    )
    smoke_rendered = bool(
        not visual_verified
        and gate.get("status") == "passed_smoke"
        and st_render.get("status") == "passed"
        and slides_ok
        and st_diff.get("status") == "passed_smoke"
    )
    return visual_verified, smoke_rendered, renderer


def _find_review_index(
    gate: dict[str, Any] | None,
    *,
    expected_slides: int | None,
) -> tuple[Path | None, dict[str, Any] | None, list[str]]:
    """Locate review_index.json strictly inside the active gate work_dir (never fall back to stale runs)."""
    if not gate:
        return None, None, []
    metrics = _as_dict(gate.get("metrics"))
    wdir_str = metrics.get("work_dir")
    if not isinstance(wdir_str, str) or not wdir_str.strip():
        return None, None, ["review_work_dir_missing"]
    active_wdir = Path(wdir_str).resolve()

    ri = metrics.get("review_index")
    if isinstance(ri, str) and ri.strip():
        ri_path = Path(ri)
        if ri_path.is_absolute():
            return None, None, ["review_index_outside_active_work_dir"]
        cand = (active_wdir / ri_path).resolve()
        if not cand.is_relative_to(active_wdir):
            return None, None, ["review_index_outside_active_work_dir"]
    else:
        cand = (active_wdir / "review" / "review_index.json").resolve()

    if not cand.is_file():
        return None, None, []

    obj, err = _read_json_safe(cand)
    if err or not obj:
        return cand, None, [err or "invalid_review_index"]

    issues: list[str] = []
    if expected_slides is not None and obj.get("slide_count") != expected_slides:
        issues.append(f"review_slide_count_mismatch:{obj.get('slide_count')}!={expected_slides}")
    if expected_slides is not None and len(_as_list(obj.get("slides"))) != expected_slides:
        issues.append("review_slides_list_mismatch")
    sheets = _as_list(obj.get("sheets"))
    if expected_slides and not sheets:
        issues.append("review_sheets_empty")
    for sh in sheets:
        sh_rel = sh.get("path") if isinstance(sh, dict) else None
        if not isinstance(sh_rel, str) or not _resolve_rel(sh_rel, cand.parent).is_file():
            issues.append(f"contact_sheet_missing:{sh_rel}")
    return cand, obj, issues


def inspect_project(project_dir: str | Path) -> dict[str, Any]:
    """Inspect a MemoPPT project directory and return a truthful delivery state."""
    pdir = Path(project_dir).resolve()
    audit_dir = pdir / "gate_work" / "audit"
    manifest_path = audit_dir / "manifest.json"
    gate_path = audit_dir / "gate.json"
    snapshot_path = audit_dir / "source_snapshot.json"
    finalized_path = audit_dir / "finalized.json"
    slot_map_path = pdir / "slot_map.json"

    manifest, manifest_err = _read_json_safe(manifest_path)
    gate, gate_err = _read_json_safe(gate_path)
    snapshot, snapshot_err = _read_json_safe(snapshot_path)
    finalized, finalized_err = _read_json_safe(finalized_path)
    slot_map, slot_map_err = _read_json_safe(slot_map_path)

    stale_reasons: list[str] = []
    blockers: list[str] = []
    limitations: list[str] = []
    artifacts: dict[str, Any] = {}

    for err in (manifest_err, gate_err, snapshot_err, finalized_err, slot_map_err):
        if err:
            blockers.append(err)
            stale_reasons.append(err)

    built = False
    pptx_path: Path | None = None
    pptx_sha: str | None = None
    expected_slides: int | None = None
    scene_path: Path | None = None
    if manifest is not None:
        artifacts["manifest"] = str(manifest_path)
        built, pptx_path, pptx_sha, expected_slides, scene_path, m_stale = _verify_manifest_inline(manifest_path, manifest)
        stale_reasons.extend(m_stale)
        if pptx_path is not None and pptx_path.is_file():
            artifacts["pptx"] = str(pptx_path)
    else:
        blockers.append("not_built_manifest_missing")

    if gate is not None:
        artifacts["gate"] = str(gate_path)

    if snapshot is not None:
        artifacts["source_snapshot"] = str(snapshot_path)
        rec_snap_sha = snapshot.get("snapshot_sha256")
        if not isinstance(rec_snap_sha, str) or not rec_snap_sha:
            stale_reasons.append("source_snapshot_missing_digest")
        else:
            snap_body = {
                k: v for k, v in snapshot.items()
                if k not in ("snapshot_sha256", "generated_at", "pptx_sha256")
            }
            if _sha256_json(snap_body) != rec_snap_sha:
                stale_reasons.append("source_snapshot_tampered")
        stale_reasons.extend(_compare_source_snapshot(pdir, snapshot))
        if pptx_sha and snapshot.get("pptx_sha256") != pptx_sha:
            stale_reasons.append("source_snapshot_pptx_mismatch")
        # HTML-engine builds must carry non-empty html_files covering the deck;
        # adaptive-engine builds have no raw html_dir and must carry payload in files.
        engine = _as_dict(slot_map).get("engine")
        is_html_build = (
            engine == "html"
            or (engine != "adaptive" and manifest is not None and bool(_as_dict(manifest.get("sources"))))
        )
        if is_html_build:
            rec_html_files = _as_dict(snapshot.get("html_files"))
            if not isinstance(snapshot.get("html_dir"), str) or not snapshot.get("html_dir") or not rec_html_files:
                stale_reasons.append("source_snapshot_missing_html_files")
            elif expected_slides is not None and len(rec_html_files) < expected_slides:
                stale_reasons.append("source_snapshot_incomplete_html_files")
        elif engine == "adaptive":
            if "payload" not in _as_dict(snapshot.get("files")):
                stale_reasons.append("source_snapshot_missing_payload")
    elif built:
        # Deleting or omitting source_snapshot.json MUST NEVER bypass source freshness checks.
        stale_reasons.append("source_snapshot_missing")

    slot_map_current = False
    if slot_map is not None:
        artifacts["slot_map"] = str(slot_map_path)
        expected_sm_sha = slot_map.get("output_sha256")
        sm_slides = slot_map.get("slides")
        sm_issues: list[str] = []
        if not (pptx_sha and expected_sm_sha == pptx_sha):
            sm_issues.append("slot_map_sha256_mismatch")
        if not isinstance(sm_slides, list) or (expected_slides is not None and len(sm_slides) != expected_slides):
            sm_issues.append("slot_map_slides_mismatch")
        rec_sm_sha = _as_dict(snapshot).get("slot_map_sha256")
        if not isinstance(rec_sm_sha, str) or not rec_sm_sha:
            sm_issues.append("slot_map_snapshot_digest_missing")
        elif _sha256_file(slot_map_path) != rec_sm_sha:
            sm_issues.append("slot_map_modified_after_build")
        if not sm_issues and built:
            slot_map_current = True
        elif built:
            stale_reasons.extend(sm_issues)
    elif built:
        stale_reasons.append("slot_map_missing")

    source_current = built and len(stale_reasons) == 0

    gate_matches, _ = _gate_matches_pptx(gate, pptx_sha)
    content_verified, content_reasons = _check_content_verified(
        gate,
        pdir=pdir,
        pptx_sha=pptx_sha,
        expected_slides=expected_slides,
        slot_map=slot_map,
        snapshot=snapshot,
        scene_path=scene_path,
    )
    if built and not content_verified:
        blockers.extend(content_reasons)

    gate_status = (gate or {}).get("status")
    visual_verified, smoke_rendered, renderer = _check_visual_stages(
        gate, gate_matches=gate_matches, expected_slides=expected_slides
    )

    if built and not visual_verified:
        if smoke_rendered:
            limitations.append(
                f"{renderer}_smoke_only: visual diff passed on fallback renderer, not Microsoft PowerPoint COM."
            )
        elif gate_matches and gate_status == "passed_unverified":
            limitations.append(
                "visual_render_skipped: build passed non-visual gates with --allow-render-skip; not visually verified."
            )
        else:
            limitations.append("visual_not_verified")

    review_index_path, review_index, review_issues = _find_review_index(
        gate if gate_matches else None, expected_slides=expected_slides
    )
    if review_index_path is not None:
        artifacts["review_index"] = str(review_index_path)
    if review_index is not None and review_index_path is not None:
        artifacts["contact_sheets"] = [
            str(_resolve_rel(sh["path"], review_index_path.parent))
            for sh in _as_list(review_index.get("sheets"))
            if isinstance(sh, dict) and isinstance(sh.get("path"), str)
        ]
    contact_stage_ok = _as_dict(_as_dict((gate or {}).get("stages")).get("contact_sheets")).get("status") == "passed"
    review_current = bool(
        source_current
        and gate_matches
        and contact_stage_ok
        and review_index is not None
        and not review_issues
        and (
            review_index.get("source_kind") == "rendered_pptx"
            or (gate_status == "passed_unverified" and review_index.get("source_kind") == "ref_preview")
        )
    )
    if review_issues:
        stale_reasons.extend(review_issues)
        source_current = built and len(stale_reasons) == 0

    if stale_reasons:
        blockers.extend(stale_reasons)

    delivery_ready = bool(built and source_current and content_verified and visual_verified)
    draft_ready = bool(built and source_current and content_verified)

    finalized_current = False
    finalized_tier: str | None = None
    if finalized is not None:
        artifacts["finalized"] = str(finalized_path)
        snap_sha = _as_dict(snapshot).get("snapshot_sha256")
        same_pptx = bool(pptx_sha and finalized.get("pptx_sha256") == pptx_sha)
        same_snap = bool(isinstance(snap_sha, str) and snap_sha and finalized.get("source_snapshot_sha256") == snap_sha)
        if source_current and same_pptx and same_snap:
            finalized_current = True
            finalized_tier = finalized.get("delivery_tier")
        else:
            stale_reasons.append("finalized_receipt_stale")

    complete = bool(
        finalized_current
        and (
            (finalized_tier == "formal" and delivery_ready)
            or (finalized_tier == "draft_accepted" and draft_ready)
        )
    )
    delivery_tier = finalized_tier if complete and finalized_tier else "incomplete"

    requires_user = False
    if not pdir.is_dir():
        blockers.append("project_dir_missing")
        next_action = "prepare"
    elif not built:
        next_action = "build"
    elif not source_current:
        next_action = "rebuild_stale_sources"
    elif not content_verified:
        next_action = "fix_content_blockers"
    elif complete:
        next_action = "ready_for_feedback"
    elif delivery_ready:
        next_action = "finalize"
    else:
        requires_user = True
        next_action = "verify_with_powerpoint_or_finalize_draft"

    return {
        "schema": SCHEMA,
        "project_dir": str(pdir),
        "built": built,
        "source_current": source_current,
        "slot_map_current": slot_map_current,
        "content_verified": content_verified,
        "visual_verified": visual_verified,
        "smoke_rendered": smoke_rendered,
        "review_current": review_current,
        "delivery_ready": delivery_ready,
        "draft_ready": draft_ready,
        "complete": complete,
        "delivery_tier": delivery_tier,
        "renderer": renderer,
        "gate_status": gate_status,
        "pptx_sha256": pptx_sha,
        "stale_reasons": sorted(set(stale_reasons)),
        "blockers": sorted(set(blockers)),
        "limitations": limitations,
        "requires_user": requires_user,
        "next_action": next_action,
        "artifacts": artifacts,
    }


def finalize_project(
    project_dir: str | Path,
    *,
    accept_draft: bool = False,
    note: str | None = None,
) -> tuple[dict[str, Any], int]:
    """Explicit delivery gate closure.

    - Formal delivery (exit 0): requires built & source_current & content_verified & visual_verified.
    - Draft acceptance (`--accept-draft`, exit 3 or 4): requires built & source_current &
      content_verified; records visual_verified=False and explicit limitations.
    - NEVER waives missing builds, missing/corrupt source snapshots, stale sources,
      tampered slot_map, edited PPTX, or failed content/fact/package/provenance gates.
    """
    pdir = Path(project_dir).resolve()
    state = inspect_project(pdir)
    audit_dir = pdir / "gate_work" / "audit"
    snapshot, snapshot_err = _read_json_safe(audit_dir / "source_snapshot.json")

    hard_blockers: list[str] = []
    if snapshot_err:
        hard_blockers.append(snapshot_err)
    if not snapshot or not isinstance(snapshot.get("snapshot_sha256"), str) or not snapshot["snapshot_sha256"]:
        hard_blockers.append("source_snapshot_missing")
    if not state["built"]:
        hard_blockers.append("not_built")
    if not state["source_current"]:
        hard_blockers.extend(state["stale_reasons"] or ["sources_not_current"])
    if not state["content_verified"]:
        hard_blockers.extend(b for b in state["blockers"] if b not in state["stale_reasons"])

    if hard_blockers:
        problems = sorted(set(hard_blockers))
        report = {
            "schema": SCHEMA,
            "tool": "finalize",
            "version": KIT_VERSION,
            "status": "failed",
            "problems": problems,
            "warnings": [],
            "blockers": problems,
            "limitations": state["limitations"],
            "requires_user": False,
            "next_action": state["next_action"],
            "artifacts": state["artifacts"],
            "metrics": state,
        }
        return report, 1

    if state["delivery_ready"]:
        receipt = {
            "schema": FINALIZED_SCHEMA,
            "finalized_at": datetime.now(timezone.utc).isoformat(),
            "delivery_tier": "formal",
            "complete": True,
            "visual_verified": True,
            "accepted_draft": False,
            "renderer": state["renderer"],
            "pptx_sha256": state["pptx_sha256"],
            "source_snapshot_sha256": snapshot["snapshot_sha256"],
            "limitations": [],
            **({"note": note} if note else {}),
        }
        out = _write_json_atomic(audit_dir / "finalized.json", receipt)
        updated = inspect_project(pdir)
        report = {
            "schema": SCHEMA,
            "tool": "finalize",
            "version": KIT_VERSION,
            "status": "passed",
            "problems": [],
            "warnings": [],
            "blockers": [],
            "limitations": [],
            "requires_user": False,
            "next_action": "ready_for_feedback",
            "artifacts": {**updated["artifacts"], "finalized": str(out)},
            "metrics": updated,
        }
        return report, 0

    if not accept_draft:
        blockers = ["visual_not_powerpoint_verified"]
        report = {
            "schema": SCHEMA,
            "tool": "finalize",
            "version": KIT_VERSION,
            "status": "failed",
            "problems": blockers,
            "warnings": [{"code": "draft_requires_explicit_acceptance", "reason": lim} for lim in state["limitations"]],
            "blockers": blockers,
            "limitations": state["limitations"],
            "requires_user": True,
            "next_action": "verify_with_powerpoint_or_finalize_draft",
            "artifacts": state["artifacts"],
            "metrics": state,
        }
        return report, 1

    # Draft accepted explicitly: keep honest visual_verified=False and exit 3 or 4.
    receipt = {
        "schema": FINALIZED_SCHEMA,
        "finalized_at": datetime.now(timezone.utc).isoformat(),
        "delivery_tier": "draft_accepted",
        "complete": True,
        "visual_verified": False,
        "accepted_draft": True,
        "renderer": state["renderer"],
        "pptx_sha256": state["pptx_sha256"],
        "source_snapshot_sha256": snapshot["snapshot_sha256"],
        "limitations": state["limitations"],
        **({"note": note} if note else {}),
    }
    out = _write_json_atomic(audit_dir / "finalized.json", receipt)
    updated = inspect_project(pdir)
    if state["smoke_rendered"]:
        status, code = "passed_smoke", 3
    else:
        status, code = "passed_unverified", 4

    report = {
        "schema": SCHEMA,
        "tool": "finalize",
        "version": KIT_VERSION,
        "status": status,
        "problems": [],
        "warnings": [{"code": "draft_accepted_without_powerpoint_verification", "reason": lim} for lim in state["limitations"]],
        "blockers": [],
        "limitations": state["limitations"],
        "requires_user": False,
        "next_action": "ready_for_feedback",
        "artifacts": {**updated["artifacts"], "finalized": str(out)},
        "metrics": updated,
    }
    return report, code


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    st = sub.add_parser("status", help="Inspect project delivery state and evidence freshness")
    st.add_argument("--project", required=True)

    fin = sub.add_parser("finalize", help="Close project delivery explicitly (formal or --accept-draft)")
    fin.add_argument("--project", required=True)
    fin.add_argument("--accept-draft", action="store_true", help="Explicitly accept a smoke/unverified draft without faking PowerPoint verification")
    fin.add_argument("--note", help="Optional short finalization note")

    args = ap.parse_args(argv)
    if args.cmd == "status":
        state = inspect_project(args.project)
        out = {
            "schema": SCHEMA,
            "tool": "delivery_state",
            "version": KIT_VERSION,
            "status": "passed" if state["delivery_ready"] or state["complete"] else ("passed_smoke" if state["draft_ready"] and state["smoke_rendered"] else ("passed_unverified" if state["draft_ready"] else "failed")),
            "problems": state["blockers"],
            "warnings": [{"code": "limitation", "reason": lim} for lim in state["limitations"]],
            "blockers": state["blockers"],
            "limitations": state["limitations"],
            "requires_user": state["requires_user"],
            "next_action": state["next_action"],
            "artifacts": state["artifacts"],
            "metrics": state,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        raise SystemExit(0)

    report, code = finalize_project(args.project, accept_draft=args.accept_draft, note=args.note)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(code)


if __name__ == "__main__":
    main()

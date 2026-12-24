"""Two-phase verified image-to-layout learning and archetype application (v4.4).

Flow:
  1. inspect-image <img.png> [--grid-out grid.png]
       Read-only local Pillow+NumPy pixel measurement + source_sha256.
  2. learn-image <img.png> --genre <g> [--blueprint bp.json] [--scope style|archetype|all]
       Phase 1 (no --confirmed): strictly read-only verification across 3 synthetic
       trial cases (short_cn_en, long_stress, cross_domain_transfer) via real
       html_fact_inject + Chromium html_to_scene + deck_lint. Returns proposal_sha256.
       Phase 2 (--confirmed --sha256 <proposal_sha256>): re-verifies and persists
       into isolated image_styles / image_archetypes / image_verifications tables.
  3. apply-archetype --project <dir> --id <arc_id> --bindings <b.json> [--facts f.json]
       Compiles a new-topic slide from a stored archetype with strict capacity guards
       and writes project/html/<page_id>.html ready for resolve -> build.
"""
from __future__ import annotations

from hashlib import sha256
import json
from math import dist
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any

from _ooxml import write_json
from _taxonomy import normalize_genre
import archetype_compiler
import block_compiler
import block_graph
import deck_lint
import html_fact_inject
import html_to_scene
import image_inspect
import image_store
import pptx_to_block_graph
import topology_lint
import visual_critic


def _sha256_bytes(data: bytes) -> str:
    return sha256(data).hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def inspect_image_cmd(
    source_path: str | Path,
    *,
    grid_out: str | Path | None = None,
) -> dict[str, Any]:
    src = Path(source_path)
    if not src.is_file():
        raise ValueError(f"image_not_found: {source_path}")
    source_sha = _sha256_bytes(src.read_bytes())
    obs = image_inspect.inspect_image(src, grid_out=grid_out)
    return {
        **obs,
        "source_sha256": source_sha,
    }


def _is_v2_blueprint(bp: dict[str, Any]) -> bool:
    return isinstance(bp, dict) and bp.get("schema") == block_graph.SCHEMA_V2


def audit_blueprint_cmd(
    source_path: str | Path,
    blueprint_path: str | Path,
    *,
    overlay_out: str | Path | None = None,
) -> dict[str, Any]:
    """Read-only completeness audit: which reference elements the blueprint neither renders nor accounts for."""
    src = Path(source_path)
    if not src.is_file():
        raise ValueError(f"image_not_found: {source_path}")
    bp_file = Path(blueprint_path)
    if not bp_file.is_file():
        raise ValueError(f"blueprint_not_found: {blueprint_path}")
    raw_bp = json.loads(bp_file.read_text(encoding="utf-8-sig"))
    if not _is_v2_blueprint(raw_bp):
        raise ValueError("audit_requires_blueprint_v2")
    clean_bp = block_graph.validate_block_graph(raw_bp)
    import blueprint_audit

    audit_rep = blueprint_audit.audit_blueprint(src, clean_bp, overlay_out=overlay_out)
    return {**audit_rep, "source_sha256": _sha256_bytes(src.read_bytes()), "schema": audit_rep["schema"]}


def _omission_counts(blueprint: dict[str, Any]) -> dict[str, int]:
    items = blueprint.get("omitted_elements") or []
    return {
        "omitted_count": sum(1 for o in items if o["status"] != "ignored"),
        "omitted_critical_count": sum(1 for o in items if o["importance"] == "critical" and o["status"] != "ignored"),
        "ignored_count": sum(1 for o in items if o["status"] == "ignored"),
    }


def _learning_completeness(source: Path, blueprint: dict[str, Any]) -> dict[str, Any]:
    """Completeness of what was learned from the reference, kept separate from trial reliability.

    The CV audit is advisory: it never blocks a preview, and a missing/failing audit is reported as such.
    """
    declared = _omission_counts(blueprint)
    try:
        import blueprint_audit

        audit_rep = blueprint_audit.audit_blueprint(source, blueprint)
        metrics = audit_rep["metrics"]
        out: dict[str, Any] = {
            "status": audit_rep["completeness_status"],
            "unaccounted_outer_count": metrics["unaccounted_outer_count"],
            "unaccounted_intra_count": metrics["unaccounted_intra_count"],
            "omitted_count": metrics["omitted_count"],
            "omitted_critical_count": metrics["omitted_critical_count"],
            "ignored_count": metrics["ignored_count"],
            "finding_detectors": sorted({f["detector"] for f in audit_rep["findings"] if not f.get("accounted_by")}),
        }
    except Exception as exc:  # advisory heuristics must never hard-block learning
        out = {
            "status": "unaudited",
            "unaccounted_outer_count": None,
            "unaccounted_intra_count": None,
            **declared,
            "finding_detectors": [],
            "audit_error": "audit_unavailable" if isinstance(exc, ImportError) else type(exc).__name__,
        }
    # Declared critical omissions are authoritative even if the heuristic audit disagrees.
    out["omitted_critical_count"] = max(int(out["omitted_critical_count"] or 0), declared["omitted_critical_count"])
    if out["omitted_critical_count"] > 0 and out["status"] in ("complete", "unaudited"):
        out["status"] = "partial_explicit"
    return out


def _brand_preserved(blueprint: dict[str, Any], html: str) -> bool:
    """Require each relevant brand swatch to survive as paint in the trial."""
    style = blueprint["style"]
    bg = bytes.fromhex(style["background"][1:])
    blocks = blueprint["blocks"]
    decorated = any(b.get("frame", "none") != "none" or b.get("header", "none") != "none"
                    or b["kind"] == "icon" for b in blocks)
    # Inspect paint attributes and chart configuration, excluding prose and metadata.
    paint = re.findall(r'''(?:style|fill|stroke|stop-color)=["']([^"']+)["']''', html, re.I)
    paint.extend(re.findall(r"<script\b[^>]*application/json[^>]*>(.*?)</script>", html, re.S | re.I))
    actual = [bytes.fromhex(c) for c in set(re.findall(r"#([a-fA-F0-9]{6})\b", " ".join(paint)))]
    for role in ("primary", "accent"):
        color = bytes.fromhex(style[role][1:])
        if max(color)-min(color) < 36 or dist(color, bg) < 65:
            continue
        if decorated or any(b.get("accent_role") == role for b in blocks):
            if not any(dist(color, c) <= 60 for c in actual):
                return False
    return True


def _verify_blueprint_trials(blueprint: dict[str, Any], *,
                             pixel_support: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run real deterministic verification across short, long-stress, and cross-domain cases."""
    is_v2 = _is_v2_blueprint(blueprint)
    cases = (
        block_compiler.synthetic_block_trial_cases(blueprint)
        if is_v2
        else archetype_compiler.synthetic_trial_cases(blueprint)
    )
    if len(cases) < 3:
        raise ValueError("insufficient_synthetic_trial_cases")

    case_results: list[dict[str, Any]] = []
    all_passed = True
    cross_domain_passed = False
    topo_scores: list[float] = []
    trial_pages: list[tuple[Path, dict[str, Any]]] = []
    shrunk = 0
    brand_ok = True

    with TemporaryDirectory(prefix="memoppt-img-trial-") as tmp:
        root = Path(tmp)
        for idx, case in enumerate(cases, 1):
            reduced = case.get("shrunk_blocks") or 0
            shrunk += reduced if isinstance(reduced, int) else len(reduced)
            cname = str(case.get("name") or f"case_{idx}")
            cdir = root / f"case_{idx}_{re.sub(r'[^A-Za-z0-9_-]', '_', cname)}"
            hdir = cdir / "html"
            rdir = cdir / "render"
            sdir = cdir / "scene"
            hdir.mkdir(parents=True, exist_ok=True)
            facts_p = cdir / "facts.json"
            facts_p.write_text(json.dumps(case["facts"], ensure_ascii=False), encoding="utf-8")

            trial_facts = html_fact_inject._normalize_facts(case["facts"])
            if is_v2:
                compiled = block_compiler.compile_block_graph_html(
                    blueprint,
                    case["bindings"],
                    page_id="p01",
                    graph_id="arc_trial",
                    trial_mode=True,
                    fact_values=trial_facts,
                )
            else:
                compiled = archetype_compiler.compile_archetype_html(
                    blueprint,
                    case["bindings"],
                    page_id="p01",
                    archetype_id="arc_trial",
                    trial_mode=True,
                    fact_values=trial_facts,
                )
            (hdir / "01_trial.html").write_text(compiled["html"], encoding="utf-8")

            inj = html_fact_inject.inject_html_dir(hdir, rdir, facts_path=facts_p)
            if inj["status"] != "passed":
                all_passed = False
                case_results.append({
                    "name": cname,
                    "passed": False,
                    "stage": "html_fact_inject",
                    "problems": inj.get("problems", []),
                })
                continue

            page, = Path(inj["metrics"]["html_dir"]).glob("*.html")
            if is_v2 and not _brand_preserved(blueprint, page.read_text(encoding="utf-8")):
                brand_ok = False
            scene_rep = html_to_scene.extract_deck(
                inj["metrics"]["html_dir"],
                sdir,
            )
            if scene_rep["status"] != "passed":
                all_passed = False
                case_results.append({
                    "name": cname,
                    "passed": False,
                    "stage": "html_to_scene",
                    "problems": scene_rep.get("problems", []),
                })
                continue

            fact_lock = json.loads(Path(inj["metrics"]["fact_lock"]).read_text(encoding="utf-8"))
            scene_file = Path(scene_rep["metrics"]["scene_path"])
            if not scene_file.is_absolute():
                scene_file = sdir / scene_file
            lint_rep = deck_lint.lint_scene(scene_file, fact_lock=fact_lock)
            problems = list(lint_rep.get("problems", []))
            stage = "deck_lint"
            topo_score = None
            if is_v2:
                topo_rep = topology_lint.lint_topology(scene_file, blueprint, strict=True)
                topo_score = float(topo_rep.get("structural_score", 0.0))
                topo_scores.append(topo_score)
                if topo_rep["status"] != "passed" or topo_score < 0.99:
                    stage = "topology_lint"
                    problems.extend(topo_rep.get("problems") or [{"code": "low_topology_score"}])
            ok = lint_rep["status"] == "passed" and not problems
            if not ok:
                all_passed = False
            elif cname == "cross_domain_transfer":
                cross_domain_passed = True

            entry: dict[str, Any] = {
                "name": cname,
                "passed": ok,
                "stage": stage,
                "problems": problems[:5],
                "elements": scene_rep["metrics"].get("total_elements", 0),
                "facts_injected": inj["metrics"].get("facts_injected", 0),
            }
            if topo_score is not None:
                entry["topology_score"] = topo_score
            case_results.append(entry)
            trial_pages.append((page, entry))

        all_visual_ok = False
        if trial_pages:
            critic = visual_critic.critique_html_dir([path for path, _ in trial_pages])
            slides = critic.get("slides", [])
            all_visual_ok = (critic["status"] == "passed" and not critic.get("problems")
                             and len(slides) == len(cases))
            for (_, entry), slide in zip(trial_pages, slides):
                # Only codes are persisted, never DOM snippets or local filenames.
                entry["visual_problems"] = [p["code"] for p in slide["problems"]]
                entry["visual_warnings"] = [p["code"] for p in slide["warnings"]]
                entry["block_frames_checked"] = slide["dom"]["block_frames_checked"]

    alignment = float(pixel_support.get("reference_alignment_score", 0.0)) if pixel_support is not None else None
    visual_ok = bool(all_passed and all_visual_ok)
    ref_fidelity = bool(
        is_v2
        and visual_ok
        and brand_ok
        and topo_scores
        and min(topo_scores) >= 0.99
        and pixel_support
        and pixel_support.get("supported")
        and alignment is not None
        and alignment >= 0.65
    )
    out: dict[str, Any] = {
        "all_passed": all_passed,
        "blueprint_trial_passed": all_passed,
        "reference_alignment_score": alignment,
        "reference_fidelity": ref_fidelity,
        "transfer_verified": bool(all_passed and cross_domain_passed),
        "visual_verified": visual_ok,
        "brand_color_preserved": brand_ok if is_v2 else None,
        "trial_shrunk_blocks": shrunk,
        "warnings": [] if brand_ok else ["brand_color_dropped"],
        "trial_cases_passed": sum(1 for r in case_results if r["passed"]),
        "trial_cases_total": len(case_results),
        "cases": case_results,
        "compiler_version": block_compiler.BLOCK_COMPILER_VERSION if is_v2 else archetype_compiler.COMPILER_VERSION,
    }
    if topo_scores:
        out["topology_score"] = round(min(topo_scores), 4)
    if blueprint.get("source_ref"):
        out["source_ref"] = image_store.clean_source_ref(blueprint["source_ref"])
    return out


def learn_image_cmd(
    library: Path | str | None,
    source_path: str | Path,
    genre: str,
    *,
    blueprint_path: str | Path | None = None,
    scope: str = "all",
    confirmed: bool = False,
    sha256_digest: str | None = None,
) -> dict[str, Any]:
    if scope not in ("style", "archetype", "all"):
        raise ValueError("invalid_image_learn_scope")
    canon_genre = normalize_genre(genre, strict=True)
    src = Path(source_path)
    if not src.is_file():
        raise ValueError(f"image_not_found: {source_path}")
    source_sha = _sha256_bytes(src.read_bytes())
    obs = image_inspect.inspect_image(src)

    # Style-only path (works on ANY aspect ratio, including tall posters!)
    if scope == "style" and not blueprint_path:
        style_payload = {
            "genre": canon_genre,
            "scope": "style",
            "source_sha256": source_sha,
            "tone": obs["tone"],
            "palette": obs["palette"],
        }
        proposal_sha = _sha256_bytes(_canonical_json(style_payload).encode("utf-8"))
        if confirmed is not True:
            return {
                "status": "preview",
                "requires_confirmation": True,
                "proposal_sha256": proposal_sha,
                "source_sha256": source_sha,
                "genre": canon_genre,
                "scope": "style",
                "origin": "image_pixel_measured",
                "geometry_basis": "pixel_measured",
                "tone": obs["tone"],
                "palette": obs["palette"],
                "dimensions": obs["dimensions"],
            }
        if not sha256_digest or sha256_digest != proposal_sha:
            raise ValueError("image_learn_confirmation_mismatch")
        saved = image_store.save_style(
            library,
            genre=canon_genre,
            tone=obs["tone"],
            palette=obs["palette"],
            source_digest=source_sha,
            origin="image_pixel_measured",
            geometry_basis="pixel_measured",
        )
        return {
            "status": saved["status"],
            "confirmed": True,
            "proposal_sha256": proposal_sha,
            "source_sha256": source_sha,
            "scope": "style",
            "style": saved,
        }

    # Archetype or All path (requires validated host-inferred blueprint!)
    if not blueprint_path:
        raise ValueError("blueprint_required_for_archetype_scope")
    bp_file = Path(blueprint_path)
    if not bp_file.is_file():
        raise ValueError(f"blueprint_not_found: {blueprint_path}")
    raw_bp = json.loads(bp_file.read_text(encoding="utf-8"))
    is_v2 = _is_v2_blueprint(raw_bp)
    legacy_ref = None
    if is_v2:
        raw_bp = dict(raw_bp)
        raw_bp["origin"] = "image_host_inferred"
        raw_bp["geometry_basis"] = "host_estimated"
        raw_bp["source_content"] = "excluded"
        # v5.0 can compile the graph but cannot consume v5.1 provenance.
        if "source_ref" in raw_bp and not hasattr(block_graph, "_validate_source_ref"):
            legacy_ref = image_store.clean_source_ref(raw_bp.pop("source_ref"))
        clean_bp = block_graph.validate_block_graph(raw_bp)
        arch_label = str(clean_bp.get("archetype_hint") or "block_graph")
        cver = block_compiler.BLOCK_COMPILER_VERSION
    else:
        clean_bp = archetype_compiler.validate_blueprint(raw_bp)
        arch_label = clean_bp["archetype"]
        cver = archetype_compiler.COMPILER_VERSION

    support = image_inspect.check_blueprint_pixel_support(clean_bp, obs)
    if scope in ("archetype", "all") and not support["supported"]:
        reasons = ",".join(support.get("blocking_reasons") or ["unsupported_image_aspect"])
        raise ValueError(f"image_not_eligible_for_archetype: {reasons}")

    verification = _verify_blueprint_trials(clean_bp, pixel_support=support)
    if not verification["all_passed"]:
        failed = [f"{c['name']}({c['stage']})" for c in verification["cases"] if not c["passed"]]
        raise ValueError("blueprint_trial_failed: " + ", ".join(failed))
    completeness = None
    if is_v2:
        completeness = _learning_completeness(src, clean_bp)
        # Never claim full reference fidelity when the Host explicitly left critical elements out.
        if completeness["omitted_critical_count"] > 0:
            verification["reference_fidelity"] = False
        verification["learning_completeness"] = completeness
        verification["trial_reliability"] = {
            "blueprint_trial_passed": verification["blueprint_trial_passed"],
            "visual_verified": verification["visual_verified"],
            "transfer_verified": verification["transfer_verified"],
            "topology_score": verification.get("topology_score"),
        }

    proposal_body = {
        "genre": canon_genre,
        "scope": scope,
        "source_sha256": source_sha,
        "blueprint": clean_bp,
        "compiler_version": cver,
        "trial_cases_passed": verification["trial_cases_passed"],
        "transfer_verified": verification["transfer_verified"],
    }
    if legacy_ref:
        proposal_body["source_ref"] = verification["source_ref"] = legacy_ref
    proposal_sha = _sha256_bytes(_canonical_json(proposal_body).encode("utf-8"))

    if confirmed is not True:
        prev_out: dict[str, Any] = {
            "status": "preview",
            "requires_confirmation": True,
            "proposal_sha256": proposal_sha,
            "source_sha256": source_sha,
            "schema": clean_bp.get("schema", "memoppt.blueprint/1"),
            "genre": canon_genre,
            "scope": scope,
            "archetype": arch_label,
            "origin": clean_bp["origin"],
            "geometry_basis": clean_bp["geometry_basis"],
            "pixel_support": support,
            "verification": verification,
        }
        if is_v2:
            prev_out["block_count"] = len(clean_bp["blocks"])
            prev_out["relation_count"] = len(clean_bp["relations"])
            prev_out["learning_completeness"] = completeness
            prev_out["trial_reliability"] = verification["trial_reliability"]
            if verification.get("source_ref"):
                prev_out["source_ref"] = verification["source_ref"]
        return prev_out

    if not sha256_digest or sha256_digest != proposal_sha:
        raise ValueError("image_learn_confirmation_mismatch")

    result: dict[str, Any] = {
        "status": "saved",
        "confirmed": True,
        "proposal_sha256": proposal_sha,
        "source_sha256": source_sha,
        "schema": clean_bp.get("schema", "memoppt.blueprint/1"),
        "genre": canon_genre,
        "scope": scope,
        "pixel_support": support,
        "verification": verification,
    }
    if scope in ("style", "all"):
        result["style"] = image_store.save_style(
            library,
            genre=canon_genre,
            tone=clean_bp["style"]["tone"],
            palette=clean_bp["style"],
            source_digest=source_sha,
            origin="image_host_inferred",
            geometry_basis="host_estimated",
        )
    if scope in ("archetype", "all"):
        result["archetype"] = image_store.save_archetype(
            library,
            genre=canon_genre,
            blueprint=clean_bp,
            verification=verification,
            source_digest=source_sha,
            compiler_version=cver,
            origin="image_host_inferred",
            geometry_basis="host_estimated",
        )
    return result


def _inject_auto_chart_previews(html_text: str, facts_map: dict[str, Any] | None) -> str:
    """Inject deterministic ``data-ppt-auto-chart='1'`` SVG previews into chart containers.

    Preserves the original ``<script type="application/json">`` (including ``{"fact": "Fxx"}``
    references) untouched so downstream ``html_fact_inject`` / ``build --facts`` still enforces
    fact locking while replacing the auto SVG preview cleanly.
    """
    if 'data-ppt="chart"' not in html_text and "data-ppt='chart'" not in html_text:
        return html_text
    spans: list[tuple[int, int, str]] = []
    pos = 0
    while True:
        cm = html_fact_inject._CHART_CONTAINER_OPEN_RE.search(html_text, pos)
        if not cm:
            break
        tag = cm.group("tag")
        end_idx = html_fact_inject._find_balanced_element_end(html_text, tag, cm.end())
        if end_idx == -1:
            pos = cm.end()
            continue
        close_len = len(f"</{tag}>")
        inner = html_text[cm.end() : end_idx - close_len]
        sm = html_fact_inject._CHART_SCRIPT_RE.search(inner)
        if sm is None or 'data-ppt-auto-chart="1"' in inner:
            pos = end_idx
            continue
        try:
            obj = json.loads(sm.group(2).strip())
        except Exception:
            pos = end_idx
            continue
        if isinstance(obj, dict):
            preview_obj = json.loads(json.dumps(obj))
            if facts_map is not None:
                errs: list[str] = []
                preview_obj, _ = html_fact_inject._resolve_chart_json_obj(
                    preview_obj, "preview.html", facts_map, False, set(), errs
                )
            else:
                errs = []
            if not errs:
                try:
                    svg = html_fact_inject._render_chart_preview_svg(preview_obj)
                except Exception:
                    svg = ""
                if svg:
                    insert_at = cm.end() + sm.end()
                    spans.append((insert_at, insert_at, "\n" + svg))
        pos = end_idx
    if not spans:
        return html_text
    for s_i, e_i, rep in reversed(spans):
        html_text = html_text[:s_i] + rep + html_text[e_i:]
    return html_text


def apply_archetype_cmd(
    project: str | Path,
    archetype_id: str,
    bindings_path: str | Path,
    library: Path | str | None,
    *,
    facts_path: str | Path | None = None,
    force_overwrite: bool = False,
    profile: str = "editorial",
    emit_recipe: bool = False,
    prefs: dict[str, Any] | None = None,
    allow_partial: bool = False,
    render_relations: bool = True,
    emit_payload: bool = False,
) -> dict[str, Any]:
    rec = image_store.get_archetype(library, archetype_id)
    bp = rec["blueprint"]

    b_file = Path(bindings_path)
    if not b_file.is_file():
        raise ValueError(f"bindings_not_found: {bindings_path}")
    bindings = json.loads(b_file.read_text(encoding="utf-8"))
    if not isinstance(bindings, dict):
        raise ValueError("invalid_bindings_json")

    page_id = str(bindings.get("page_id") or "p01").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", page_id):
        raise ValueError("invalid_page_id")

    facts_sha = None
    facts_map: dict[str, Any] | None = None
    if facts_path and Path(facts_path).is_file():
        f_bytes = Path(facts_path).read_bytes()
        facts_sha = _sha256_bytes(f_bytes)
        facts_map = html_fact_inject._normalize_facts(json.loads(f_bytes.decode("utf-8")))

    is_v2 = _is_v2_blueprint(bp)
    if is_v2:
        compiled = block_compiler.compile_block_graph_html(
            bp,
            bindings,
            page_id=page_id,
            graph_id=archetype_id,
            trial_mode=False,
            fact_values=facts_map,
            prefs=prefs,
            render_relations=render_relations,
        )
        expected_cver = block_compiler.BLOCK_COMPILER_VERSION
    else:
        compiled = archetype_compiler.compile_archetype_html(
            bp,
            bindings,
            page_id=page_id,
            archetype_id=archetype_id,
            trial_mode=False,
            profile=profile,
            fact_values=facts_map,
        )
        expected_cver = archetype_compiler.COMPILER_VERSION

    if compiled["fact_ids"]:
        if facts_map is None:
            raise ValueError("facts_required_for_archetype_bindings")
        missing = [fid for fid in compiled["fact_ids"] if fid not in facts_map]
        if missing:
            raise ValueError("unknown_facts: " + ",".join(missing))

    unrendered = list(compiled.get("unrendered_required_blocks") or []) if is_v2 else []
    binding_hints = list(compiled.get("binding_hints") or []) if is_v2 else []
    if is_v2 and unrendered and not allow_partial:
        rendered_n = len(compiled.get("rendered_blocks") or [])
        total_req = rendered_n + len(unrendered)
        return {
            "status": "failed",
            "problems": [
                f"incomplete_archetype_render: {len(unrendered)} required block(s) not rendered ({', '.join(unrendered)}; "
                f"rendered {rendered_n}/{total_req}). Check expected keys via `memoppt slot-brief --id {archetype_id}` "
                f"or pass --allow-partial for draft inspection."
            ],
            "page_id": page_id,
            "archetype_id": archetype_id,
            "schema": bp.get("schema", "memoppt.blueprint/2"),
            "rendered_blocks": compiled.get("rendered_blocks", []),
            "unrendered_required_blocks": unrendered,
            "binding_hints": binding_hints,
            "fit_warnings": compiled.get("fit_warnings", []),
        }

    pdir = Path(project)
    html_dir = pdir / "html"
    html_dir.mkdir(parents=True, exist_ok=True)
    out_html = html_dir / f"{page_id}.html"
    if out_html.exists() and not force_overwrite:
        raise ValueError(f"target_html_exists: {out_html.name}")
    html_with_previews = _inject_auto_chart_previews(compiled["html"], facts_map)
    html_bytes = html_with_previews.encode("utf-8")
    out_html.write_bytes(html_bytes)

    comp_req = compiled.get("image_request") if isinstance(compiled.get("image_request"), dict) else {}
    image_request = None
    image_requests: list[dict[str, Any]] = []
    if is_v2:
        image_requests = list(compiled.get("image_requests") or [])
        needs_image = bool(image_requests)
        if image_requests:
            first_req = image_requests[0]
            image_request = {
                **first_req,
                "page_id": page_id,
                "archetype_id": archetype_id,
                "asset_id": bindings.get("asset_id") or first_req.get("asset_id") or f"{page_id}_hero",
                "entity_id": bindings.get("entity_id"),
            }
    else:
        needs_image = bool(compiled.get("needs_image"))
        hero_slot = bp.get("slots", {}).get("hero_visual_slot")
        if needs_image and isinstance(hero_slot, dict):
            image_request = {
                **comp_req,
                "page_id": page_id,
                "archetype_id": archetype_id,
                "asset_policy": hero_slot.get("asset_policy", "new_text_free_asset"),
                "framing": hero_slot.get("framing", "center"),
                "slot_box": hero_slot.get("box"),
                "asset_id": bindings.get("asset_id") or f"{page_id}_hero",
                "entity_id": bindings.get("entity_id"),
                "subject": bindings.get("hero_subject") or bindings.get("title"),
            }

    recipe_file = None
    if emit_recipe:
        if __package__:
            from . import design_recipe
        else:
            import design_recipe
        rec_out = design_recipe.build_recipe(
            library,
            archetype_id=archetype_id,
            project=pdir,
            out_path=pdir / "recipes" / f"{page_id}.recipe.json",
            force_overwrite=force_overwrite,
            prefs=prefs,
        )
        recipe_file = rec_out["recipe_file"]

    slot_summary = (
        {
            "rendered_blocks": compiled.get("rendered_blocks", []),
            "structural_blocks": compiled.get("structural_blocks", []),
            "rendered_relations": compiled.get("rendered_relations", []),
            "graph_block_count": compiled.get("graph_block_count", len(bp.get("blocks", []))),
        }
        if is_v2
        else compiled["slot_summary"]
    )
    receipt = {
        "page_id": page_id,
        "archetype_id": archetype_id,
        "schema": bp.get("schema", "memoppt.blueprint/1"),
        "archetype": rec["archetype"],
        "origin": rec["origin"],
        "geometry_basis": rec["geometry_basis"],
        "intent": compiled.get("intent", "overview"),
        "profile": "block_graph" if is_v2 else compiled.get("profile", profile),
        "compiler_version": compiled.get("compiler_version", expected_cver),
        "html_file": out_html.name,
        "html_sha256": _sha256_bytes(html_bytes),
        "facts_sha256": facts_sha,
        "needs_image": needs_image,
        "image_request": image_request,
        **({"image_requests": image_requests} if is_v2 else {}),
        "slot_summary": slot_summary,
        "quality_metrics": compiled.get("quality_metrics"),
        "recipe_file": recipe_file,
    }
    receipt_path = write_json(pdir / "archetypes" / f"{page_id}.json", receipt)
    payload_slide: dict[str, Any] = {
        "page_id": page_id,
        "intent": compiled.get("intent", "metrics"),
        "archetype_id": archetype_id,
    }
    if is_v2 and image_requests:
        payload_slide["media_slots"] = {
            (req.get("block_id") or req.get("slot_id") or f"img_{i}"): {
                "slot_id": req.get("slot_id") or f"{page_id}_{req.get('block_id') or i}",
                "subject": req.get("subject") or bindings.get("hero_subject") or bindings.get("title") or page_id,
                "aspect": req.get("aspect", "4:3"),
                "required": True,
            }
            for i, req in enumerate(image_requests, 1)
        }
    elif image_request:
        payload_slide["media"] = {
            "slot_id": page_id,
            "subject": image_request.get("subject") or page_id,
            "aspect": image_request.get("aspect", "4:3"),
            "required": True,
        }

    payload_file = None
    if emit_payload:
        p_path = pdir / "payload.json"
        if p_path.is_file():
            existing_p = json.loads(p_path.read_text(encoding="utf-8-sig"))
            slides_list = list(existing_p.get("slides") or [])
            replaced = False
            for idx, sl in enumerate(slides_list):
                if isinstance(sl, dict) and sl.get("page_id") == page_id:
                    slides_list[idx] = payload_slide
                    replaced = True
                    break
            if not replaced:
                slides_list.append(payload_slide)
            existing_p["slides"] = slides_list
            payload_doc = existing_p
        else:
            prep_genre = None
            prep_f = pdir / "prepare.json"
            if prep_f.is_file():
                try:
                    prep_genre = json.loads(prep_f.read_text(encoding="utf-8-sig")).get("genre")
                except Exception:
                    prep_genre = None
            payload_doc = {
                "genre": prep_genre or rec.get("genre") or "executive_report",
                "slides": [payload_slide],
            }
        write_json(p_path, payload_doc)
        payload_file = str(p_path.resolve())

    out = {
        "page_id": page_id,
        "archetype_id": archetype_id,
        "schema": bp.get("schema", "memoppt.blueprint/1"),
        "archetype": rec["archetype"],
        "origin": rec["origin"],
        "profile": "block_graph" if is_v2 else compiled.get("profile", profile),
        "compiler_version": compiled.get("compiler_version", expected_cver),
        "html": str(out_html.resolve()),
        "receipt": str(receipt_path.resolve()),
        "needs_image": needs_image,
        "image_request": image_request,
        **({"image_requests": image_requests} if is_v2 else {}),
        "slot_summary": slot_summary,
        "fact_ids": compiled["fact_ids"],
        "quality_metrics": compiled.get("quality_metrics"),
        "fit_warnings": compiled.get("fit_warnings", []),
        "payload_slide": payload_slide,
        **({"payload": payload_file} if payload_file else {}),
        **({"unrendered_required_blocks": unrendered, "binding_hints": binding_hints} if unrendered else {}),
        **({"budget_audit": compiled.get("budget_audit")} if is_v2 and compiled.get("budget_audit") is not None else {}),
    }
    if recipe_file:
        out["recipe_file"] = recipe_file
    if rec.get("compiler_version") and str(rec["compiler_version"]) != str(expected_cver):
        out["warnings"] = ["verified_with_older_compiler"]
    return out


def inspect_blocks_cmd(
    source_path: str | Path,
    *,
    pages: list[int] | None = None,
) -> dict[str, Any]:
    """Read-only PPTX -> memoppt.blueprint/2 block-graph inspection (zero source text stored)."""
    src = Path(source_path)
    if src.suffix.lower() != ".pptx":
        raise ValueError("block_inspection_requires_pptx")
    if not src.is_file():
        raise ValueError(f"pptx_not_found: {source_path}")
    source_sha = _sha256_bytes(src.read_bytes())

    import element_inventory
    import style_dna

    deck = element_inventory.inventory_pptx(src, pages)
    dna = style_dna.resolve_style_dna(style_dna.extract_deck_style_dna(src, pages))
    slides_out: list[dict[str, Any]] = []
    for slide in deck["slides"]:
        pnum = int(slide["page"])
        try:
            graph = pptx_to_block_graph._extract(slide, deck["canvas"], dna)
            slides_out.append({
                "page": pnum,
                "status": "extracted",
                "schema": graph["schema"],
                "block_count": len(graph["blocks"]),
                "relation_count": len(graph["relations"]),
                "density": graph["style"]["density"],
                "graph": graph,
            })
        except ValueError as exc:
            slides_out.append({
                "page": pnum,
                "status": "skipped",
                "reason": str(exc),
            })
    return {
        "schema": block_graph.SCHEMA_V2,
        "source_sha256": source_sha,
        "origin": "ooxml_measured",
        "geometry_basis": "ooxml_measured",
        "extracted_pages": sum(1 for s in slides_out if s["status"] == "extracted"),
        "skipped_pages": sum(1 for s in slides_out if s["status"] == "skipped"),
        "slides": slides_out,
    }


def learn_blocks_cmd(
    library: Path | str | None,
    source_path: str | Path,
    genre: str,
    *,
    page: int = 1,
    confirmed: bool = False,
    sha256_digest: str | None = None,
) -> dict[str, Any]:
    """Two-phase verified PPTX slide -> memoppt.blueprint/2 learning (isolated from personal_layouts)."""
    canon_genre = normalize_genre(genre, strict=True)
    src = Path(source_path)
    if src.suffix.lower() != ".pptx":
        raise ValueError("block_learning_requires_pptx")
    if not src.is_file():
        raise ValueError(f"pptx_not_found: {source_path}")
    if page < 1:
        raise ValueError("invalid_page_number")
    source_sha = _sha256_bytes(src.read_bytes())
    graph = pptx_to_block_graph.extract_slide_block_graph(src, page=page)

    verification = _verify_blueprint_trials(graph)
    if not verification["all_passed"]:
        failed = [f"{c['name']}({c['stage']})" for c in verification["cases"] if not c["passed"]]
        raise ValueError("block_graph_trial_failed: " + ", ".join(failed))

    proposal_body = {
        "genre": canon_genre,
        "page": int(page),
        "source_sha256": source_sha,
        "graph": graph,
        "compiler_version": block_compiler.BLOCK_COMPILER_VERSION,
        "trial_cases_passed": verification["trial_cases_passed"],
        "transfer_verified": verification["transfer_verified"],
    }
    proposal_sha = _sha256_bytes(_canonical_json(proposal_body).encode("utf-8"))

    if confirmed is not True:
        return {
            "status": "preview",
            "requires_confirmation": True,
            "proposal_sha256": proposal_sha,
            "source_sha256": source_sha,
            "schema": block_graph.SCHEMA_V2,
            "genre": canon_genre,
            "page": int(page),
            "origin": "ooxml_measured",
            "geometry_basis": "ooxml_measured",
            "block_count": len(graph["blocks"]),
            "relation_count": len(graph["relations"]),
            "density": graph["style"]["density"],
            "verification": verification,
        }

    if not sha256_digest or sha256_digest != proposal_sha:
        raise ValueError("block_learn_confirmation_mismatch")

    saved = image_store.save_archetype(
        library,
        genre=canon_genre,
        blueprint=graph,
        verification=verification,
        source_digest=source_sha,
        compiler_version=block_compiler.BLOCK_COMPILER_VERSION,
        origin="ooxml_measured",
        geometry_basis="ooxml_measured",
    )
    return {
        "status": "saved",
        "confirmed": True,
        "proposal_sha256": proposal_sha,
        "source_sha256": source_sha,
        "schema": block_graph.SCHEMA_V2,
        "genre": canon_genre,
        "page": int(page),
        "verification": verification,
        "archetype": saved,
    }

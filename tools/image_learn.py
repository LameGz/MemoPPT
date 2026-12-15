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
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any

from _ooxml import write_json
from _taxonomy import normalize_genre
import archetype_compiler
import deck_lint
import html_fact_inject
import html_to_scene
import image_inspect
import image_store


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


def _verify_blueprint_trials(blueprint: dict[str, Any]) -> dict[str, Any]:
    """Run real deterministic verification across short, long-stress, and cross-domain cases."""
    cases = archetype_compiler.synthetic_trial_cases(blueprint)
    if len(cases) < 3:
        raise ValueError("insufficient_synthetic_trial_cases")

    case_results: list[dict[str, Any]] = []
    all_passed = True
    cross_domain_passed = False

    with TemporaryDirectory(prefix="memoppt-img-trial-") as tmp:
        root = Path(tmp)
        for idx, case in enumerate(cases, 1):
            cname = str(case.get("name") or f"case_{idx}")
            cdir = root / f"case_{idx}_{re.sub(r'[^A-Za-z0-9_-]', '_', cname)}"
            hdir = cdir / "html"
            rdir = cdir / "render"
            sdir = cdir / "scene"
            hdir.mkdir(parents=True, exist_ok=True)
            facts_p = cdir / "facts.json"
            facts_p.write_text(json.dumps(case["facts"], ensure_ascii=False), encoding="utf-8")

            trial_facts = html_fact_inject._normalize_facts(case["facts"])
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
            problems = lint_rep.get("problems", [])
            ok = lint_rep["status"] == "passed" and not problems
            if not ok:
                all_passed = False
            elif cname == "cross_domain_transfer":
                cross_domain_passed = True

            case_results.append({
                "name": cname,
                "passed": ok,
                "stage": "deck_lint",
                "problems": problems[:5],
                "elements": scene_rep["metrics"].get("total_elements", 0),
                "facts_injected": inj["metrics"].get("facts_injected", 0),
            })

    return {
        "all_passed": all_passed,
        "blueprint_trial_passed": all_passed,
        "reference_fidelity": False,  # Reference image geometry is not pixel-compared against compiled output
        "transfer_verified": bool(all_passed and cross_domain_passed),
        "visual_verified": False,
        "trial_cases_passed": sum(1 for r in case_results if r["passed"]),
        "trial_cases_total": len(case_results),
        "cases": case_results,
        "compiler_version": archetype_compiler.COMPILER_VERSION,
    }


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
    clean_bp = archetype_compiler.validate_blueprint(raw_bp)

    support = image_inspect.check_blueprint_pixel_support(clean_bp, obs)
    if scope in ("archetype", "all") and not support["supported"]:
        reasons = ",".join(support.get("blocking_reasons") or ["unsupported_image_aspect"])
        raise ValueError(f"image_not_eligible_for_archetype: {reasons}")

    verification = _verify_blueprint_trials(clean_bp)
    if not verification["all_passed"]:
        failed = [f"{c['name']}({c['stage']})" for c in verification["cases"] if not c["passed"]]
        raise ValueError("blueprint_trial_failed: " + ", ".join(failed))

    proposal_body = {
        "genre": canon_genre,
        "scope": scope,
        "source_sha256": source_sha,
        "blueprint": clean_bp,
        "compiler_version": archetype_compiler.COMPILER_VERSION,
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
            "genre": canon_genre,
            "scope": scope,
            "archetype": clean_bp["archetype"],
            "origin": clean_bp["origin"],
            "geometry_basis": clean_bp["geometry_basis"],
            "pixel_support": support,
            "verification": verification,
        }

    if not sha256_digest or sha256_digest != proposal_sha:
        raise ValueError("image_learn_confirmation_mismatch")

    result: dict[str, Any] = {
        "status": "saved",
        "confirmed": True,
        "proposal_sha256": proposal_sha,
        "source_sha256": source_sha,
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
            compiler_version=archetype_compiler.COMPILER_VERSION,
        )
    return result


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

    compiled = archetype_compiler.compile_archetype_html(
        bp,
        bindings,
        page_id=page_id,
        archetype_id=archetype_id,
        trial_mode=False,
        profile=profile,
        fact_values=facts_map,
    )

    if compiled["fact_ids"]:
        if facts_map is None:
            raise ValueError("facts_required_for_archetype_bindings")
        missing = [fid for fid in compiled["fact_ids"] if fid not in facts_map]
        if missing:
            raise ValueError("unknown_facts: " + ",".join(missing))

    pdir = Path(project)
    html_dir = pdir / "html"
    html_dir.mkdir(parents=True, exist_ok=True)
    out_html = html_dir / f"{page_id}.html"
    if out_html.exists() and not force_overwrite:
        raise ValueError(f"target_html_exists: {out_html.name}")
    html_bytes = compiled["html"].encode("utf-8")
    out_html.write_bytes(html_bytes)

    hero_slot = bp.get("slots", {}).get("hero_visual_slot")
    comp_req = compiled.get("image_request") if isinstance(compiled.get("image_request"), dict) else {}
    image_request = None
    if compiled["needs_image"] and isinstance(hero_slot, dict):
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
        )
        recipe_file = rec_out["recipe_file"]

    receipt = {
        "page_id": page_id,
        "archetype_id": archetype_id,
        "archetype": rec["archetype"],
        "origin": rec["origin"],
        "geometry_basis": rec["geometry_basis"],
        "intent": compiled["intent"],
        "profile": compiled.get("profile", profile),
        "compiler_version": compiled.get("compiler_version", archetype_compiler.COMPILER_VERSION),
        "html_file": out_html.name,
        "html_sha256": _sha256_bytes(html_bytes),
        "facts_sha256": facts_sha,
        "needs_image": compiled["needs_image"],
        "image_request": image_request,
        "slot_summary": compiled["slot_summary"],
        "quality_metrics": compiled.get("quality_metrics"),
        "recipe_file": recipe_file,
    }
    receipt_path = write_json(pdir / "archetypes" / f"{page_id}.json", receipt)
    out = {
        "page_id": page_id,
        "archetype_id": archetype_id,
        "archetype": rec["archetype"],
        "origin": rec["origin"],
        "profile": compiled.get("profile", profile),
        "compiler_version": compiled.get("compiler_version", archetype_compiler.COMPILER_VERSION),
        "html": str(out_html.resolve()),
        "receipt": str(receipt_path.resolve()),
        "needs_image": compiled["needs_image"],
        "image_request": image_request,
        "slot_summary": compiled["slot_summary"],
        "fact_ids": compiled["fact_ids"],
        "quality_metrics": compiled.get("quality_metrics"),
        "fit_warnings": compiled.get("fit_warnings", []),
    }
    if recipe_file:
        out["recipe_file"] = recipe_file
    if rec.get("compiler_version") and str(rec["compiler_version"]) != str(archetype_compiler.COMPILER_VERSION):
        out["warnings"] = ["verified_with_older_compiler"]
    return out

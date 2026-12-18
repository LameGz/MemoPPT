"""Stateless multi-slot media handoff contracts (memoppt.media-requests/2 & memoppt.assets/2).

Supports both:
- Legacy v4 per-page ``memoppt.assets/1`` manifests (100% backward-compatible), and
- v5.2 multi-slot ``memoppt.media-requests/2`` / ``memoppt.assets/2`` contracts keyed by ``slot_id``
  so Hermes (knowledge-base/MCP search) or Coding Agents (local ``asset_find`` / ``pdf_figure``)
  can bind multiple existing images per slide with aspect/PPI/alpha verification.
"""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from typing import Any

from _ooxml import write_json
import visual_media

MEDIA_REQUESTS_SCHEMA = "memoppt.media-requests/2"
ASSETS_V1_SCHEMA = "memoppt.assets/1"
ASSETS_V2_SCHEMA = "memoppt.assets/2"
_FIT_MODES = ("auto", "contain", "cover")
_ASSET_SOURCES = ("user_supplied", "pdf_crop", "project_library", "brand_shared", "generated")
_CONTAIN_ONLY_POLICIES = frozenset({"logo", "chart", "diagram", "screenshot", "icon", "pdf_crop"})


def _slot_aspect(box: list[float] | None, fallback: str | None = None) -> float:
    if isinstance(box, list) and len(box) == 4 and box[2] > 0 and box[3] > 0:
        return round((float(box[2]) * 1280.0) / max(1.0, float(box[3]) * 720.0), 4)
    if isinstance(fallback, str) and ":" in fallback:
        parts = fallback.split(":", 1)
        try:
            a, b = float(parts[0]), float(parts[1])
            if a > 0 and b > 0:
                return round(a / b, 4)
        except ValueError:
            pass
    return 1.3333


def _slot_min_px(box: list[float] | None) -> list[int]:
    if isinstance(box, list) and len(box) == 4 and box[2] > 0 and box[3] > 0:
        return [max(240, round(float(box[2]) * 1280.0)), max(180, round(float(box[3]) * 720.0))]
    return [480, 360]


def _suggested_fit(policy: str, explicit_fit: str | None = None) -> str:
    if explicit_fit in ("contain", "cover"):
        return explicit_fit
    if policy in _CONTAIN_ONLY_POLICIES:
        return "contain"
    return "auto"


def _request_id(project_id: str, page_id: str, slot_id: str, box: Any, routing: dict[str, Any] | None = None) -> str:
    payload: list[Any] = [project_id, page_id, slot_id, box]
    if routing and routing.get("generation"):
        payload.append(routing["generation"].get("prompt"))
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode("utf-8")).hexdigest()[:16]


def collect_media_requests(
    project: str | Path,
    slides: list[dict[str, Any]] | None = None,
    *,
    project_id: str | None = None,
) -> dict[str, Any]:
    """Emit ``memoppt.media-requests/2`` scanning both ``layout_fills/`` and ``archetypes/``."""
    pdir = Path(project)
    pid_tag = project_id or pdir.name
    slide_by_pid: dict[str, dict[str, Any]] = {}
    if isinstance(slides, list):
        for i, sl in enumerate(slides, 1):
            spid = str(sl.get("page_id") or f"p{i:02d}")
            slide_by_pid[spid] = sl

    items: list[dict[str, Any]] = []
    seen_slots: set[str] = set()

    def _add_req(page_id: str, slot_id: str, block_id: str, raw: dict[str, Any], origin: str) -> None:
        if slot_id in seen_slots:
            return
        seen_slots.add(slot_id)
        box = raw.get("slot_box") or raw.get("box")
        if not (isinstance(box, list) and len(box) == 4) and isinstance(raw.get("box_px"), list) and len(raw["box_px"]) == 4:
            bx, by, bw, bh = raw["box_px"]
            box = [round(bx / 1280.0, 6), round(by / 720.0, 6), round(bw / 1280.0, 6), round(bh / 720.0, 6)]
        policy = str(raw.get("policy") or raw.get("asset_policy") or "any")
        if policy == "new_text_free_asset":
            policy = "diagram"
        aspect = _slot_aspect(box, raw.get("aspect"))
        routing = visual_media.route(raw, policy, aspect)
        items.append({
            "request_id": _request_id(pid_tag, page_id, slot_id, box, routing),
            "page_id": page_id,
            "slot_id": slot_id,
            "block_id": block_id,
            "origin": origin,
            "box": box if isinstance(box, list) and len(box) == 4 else None,
            "aspect": aspect,
            "min_px": _slot_min_px(box),
            "policy": policy,
            "suggested_fit": "contain" if routing["visual"].get("role") in visual_media.EVIDENCE else _suggested_fit(policy, raw.get("fit")),
            "transparent_bg": bool(raw.get("transparent_bg", False)),
            "required": bool(raw.get("required", True)),
            **routing,
            **({"entity_id": raw["entity_id"]} if raw.get("entity_id") else {}),
            **({"asset_id": raw["asset_id"]} if raw.get("asset_id") else {}),
            **({"subject": raw["subject"]} if raw.get("subject") else {}),
        })

    # 1. Scan v5 archetype receipts (multi-slot per page supported via image_requests[])
    arc_dir = pdir / "archetypes"
    if arc_dir.is_dir():
        for rec_file in sorted(arc_dir.glob("*.json")):
            try:
                rec = json.loads(rec_file.read_bytes())
            except Exception:
                continue
            page_id = str(rec.get("page_id") or rec_file.stem)
            reqs = rec.get("image_requests")
            if isinstance(reqs, list) and reqs:
                for idx, req in enumerate(reqs, 1):
                    if not isinstance(req, dict):
                        continue
                    bid = str(req.get("block_id") or f"media_{idx}")
                    sid = str(req.get("slot_id") or f"{page_id}_{bid}")
                    _add_req(page_id, sid, bid, req, "archetype")
            elif isinstance(rec.get("image_request"), dict):
                req = rec["image_request"]
                bid = str(req.get("block_id") or "hero")
                sid = str(req.get("slot_id") or f"{page_id}_{bid}")
                _add_req(page_id, sid, bid, req, "archetype")

    # 2. Scan v4 layout_fills receipts (per-page single slot)
    fill_dir = pdir / "layout_fills"
    if fill_dir.is_dir():
        for rec_file in sorted(fill_dir.glob("*.json")):
            try:
                rec = json.loads(rec_file.read_bytes())
            except Exception:
                continue
            req = rec.get("image_request")
            if not isinstance(req, dict):
                continue
            page_id = str(rec.get("page_id") or rec_file.stem)
            sid = str(req.get("slot_id") or page_id)
            _add_req(page_id, sid, str(req.get("block_id") or "media"), req, "layout_fill")

    # 3. Also include payload-declared media / media_slots not already emitted by receipts
    for spid, sl in slide_by_pid.items():
        mslots = sl.get("media_slots")
        if isinstance(mslots, dict):
            for bid, mspec in mslots.items():
                if not isinstance(mspec, dict):
                    continue
                sid = str(mspec.get("slot_id") or f"{spid}_{bid}")
                _add_req(spid, sid, str(bid), mspec, "payload_slot")
        media = sl.get("media")
        if isinstance(media, dict):
            sid = str(media.get("slot_id") or spid)
            _add_req(spid, sid, str(media.get("block_id") or "media"), media, "payload_media")

    return {
        "schema": MEDIA_REQUESTS_SCHEMA,
        "project_id": pid_tag,
        "requests": items,
    }


def requests(project, slides):
    """Collect active image receipts from ``layout_fills/`` and ``archetypes/`` keyed by slot/page id."""
    pdir = Path(project)
    result: dict[str, dict[str, Any]] = {}
    seen = set()
    for i, slide in enumerate(slides, 1):
        pid = str(slide.get("page_id") or f"p{i:02d}")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid) or pid in seen:
            raise ValueError("invalid_or_duplicate_page_id")
        seen.add(pid)
        file = pdir / "layout_fills" / f"{pid}.json"
        if file.is_file():
            receipt = json.loads(file.read_bytes())
            req = receipt.get("image_request")
            if req:
                media = slide.get("media")
                if not isinstance(media, dict) or req["page_id"] != pid:
                    raise ValueError("image_request_missing_from_payload")
                for key in ("asset_id", "entity_id"):
                    if req.get(key) and media.get(key) != req[key]:
                        raise ValueError(f"image_request_{key}_mismatch")
                result[pid] = receipt
        arc_file = pdir / "archetypes" / f"{pid}.json"
        if arc_file.is_file():
            receipt = json.loads(arc_file.read_bytes())
            reqs = receipt.get("image_requests") or ([receipt["image_request"]] if receipt.get("image_request") else [])
            for req in reqs:
                if not isinstance(req, dict):
                    continue
                bid = str(req.get("block_id") or "hero")
                sid = str(req.get("slot_id") or f"{pid}_{bid}")
                result[sid] = {**receipt, "slot_id": sid, "block_id": bid, "image_request": req}
    return result


def _inspect_image_bytes(raw: bytes, suffix: str | None = None) -> dict[str, Any]:
    from PIL import Image, ImageOps

    with Image.open(BytesIO(raw)) as im:
        fmt = im.format
        if fmt not in ("PNG", "JPEG") or (suffix is not None and suffix.lower() not in (".png", ".jpg", ".jpeg")):
            raise ValueError("image_requires_png_or_jpeg")
        im.verify()
    with Image.open(BytesIO(raw)) as im2:
        oriented = ImageOps.exif_transpose(im2)
        w, h = oriented.size
        has_alpha = oriented.mode in ("RGBA", "LA") or (oriented.mode == "P" and "transparency" in oriented.info)
    if w <= 0 or h <= 0:
        raise ValueError("invalid_image_dimensions")
    return {"width": int(w), "height": int(h), "aspect": round(w / h, 4), "format": fmt, "has_alpha": bool(has_alpha)}


def _evaluate_fit_and_ppi(
    img_info: dict[str, Any],
    req: dict[str, Any] | None,
    requested_fit: str = "auto",
    *,
    min_ppi: int = 96,
    warn_ppi: int = 150,
) -> dict[str, Any]:
    policy = str((req or {}).get("policy") or "any")
    fit_mode = requested_fit
    if fit_mode == "auto":
        if policy in _CONTAIN_ONLY_POLICIES or img_info["has_alpha"]:
            fit_mode = "contain"
        elif req and req.get("aspect"):
            ar_img = img_info["aspect"]
            ar_slot = float(req["aspect"])
            ratio = min(ar_img / ar_slot, ar_slot / ar_img)
            fit_mode = "cover" if ratio >= 0.80 else "contain"
        else:
            fit_mode = "contain"

    warnings: list[str] = []
    problems: list[str] = []
    retention = 1.0
    eff_ppi = None
    box = (req or {}).get("box")
    if isinstance(box, list) and len(box) == 4 and box[2] > 0 and box[3] > 0:
        slot_w_in = float(box[2]) * 13.3333
        slot_h_in = float(box[3]) * 7.5
        ar_slot = (float(box[2]) * 1280.0) / max(1.0, float(box[3]) * 720.0)
        ar_img = img_info["aspect"]
        retention = round(min(ar_img / ar_slot, ar_slot / ar_img), 4)
        if fit_mode == "cover":
            if policy in _CONTAIN_ONLY_POLICIES:
                warnings.append(f"cover_on_sensitive_policy:{policy}")
            if retention < 0.70:
                warnings.append(f"cover_excessive_crop:{retention:.2f}")
            scale_in = max(slot_w_in / max(1, img_info["width"]), slot_h_in / max(1, img_info["height"]))
        else:
            if retention < 0.50:
                warnings.append(f"contain_low_fill_ratio:{retention:.2f}")
            scale_in = min(slot_w_in / max(1, img_info["width"]), slot_h_in / max(1, img_info["height"]))
        eff_ppi = round(1.0 / max(1e-6, scale_in), 1)
        if eff_ppi < min_ppi:
            problems.append(f"low_effective_ppi:{eff_ppi}<{min_ppi}")
        elif eff_ppi < warn_ppi:
            warnings.append(f"moderate_effective_ppi:{eff_ppi}<{warn_ppi}")

    return {
        "effective_fit": fit_mode,
        "retention": retention,
        "effective_ppi": eff_ppi,
        "warnings": warnings,
        "problems": problems,
    }


def _collect_payload_slots(slides: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    slots: dict[str, dict[str, Any]] = {}
    for i, s in enumerate(slides, 1):
        pid = str(s.get("page_id") or f"p{i:02d}")
        if isinstance(s.get("media"), dict):
            m = s["media"]
            slots[pid] = m
            if m.get("slot_id"):
                slots[str(m["slot_id"])] = m
        if isinstance(s.get("media_slots"), dict):
            for bid, m in s["media_slots"].items():
                if isinstance(m, dict):
                    sid = str(m.get("slot_id") or f"{pid}_{bid}")
                    slots[sid] = m
    return slots


def supplied(path, slides, *, requests_payload: dict[str, Any] | None = None):
    """Validate and resolve a host-supplied ``memoppt.assets/1`` or ``memoppt.assets/2`` manifest."""
    if not path:
        return {}
    manifest = Path(path)
    data = json.loads(manifest.read_bytes())
    if not isinstance(data, dict) or not isinstance(data.get("assets"), list):
        raise ValueError("invalid_image_manifest")
    schema = data.get("schema")
    if schema == ASSETS_V1_SCHEMA:
        if set(data) != {"schema", "assets"}:
            raise ValueError("invalid_image_manifest")
        slots = {str(s.get("page_id") or f"p{i:02d}"): s.get("media") for i, s in enumerate(slides, 1)}
        result = {}
        identities = {}
        for item in data["assets"]:
            keys = {"page_id", "asset_id", "sha256", "path", "license"}
            if (
                not isinstance(item, dict)
                or not keys <= item.keys() <= keys | {"entity_id", "slot_id"}
                or any(not isinstance(v, str) or not v.strip() for v in item.values())
            ):
                raise ValueError("invalid_image_fields")
            pid = item["page_id"]
            sid = item.get("slot_id") or pid
            slot = slots.get(pid)
            if not isinstance(slot, dict) or sid in result:
                raise ValueError("unknown_or_duplicate_image_page")
            if not (slot.get("asset_id") or slot.get("entity_id")):
                raise ValueError("image_identity_required")
            for k in ("asset_id", "entity_id"):
                if slot.get(k) and item.get(k) != slot[k]:
                    raise ValueError(f"image_{k}_mismatch")
            src = (manifest.parent / item["path"]).resolve()
            raw = src.read_bytes()
            digest = sha256(raw).hexdigest()
            if digest != item["sha256"] or identities.setdefault(item["asset_id"], digest) != digest:
                raise ValueError("image_sha256_mismatch")
            info = _inspect_image_bytes(raw, src.suffix)
            result[sid] = dict(
                slot_id=sid,
                page_id=pid,
                asset_id=item["asset_id"],
                entity_id=item.get("entity_id"),
                sha256=digest,
                license=item["license"],
                resolved_path=str(src),
                fit_mode="contain",
                focal=[0.5, 0.5],
                image_info=info,
                _resolve_verified=True,
            )
        return result

    if schema != ASSETS_V2_SCHEMA:
        raise ValueError("invalid_image_manifest")

    allowed_top = {"schema", "project_id", "scope", "assets"}
    if set(data) - allowed_top:
        raise ValueError("invalid_image_manifest")
    req_by_slot: dict[str, dict[str, Any]] = {}
    if isinstance(requests_payload, dict):
        for r in requests_payload.get("requests") or []:
            if isinstance(r, dict) and r.get("slot_id"):
                req_by_slot[str(r["slot_id"])] = r
    payload_slots = _collect_payload_slots(slides or [])
    result: dict[str, dict[str, Any]] = {}
    identities: dict[str, str] = {}

    for item in data["assets"]:
        req_keys = {"page_id", "slot_id", "asset_id", "path", "license"}
        opt_keys = {"request_id", "block_id", "entity_id", "sha256", "source", "fit_mode", "focal", "provenance"}
        if not isinstance(item, dict) or not req_keys <= item.keys() <= (req_keys | opt_keys):
            raise ValueError("invalid_image_fields")
        for k in ("page_id", "slot_id", "asset_id", "path", "license"):
            if not isinstance(item.get(k), str) or not item[k].strip():
                raise ValueError("invalid_image_fields")
        sid = item["slot_id"]
        pid = item["page_id"]
        if sid in result:
            raise ValueError(f"duplicate_image_slot: {sid}")
        fit_mode = str(item.get("fit_mode") or "auto")
        if fit_mode not in _FIT_MODES:
            raise ValueError(f"invalid_fit_mode: {fit_mode}")
        focal = item.get("focal", [0.5, 0.5])
        if (
            not isinstance(focal, list)
            or len(focal) != 2
            or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not 0.0 <= float(v) <= 1.0 for v in focal)
        ):
            raise ValueError("invalid_focal")
        source = str(item.get("source") or "user_supplied")
        if source not in _ASSET_SOURCES:
            raise ValueError(f"invalid_asset_source: {source}")

        req = req_by_slot.get(sid)
        if req_by_slot and sid not in req_by_slot:
            raise ValueError(f"unknown_image_slot: {sid}")
        if req and item.get("request_id") and item["request_id"] != req["request_id"]:
            raise ValueError(f"stale_request_id: {sid}")
        slot_meta = payload_slots.get(sid) or payload_slots.get(pid) or req or {}
        for k in ("asset_id", "entity_id"):
            if slot_meta.get(k) and item.get(k) != slot_meta[k]:
                raise ValueError(f"image_{k}_mismatch")

        src = (manifest.parent / item["path"]).resolve()
        if not src.is_file():
            raise ValueError(f"image_file_not_found: {item['path']}")
        raw = src.read_bytes()
        digest = sha256(raw).hexdigest()
        if item.get("sha256") and item["sha256"] != digest:
            raise ValueError("image_sha256_mismatch")
        if identities.setdefault(item["asset_id"], digest) != digest:
            raise ValueError("image_sha256_mismatch")
        info = _inspect_image_bytes(raw, src.suffix)
        check = _evaluate_fit_and_ppi(info, req, fit_mode)
        if req and (req.get("visual") or source == "generated"):
            visual_media.check_source(req, source, item.get("provenance"), check["effective_fit"])

        result[sid] = dict(
            slot_id=sid,
            page_id=pid,
            block_id=item.get("block_id") or (req.get("block_id") if req else None),
            asset_id=item["asset_id"],
            entity_id=item.get("entity_id"),
            sha256=digest,
            license=item["license"],
            source=source,
            provenance=item.get("provenance") or {},
            resolved_path=str(src),
            fit_mode=check["effective_fit"],
            focal=[round(float(focal[0]), 4), round(float(focal[1]), 4)],
            image_info=info,
            verification=check,
            _resolve_verified=True,
        )
    return result


def media_verify(
    manifest_path: str | Path,
    *,
    requests_payload: dict[str, Any] | None = None,
    slides: list[dict[str, Any]] | None = None,
    min_ppi: int = 96,
    warn_ppi: int = 150,
) -> dict[str, Any]:
    """Deterministically verify a host-supplied ``assets/1`` or ``assets/2`` manifest against media requests."""
    resolved = supplied(manifest_path, slides or [], requests_payload=requests_payload)
    problems: list[str] = []
    warnings: list[str] = []
    req_by_slot: dict[str, dict[str, Any]] = {}
    if isinstance(requests_payload, dict):
        for r in requests_payload.get("requests") or []:
            if isinstance(r, dict) and r.get("slot_id"):
                req_by_slot[str(r["slot_id"])] = r
                if r.get("required", True) and str(r["slot_id"]) not in resolved:
                    problems.append(f"missing_required_slot: {r['slot_id']}")

    slot_reports: dict[str, Any] = {}
    for sid, entry in resolved.items():
        chk = _evaluate_fit_and_ppi(
            entry["image_info"], req_by_slot.get(sid), entry["fit_mode"], min_ppi=min_ppi, warn_ppi=warn_ppi
        )
        for p in chk["problems"]:
            problems.append(f"{sid}: {p}")
        for w in chk["warnings"]:
            warnings.append(f"{sid}: {w}")
        slot_reports[sid] = {
            "page_id": entry["page_id"],
            "asset_id": entry["asset_id"],
            "width": entry["image_info"]["width"],
            "height": entry["image_info"]["height"],
            "has_alpha": entry["image_info"]["has_alpha"],
            "effective_fit": chk["effective_fit"],
            "effective_ppi": chk["effective_ppi"],
            "retention": chk["retention"],
            "warnings": chk["warnings"],
            "problems": chk["problems"],
        }

    return {
        "schema": ASSETS_V2_SCHEMA,
        "status": "passed" if not problems else "failed",
        "verified_slots": len(resolved),
        "problems": problems,
        "warnings": warnings,
        "slots": slot_reports,
    }


def pdf_crop_to_assets(
    crop_manifest_path: str | Path,
    slot_assignments: dict[str, str],
    *,
    project_id: str = "",
    scope: str = "",
    out_path: str | Path | None = None,
) -> dict[str, Any]:
    """Bridge ``pdf_figure crop`` output into a valid ``memoppt.assets/2`` manifest.

    ``slot_assignments`` maps ``crop_asset_id -> slot_id`` (or ``slot_id -> crop_asset_id`` when value is an id).
    """
    src = Path(crop_manifest_path)
    raw = json.loads(src.read_bytes())
    entries = raw.get("assets") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        raise ValueError("invalid_pdf_crop_manifest")
    by_id = {str(e.get("id")): e for e in entries if isinstance(e, dict) and e.get("id")}
    assets: list[dict[str, Any]] = []
    for k, v in slot_assignments.items():
        if k in by_id:
            crop, sid = by_id[k], str(v)
        elif v in by_id:
            crop, sid = by_id[v], str(k)
        else:
            raise ValueError(f"pdf_crop_asset_not_found: {k}")
        img_p = (src.parent / str(crop["path"])).resolve()
        if not img_p.is_file():
            raise ValueError(f"pdf_crop_file_missing: {crop['path']}")
        pid = sid.split("_", 1)[0] if "_" in sid else sid
        bid = sid.split("_", 1)[1] if "_" in sid else "media"
        rel_or_abs = str(img_p)
        if out_path is not None:
            try:
                rel_or_abs = str(img_p.relative_to(Path(out_path).resolve().parent)).replace("\\", "/")
            except ValueError:
                rel_or_abs = str(img_p)
        assets.append({
            "page_id": pid,
            "slot_id": sid,
            "block_id": bid,
            "asset_id": str(crop["id"]),
            "source": "pdf_crop",
            "path": rel_or_abs,
            "sha256": str(crop.get("sha256") or sha256(img_p.read_bytes()).hexdigest()),
            "license": str(crop.get("license") or "source_document"),
            "fit_mode": "contain",
            "focal": [0.5, 0.5],
            "provenance": {
                k2: crop[k2]
                for k2 in ("source_pdf", "page", "bbox", "caption", "kind")
                if k2 in crop
            },
        })
    manifest = {
        "schema": ASSETS_V2_SCHEMA,
        "project_id": project_id or src.parent.name,
        "scope": scope or f"project:{project_id or src.parent.name}",
        "assets": assets,
    }
    if out_path is not None:
        write_json(Path(out_path), manifest)
    return manifest


def record(project, receipts, slides):
    """Keep the exact resolve decision separate from the editable payload (supports both v1 page and v2 slot)."""
    pdir = Path(project)
    for i, slide in enumerate(slides, 1):
        pid = str(slide.get("page_id") or f"p{i:02d}")
        if pid in receipts and isinstance(slide.get("media"), dict):
            media = slide["media"]
            candidates = media.get("candidates", [])
            if media.get("_resolve_verified") is True:
                candidates = [media]
            choices = [
                dict(
                    id=media.get("asset_id") or "lib_" + c["sha256"][:10],
                    entity_id=media.get("entity_id"),
                    sha256=c["sha256"],
                )
                for c in candidates
            ]
            write_json(
                pdir / "image_bindings" / f"{pid}.json",
                dict(layout_id=receipts[pid].get("layout_id") or receipts[pid].get("archetype_id"), choices=choices),
            )
        mslots = slide.get("media_slots")
        if isinstance(mslots, dict):
            for bid, media in mslots.items():
                if not isinstance(media, dict):
                    continue
                sid = str(media.get("slot_id") or f"{pid}_{bid}")
                if sid not in receipts:
                    continue
                candidates = media.get("candidates", [])
                if media.get("_resolve_verified") is True:
                    candidates = [media]
                choices = [
                    dict(
                        id=media.get("asset_id") or "lib_" + c["sha256"][:10],
                        entity_id=media.get("entity_id"),
                        sha256=c["sha256"],
                    )
                    for c in candidates
                ]
                write_json(
                    pdir / "image_bindings" / f"{sid}.json",
                    dict(
                        layout_id=receipts[sid].get("layout_id") or receipts[sid].get("archetype_id"),
                        slot_id=sid,
                        choices=choices,
                    ),
                )


def verify(project, receipt, asset, *, slot_id: str | None = None):
    req = receipt["image_request"]
    key = slot_id or req.get("slot_id") or receipt["page_id"]
    path = Path(project) / "image_bindings" / f"{key}.json"
    if not path.is_file() and slot_id:
        path = Path(project) / "image_bindings" / f"{receipt['page_id']}.json"
    if not path.is_file():
        raise ValueError("image_requires_resolve")
    proof = json.loads(path.read_bytes())
    actual = {k: asset.get(k) for k in ("id", "entity_id", "sha256")}
    expected_layout = receipt.get("layout_id") or receipt.get("archetype_id")
    if (
        proof.get("layout_id") != expected_layout
        or actual not in proof["choices"]
        or (req.get("entity_id") and actual["entity_id"] != req["entity_id"])
        or (req.get("asset_id") and actual["id"] != req["asset_id"])
        or sha256(Path(asset["path"]).read_bytes()).hexdigest() != actual["sha256"]
    ):
        raise ValueError("image_binding_changed")

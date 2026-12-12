"""Pass one explicit image per page from a host, without indexing its collection."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re

from _ooxml import write_json


def requests(project, slides):
    """Only bind a new image to the current instance of the composed page."""
    result = {}
    seen = set()
    for i, slide in enumerate(slides, 1):
        pid = str(slide.get("page_id") or f"p{i:02d}")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid) or pid in seen:
            raise ValueError("invalid_or_duplicate_page_id")
        seen.add(pid)
        file = project / "layout_fills" / f"{pid}.json"
        if not file.is_file():
            continue
        receipt = json.loads(file.read_bytes())
        req = receipt.get("image_request")
        if not req:
            continue
        media = slide.get("media")
        if not isinstance(media, dict) or req["page_id"] != pid:
            raise ValueError("image_request_missing_from_payload")
        for key in ("asset_id", "entity_id"):
            if req.get(key) and media.get(key) != req[key]:
                raise ValueError(f"image_request_{key}_mismatch")
        result[pid] = receipt
    return result


def supplied(path, slides):
    if not path:
        return {}
    from PIL import Image

    manifest = Path(path)
    data = json.loads(manifest.read_bytes())
    if (
        not isinstance(data, dict)
        or set(data) != {"schema", "assets"}
        or data["schema"] != "memoppt.assets/1"
        or not isinstance(data["assets"], list)
    ):
        raise ValueError("invalid_image_manifest")
    slots = {str(s.get("page_id") or f"p{i:02d}"): s.get("media") for i, s in enumerate(slides, 1)}
    result = {}
    identities = {}
    for item in data["assets"]:
        keys = {"page_id", "asset_id", "sha256", "path", "license"}
        if (
            not isinstance(item, dict)
            or not keys <= item.keys() <= keys | {"entity_id"}
            or any(not isinstance(v, str) or not v.strip() for v in item.values())
        ):
            raise ValueError("invalid_image_fields")
        pid = item["page_id"]
        slot = slots.get(pid)
        if not isinstance(slot, dict) or pid in result:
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
        with Image.open(BytesIO(raw)) as im:
            if im.format not in ("PNG", "JPEG") or src.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                raise ValueError("image_requires_png_or_jpeg")
            im.verify()
        result[pid] = dict(
            asset_id=item["asset_id"],
            entity_id=item.get("entity_id"),
            sha256=digest,
            license=item["license"],
            resolved_path=str(src),
            _resolve_verified=True,
        )
    return result


def record(project, receipts, slides):
    """Keep the exact resolve decision separate from the editable payload."""
    for i, slide in enumerate(slides, 1):
        pid = str(slide.get("page_id") or f"p{i:02d}")
        if pid not in receipts:
            continue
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
            project / "image_bindings" / f"{pid}.json",
            dict(layout_id=receipts[pid]["layout_id"], choices=choices),
        )


def verify(project, receipt, asset):
    req = receipt["image_request"]
    path = project / "image_bindings" / f"{receipt['page_id']}.json"
    if not path.is_file():
        raise ValueError("image_requires_resolve")
    proof = json.loads(path.read_bytes())
    actual = {k: asset.get(k) for k in ("id", "entity_id", "sha256")}
    if (
        proof["layout_id"] != receipt["layout_id"]
        or actual not in proof["choices"]
        or (req.get("entity_id") and actual["entity_id"] != req["entity_id"])
        or (req.get("asset_id") and actual["id"] != req["asset_id"])
        or sha256(Path(asset["path"]).read_bytes()).hexdigest() != actual["sha256"]
    ):
        raise ValueError("image_binding_changed")

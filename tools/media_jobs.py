"""Run missing illustration jobs, after explicit assets and authorized library search."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import image_handoff
import image_provider
from _ooxml import write_json


class MediaJobs:
    def __init__(self, project, requests, provider=None, limit=None):
        if limit is not None and limit < 0:
            raise ValueError("invalid_max_images")
        self.project = Path(project)
        self.requests = requests
        self.provider = provider
        self.limit = limit
        self.jobs = []
        self.attempts = 0
        self.stop = None

    def _create(self, req, folder):
        job = {"slot_id": req["slot_id"], "request_id": req["request_id"], **req["generation"]}
        self.attempts += 1
        folder.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder.parent) as tmp:
            raw = image_provider.generate(self.provider, job, Path(tmp))
            info = image_handoff._inspect_image_bytes(raw)
            check = image_handoff._evaluate_fit_and_ppi(info, req, "contain")
            if check["problems"]:
                raise ValueError("image_provider_resolution_too_low")
            out = Path(tmp) / "validated"
            out.mkdir()
            filename = "illustration.png" if info["format"] == "PNG" else "illustration.jpg"
            with (out / filename).open("xb") as stream:
                stream.write(raw)
            digest = sha256(raw).hexdigest()
            record = {k: req[k] for k in ("request_id", "page_id", "block_id", "slot_id", "entity_id") if k in req}
            record.update(asset_id="generated_" + req["request_id"], path=filename, sha256=digest,
                          source="generated", license="provider_terms", fit_mode="contain",
                          provenance={"disclosure": req["generation"]["disclosure"]})
            write_json(out / "asset.json", {"schema": image_handoff.ASSETS_V2_SCHEMA,
                                           "project_id": self.requests["project_id"], "assets": [record]})
            out.rename(folder)

    def resolve(self, req):
        """Return a verified generated asset or an explicit reason for leaving the slot empty."""
        if not req.get("allow_ai_generation"):
            return None, req.get("decision", "source_required")
        folder = self.project / "generated_media" / req["request_id"]
        manifest = folder / "asset.json"
        sid = req["slot_id"]
        cached = manifest.is_file()
        if not cached:
            if not self.provider:
                return None, "provider_not_configured"
            if self.stop:
                return None, self.stop
            if self.limit is not None and self.attempts >= self.limit:
                return None, "generation_limit"
        try:
            if not cached:
                self._create(req, folder)
            verified = image_handoff.supplied(manifest, [], requests_payload=self.requests)
            asset = verified.get(sid)
            if (not asset or asset.get("source") != "generated" or asset["verification"]["problems"]
                    or Path(asset["resolved_path"]).parent != folder.resolve()):
                raise ValueError("image_provider_invalid_cached_result")
        except (ValueError, OSError, KeyError) as exc:
            reason = str(exc) if str(exc).startswith("image_provider_") else "image_provider_invalid_result"
            # No automatic paid retries and no repeated calls to a disabled group.
            if reason.startswith(("image_provider_group_disabled", "image_provider_http_401",
                                  "image_provider_http_403", "image_provider_http_429")):
                self.stop = reason
            self.jobs.append({"slot_id": sid, "status": "failed", "reason": reason})
            return None, reason
        self.jobs.append({"slot_id": sid, "status": "reused" if cached else "generated",
                          "request_id": req["request_id"], "manifest": str(manifest)})
        return asset, None

"""Private in-memory review of PPTX objects and source SVGs.

Only counts and the source digest leave inspect_source by default. A review
file, if explicitly requested, contains the source text of the selected pages.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

if __package__:
    from .design_patterns import discover
    from .element_inventory import inventory_pptx
    from .layout_relations import infer_relations
    from .svg_inventory import inspect_html_svgs, inspect_svg
else:
    from design_patterns import discover
    from element_inventory import inventory_pptx
    from layout_relations import infer_relations
    from svg_inventory import inspect_html_svgs, inspect_svg


def _vector(archive, part):
    # Check the declared size before allowing zipfile to allocate the payload.
    try:
        entry = archive.getinfo(part)
        if entry.file_size > 8 * 1024 * 1024:
            return None, "svg_size_limit"
        return inspect_svg(archive.read(entry)), None
    except (ValueError, KeyError, BadZipFile, OSError, RuntimeError, EOFError, ZlibError):
        # A broken extension must not invalidate its PNG fallback or sibling objects.
        return None, "invalid_embedded_svg"


def inspect_deck(data: bytes, pages=None) -> dict:
    """Review a single byte snapshot, without reading sibling files or external links."""
    try:
        inventory = inventory_pptx(BytesIO(data), pages)
        cache = {}
        with ZipFile(BytesIO(data)) as archive:
            for slide in inventory["slides"]:
                slide["relations"] = infer_relations(slide, inventory["canvas"])
                slide["designs"] = discover(slide, inventory["canvas"])
                slide["svgs"] = []
                for node in [*slide["nodes"], *slide["background_chain"]]:
                    part = node.get("svg_part")
                    if not part:
                        continue
                    if part not in cache:
                        cache[part] = _vector(archive, part)
                    vector, error = cache[part]
                    owner = node.get("id") or f"background:{node['source']}"
                    if error:
                        slide["warnings"].append({"code": error, "id": owner, "part": part})
                        node["vector_source"] = None
                    else:
                        slide["svgs"].append(dict(vector, owner=owner, part=part))
    except BadZipFile as exc:
        raise ValueError("Invalid PPTX package") from exc
    inventory["sha256"] = sha256(data).hexdigest()
    return inventory


def _vector_document(data, kind, pages):
    # HTML is one source document. Several diagrams do not imply several pages.
    if pages is not None:
        selected = list(pages)
        if not selected or any(type(n) is not int or n != 1 for n in selected):
            raise ValueError("Standalone SVG and HTML sources have one page")
    svgs = [inspect_svg(data)] if kind == "svg" else inspect_html_svgs(data)
    slide = dict(page=1, nodes=[], svgs=svgs, relations=[], warnings=[])
    return dict(schema="svg-source-inventory/1", page_count=1, slides=[slide],
                sha256=sha256(data).hexdigest())


def _summary(slide, kind):
    vectors = slide["svgs"]
    nodes = slide["nodes"]
    return dict(
        page=slide["page"],
        objects=len(nodes) if kind == "pptx" else sum(v["primitive_count"] for v in vectors),
        runs=sum(len(n["runs"]) for n in nodes),
        vectors=len(vectors),
        svg_primitives=sum(v["primitive_count"] for v in vectors),
        svg_rects=sum(v["counts"].get("rect", 0) for v in vectors),
        svg_connectors=sum(v["connector_count"] for v in vectors),
        svg_markers=sum(v["marker_count"] for v in vectors),
        relations=len(slide["relations"]),
        warnings=len(slide["warnings"]),
        svg_risks=sum(len(v["risks"]) for v in vectors),
    )


def _write_review(output, source, inventory):
    target = Path(output)
    if target.resolve() == source.resolve() or (target.exists() and target.samefile(source)):
        raise ValueError("Review output must not overwrite its source")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile("w", dir=target.parent, encoding="utf-8",
                                newline="\n", delete=False) as stream:
            temp = Path(stream.name)
            json.dump(inventory, stream, ensure_ascii=False, allow_nan=False, indent=2)
        temp.replace(target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def inspect_source(path, pages=None, output=None, *, designs=False) -> dict:
    """Return non-content metrics for the requested 1-based pages. No library writes."""
    source = Path(path)
    kind = source.suffix.lower().lstrip(".")
    if kind == "htm":
        kind = "html"
    if kind not in {"pptx", "svg", "html"}:
        raise ValueError("Expected a .pptx, .svg, or .html source")
    data = source.read_bytes()
    inventory = inspect_deck(data, pages) if kind == "pptx" else _vector_document(data, kind, pages)
    inventory["format"] = kind
    if output is not None:
        _write_review(output, source, inventory)
    pages_out = [_summary(slide, kind) for slide in inventory["slides"]]
    if designs:
        for summary, slide in zip(pages_out, inventory["slides"]):
            summary["designs"] = slide.get("designs", [])
            if kind != "pptx":
                summary["module_review"] = "vector_inspection_only"
                continue
            from template_fill import compile_layout, slots
            try:
                layout = compile_layout(slide, inventory["canvas"])
                summary["whole_page"] = dict(status="pending_trial", intent=layout["intent"],
                                             slots=len(slots(layout)))
            except ValueError as exc:
                summary["whole_page"] = dict(status="skipped", reason=str(exc))
            if summary["designs"]:
                summary["module_review"] = "pending_trial"
            elif summary["whole_page"].get("reason") == "no_editable_text":
                summary["module_review"] = "no_editable_text"
            else:
                summary["module_review"] = "no_reliable_patterns"
    return dict(format=kind, sha256=inventory["sha256"], page_count=inventory["page_count"], slides=pages_out)

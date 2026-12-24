"""Private layout store. Reading a missing profile must not create it."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from _ooxml import make_report, write_json
from _taxonomy import normalize_genre, normalize_intent
from html_fact_inject import _normalize_facts
import pattern_store
from template_fill import compile_layout, fit_contents, measurement_page, slots, trial


def library_path(explicit=None):
    if explicit:
        return Path(explicit).expanduser().resolve()
    for key, suffix in (("MEMOPPT_HOME", "layouts.sqlite"), ("HERMES_HOME", "memoppt/layouts.sqlite")):
        if os.environ.get(key):
            root = Path(os.environ[key]).expanduser()
            if not root.is_absolute():
                raise ValueError(f"{key} must be absolute")
            return root / suffix
    return None


def browser_ready():
    try:
        with measurement_page():
            return True
    except Exception:
        return False


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _pages(value):
    if value == "all":
        return None
    if not re.fullmatch(r"[1-9]\d*(?:,[1-9]\d*)*", value):
        raise ValueError("use --pages all or a comma-separated list of positive page numbers")
    return sorted(set(map(int, value.split(","))))


def _initialize(con):
    con.executescript("""
        CREATE TABLE IF NOT EXISTS personal_layouts(
          layout_id TEXT PRIMARY KEY, genre TEXT, intent TEXT, layout TEXT, active INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS personal_sources(
          source_sha256 TEXT, page INTEGER, layout_id TEXT, PRIMARY KEY(source_sha256,page,layout_id));
        CREATE TABLE IF NOT EXISTS personal_outcomes(
          delivery TEXT, page INTEGER, layout_id TEXT, outcome TEXT, PRIMARY KEY(delivery,page));
    """)


def _candidates(path, genre=None):
    if not path or not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name='personal_layouts'").fetchone():
            return []
        rows = con.execute("""
            SELECT l.layout_id,l.genre,l.layout,
                   count(CASE WHEN outcome='adopted' THEN 1 END) used_count,
                   count(CASE WHEN outcome='replaced' THEN 1 END) changed_count
            FROM personal_layouts l LEFT JOIN personal_outcomes o USING(layout_id)
            WHERE active=1 AND (? IS NULL OR genre=?)
            GROUP BY l.layout_id
            ORDER BY sum(CASE outcome WHEN 'adopted' THEN 1 WHEN 'replaced' THEN -1 ELSE 0 END) DESC,
                     l.layout_id
        """, (genre, genre))
        return [{"layout_id": key, "genre": g, "layout": json.loads(raw),
                 "adopted": used, "replaced": changed} for key,g,raw,used,changed in rows]


def recall(genre, path=None, *, decoded_layouts=None):
    result = []
    for row in _candidates(library_path(path), genre):
        if decoded_layouts is not None:
            decoded_layouts.append(row.copy())
        layout = row.pop("layout")
        result.append({**row, "intent": layout["intent"], "slots": slots(layout),
                       "version": layout["schema"]})
    return result


def layout_info(path, key, retire=False, confirmed=False, restore=False):
    """Show the sanitized layout with source page numbers, stop suggesting it, or restore it."""
    if not path or not path.is_file():
        raise ValueError("missing_layout_library")
    if retire and restore:
        raise ValueError("cannot_retire_and_restore_together")
    if (retire or restore) and not confirmed:
        raise ValueError("retirement_confirmation_required" if retire else "restore_confirmation_required")
    mode = "rw" if (retire or restore) else "ro"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)) as con, con:
        row = con.execute("SELECT genre,layout,active FROM personal_layouts WHERE layout_id=?", (key,)).fetchone()
        if row is None:
            raise ValueError("unknown_layout")
        if retire:
            con.execute("UPDATE personal_layouts SET active=0 WHERE layout_id=?", (key,))
            return {"layout_id": key, "active": False}
        if restore:
            con.execute("UPDATE personal_layouts SET active=1 WHERE layout_id=?", (key,))
            return {"layout_id": key, "active": True}
        sources = con.execute("SELECT source_sha256,page FROM personal_sources WHERE layout_id=? ORDER BY page", (key,))
        return {"layout_id": key, "genre": row[0], "layout": json.loads(row[1]), "active": bool(row[2]),
                "sources": [{"sha256": digest, "page": page} for digest, page in sources]}


def learn(path, source, genre, pages, sha256, confirmed, scope="layouts", patterns=None):
    if confirmed is not True:
        raise ValueError("learning_confirmation_required")
    if scope not in {"layouts","modules","both"} or (patterns is not None and scope != "modules"):
        raise ValueError("use_patterns_with_module_scope_only")
    if path is None:
        raise ValueError("profile_required")
    genre = normalize_genre(genre)
    if Path(source).suffix.lower() != ".pptx":
        raise ValueError("learning_requires_pptx")
    data = Path(source).read_bytes()
    if _digest(data) != sha256:
        raise ValueError("attachment_changed")
    from inspect_source import inspect_deck
    deck = inspect_deck(data, pages)
    selected = pattern_store.choose(deck["slides"], patterns) if scope != "layouts" else []
    if scope == "modules" and not selected:
        return {"added":0, "duplicates":0, "skipped":0, "slides":[], "modules":pattern_store.summary([]),
                "reason":"no_reliable_patterns"}
    results, candidates = [], []
    for slide in deck["slides"] if scope != "modules" else []:
        result = {"page": slide["page"]}
        results.append(result)
        try:
            layout = compile_layout(slide, deck["canvas"])
        except ValueError as exc:
            result.update(status="skipped", reason=str(exc))
            continue
        if (slide.get("background") or {}).get("media"):
            result["warning"] = "source_background_removed"
        candidates.append((result, layout))
    ready, tested = [], []
    if candidates or selected:
        with measurement_page() as page:
            tested = pattern_store.try_patterns(selected, page)
            for result, layout in candidates:
                try:
                    trial(layout, page)
                except ValueError as exc:
                    result.update(status="skipped", reason=str(exc))
                    continue
                raw = json.dumps(layout, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                key = "layout_" + _digest((genre + "\n" + raw).encode())
                result.update(layout_id=key, intent=layout["intent"], trial_fills=2)
                ready.append((result, raw))
    if ready or any(r["status"] == "ready" for r, _ in tested):
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as con, con:
            _initialize(con)
            pattern_store.ensure_identity(con)
            if tested:
                pattern_store.persist(con, tested, sha256, genre, "pptx")
            for result, raw in ready:
                key = result["layout_id"]
                inserted = con.execute("INSERT OR IGNORE INTO personal_layouts VALUES(?,?,?,?,1)",
                                       (key, genre, result["intent"], raw)).rowcount
                con.execute("INSERT OR IGNORE INTO personal_sources VALUES(?,?,?)", (sha256, result["page"], key))
                active = con.execute("SELECT active FROM personal_layouts WHERE layout_id=?", (key,)).fetchone()[0]
                if active:
                    result["status"] = "added" if inserted else "duplicate"
                else:
                    result.update(status="skipped", reason="layout_retired")
    return {"added": sum(r["status"] == "added" for r in results),
            "modules": pattern_store.summary(tested),
            "duplicates": sum(r["status"] == "duplicate" for r in results),
            "skipped": sum(r["status"] == "skipped" for r in results), "slides": results}


def fill(project, bindings, path, facts_path=None, force=False):
    pdir = Path(project)
    prep, request = _read(pdir / "prepare.json"), _read(bindings)
    pattern_store.check_profile(path,prep.get("personal_profile"))
    pid = request["page_id"]
    if not isinstance(pid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid):
        raise ValueError("invalid_page_id")
    intent = normalize_intent(request["intent"])
    fields = request["slots"]
    if not isinstance(fields, dict):
        raise ValueError("slots must be an object")
    shift = request.get("image_shift_px", [0, 0])
    if not isinstance(shift, list) or len(shift) != 2 or not all(type(x) is int and abs(x) <= 1280 for x in shift):
        raise ValueError("image_shift_px requires two integer offsets")
    output = pdir / "html" / f"{pid}.html"
    if output.exists() and not force:
        raise ValueError("page_exists")
    prepared = {r["layout_id"] for r in prep.get("personal_layouts", [])}
    fact_bytes = Path(facts_path).read_bytes() if facts_path else None
    facts = _normalize_facts(json.loads(fact_bytes)) if fact_bytes is not None else {}
    choices = [r for r in _candidates(path, None if prep.get("mix_genres") else prep["genre"]) if r["layout"]["intent"] == intent
               and r["layout_id"] in prepared and request.get("layout_id", r["layout_id"]) == r["layout_id"]]
    if not choices:
        raise ValueError("no_matching_layout")
    failures = []
    with measurement_page() as page:
        for row in choices:
            layout, key = row["layout"], row["layout_id"]
            from theme_adapter import adapt
            layout, fixes = adapt(layout, prep["theme"] if prep.get("mix_genres") else None)
            try:
                doc = fit_contents(page, layout, key, pid, fields, facts, shift)
            except ValueError as exc:
                failures.append(str(exc))
                continue
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(doc.encode())
            receipt = {"layout_id": key, "page_id": pid, "html_sha256": _digest(doc.encode()),
                       "profile": prep.get("personal_profile"),
                       "project_theme": bool(prep.get("mix_genres")), "contrast_fixes": fixes,
                       "needs_image": "image" in fields,
                       "facts_sha256": _digest(fact_bytes) if fact_bytes is not None else None}
            write_json(pdir/"layout_fills"/f"{pid}.json", receipt)
            return {**receipt, "html": str(output)}
    raise ValueError("no_fitting_layout: " + ", ".join(sorted(set(failures))))


def check_fills(project, html_dir, assets, facts_path):
    """Only an unchanged filled or archetype page gets verified lineage, never a copied meta tag."""
    fills = {}
    pdir = Path(project)
    src = Path(html_dir)
    for file in ([src] if src.is_file() else src.glob("*.html")):
        record = pdir / "layout_fills" / (file.stem + ".json")
        if record.is_file():
            receipt = _read(record)
            if receipt["html_sha256"] != _digest(file.read_bytes()):
                continue
            if receipt["needs_image"] and receipt["page_id"] not in assets:
                raise ValueError("missing_layout_image")
            if receipt["facts_sha256"] and (not facts_path or receipt["facts_sha256"] != _digest(Path(facts_path).read_bytes())):
                raise ValueError("facts_changed_after_fill")
            if receipt.get("image_request"):
                from image_handoff import verify
                verify(pdir, receipt, assets[receipt["page_id"]])
            fills[file.name] = receipt
            continue
        arc_record = pdir / "archetypes" / (file.stem + ".json")
        if arc_record.is_file():
            receipt = _read(arc_record)
            if receipt.get("html_sha256") != _digest(file.read_bytes()):
                continue
            if receipt.get("facts_sha256") and (
                not facts_path or receipt["facts_sha256"] != _digest(Path(facts_path).read_bytes())
            ):
                raise ValueError("facts_changed_after_fill")
            reqs = receipt.get("image_requests") or ([receipt["image_request"]] if receipt.get("image_request") else [])
            if receipt.get("needs_image") and reqs:
                from image_handoff import verify
                pid = receipt["page_id"]
                for req in reqs:
                    if not isinstance(req, dict):
                        continue
                    sid = str(req.get("slot_id") or f"{pid}_{req.get('block_id') or 'hero'}")
                    asset = assets.get(sid) or assets.get(pid)
                    if asset is None:
                        raise ValueError(f"missing_layout_image: {sid}")
                    if (pdir / "image_bindings" / f"{sid}.json").is_file() or (pdir / "image_bindings" / f"{pid}.json").is_file():
                        verify(pdir, {**receipt, "image_request": req}, asset, slot_id=sid)
            fills[file.name] = receipt
    return fills


def register(sub):
    for name in ("status", "inspect", "learn", "layout", "patterns", "import-patterns", "fill",
                 "compose", "feedback", "refine", "preview", "insights",
                 "inspect-image", "learn-image", "archetypes", "apply-archetype",
                 "learn-style", "styles", "recipe", "inspect-blocks", "learn-blocks"):
        cmd = sub.add_parser(name)
        cmd.set_defaults(personal=True)
        if name not in ("inspect", "preview", "inspect-image", "inspect-blocks"):
            cmd.add_argument("--library", help="Private layouts.sqlite (separate from the asset archive)")
        if name in ("learn", "inspect"):
            cmd.add_argument("source")
            cmd.add_argument("--pages", required=name=="learn", default="all")
        if name in ("learn", "import-patterns"):
            cmd.add_argument("--sha256", required=True, help="Digest of the approved attachment")
            cmd.add_argument("--confirmed", action="store_true")
        if name == "feedback":
            cmd.add_argument("--sha256", help="Digest of the approved attachment (required unless --emit-only)")
            cmd.add_argument("--confirmed", action="store_true")
        if name == "inspect":
            cmd.add_argument("--designs", action="store_true", help="Explain measurable reusable design candidates")
            cmd.add_argument("-o", "--output", help="Optional private inventory including original text")
        if name in ("learn","import-patterns"):
            cmd.add_argument("--genre", required=True)
        if name == "learn":
            cmd.add_argument("--scope", choices=("layouts","modules","both"), default="layouts")
            cmd.add_argument("--patterns", help="Approved pattern IDs separated by commas, with --scope modules")
        if name == "import-patterns":
            cmd.add_argument("source")
        if name == "status":
            cmd.add_argument("--project", help="Optional project directory to inspect delivery state and evidence freshness")
            cmd.add_argument("--no-local-store", action="store_true", help="Do not resolve or read local personal SQLite store")
            cmd.add_argument("--store", choices=("auto", "local", "none"), default="auto")
        if name == "patterns":
            cmd.add_argument("--kind", choices=("metrics","figure","comparison","takeaway"))
            cmd.add_argument("--retire")
            cmd.add_argument("--restore")
            cmd.add_argument("--confirmed",action="store_true")
            cmd.add_argument("--export")
        if name == "layout":
            cmd.add_argument("--id", required=True)
            cmd.add_argument("--retire", action="store_true")
            cmd.add_argument("--restore", action="store_true")
            cmd.add_argument("--confirmed", action="store_true")
        if name in ("fill","compose"):
            cmd.add_argument("--project", required=True)
            cmd.add_argument("--bindings", required=True)
            cmd.add_argument("--facts")
            cmd.add_argument("--force-overwrite", action="store_true")
        if name == "compose":
            cmd.add_argument("--style-id", help="Optional stored PPTX Style DNA ID (sty_...) to apply")
        if name == "preview":
            cmd.add_argument("--project", required=True)
            cmd.add_argument("--payload")
            cmd.add_argument("--facts")
            cmd.add_argument("-o", "--output")
            cmd.add_argument("--force-overwrite", action="store_true")
        if name == "feedback":
            for key in ("generated", "final"):
                cmd.add_argument("--" + key, required=True)
            cmd.add_argument("--slot-map", help="slot_map.json from build (required for v4 local layout feedback)")
            cmd.add_argument("--edit-map", help="Optional memoppt.edit-map/1 sidecar JSON")
            cmd.add_argument("--emit-only", action="store_true", help="Emit stateless memoppt.edit-events/1 JSON without touching SQLite")
            cmd.add_argument("--delivery-group-id", help="Optional delivery group ID for voting deduplication")
            cmd.add_argument("--scope", default="global", help="Scope ID (e.g. global or client:<id>)")
            cmd.add_argument("--no-local-store", action="store_true", help="Disable all local SQLite reads/writes")
            cmd.add_argument("--store", choices=("auto", "local", "none"), default="auto")
            cmd.add_argument("--accepted-as-is", action="store_true")
        if name == "refine":
            cmd.add_argument("--delivery", required=True)
            cmd.add_argument("--page", type=int, required=True)
            cmd.add_argument("--module", type=int, required=True, help="Zero-based index from feedback")
            cmd.add_argument("--confirmed", action="store_true")
            cmd.add_argument("--sha256", help="Approved proposal_sha256 from the preview")
        if name == "insights":
            cmd.add_argument("--genre")
            cmd.add_argument("--kind", choices=("metrics", "figure", "comparison", "takeaway"))
            cmd.add_argument("--events", help="Stateless memoppt.edit-events/1 JSON or JSONL file (no SQLite)")
            cmd.add_argument("--scope", default="global", help="Scope ID for preference aggregation")
            cmd.add_argument("--no-local-store", action="store_true", help="Disable all local SQLite reads/writes")
            cmd.add_argument("--store", choices=("auto", "local", "none"), default="auto")
            cmd.add_argument("--db", help="Optional separate archive library.sqlite for sanitized outline outcomes")
            cmd.add_argument("--judgments", help="Optional judgments.jsonl when confirming an outline ruling")
            cmd.add_argument("--apply", help="Proposal ID to apply after reviewing read-only insights")
            cmd.add_argument("--sha256", help="Approved proposal_sha256 when using --apply")
            cmd.add_argument("--confirmed", action="store_true")
        if name == "inspect-image":
            cmd.add_argument("source", help="Reference PNG/JPG/WebP image path")
            cmd.add_argument("--grid-out", help="Optional PNG path for normalized 0..1 coordinate grid overlay")
        if name == "learn-image":
            cmd.add_argument("source", help="Reference PNG/JPG/WebP image path")
            cmd.add_argument("--genre", required=True)
            cmd.add_argument("--blueprint", help="Host-inferred memoppt.blueprint/1 or memoppt.blueprint/2 JSON")
            cmd.add_argument("--scope", choices=("style", "archetype", "all"), default="all")
            cmd.add_argument("--sha256", help="Approved proposal_sha256 from read-only preview")
            cmd.add_argument("--confirmed", action="store_true")
        if name == "archetypes":
            cmd.add_argument("--genre")
            cmd.add_argument(
                "--archetype",
                choices=(
                    "central_hero_infographic",
                    "split_hero_cards",
                    "kpi_dashboard_grid",
                    "process_comparison",
                    "block_graph",
                ),
            )
            cmd.add_argument("--retire")
            cmd.add_argument("--restore")
            cmd.add_argument("--confirmed", action="store_true")
        if name == "apply-archetype":
            cmd.add_argument("--project", required=True)
            cmd.add_argument("--id", required=True, help="Stored archetype_id (arc_...)")
            cmd.add_argument("--bindings", required=True, help="New-topic bindings JSON")
            cmd.add_argument("--facts", help="Optional facts.json when bindings reference fact IDs")
            cmd.add_argument("--profile", choices=("editorial", "classic"), default="editorial")
            cmd.add_argument("--emit-recipe", action="store_true", help="Also write memoppt.design-recipe/1 JSON")
            cmd.add_argument("--emit-payload", action="store_true", help="Create or update project/payload.json with this slide")
            cmd.add_argument("--allow-partial", action="store_true", help="Allow partial drafts with unrendered required blocks")
            cmd.add_argument("--no-relation-arrows", action="store_true", help="Suppress drawing SVG relation arrows while keeping topology")
            cmd.add_argument("--prefs", help="External memoppt.prefs/1 JSON snapshot")
            cmd.add_argument("--scope", default="global")
            cmd.add_argument("--no-local-store", action="store_true")
            cmd.add_argument("--store", choices=("auto", "local", "none"), default="auto")
            cmd.add_argument("--force-overwrite", action="store_true")
        if name == "learn-style":
            cmd.add_argument("source", help="Reference PPTX file path")
            cmd.add_argument("--genre", default="general")
            cmd.add_argument("--pages", default="all")
            cmd.add_argument("--sha256", help="Approved proposal_sha256 from read-only preview")
            cmd.add_argument("--confirmed", action="store_true")
        if name == "styles":
            cmd.add_argument("--genre")
            cmd.add_argument("--retire", help="Stored PPTX Style DNA ID (sty_...) to retire")
            cmd.add_argument("--restore", help="Retired PPTX Style DNA ID (sty_...) to restore")
            cmd.add_argument("--confirmed", action="store_true")
        if name == "recipe":
            cmd.add_argument("--id", help="Optional stored image archetype_id (arc_...)")
            cmd.add_argument("--style-id", help="Optional stored PPTX Style DNA ID (sty_...)")
            cmd.add_argument("--genre", help="Optional genre fallback when neither --id nor --style-id is given")
            cmd.add_argument("--bindings", help="Optional bindings JSON when using --with-scaffold")
            cmd.add_argument("--facts", help="Optional facts.json when using --with-scaffold")
            cmd.add_argument("--project", help="Optional project directory for writing recipes/")
            cmd.add_argument("-o", "--output", help="Optional explicit output path for recipe JSON")
            cmd.add_argument("--with-scaffold", action="store_true", help="Also emit an editorial HTML scaffold")
            cmd.add_argument("--prefs", help="External memoppt.prefs/1 JSON snapshot")
            cmd.add_argument("--scope", default="global")
            cmd.add_argument("--no-local-store", action="store_true")
            cmd.add_argument("--store", choices=("auto", "local", "none"), default="auto")
            cmd.add_argument("--force-overwrite", action="store_true")
        if name == "inspect-blocks":
            cmd.add_argument("source", help="Reference PPTX file path")
            cmd.add_argument("--pages", default="all", help="all or comma-separated 1-based page numbers")
        if name == "learn-blocks":
            cmd.add_argument("source", help="Reference PPTX file path")
            cmd.add_argument("--genre", required=True)
            cmd.add_argument("--page", type=int, default=1, help="1-based slide page number to extract as blueprint/2")
            cmd.add_argument("--sha256", help="Approved proposal_sha256 from read-only preview")
            cmd.add_argument("--confirmed", action="store_true")


def _feedback_status(count, reason):
    return dict(status="recorded" if count else "skipped", count=count, reason="new_votes" if count else reason)


def _bind_delivery(payload, slots, generated, delivery):
    """Only called after record_feedback has verified this exact slot map."""
    import edit_events
    from collections import Counter

    payload["delivery_sha"] = delivery
    rows = slots["slides"]
    counts = Counter(r["page_num"] for r in rows)
    arcs = {r["page_num"]: r["archetype_id"] for r in rows
            if r.get("archetype_id") and counts[r["page_num"]] == 1}
    planned = {r["page_num"]: r for r in rows if "realized" in r}
    if not arcs and not planned:
        return
    pages = payload["delivery_pages"]
    if not (arcs.keys() | planned.keys()) <= set(pages.values()):
        for num, page in enumerate(edit_events.read_pptx_anchors(generated), 1):
            uid = page["page_uid"] or f'p_{page["sld_id"]}'
            if num in arcs or num in planned:
                pages[uid] = num
    if planned:
        from design_plan_lint import voting_archetype
        payload["delivery_group_id"] = slots.get("delivery_group_id") or delivery
        # An HTML edit map can still carry an obsolete prototype. Only the
        # measured, uniquely aligned slot is authoritative for planned pages.
        trusted = []
        for event in payload["events"]:
            num = pages.get(event["page_uid"])
            if num not in planned or counts[num] != 1 or planned[num]["realized"].get("verified") is not True:
                continue
            arc = voting_archetype(planned[num])
            event["archetype_id"] = arc if arc and arcs.get(num) == arc else ""
            trusted.append(event)
        payload["events"] = trusted
        return
    for ev in payload["events"]:
        arc = arcs.get(pages.get(ev["page_uid"]))
        if arc:
            if ev.get("archetype_id") and ev["archetype_id"] != arc:
                raise ValueError("archetype_map_mismatch")
            ev["archetype_id"] = arc


def dispatch(args):
    if args.cmd == "inspect":
        from inspect_source import inspect_source
        metrics = inspect_source(args.source, _pages(args.pages), args.output, designs=args.designs)
    elif args.cmd == "inspect-image":
        from image_learn import inspect_image_cmd
        metrics = inspect_image_cmd(args.source, grid_out=args.grid_out)
    elif args.cmd == "inspect-blocks":
        from image_learn import inspect_blocks_cmd
        metrics = inspect_blocks_cmd(args.source, pages=_pages(args.pages))
    elif args.cmd == "preview":
        from portable_preview import preview
        metrics = preview(args.project,args.facts,args.payload,args.output,args.force_overwrite)
    else:
        from prefs_contract import resolve_store_mode

        no_store = hasattr(args, "store") and resolve_store_mode(args.store, args.no_local_store) == "none"
        if no_store and args.cmd in ("apply-archetype", "recipe"):
            raise ValueError("local_store_required_for_archetype_or_style")
        if no_store and args.cmd == "insights":
            if args.apply or args.db:
                raise ValueError("no_local_store_conflicts_with_apply_or_db")
            if not args.events:
                raise ValueError("no_local_store_requires_events")
        skip_lib = no_store or (args.cmd == "feedback" and args.emit_only) or (args.cmd == "insights" and args.events)
        path = None if skip_lib else library_path(args.library)
        if args.cmd == "status":
            if no_store:
                metrics = {"profile": None, "store_mode": "none",
                           "layouts": 0, "patterns": 0, "pptx_styles": 0,
                           "image_styles": 0, "image_archetypes": 0,
                           "chromium": browser_ready(),
                           "photos": "opt_in", "knowledge": "opt_in", "learning": "confirm_each"}
            else:
                import image_store, style_dna_store
                metrics = {"profile": pattern_store.identity(path),
                           "layouts": len(_candidates(path)), "patterns": len(pattern_store.read_patterns(path)),
                           "pptx_styles": len(style_dna_store.read_style_dnas(path)),
                           "image_styles": len(image_store.read_styles(path)),
                           "image_archetypes": len(image_store.read_archetypes(path)),
                           "chromium": browser_ready(),
                           "photos": "opt_in", "knowledge": "opt_in", "learning": "confirm_each"}
            if getattr(args, "project", None):
                import delivery_state
                proj_state = delivery_state.inspect_project(args.project)
                metrics["project"] = proj_state
                for k in ("next_action", "blockers", "limitations", "artifacts", "requires_user"):
                    metrics[k] = proj_state[k]
        elif args.cmd == "layout":
            metrics = layout_info(path, args.id, args.retire, args.confirmed, args.restore)
        elif args.cmd == "learn":
            metrics = learn(path, args.source, args.genre, _pages(args.pages), args.sha256, args.confirmed,
                            args.scope, args.patterns)
        elif args.cmd == "patterns":
            metrics = pattern_store.catalog(path, args.kind, args.export, args.retire, args.confirmed, args.restore)
        elif args.cmd == "import-patterns":
            metrics = pattern_store.import_patterns(path, args.source, args.genre, args.sha256, args.confirmed)
        elif args.cmd == "fill":
            metrics = fill(args.project, args.bindings, path, args.facts, args.force_overwrite)
        elif args.cmd == "compose":
            from composition import compose
            style_dna_obj = None
            if getattr(args, "style_id", None):
                import style_dna_store
                style_dna_obj = style_dna_store.get_style_dna(path, args.style_id)["dna"]
            metrics = compose(args.project, args.bindings, path, args.facts, args.force_overwrite, style_dna=style_dna_obj)
        elif args.cmd == "refine":
            from pattern_refine import refine
            metrics = refine(path,args.delivery,args.page,args.module,args.confirmed,args.sha256)
        elif args.cmd == "insights":
            import preference_insights
            if getattr(args, "events", None):
                ev_path = Path(args.events)
                raw_txt = ev_path.read_text(encoding="utf-8-sig").strip()
                # Keep scope and delivery IDs on the envelopes. A JSONL file can
                # also start with "{", including a single line containing one event.
                try:
                    ev_list = json.loads(raw_txt)
                except json.JSONDecodeError:
                    ev_list = [json.loads(line) for line in raw_txt.splitlines() if line.strip()]
                if isinstance(ev_list, dict):
                    ev_list = [ev_list]
                if not isinstance(ev_list, list) or any(not isinstance(e, dict) for e in ev_list):
                    raise ValueError("invalid_edit_events")
                metrics = preference_insights.analyze_edit_events(
                    ev_list, scope_id=getattr(args, "scope", "global"), source="external"
                )
            elif args.apply:
                metrics = preference_insights.apply_insight(
                    path, args.apply, sha256_digest=args.sha256, confirmed=args.confirmed,
                    genre=args.genre, kind=args.kind, archive_db=args.db, judgments_path=args.judgments,
                )
            else:
                metrics = preference_insights.analyze(path, genre=args.genre, kind=args.kind, archive_db=args.db)
        elif args.cmd == "learn-image":
            from image_learn import learn_image_cmd
            metrics = learn_image_cmd(
                path, args.source, args.genre,
                blueprint_path=args.blueprint, scope=args.scope,
                confirmed=args.confirmed, sha256_digest=args.sha256,
            )
        elif args.cmd == "archetypes":
            import image_store
            metrics = image_store.catalog_archetypes(
                path, genre=args.genre, archetype=args.archetype,
                retire=args.retire, restore=args.restore, confirmed=args.confirmed,
            )
        elif args.cmd == "apply-archetype":
            from image_learn import apply_archetype_cmd
            import prefs_contract
            prefs_obj = prefs_contract.load_prefs_snapshot(
                prefs_path=getattr(args, "prefs", None),
                db_path=None if getattr(args, "no_local_store", False) else path,
                store_mode=getattr(args, "store", "auto"),
                no_local_store=getattr(args, "no_local_store", False),
                scope_id=getattr(args, "scope", "global"),
            )
            metrics = apply_archetype_cmd(
                args.project, args.id, args.bindings, path,
                facts_path=args.facts, force_overwrite=args.force_overwrite,
                profile=args.profile, emit_recipe=args.emit_recipe,
                prefs=prefs_obj,
                allow_partial=getattr(args, "allow_partial", False),
                render_relations=not getattr(args, "no_relation_arrows", False),
                emit_payload=getattr(args, "emit_payload", False),
            )
            if metrics.get("status") == "failed":
                return make_report(
                    "hermes_ppt",
                    "failed",
                    problems=metrics.get("problems", ["incomplete_archetype_render"]),
                    metrics={"action": args.cmd, **{k: v for k, v in metrics.items() if k not in ("status", "problems")}},
                )
        elif args.cmd == "learn-style":
            import style_dna_store
            pages = None if args.pages == "all" else _pages(args.pages)
            prev = style_dna_store.preview_style_dna(path, args.source, genre=args.genre, pages=pages)
            if not args.confirmed:
                metrics = prev
            else:
                if not path:
                    raise ValueError("profile_required")
                if not args.sha256:
                    raise ValueError("proposal_sha256_required")
                metrics = style_dna_store.save_style_dna(
                    path, prev["dna"], genre=prev["genre"],
                    source_digest=prev["source_digest"], confirmed=True,
                    sha256_digest=args.sha256, proposal_sha256=args.sha256,
                )
        elif args.cmd == "styles":
            import style_dna_store
            metrics = style_dna_store.catalog_style_dnas(
                path, genre=args.genre, retire=args.retire, restore=args.restore, confirmed=args.confirmed,
            )
        elif args.cmd == "recipe":
            import design_recipe
            prefs_obj = None
            if getattr(args, "prefs", None):
                import prefs_contract
                prefs_obj = prefs_contract.load_prefs_snapshot(
                    prefs_path=args.prefs,
                    store_mode=getattr(args, "store", "auto"),
                    no_local_store=getattr(args, "no_local_store", False),
                    scope_id=getattr(args, "scope", "global"),
                    genre=args.genre,
                )
            elif not getattr(args, "no_local_store", False) and getattr(args, "store", "auto") != "none":
                try:
                    import prefs_contract
                    prefs_obj = prefs_contract.load_prefs_snapshot(
                        db_path=path,
                        store_mode=getattr(args, "store", "auto"),
                        scope_id=getattr(args, "scope", "global"),
                        genre=args.genre,
                    )
                except ImportError:
                    prefs_obj = None
            try:
                metrics = design_recipe.build_recipe(
                    path, archetype_id=args.id, style_id=args.style_id, genre=args.genre,
                    bindings_path=args.bindings, facts_path=args.facts, project=args.project,
                    out_path=args.output, with_scaffold=args.with_scaffold, force_overwrite=args.force_overwrite,
                    prefs=prefs_obj,
                )
            except TypeError:
                metrics = design_recipe.build_recipe(
                    path, archetype_id=args.id, style_id=args.style_id, genre=args.genre,
                    bindings_path=args.bindings, facts_path=args.facts, project=args.project,
                    out_path=args.output, with_scaffold=args.with_scaffold, force_overwrite=args.force_overwrite,
                )
        elif args.cmd == "learn-blocks":
            from image_learn import learn_blocks_cmd
            metrics = learn_blocks_cmd(
                path, args.source, args.genre,
                page=args.page, confirmed=args.confirmed, sha256_digest=args.sha256,
            )
        else:
            emit_only = bool(getattr(args, "emit_only", False))
            if emit_only or no_store:
                import edit_events
                edit_map_arg = getattr(args, "edit_map", None)
                edit_map_obj = json.loads(Path(edit_map_arg).read_text(encoding="utf-8-sig")) if edit_map_arg else None
                metrics = edit_events.diff_pptx_edits(
                    args.generated,
                    args.final,
                    edit_map=edit_map_obj,
                    delivery_group_id=getattr(args, "delivery_group_id", None),
                    scope_id=getattr(args, "scope", "global"),
                )
            else:
                from layout_feedback import record_feedback
                if not args.slot_map:
                    raise ValueError("slot_map_required_unless_emit_only")
                if not args.sha256:
                    raise ValueError("sha256_required_unless_emit_only")
                if not path or not path.is_file():
                    raise ValueError("missing_layout_library")
                slot_map = _read(args.slot_map)
                metrics = record_feedback(path, args.generated, args.final, slot_map, args.sha256,
                                          args.confirmed, args.accepted_as_is)
                planned = any("realized" in r for r in slot_map["slides"])
                metrics["pairing_feedback"] = _feedback_status(0, "no_verified_pairing")
                modules = len(metrics.get("modules", []))
                metrics["layout_feedback"] = _feedback_status(metrics["recorded"] - modules, "no_new_layout_vote")
                metrics["module_feedback"] = _feedback_status(modules, "no_new_module_vote")
                try:
                    import edit_events, image_store
                    edit_map_arg = getattr(args, "edit_map", None)
                    auto_em = Path(args.generated).with_suffix(".edit_map.json")
                    em_path = Path(edit_map_arg) if edit_map_arg else (auto_em if auto_em.is_file() else None)
                    em_obj = json.loads(em_path.read_text(encoding="utf-8-sig")) if em_path else None
                    ev_payload = edit_events.diff_pptx_edits(
                        args.generated, args.final, edit_map=em_obj, track_native=planned,
                        delivery_group_id=getattr(args, "delivery_group_id", None),
                        scope_id=getattr(args, "scope", "global"),
                    )
                    if ev_payload.get("events"):
                        _bind_delivery(ev_payload, slot_map, args.generated, metrics["delivery"])
                        if planned:
                            try:
                                accepted = image_store.record_pairing_outcomes(
                                    path, slot_map, ev_payload, confirmed=args.confirmed)
                                metrics["accepted"] = accepted
                                metrics["pairing_feedback"] = _feedback_status(len(accepted), "no_new_pairing_vote")
                            except Exception as exc:
                                metrics["pairing_feedback"] = dict(status="failed", reason=type(exc).__name__, count=0)
                        ingest = image_store.ingest_edit_events(path, ev_payload)
                        metrics["v5_edit_ingest"] = ingest
                        reason = "duplicate_events" if not ingest["inserted"] else "no_trusted_archetype_vote"
                        metrics["archetype_feedback"] = _feedback_status(ingest["outcomes_recorded"], reason)
                    else:
                        metrics["archetype_feedback"] = _feedback_status(0, "no_edit_events")
                except Exception as exc:
                    metrics["archetype_feedback"] = dict(status="failed", count=0, reason=type(exc).__name__)
                    if planned and metrics["pairing_feedback"]["reason"] == "no_verified_pairing":
                        metrics["pairing_feedback"] = dict(status="failed", count=0, reason=type(exc).__name__)
    if args.cmd == "feedback":
        for name in ("layout", "module", "archetype", "pairing"):
            metrics.setdefault(name + "_feedback", _feedback_status(0, "no_local_store" if no_store else "emit_only"))
    warnings = []
    if metrics.get("pairing_feedback", {}).get("status") == "failed":
        warnings.append("pairing_feedback_failed")
    if metrics.get("archetype_feedback", {}).get("status") == "failed":
        warnings.append("archetype_feedback_failed")
    return make_report("hermes_ppt", "passed", metrics={"action": args.cmd, **metrics}, warnings=warnings)

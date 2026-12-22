#!/usr/bin/env python3
"""Local, one-request-per-process interface for any coding agent.

Use "capabilities" to discover JSON arguments and "invoke [file|-]" to run a
request. Other commands use the same CLI as hermes_ppt.py.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _ooxml import EXIT_ERROR, make_report
import hermes_ppt

SCHEMA = "memoppt.agent/1"
# The legacy full-content archive remains an explicit separate CLI workflow.
ACTIONS = (
    "status",
    "inspect",
    "learn",
    "patterns",
    "import-patterns",
    "layout",
    "catalog",
    "recommend",
    "design-plan-lint",
    "prepare",
    "plan",
    "plan-sync",
    "draft",
    "approve-plan",
    "fill",
    "compose",
    "resolve",
    "preview",
    "build",
    "feedback",
    "refine",
    "insights",
    "inspect-image",
    "learn-image",
    "archetypes",
    "apply-archetype",
    "learn-style",
    "styles",
    "recipe",
    "inspect-blocks",
    "learn-blocks",
    "slot-brief",
    "audit-blueprint",
    "complete-blueprint",
    "media-verify",
)
_POSITIONAL = ("source", "image")
_TYPES = {"integer": int, "string": str, "boolean": bool}


def _create_parser():
    parser, commands = hermes_ppt.create_parser()
    sub = next(option for option in parser._actions if option.dest == "cmd")
    brief = sub.add_parser("slot-brief", help="Show per-block writing budgets before binding content")
    source = brief.add_mutually_exclusive_group(required=True)
    source.add_argument("--id", help="Stored archetype ID (local mode only, use --blueprint for Hermes)")
    source.add_argument("--blueprint", help="Path to a blueprint JSON file")
    brief.add_argument("--library", help="Optional personal layouts.sqlite")
    brief.add_argument("--prefs", help="External memoppt.prefs/1 JSON snapshot (ignores local store)")
    brief.add_argument("--scope", default="global", help="Scope ID for preference lookup")
    brief.add_argument("--no-local-store", action="store_true", help="Disable all local SQLite reads/writes")
    brief.add_argument("--store", choices=("auto", "local", "none"), default="auto")
    audit = sub.add_parser("audit-blueprint", help="Read-only audit of reference elements a blueprint leaves unaccounted")
    audit.add_argument("image", help="Reference PNG/JPG/WebP image path")
    audit.add_argument("--blueprint", required=True, help="Host-inferred memoppt.blueprint/2 JSON")
    audit.add_argument("--overlay-out", help="Optional PNG path for the audit overlay")
    complete = sub.add_parser("complete-blueprint", help="Fill supported reference omissions in a new, local copy")
    complete.add_argument("image", help="Reference PNG/JPG/WebP image path")
    complete.add_argument("--blueprint", required=True, help="Input memoppt.blueprint/2 JSON")
    complete.add_argument("--bindings", required=True, help="Input block bindings JSON")
    complete.add_argument("--prior-bindings", help="Reuse strips and flow markers on identical, explicitly supplied blocks")
    complete.add_argument("--facts", help="Fact dictionary JSON, required for numeric derivations")
    complete.add_argument("--out-dir", help="New directory for completed inputs and report. Omit for dry run")
    mv = sub.add_parser("media-verify", help="Verify host-supplied memoppt.assets/1 or /2 manifest against slot requirements")
    mv.add_argument("--manifest", required=True, help="Path to memoppt.assets/1 or memoppt.assets/2 JSON")
    mv.add_argument("--requests", help="Optional memoppt.media-requests/2 JSON from resolve --requests-only")
    mv.add_argument("--min-ppi", type=int, default=96, help="Minimum effective PPI before blocking")
    mv.add_argument("--warn-ppi", type=int, default=150, help="Effective PPI threshold for advisory warning")
    return parser, commands


def _audit_blueprint(args):
    try:
        import image_learn

        rep = image_learn.audit_blueprint_cmd(args.image, args.blueprint, overlay_out=args.overlay_out)
        return make_report("audit-blueprint", "passed", metrics=rep), 0
    except (ImportError, OSError, ValueError, TypeError, KeyError) as exc:
        return make_report("audit-blueprint", "error", problems=[str(exc)]), EXIT_ERROR


def _media_verify(args):
    try:
        import image_handoff

        req_obj = json.loads(Path(args.requests).read_text(encoding="utf-8-sig")) if args.requests else None
        rep = image_handoff.media_verify(
            args.manifest, requests_payload=req_obj, min_ppi=args.min_ppi, warn_ppi=args.warn_ppi
        )
        code = 0 if rep["status"] == "passed" else 1
        return make_report("media-verify", rep["status"], problems=rep["problems"], warnings=rep["warnings"], metrics=rep), code
    except (ImportError, OSError, ValueError, TypeError, KeyError) as exc:
        return make_report("media-verify", "error", problems=[str(exc)]), EXIT_ERROR


def _dispatch(args):
    if args.cmd == "complete-blueprint":
        try:
            from blueprint_completion import complete_files

            rep = complete_files(args.image, args.blueprint, args.bindings, args.facts, args.out_dir,
                                 prior_bindings=args.prior_bindings)
            return make_report(args.cmd, "passed", metrics=rep, warnings=rep["fit_warnings"]), 0
        except (ImportError, OSError, ValueError, TypeError, KeyError) as exc:
            return make_report(args.cmd, "error", problems=[str(exc)]), EXIT_ERROR
    if args.cmd == "audit-blueprint":
        return _audit_blueprint(args)
    if args.cmd == "media-verify":
        return _media_verify(args)
    if args.cmd != "slot-brief":
        return hermes_ppt.execute(args)
    try:
        import prefs_contract
        import slot_solver

        # Resolve the host before looking up even the path to a stored archetype.
        mode = prefs_contract.resolve_store_mode(args.store, args.no_local_store or args.prefs is not None)
        lib_p = None
        if args.id is not None:
            if mode == "none":
                raise ValueError("no_local_store_requires_blueprint_path")
            import image_store
            from personal_library import library_path

            lib_p = library_path(args.library)
            bp = image_store.get_archetype(lib_p, args.id)["blueprint"]
        else:
            bp = json.loads(Path(args.blueprint).read_text(encoding="utf-8-sig"))
            if mode == "local" and args.library:
                from personal_library import library_path

                lib_p = library_path(args.library)
        if not isinstance(bp, dict):
            raise ValueError("invalid_blueprint")
        prefs_obj = prefs_contract.load_prefs_snapshot(
            prefs_path=args.prefs, db_path=lib_p, store_mode=mode, scope_id=args.scope,
        )
        brief = slot_solver.format_slot_brief(bp, archetype_id=args.id, prefs=prefs_obj)
        return make_report("slot-brief", "passed", metrics=brief), 0
    except (ImportError, OSError, ValueError, TypeError) as exc:
        return make_report("slot-brief", "error", problems=[str(exc)]), EXIT_ERROR


def _spec(parser, action):
    """Use the actual parser as the single source of parameter names and defaults."""
    fields = {}
    required = []
    for option in parser._actions:
        if option.dest == "help":
            continue
        kind = "boolean" if option.nargs == 0 else "integer" if option.type is int else "string"
        spec = {"type": kind}
        if option.choices:
            spec["enum"] = list(option.choices)
        if option.help:
            spec["description"] = option.help
        if option.required or not option.option_strings:
            required.append(option.dest)
        elif option.default is not None:
            spec["default"] = option.default
        fields[option.dest] = spec
    schema = dict(type="object", properties=fields, required=required, additionalProperties=False)
    if action == "slot-brief":
        schema["oneOf"] = [{"required": ["id"]}, {"required": ["blueprint"]}]
    # Argparse can report a missing approval at execution time. JSON clients
    # should see the consent requirement before they present a tool call.
    if action in ("learn", "import-patterns"):
        required.append("confirmed")
        fields["confirmed"] = {"type": "boolean", "const": True}
    if action == "feedback":
        # Consent is required only for the local write path.
        schema["if"] = {"properties": {"emit_only": {"const": False}, "no_local_store": {"const": False},
                                        "store": {"enum": ["auto", "local"]}}}
        if hermes_ppt._effective_store_mode() == "none":
            schema["if"] = False
        schema["then"] = {
            "required": ["confirmed", "sha256", "slot_map"],
            "properties": {"confirmed": {"const": True}},
        }
    if action in ("patterns", "layout", "refine", "insights", "learn-image", "archetypes", "learn-style", "styles", "learn-blocks"):
        flag = "confirmed" if action in ("refine", "learn-image", "learn-style", "learn-blocks") else ("apply" if action == "insights" else "retire")
        schema["if"] = {"required": [flag]}
        if fields[flag]["type"] == "boolean":
            schema["if"]["properties"] = {flag: {"const": True}}
        if action in ("refine", "learn-image", "learn-style", "learn-blocks"):
            schema["then"] = {"required": ["sha256"]}
        elif action == "insights":
            schema["then"] = {
                "required": ["confirmed", "sha256"],
                "properties": {"confirmed": {"const": True}},
            }
        else:
            schema["then"] = {"required": ["confirmed"], "properties": {"confirmed": {"const": True}}}
    return schema


def _request_args(action, parameters, parser, sub):
    schema = _spec(sub, action)
    fields = schema["properties"]
    if not isinstance(parameters, dict) or set(parameters) - fields.keys():
        raise ValueError("invalid_parameters")
    if action == "slot-brief" and ("id" in parameters) == ("blueprint" in parameters):
        raise ValueError("expected_exactly_one_of_id_or_blueprint")
    argv = [action]
    positional = []
    for name, spec in fields.items():
        if name not in parameters:
            if name in schema["required"]:
                raise ValueError("missing_parameter: " + name)
            continue
        value = parameters[name]
        if type(value) is not _TYPES[spec["type"]] or isinstance(value, str) and not value.strip():
            raise ValueError("invalid_parameter_type: " + name)
        if "enum" in spec and value not in spec["enum"]:
            raise ValueError("invalid_parameter_choice: " + name)
        option = "--" + name.replace("_", "-")
        if name in _POSITIONAL:
            positional.append(value)
        elif spec["type"] == "boolean":
            if value:
                argv.append(option)
        else:
            # '=' keeps user values such as "--confirmed" literal.
            argv.append(option + "=" + str(value))
    if positional:
        argv.extend(["--", *positional])
    return parser.parse_args(argv)


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate_request_key")
    return result


def _execute(raw):
    parser, commands = _create_parser()
    action = None
    try:
        req = json.loads(raw, object_pairs_hook=_object)
        if (
            not isinstance(req, dict)
            or set(req) != {"schema", "action", "parameters"}
            or req["schema"] != SCHEMA
        ):
            raise ValueError("expected_memoppt.agent/1")
        action = req["action"]
        if action == "capabilities" and req["parameters"] == {}:
            specs = {name: _spec(commands[name], name) for name in ACTIONS}
            if hermes_ppt._effective_store_mode() == "none":
                # Advertise only the inputs a stateless host can use. Keep the
                # execution parser intact for actionable errors on old requests.
                brief = specs["slot-brief"]
                del brief["oneOf"], brief["properties"]["id"]
                brief["required"].append("blueprint")
                specs["insights"]["required"].append("events")
            report = make_report(
                "memoppt",
                "passed",
                metrics=dict(
                    actions=specs,
                    formats=[
                        "memoppt.patterns/1",
                        "memoppt.assets/1",
                        "memoppt.assets/2",
                        "memoppt.media-requests/2",
                        "memoppt.edit-events/1",
                        "memoppt.edit-map/1",
                        "memoppt.prefs/1",
                        "memoppt.image-observation/1",
                        "memoppt.blueprint/1",
                        "memoppt.blueprint/2",
                        "memoppt.completion/1",
                        "memoppt.catalog/1",
                        "memoppt.catalog-entry/1",
                        "memoppt.design-plan/1",
                        "memoppt.design-plan-lint/1",
                        "memoppt.style-dna/1",
                        "memoppt.design-recipe/1",
                    ],
                    learning="confirm_each",
                ),
            )
            return action, report, 0
        if action not in ACTIONS:
            raise ValueError("unsupported_action")
        args = _request_args(action, req["parameters"], parser, commands[action])
        report, code = _dispatch(args)
        return action, report, code
    except (ValueError, TypeError) as exc:
        return (
            action if action in ACTIONS else None,
            make_report("memoppt", "error", problems=[str(exc)]),
            EXIT_ERROR,
        )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ("invoke", "capabilities"):
        parser, _ = _create_parser()
        report, code = _dispatch(parser.parse_args(argv))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(code)
    try:
        if argv == ["capabilities"]:
            raw = json.dumps(dict(schema=SCHEMA, action="capabilities", parameters={}))
        elif argv[0] == "invoke" and len(argv) <= 2:
            raw = (
                sys.stdin.buffer.read() if len(argv) == 1 or argv[1] == "-" else Path(argv[1]).read_bytes()
            )
        else:
            raise ValueError("expected_capabilities_or_invoke_file")
        action, report, code = _execute(raw)
    except (OSError, ValueError) as exc:
        action, code = None, EXIT_ERROR
        report = make_report(
            "memoppt", "error", problems=["request_unavailable" if isinstance(exc, OSError) else str(exc)]
        )
    report.update(schema=SCHEMA, tool="memoppt", action=action, exit_code=code)
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(code)


if __name__ == "__main__":
    main()

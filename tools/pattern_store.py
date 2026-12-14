"""Versioned, content-free design library shared by all host adapters."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from _taxonomy import normalize_genre
from design_patterns import VERSION, definition, explain
from pattern_render import trial
from template_fill import measurement_page


SCHEMA = "memoppt.patterns/1"


def ensure_identity(conn):
    """A database copy retains its identity. Importing a pattern pack does not."""
    conn.execute("CREATE TABLE IF NOT EXISTS library_identity(id INTEGER PRIMARY KEY, token TEXT NOT NULL)")
    conn.execute("INSERT OR IGNORE INTO library_identity VALUES(1,lower(hex(randomblob(16))))")


def identity(path):
    if not path:
        return None
    path = Path(path).resolve()
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='library_identity'").fetchone():
                row = conn.execute("SELECT token FROM library_identity WHERE id=1").fetchone()
                if row:
                    return row[0]
    # Legacy 4.1 databases must remain read-only until an authorized addition.
    return "path_" + sha256(str(path).encode()).hexdigest()[:20]


def check_profile(path, expected):
    if expected is not None and expected != identity(path):
        raise ValueError("personal_profile_changed")


def initialize(con):
    # Deliberately additive for 4.1 libraries. Avoid executescript's implicit commit.
    ensure_identity(con)
    for sql in (
        """CREATE TABLE IF NOT EXISTS design_patterns(
           id TEXT PRIMARY KEY, spec TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1)""",
        """CREATE TABLE IF NOT EXISTS design_origins(
           id TEXT, digest TEXT, page INTEGER, genre TEXT, origin TEXT,
           PRIMARY KEY(id, digest, page, genre, origin))""",
        """CREATE TABLE IF NOT EXISTS design_outcomes(
           delivery TEXT, page INTEGER, module INTEGER, id TEXT, outcome TEXT,
           changes TEXT, PRIMARY KEY(delivery, page, module))""",
        "CREATE INDEX IF NOT EXISTS design_history ON design_outcomes(id)",
        """CREATE TABLE IF NOT EXISTS design_versions(
           id TEXT, parent TEXT, proposal TEXT PRIMARY KEY)""",
        """CREATE TABLE IF NOT EXISTS delivery_context(
           delivery TEXT PRIMARY KEY, delivery_group_id TEXT NOT NULL,
           genre TEXT, confirmed INTEGER NOT NULL DEFAULT 1)""",
    ):
        con.execute(sql)


def has_patterns(con):
    return bool(
        con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='design_patterns'").fetchone()
    )


def validated(item):
    if (
        not isinstance(item, dict)
        or set(item) - {"kind", "rules", "pattern_id", "version"}
        or type(item.get("version", VERSION)) is not int
        or item.get("version", VERSION) != VERSION
    ):
        raise ValueError("invalid_pattern_definition")
    data = definition(item.get("kind"), item.get("rules"))
    if data["pattern_id"] != item.get("pattern_id", data["pattern_id"]):
        raise ValueError("pattern_digest_mismatch")
    return data


def read_patterns(path, genre=None, *, kind=None, include_inactive=False):
    """No automatic creation, no source copy and no dependence on an agent session."""
    if not path or not Path(path).is_file():
        return []
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as con:
        if not has_patterns(con):
            return []
        origins = {}
        for key, digest, page, g, source in con.execute(
            "SELECT id,digest,page,genre,origin FROM design_origins ORDER BY id,digest,page"
        ):
            origins.setdefault(key, []).append(
                {"page": page or None, "sha256": digest, "genre": g, "origin": source}
            )
        counts = {}
        for key, outcome, count in con.execute(
            "SELECT id,outcome,count(*) FROM design_outcomes GROUP BY id,outcome"
        ):
            counts.setdefault(key, {})[outcome] = count
        parents = {}
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='design_versions'").fetchone():
            for child, parent in con.execute(
                "SELECT DISTINCT id,parent FROM design_versions ORDER BY id,parent"
            ):
                parents.setdefault(child, []).append(parent)
        cards = []
        for key, spec, active in con.execute("SELECT id,spec,active FROM design_patterns"):
            if not include_inactive and not active:
                continue
            sources = origins.get(key, [])
            if genre and not any(x["genre"] == genre for x in sources):
                continue
            pattern = validated(json.loads(spec))
            if key != pattern["pattern_id"]:
                raise ValueError("pattern_index_mismatch")
            if kind and pattern["kind"] != kind:
                continue
            stats = {s: counts.get(key, {}).get(s, 0) for s in ("adopted", "adjusted", "replaced")}
            cards.append(
                {
                    **pattern,
                    **explain(pattern),
                    **stats,
                    "sources": sources,
                    "active": bool(active),
                    "derived_from": parents.get(key, []),
                }
            )
    # One-off edits are neutral. A small prior prevents a single adopted example
    # from permanently displacing a frequently used design.
    return sorted(cards, key=lambda c: (-score(c), -c["adopted"], not c["derived_from"], c["pattern_id"]))


def score(card):
    return (1 + card["adopted"]) / (2 + card["adopted"] + card["replaced"])


def choose(slides, selection):
    requested = None if selection is None else set(selection.split(","))
    picked = []
    for slide in slides:
        for pattern in slide["designs"]:
            if requested is None or pattern["pattern_id"] in requested:
                clean = validated({k: pattern[k] for k in ("kind", "rules", "version", "pattern_id")})
                picked.append((slide["page"], clean))
    if requested is not None and requested != {p["pattern_id"] for _, p in picked}:
        raise ValueError("pattern_not_in_approved_pages")
    return picked


def try_patterns(items, browser):
    results = []
    cache = {}
    for page, pattern in items:
        key = pattern["pattern_id"]
        entry = {"page": page or None, "pattern_id": key, "kind": pattern["kind"]}
        if key not in cache:
            try:
                trial(pattern, browser)
                cache[key] = None
            except ValueError as exc:
                cache[key] = str(exc)
        if cache[key]:
            entry.update(status="skipped", reason=cache[key])
        else:
            entry.update(status="ready", trial_fills=2)
        results.append((entry, pattern))
    return results


def put(con, pattern, digest, page, genre, origin):
    key = pattern["pattern_id"]
    spec = json.dumps(pattern, sort_keys=True, separators=(",", ":"))
    inserted = con.execute(
        "INSERT OR IGNORE INTO design_patterns(id,spec) VALUES(?,?)", (key, spec)
    ).rowcount
    if not con.execute("SELECT active FROM design_patterns WHERE id=?", (key,)).fetchone()[0]:
        return "retired"
    con.execute(
        "INSERT OR IGNORE INTO design_origins VALUES(?,?,?,?,?)", (key, digest, page or 0, genre, origin)
    )
    return "added" if inserted else "duplicate"


def persist(con, results, digest, genre, origin):
    initialize(con)
    for entry, pattern in results:
        if entry["status"] == "ready":
            entry["status"] = put(con, pattern, digest, entry["page"], genre, origin)


def summary(results):
    entries = [entry for entry, _ in results]
    return dict(
        added=sum(e["status"] == "added" for e in entries),
        duplicates=sum(e["status"] == "duplicate" for e in entries),
        skipped=sum(e["status"] in ("skipped", "retired") for e in entries),
        results=entries,
    )


def import_patterns(path, source, genre, digest, confirmed):
    """An agent can start with hand-authored roles and dimensions, without a PPTX."""
    if confirmed is not True or path is None:
        raise ValueError("confirmation_and_profile_required")
    genre = normalize_genre(genre)
    data = Path(source).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("definition_file_changed")
    doc = json.loads(data)
    if (
        not isinstance(doc, dict)
        or set(doc) != {"schema", "patterns"}
        or doc["schema"] != SCHEMA
        or not isinstance(doc["patterns"], list)
        or not doc["patterns"]
    ):
        raise ValueError("invalid_pattern_pack")
    items = [(0, validated(item)) for item in doc["patterns"]]
    with measurement_page() as browser:
        tested = try_patterns(items, browser)
    if any(e["status"] != "ready" for e, _ in tested):
        raise ValueError("pack_trial_failed")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as con, con:
        persist(con, tested, digest, genre, "definition")
    return summary(tested)


def catalog(path, kind=None, export=None, retire=None, confirmed=False, restore=None):
    if retire and restore:
        raise ValueError("cannot_retire_and_restore_together")
    if retire:
        if confirmed is not True or not path or not path.is_file() or export or kind:
            raise ValueError("retirement_requires_confirmation_and_library")
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as con, con:
            if (
                not has_patterns(con)
                or not con.execute("UPDATE design_patterns SET active=0 WHERE id=?", (retire,)).rowcount
            ):
                raise ValueError("unknown_pattern")
        return {"pattern_id": retire, "active": False}
    if restore:
        if confirmed is not True or not path or not path.is_file() or export or kind:
            raise ValueError("restore_requires_confirmation_and_library")
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as con, con:
            if (
                not has_patterns(con)
                or not con.execute("UPDATE design_patterns SET active=1 WHERE id=?", (restore,)).rowcount
            ):
                raise ValueError("unknown_pattern")
        return {"pattern_id": restore, "active": True}
    cards = read_patterns(path, kind=kind)
    if export:
        if not cards:
            raise ValueError("no_patterns_to_export")
        clean = [{k: card[k] for k in ("kind", "rules", "version", "pattern_id")} for card in cards]
        target = Path(export)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf8", newline="\n") as f:
            json.dump(dict(schema=SCHEMA, patterns=clean), f, indent=2)
        return {"exported": len(clean), "sha256": sha256(target.read_bytes()).hexdigest()}
    return {"patterns": cards}

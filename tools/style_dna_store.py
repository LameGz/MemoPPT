"""Explicit approval of sanitized style observations, isolated from layout admission."""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

if __package__:
    from ._taxonomy import normalize_genre
    from .style_dna import extract_deck_style_dna, validate_style_dna
else:
    from _taxonomy import normalize_genre
    from style_dna import extract_deck_style_dna, validate_style_dna


def _genre(value):
    return "general" if value == "general" else normalize_genre(value)


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(obj):
    return sha256(_json(obj).encode("utf-8")).hexdigest()


def _proposal(dna, genre, source_digest):
    if not isinstance(source_digest, str) or not re.fullmatch("[a-f0-9]{64}", source_digest):
        raise ValueError("invalid_source_digest")
    return _digest(dict(dna=dna, genre=genre, source_digest=source_digest))


def preview_style_dna(library, pptx_path, *, genre="general", pages=None):
    """No DB access. The origin identifies selected visual evidence, never file bytes."""
    genre = _genre(genre)
    selection = list(pages) if pages is not None else None
    dna = extract_deck_style_dna(pptx_path, selection)
    source = _digest(dict(observation=dna, pages=sorted(set(selection)) if selection else None))
    return dict(status="requires_confirmation" if dna["status"] != "insufficient_evidence" else dna["status"],
                genre=genre, dna=dna, evidence=dna["evidence"], support_pages=dna["support_pages"],
                source_digest=source, proposal_sha256=_proposal(dna, genre, source))


def _initialize(con):
    for sql in (
        """CREATE TABLE IF NOT EXISTS pptx_style_dna(
           style_id TEXT PRIMARY KEY, genre TEXT NOT NULL, dna TEXT NOT NULL,
           active INTEGER NOT NULL DEFAULT 1)""",
        """CREATE TABLE IF NOT EXISTS pptx_style_origins(
           style_id TEXT, source_digest TEXT, PRIMARY KEY(style_id,source_digest))""",
        """CREATE TABLE IF NOT EXISTS pptx_style_outcomes(
           delivery TEXT, page INTEGER, style_id TEXT NOT NULL, outcome TEXT NOT NULL,
           PRIMARY KEY(delivery,page))""",
    ):
        con.execute(sql)


def save_style_dna(library, dna, *, genre, source_digest, confirmed, sha256_digest, proposal_sha256=None):
    if confirmed is not True:
        raise ValueError("confirmation_required")
    genre, dna = _genre(genre), validate_style_dna(dna)
    expected = _proposal(dna, genre, source_digest)
    if sha256_digest != expected or proposal_sha256 is not None and proposal_sha256 != expected:
        raise ValueError("proposal_sha256_mismatch")
    if dna["status"] == "insufficient_evidence":
        raise ValueError("insufficient_evidence")
    key = "sty_" + _digest(dict(genre=genre, dna=dna))
    path = Path(library)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        _initialize(con)
        added = con.execute("INSERT OR IGNORE INTO pptx_style_dna(style_id,genre,dna) VALUES(?,?,?)",
                            (key, genre, _json(dna))).rowcount
        con.execute("INSERT OR IGNORE INTO pptx_style_origins VALUES(?,?)", (key, source_digest))
        active, = con.execute("SELECT active FROM pptx_style_dna WHERE style_id=?", (key,)).fetchone()
    return dict(status="saved" if added else "duplicate", style_id=key, genre=genre, added=bool(added),
                active=bool(active), proposal_sha256=expected, support_pages=dna["support_pages"])


def _available(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pptx_style_dna'").fetchone()


def read_style_dnas(library, genre=None, *, include_inactive=False):
    if not library or not Path(library).is_file():
        return []
    genre = _genre(genre) if genre is not None else None
    with closing(sqlite3.connect(Path(library).resolve().as_uri()+"?mode=ro", uri=True)) as con:
        if not _available(con):
            return []
        rows = con.execute("""SELECT style_id, genre, dna, active FROM pptx_style_dna
                            WHERE (active=1 OR ?) AND (? IS NULL OR genre=?) ORDER BY style_id""",
                           (include_inactive, genre, genre))
        result = []
        for key, category, raw, active in rows:
            dna = validate_style_dna(json.loads(raw))
            if key != "sty_" + _digest(dict(genre=_genre(category), dna=dna)):
                raise ValueError("style_id_mismatch")
            result.append(dict(style_id=key, genre=category, active=bool(active), dna=dna,
                               support_pages=dna["support_pages"]))
        return result


def get_style_dna(library, style_id, *, include_inactive=False):
    for item in read_style_dnas(library, include_inactive=include_inactive):
        if item["style_id"] == style_id:
            return item
    raise ValueError("style_not_found")


def catalog_style_dnas(library, *, genre=None, retire=None, restore=None, confirmed=False):
    if retire is not None and restore is not None:
        raise ValueError("conflicting_style_actions")
    genre = _genre(genre) if genre is not None else None
    key = restore if restore is not None else retire
    if key is not None:
        if confirmed is not True:
            raise ValueError("confirmation_required")
        if not library or not Path(library).is_file():
            raise ValueError("style_not_found")
        with closing(sqlite3.connect(Path(library).resolve().as_uri()+"?mode=rw", uri=True)) as con, con:
            if not _available(con) or not con.execute(
                    "UPDATE pptx_style_dna SET active=? WHERE style_id=? AND (? IS NULL OR genre=?)",
                    (restore is not None, key, genre, genre)).rowcount:
                raise ValueError("style_not_found")
    styles = read_style_dnas(library, genre, include_inactive=True)
    return dict(status="ok", styles=styles, count=len(styles), style_id=key,
                active=restore is not None if key is not None else None)

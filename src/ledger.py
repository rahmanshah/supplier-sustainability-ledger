"""Claim ledger: data/ledger.sqlite with two tables.

  claims  one row per figure (see src/claims.py for the record and its rules)
  edits   append-only log of every change to a claim: who, when, which field, old and new value, why, and
          `figure`, a JSON snapshot of the claim right after the change ({site, period, quantity, type, value,
          unit}), so a row still says what was decided after the claim itself has been replaced or removed.
          People edit through edit() / approve(); the checks write through record_check(). Nothing deletes or
          updates an edits row. claim_id has no foreign key: a row outlives the claim it is about.

Adapted from Lingonberry (junction26-lingonberry-equal-care, MIT, Copyright (c) 2026 Shah Rahman),
src/ledger.py. Differences: pydantic record, an edit log, and create() refuses to overwrite an existing
ledger (the log is evidence) unless replace=True.

Run directly to create an empty ledger.
"""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from claims import METHODS, STATUSES, TYPES, Claim, Flag

DB = Path("data/ledger.sqlite")

# Fields a person may change in the review screen. A computed claim is never edited by hand.
EDITABLE = ("site", "period", "value", "unit", "source_file", "page", "quote", "notes")
# Changing one of these means the figure no longer is what the extractor read, so method becomes "manual".
CONTENT_FIELDS = ("value", "unit", "source_file", "page", "quote")

COLUMNS = ("id", "site", "period", "quantity", "value", "unit", "source_file", "page", "quote", "method",
           "method_detail", "type", "status", "flags", "inputs", "notes")


def _in(values) -> str:
    return ", ".join(repr(v) for v in values)


SCHEMA = f"""
CREATE TABLE claims (
    id            TEXT PRIMARY KEY,
    site          TEXT,
    period        TEXT NOT NULL,
    quantity      TEXT NOT NULL,
    value         REAL NOT NULL,
    unit          TEXT NOT NULL,
    source_file   TEXT,
    page          INTEGER,
    quote         TEXT,
    method        TEXT NOT NULL CHECK (method IN ({_in(METHODS)})),
    method_detail TEXT,
    type          TEXT NOT NULL CHECK (type IN ({_in(TYPES)})),
    status        TEXT NOT NULL CHECK (status IN ({_in(STATUSES)})),
    flags         TEXT NOT NULL DEFAULT '[]',
    inputs        TEXT NOT NULL DEFAULT '[]',
    notes         TEXT
);
CREATE TABLE edits (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id  TEXT NOT NULL,
    field     TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    who       TEXT NOT NULL,
    reason    TEXT,
    at        TEXT NOT NULL,
    figure    TEXT NOT NULL
);
"""

# What an edits row records about the claim it is about (see figure_snapshot).
FIGURE_FIELDS = ("site", "period", "quantity", "type", "value", "unit")

# The name the automatic checks write under (record_check). A person may not use it.
RESERVED_NAME_MESSAGE = 'The name "code" is reserved for the automatic checks. Enter your own name.'


def reserved_name(who: str) -> bool:
    """True if `who`, stripped, is "code" in any case. Names that only contain it ("Codey", "Ann Code") are allowed."""
    return who.strip().casefold() == "code"


class OldSchemaError(RuntimeError):
    """The ledger file was created by an older version of this code."""


class NotALedgerError(ValueError):
    """The file is not a claim ledger: not an SQLite database, or one with tables but not claims and edits."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def figure_snapshot(c: Claim) -> str:
    """The claim as an edits row records it: JSON {site, period, quantity, type, value, unit}. Every writer of an
    edits row uses this, so the log describes the figure even after the claim row is replaced or gone."""
    return json.dumps({f: getattr(c, f) for f in FIGURE_FIELDS}, ensure_ascii=False)


def _check_schema(con: sqlite3.Connection, path) -> None:
    """Refuse a ledger whose edits table predates the `figure` column. A new or empty file passes."""
    cols = {r["name"] for r in con.execute("PRAGMA table_info(edits)")}
    if cols and "figure" not in cols:
        con.close()
        raise OldSchemaError(
            f"{path} was created with an older ledger schema: its edits table has no 'figure' column. There is no "
            "migration. Move the file aside (it holds the old edit log), then create the ledger again: load the "
            "figures (load_curator.py) and compute the totals (compute_totals.py), or copy in a backup that was "
            "regenerated with the current code.")


def connect(path: Path = DB, read_only: bool = False) -> sqlite3.Connection:
    """Open a ledger. With read_only, SQLite opens the file in mode=ro: nothing can be written, and a missing file is
    an error instead of being created."""
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True) if read_only else sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    _check_schema(con, path)
    return con


def create(path: Path = DB, replace: bool = False) -> sqlite3.Connection:
    """Create an empty ledger. Refuses to overwrite an existing one unless replace=True."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if not replace:
            raise FileExistsError(f"{path} exists; pass replace=True to discard it and its edit log")
        path.unlink()
    con = connect(path)
    con.executescript(SCHEMA)
    return con


def _tables_read_only(path: Path) -> set[str]:
    """The table names in an existing file, read with mode=ro so nothing can be written. Raises NotALedgerError if
    the file is not an SQLite database."""
    try:
        ro = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            return {r[0] for r in ro.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            ro.close()
    except sqlite3.DatabaseError as e:
        if e.sqlite_errorname != "SQLITE_NOTADB":        # locked, unreadable, ...: not ours to reword
            raise
        raise NotALedgerError(f"{path} is not an SQLite database; it was left unchanged") from e


def open_or_create(path: Path = DB) -> sqlite3.Connection:
    """Open the ledger at `path`, creating the schema if the file is missing or has no tables (an empty file left by
    a bare sqlite3.connect). A file that already has tables is never overwritten: a ledger is opened as it is, and a
    file that is not SQLite or has other tables is refused with NotALedgerError, found by a read-only look before
    anything can write to it. An old ledger still raises OldSchemaError (from connect)."""
    path = Path(path)
    if path.exists() and path.stat().st_size:
        names = _tables_read_only(path)
        if names and not {"claims", "edits"} <= names:
            raise NotALedgerError(f"{path} is not a claim ledger (tables: {', '.join(sorted(names))}); it was left unchanged")
    path.parent.mkdir(parents=True, exist_ok=True)
    con = connect(path)
    names = {r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not names:
        con.executescript(SCHEMA)
    return con


def _to_row(c: Claim) -> tuple:
    d = c.model_dump()
    d["flags"] = json.dumps(d["flags"], ensure_ascii=False)
    d["inputs"] = json.dumps(d["inputs"], ensure_ascii=False)
    return tuple(d[col] for col in COLUMNS)


def _from_row(row: sqlite3.Row) -> Claim:
    d = dict(row)
    d["flags"] = [Flag(**f) for f in json.loads(d["flags"])]
    d["inputs"] = json.loads(d["inputs"])
    return Claim(**d)


def insert(con: sqlite3.Connection, claims: list[Claim]) -> None:
    ids = [c.id for c in claims]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"Duplicate claim ids in this batch: {sorted(dupes)[:5]}")
    existing = {r["id"] for r in con.execute(f"SELECT id FROM claims WHERE id IN ({','.join('?' * len(ids))})", ids)}
    if existing:
        raise ValueError(f"Claim ids already in the ledger: {sorted(existing)[:5]}")
    with con:
        con.executemany(f"INSERT INTO claims ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                        [_to_row(c) for c in claims])


def rebuild_computed(con: sqlite3.Connection, claims: list[Claim]) -> tuple[int, int]:
    """Make the ledger's computed claims exactly `claims`. Returns (added, removed).

    Computed claims are derived: a person never edits one (edit() refuses), but a person may approve one (for
    example a total over 11 months), so their log can hold people's decisions as well as automated checks.
    A computed claim that is unchanged (same id, so the same inputs, and the same figure) is kept as it is,
    including a person's approval. One whose inputs changed has a new id. One whose inputs are the same claims but
    whose figure changed (a person corrected an input's value) is replaced too, under the same id: an approval of
    the old figure does not carry over to the new one.
    Only claim rows are removed. The edits table is never touched: every row stays, and its `figure` snapshot
    says which figure it was about."""
    wanted = {c.id: c for c in claims}
    have = {r["id"]: (r["value"], r["unit"]) for r in con.execute("SELECT id, value, unit FROM claims WHERE type = 'computed'")}
    stale = sorted(i for i, figure in have.items() if i not in wanted or figure != (wanted[i].value, wanted[i].unit))
    if stale:
        marks = ", ".join("?" * len(stale))
        with con:
            con.execute(f"DELETE FROM claims WHERE id IN ({marks})", stale)
    kept = set(have) - set(stale)
    new = [c for i, c in wanted.items() if i not in kept]
    if new:
        insert(con, new)
    return len(new), len(stale)


def get(con: sqlite3.Connection, claim_id: str) -> Claim:
    row = con.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if row is None:
        raise KeyError(f"No claim {claim_id!r}")
    return _from_row(row)


def all_claims(con: sqlite3.Connection) -> list[Claim]:
    return [_from_row(r) for r in con.execute("SELECT * FROM claims ORDER BY id")]


def edit_log(con: sqlite3.Connection, claim_id: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM edits", ()
    if claim_id:
        sql, args = sql + " WHERE claim_id = ?", (claim_id,)
    return [dict(r) for r in con.execute(sql + " ORDER BY id", args)]


def _show(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, list):
        return json.dumps([x.model_dump() if hasattr(x, "model_dump") else x for x in v], ensure_ascii=False)
    return str(v)


def _write(con: sqlite3.Connection, old: Claim, new: Claim, fields: tuple[str, ...], who: str,
           reason: str | None, at: str | None) -> list[str]:
    """Update the claim row and log one edits row per field that actually changed. Returns those fields.
    This is the only place that writes edits rows; each carries figure_snapshot(new)."""
    changed = [f for f in fields if getattr(old, f) != getattr(new, f)]
    if not changed:
        return []
    at = at or _now()
    figure = figure_snapshot(new)
    with con:
        sets = ", ".join(f"{f} = ?" for f in changed)
        vals = [json.dumps([x.model_dump() for x in getattr(new, f)], ensure_ascii=False) if f == "flags"
                else getattr(new, f) for f in changed]
        con.execute(f"UPDATE claims SET {sets} WHERE id = ?", (*vals, old.id))
        con.executemany(
            "INSERT INTO edits (claim_id, field, old_value, new_value, who, reason, at, figure) VALUES (?,?,?,?,?,?,?,?)",
            [(old.id, f, _show(getattr(old, f)), _show(getattr(new, f)), who, reason, at, figure) for f in changed])
    return changed


def edit(con: sqlite3.Connection, claim_id: str, changes: dict, who: str, reason: str,
         at: str | None = None) -> Claim:
    """A person corrects a figure. Re-validates the whole claim, sets method to "manual" if the figure
    itself changed, marks it person-approved, and logs every changed field."""
    if not who.strip() or not reason.strip():
        raise ValueError("an edit needs who and a reason")
    if reserved_name(who):
        raise ValueError(RESERVED_NAME_MESSAGE)
    old = get(con, claim_id)
    if old.type == "computed":
        raise ValueError(f"{claim_id} is computed: correct its inputs, code recomputes it")
    bad = set(changes) - set(EDITABLE)
    if bad:
        raise ValueError(f"cannot edit {sorted(bad)}; editable: {', '.join(EDITABLE)}")
    data = old.model_dump()
    data.update(changes)
    if any(data[f] != getattr(old, f) for f in CONTENT_FIELDS):
        data["method"] = "manual"
    data["status"] = "person-approved"
    new = Claim.model_validate(data)  # raises if the corrected claim is no longer valid
    if not _write(con, old, new, EDITABLE + ("method", "status"), who, reason, at):
        raise ValueError("nothing to change")
    return new


def approve(con: sqlite3.Connection, claim_id: str, who: str, reason: str = "accepted as extracted",
            at: str | None = None) -> Claim:
    """A person accepts a figure as it is (flags stay on record)."""
    if not who.strip():
        raise ValueError("an approval needs who")
    if reserved_name(who):
        raise ValueError(RESERVED_NAME_MESSAGE)
    old = get(con, claim_id)
    new = old.model_copy(update={"status": "person-approved"})
    _write(con, old, new, ("status",), who, reason, at)
    return new


def record_check(con: sqlite3.Connection, claim_id: str, status: str, flags: list[Flag],
                 who: str = "code", at: str | None = None) -> bool:
    """Store a check run's flags and status. Logs only if something changed. Returns True if it did."""
    old = get(con, claim_id)
    new = old.model_copy(update={"status": status, "flags": flags})
    return bool(_write(con, old, new, ("status", "flags"), who, "automated check", at))


if __name__ == "__main__":
    create().close()
    print("Created empty", DB)

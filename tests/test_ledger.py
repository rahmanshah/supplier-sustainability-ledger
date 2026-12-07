import json
import sqlite3

import pytest

import ledger
from claims import Flag
from conftest import fact


def test_roundtrip_and_duplicate_ids(con):
    c = fact()
    ledger.insert(con, [c])
    assert ledger.get(con, c.id) == c
    with pytest.raises(ValueError, match="already in the ledger"):
        ledger.insert(con, [c])
    with pytest.raises(ValueError, match="Duplicate claim ids"):
        ledger.insert(con, [fact(page=2), fact(page=2)])


def test_create_refuses_to_overwrite(tmp_path):
    p = tmp_path / "l.sqlite"
    ledger.create(p).close()
    with pytest.raises(FileExistsError):
        ledger.create(p)
    ledger.create(p, replace=True).close()


def test_edit_logs_every_field_and_marks_person_approved(con):
    c = fact()
    ledger.insert(con, [c])
    new = ledger.edit(con, c.id, {"value": 12354.67}, who="shah", reason="digits swapped", at="2026-11-29T10:00:00+00:00")
    assert (new.value, new.method, new.status) == (12354.67, "manual", "person-approved")
    assert new.id == c.id  # the id does not change when a person edits
    log = {r["field"]: r for r in ledger.edit_log(con, c.id)}
    assert set(log) == {"value", "method", "status"}
    assert log["value"]["old_value"] == "12345.67" and log["value"]["new_value"] == "12354.67"
    assert log["method"]["old_value"] == "extracted" and log["value"]["who"] == "shah"
    assert log["value"]["reason"] == "digits swapped" and log["value"]["at"] == "2026-11-29T10:00:00+00:00"


def test_edit_needs_who_reason_and_valid_result(con):
    c = fact()
    ledger.insert(con, [c])
    with pytest.raises(ValueError, match="who and a reason"):
        ledger.edit(con, c.id, {"value": 1.0}, who="", reason="x")
    with pytest.raises(ValueError, match="cannot edit"):
        ledger.edit(con, c.id, {"status": "open"}, who="s", reason="x")
    with pytest.raises(ValueError, match="not allowed for electricity_consumed"):
        ledger.edit(con, c.id, {"unit": "tCO2e"}, who="s", reason="x")
    assert ledger.get(con, c.id) == c and ledger.edit_log(con) == []  # failed edits leave no trace
    ledger.edit(con, c.id, {"notes": "n"}, who="s", reason="first")
    with pytest.raises(ValueError, match="nothing to change"):
        ledger.edit(con, c.id, {"notes": "n"}, who="s", reason="again")


def test_note_only_edit_keeps_method(con):
    c = fact()
    ledger.insert(con, [c])
    new = ledger.edit(con, c.id, {"notes": "checked against paper copy"}, who="s", reason="note")
    assert new.method == "extracted" and new.status == "person-approved"


def test_computed_claims_cannot_be_edited(con):
    from claims import Claim
    f = fact()
    t = Claim.new(type="computed", method="computed", site="Site A", period="2026", quantity="total_energy",
                  value=12.34567, unit="MWh", inputs=[f.id])
    ledger.insert(con, [f, t])
    with pytest.raises(ValueError, match="computed"):
        ledger.edit(con, t.id, {"value": 99.0}, who="s", reason="x")


def test_approve_and_record_check_log_only_changes(con):
    c = fact()
    ledger.insert(con, [c])
    assert ledger.record_check(con, c.id, "code-checked", []) is True
    assert ledger.record_check(con, c.id, "code-checked", []) is False  # unchanged: no log row
    ledger.approve(con, c.id, who="shah")
    fields = [(r["field"], r["who"]) for r in ledger.edit_log(con, c.id)]
    assert fields == [("status", "code"), ("status", "shah")]
    ledger.record_check(con, c.id, "open", [Flag(code="x", detail="y")])
    assert ledger.get(con, c.id).flags == [Flag(code="x", detail="y")]


def test_every_edits_row_carries_a_snapshot_of_the_figure_after_the_change(con):
    c = fact()
    ledger.insert(con, [c])
    ledger.record_check(con, c.id, "code-checked", [])                         # code
    ledger.edit(con, c.id, {"value": 12346.0}, who="shah", reason="typo")      # a person's correction
    ledger.approve(con, c.id, who="anna", reason="fine")                       # no change: nothing logged
    ledger.record_check(con, c.id, "person-approved", [Flag(code="x")])        # code again
    log = ledger.edit_log(con, c.id)
    assert [(e["who"], e["field"]) for e in log] == [("code", "status"), ("shah", "value"), ("shah", "method"),
                                                     ("shah", "status"), ("code", "flags")]
    base = {"site": "Site A", "period": "2026-03", "quantity": "electricity_consumed", "type": "fact", "unit": "kWh"}
    assert [json.loads(e["figure"]) for e in log] == [{**base, "value": 12345.67}] + [{**base, "value": 12346.0}] * 4


def test_edits_has_no_foreign_key_so_a_row_outlives_its_claim(con):
    assert con.execute("PRAGMA foreign_key_list(edits)").fetchall() == []
    cols = {r["name"]: r for r in con.execute("PRAGMA table_info(edits)")}
    assert cols["figure"]["notnull"] == 1 and cols["claim_id"]["notnull"] == 1


def test_connect_refuses_a_ledger_with_the_old_edits_schema(tmp_path):
    old = tmp_path / "old.sqlite"
    raw = sqlite3.connect(old)
    raw.executescript("CREATE TABLE claims (id TEXT PRIMARY KEY);"
                      "CREATE TABLE edits (id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id TEXT NOT NULL REFERENCES claims(id),"
                      " field TEXT NOT NULL, old_value TEXT, new_value TEXT, who TEXT NOT NULL, reason TEXT, at TEXT NOT NULL);")
    raw.close()
    with pytest.raises(ledger.OldSchemaError, match="older ledger schema"):
        ledger.connect(old)


def test_a_read_only_connection_cannot_write_and_still_refuses_an_old_schema(tmp_path):
    path = tmp_path / "ledger.sqlite"
    ledger.create(path).close()
    ro = ledger.connect(path, read_only=True)
    assert ro.execute("SELECT count(*) FROM claims").fetchone()[0] == 0
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.execute("INSERT INTO edits (claim_id, field, who, at, figure) VALUES ('x', 'f', 'w', 'now', '{}')")
    ro.close()
    old = tmp_path / "old.sqlite"
    raw = sqlite3.connect(old)
    raw.executescript("CREATE TABLE edits (id INTEGER PRIMARY KEY, claim_id TEXT, field TEXT);")
    raw.close()
    with pytest.raises(ledger.OldSchemaError):
        ledger.connect(old, read_only=True)


def test_connect_still_accepts_a_missing_or_empty_file(tmp_path):
    ledger.connect(tmp_path / "new.sqlite").close()                           # missing: created, as before
    empty = tmp_path / "empty.sqlite"
    sqlite3.connect(empty).close()
    ledger.connect(empty).close()
    ledger.create(tmp_path / "fresh.sqlite").close()
    ledger.connect(tmp_path / "fresh.sqlite").close()


# --- open_or_create: what load_curator uses, so an empty file left behind does not break loading ------------

def old_schema_file(path):
    """A ledger as the code made it before edits had its figure column."""
    raw = sqlite3.connect(path)
    raw.executescript("CREATE TABLE claims (id TEXT PRIMARY KEY);"
                      "CREATE TABLE edits (id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id TEXT NOT NULL REFERENCES claims(id),"
                      " field TEXT NOT NULL, old_value TEXT, new_value TEXT, who TEXT NOT NULL, reason TEXT, at TEXT NOT NULL);")
    raw.close()
    return path


def tables(path):
    raw = sqlite3.connect(path)
    names = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    raw.close()
    return names


def test_open_or_create_makes_the_schema_in_a_missing_or_empty_file(tmp_path):
    missing, empty = tmp_path / "missing.sqlite", tmp_path / "empty.sqlite"
    sqlite3.connect(empty).close()
    for path in (missing, empty):
        con = ledger.open_or_create(path)
        ledger.insert(con, [fact()])
        assert len(ledger.all_claims(con)) == 1
        con.close()
        assert {"claims", "edits"} <= tables(path)


def test_open_or_create_never_overwrites_a_ledger_that_has_claims(tmp_path):
    path = tmp_path / "l.sqlite"
    con = ledger.create(path)
    c = fact()
    ledger.insert(con, [c])
    ledger.approve(con, c.id, who="shah", reason="kept")
    con.close()
    con = ledger.open_or_create(path)
    assert [x.id for x in ledger.all_claims(con)] == [c.id] and len(ledger.edit_log(con)) == 1
    con.close()


def test_open_or_create_refuses_a_file_with_other_tables_and_leaves_it_alone(tmp_path):
    path = tmp_path / "other.sqlite"
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE something (x)")
    raw.commit()
    raw.close()
    before = path.read_bytes()
    with pytest.raises(ValueError, match="not a claim ledger"):
        ledger.open_or_create(path)
    assert path.read_bytes() == before and tables(path) == {"something"}


def test_open_or_create_refuses_a_file_that_is_not_sqlite_and_leaves_it_alone(tmp_path):
    path = tmp_path / "notes.sqlite"
    path.write_text("hello, this is not a database\n", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ledger.NotALedgerError):
        ledger.open_or_create(path)
    assert path.read_bytes() == before


def test_open_or_create_still_refuses_the_old_schema(tmp_path):
    path = old_schema_file(tmp_path / "old.sqlite")
    with pytest.raises(ledger.OldSchemaError):
        ledger.open_or_create(path)

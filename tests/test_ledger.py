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

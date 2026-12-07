"""The name "code" belongs to the automatic checks (ledger.record_check). A person may not use it, in any case or with
surrounding spaces, or their decisions would look like check runs and drop out of the audit log and the export.
Names that only contain it are fine. Every ledger here is under tmp_path."""
import pytest

import ledger
import review
from claims import Flag
from conftest import fact
from test_app_smoke import (NAME, SUPPLIER_LABEL, Rerun, current, first_in_queue, make_review_workspace, make_stub,
                            make_workspace, open_con, run_app, template_shown, texts, total_of)
from test_review import setup

RESERVED = ["code", "Code", "CODE", "  code  "]
ALLOWED = ["Codey", "Ann Code"]
MESSAGE = 'The name "code" is reserved for the automatic checks. Enter your own name.'


def snapshot(con):
    return ledger.all_claims(con), ledger.edit_log(con)


@pytest.mark.parametrize("who", RESERVED)
def test_ledger_refuses_a_reserved_name_and_writes_nothing(con, who):
    c = fact()
    ledger.insert(con, [c])
    before = snapshot(con)
    with pytest.raises(ValueError, match="reserved"):
        ledger.approve(con, c.id, who=who, reason="looks fine")
    with pytest.raises(ValueError, match="reserved"):
        ledger.edit(con, c.id, {"value": 1.0}, who=who, reason="typo")
    assert snapshot(con) == before


@pytest.mark.parametrize("who", RESERVED)
def test_review_refuses_a_reserved_name_and_writes_nothing(con, tmp_path, who):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    target = review.queue(claims)[0]
    before = snapshot(con)
    with pytest.raises(ValueError, match="reserved"):
        review.approve(con, tmp_path, target.id, who, "first copy counts")
    with pytest.raises(ValueError, match="reserved"):
        review.correct(con, tmp_path, target.id, {"value": target.value + 1}, who, "typo")
    assert snapshot(con) == before


@pytest.mark.parametrize("who", ALLOWED)
def test_names_that_only_contain_code_still_approve_and_correct(con, tmp_path, who):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    first, other = [c for c in claims if c.period == "2025-03" and c.type == "fact"]
    assert review.approve(con, tmp_path, first.id, who, "first copy counts").status == "person-approved"
    got = review.correct(con, tmp_path, other.id, {"value": other.value + 1}, who, "typo")
    assert (got.status, got.method) == ("person-approved", "manual")
    edits = ledger.edit_log(con)
    assert {g["who"] for g in review.decisions(edits)} == {who}               # in the audit log, as before
    assert [r["Who"] for r in review.audit_rows(edits)] == [who, who]
    assert review.approvals(edits, ledger.all_claims(con))[first.id]["who"] == who


def test_rows_code_writes_are_unchanged(con):
    c = fact()
    ledger.insert(con, [c])
    assert ledger.record_check(con, c.id, "code-checked", []) is True
    assert ledger.record_check(con, c.id, "open", [Flag(code="x", detail="y")]) is True
    log = ledger.edit_log(con)
    assert {(e["who"], e["reason"]) for e in log} == {("code", "automated check")}
    assert [e["field"] for e in log] == ["status", "status", "flags"]
    assert review.decisions(log) == []                                        # still not a person's decision


# --- on screen: a reserved name is treated as no name -------------------------------------------------------------

@pytest.mark.parametrize("who", RESERVED)
def test_screen_treats_a_reserved_name_as_empty(workspace, monkeypatch, who):
    target = first_in_queue(workspace)
    st = make_stub(inputs={"who": who, f"reason_{target.id}": "first copy counts"}, submit={"Approve this figure"})
    run_app(monkeypatch, st)                                                  # no Rerun: nothing was approved
    assert MESSAGE in texts(st, "error")
    disabled = [c.kwargs.get("disabled") for c in st.form_submit_button.call_args_list if c.args[0] == "Approve this figure"]
    assert disabled == [True]
    assert "Type your name in the sidebar first." in texts(st, "caption")
    assert not any("Logged as" in t for t in texts(st, "caption"))
    assert not any(c.status == "person-approved" for c in ledger.all_claims(open_con(workspace)))


@pytest.mark.parametrize("who", RESERVED)
def test_screen_correction_is_disabled_for_a_reserved_name(workspace, monkeypatch, who):
    target = first_in_queue(workspace)
    st = make_stub(inputs={"who": who, f"mode_{target.id}": "correct", f"v-{target.id}": 5555.0,
                           f"w-{target.id}": "typo"}, submit={"Save correction"})
    run_app(monkeypatch, st)
    disabled = [c.kwargs.get("disabled") for c in st.form_submit_button.call_args_list if c.args[0] == "Save correction"]
    assert disabled == [True] and MESSAGE in texts(st, "error")
    assert ledger.get(open_con(workspace), target.id).value == target.value


@pytest.mark.parametrize("who", RESERVED)
def test_supplier_request_is_signed_your_name_for_a_reserved_name(tmp_path, monkeypatch, who):
    ws, _ = make_review_workspace(tmp_path, monkeypatch)
    claims, _ = current(ws, _.id)
    st = make_stub(inputs={"who": who, SUPPLIER_LABEL: NAME}, state={"selected": total_of(claims, "Site A").id})
    run_app(monkeypatch, st)
    [text] = template_shown(st)
    assert text.splitlines()[-1] == "[your name]"
    assert MESSAGE in texts(st, "error")


@pytest.mark.parametrize("who", ALLOWED)
def test_screen_accepts_names_that_only_contain_code(workspace, monkeypatch, who):
    target = first_in_queue(workspace)
    st = make_stub(inputs={"who": who, f"reason_{target.id}": "first copy counts"}, submit={"Approve this figure"})
    with pytest.raises(Rerun):
        run_app(monkeypatch, st)
    assert MESSAGE not in texts(st, "error")
    con = open_con(workspace)
    assert ledger.get(con, target.id).status == "person-approved"
    assert [e["who"] for e in review.history(con, target.id)] == [who]


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A year of invoices with March twice and August missing, as in test_app_smoke."""
    return make_workspace(tmp_path, monkeypatch, skip=(8,), dup=(3,))

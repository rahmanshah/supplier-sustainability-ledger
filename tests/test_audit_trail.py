"""The audit trail must be append-only: no person's decision may ever disappear from the edits table, from
review.audit_rows() or from review.audit_csv().

These tests reproduce a bug: ledger.rebuild_computed deletes a computed claim whose figure changed, and deletes its
edits rows with it, including a person's approval of a yearly total. Every ledger here lives in tmp_path (the `con`
fixture); data/ledger.sqlite is never opened.
"""
import ledger
import review
import totals
from test_review import REF, comp, month_claims

WHO, REASON = "Auditor A", "August has no invoice; approving the total as 11 of 12 months."


def build(con, tmp_path):
    """One site, a year with August missing (so the total is flagged and needs a person), plus the grid factor."""
    ledger.insert(con, month_claims(tmp_path, skip=(8,)) + [totals.factor_claim("2025", 26.0, REF, "test factor")])
    review.refresh(con, tmp_path)


def fact_for(con, period):
    return next(c for c in ledger.all_claims(con) if c.type == "fact" and c.period == period)


def edit_rows(con):
    return {r["id"]: dict(r) for r in con.execute("SELECT * FROM edits ORDER BY id")}


def test_approval_of_a_total_disappears_from_the_audit_log_when_an_input_is_corrected(con, tmp_path):
    build(con, tmp_path)
    old_total = comp(con)
    assert old_total.flags, "setup: the 11-month total should be flagged, so a person has to approve it"
    review.approve(con, tmp_path, old_total.id, who=WHO, reason=REASON)
    assert [e for e in ledger.edit_log(con, old_total.id) if e["who"] == WHO], "setup: the approval was not logged"

    # A person corrects January; the total's figure changes, so refresh -> rebuild_computed replaces it.
    jan = fact_for(con, "2025-01")
    review.correct(con, tmp_path, jan.id, {"value": jan.value + 500}, who="Corrector B", reason="meter reading fix")
    assert comp(con).value != old_total.value, "setup: the correction should have changed the total"

    in_edits = [dict(r) for r in con.execute("SELECT * FROM edits WHERE who = ? AND reason = ?", (WHO, REASON))]
    rows = [r for r in review.audit_rows(ledger.edit_log(con), ledger.all_claims(con))
            if r["Who"] == WHO and r["Reason"] == REASON]
    readable = [r for r in rows if r["Figure"] != "(removed figure)" and "Site A" in r["Figure"]
                and "2025" in r["Figure"] and "Total electricity" in r["Figure"]]
    csv_text = review.audit_csv(review.audit_rows(ledger.edit_log(con), ledger.all_claims(con))).decode("utf-8-sig")
    survived = {
        "edits table has the approval": bool(in_edits),
        "audit_rows has it with who and reason": bool(rows),
        "audit_rows describes the figure (Site A, 2025, Total electricity)": bool(readable),
        "audit_csv has it": WHO in csv_text and REASON in csv_text,
    }
    assert all(survived.values()), (
        f"AUDIT TRAIL LOST A DECISION: {WHO}'s approval of the old total ({old_total.value} MWh, id {old_total.id}) "
        f"is gone after a correction rebuilt the totals (ledger.rebuild_computed deletes the edits rows). {survived}")


def test_edits_table_is_append_only_no_row_disappears_across_rebuilds_and_refreshes(con, tmp_path):
    build(con, tmp_path)

    def approve_total():
        review.approve(con, tmp_path, comp(con).id, who=WHO, reason=REASON)

    def correct_via_ledger_then_rebuild(period, delta):
        def step():
            c = fact_for(con, period)
            ledger.edit(con, c.id, {"value": c.value + delta}, who="Corrector B", reason="meter reading fix")
            ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con)))
        return step

    def correct_via_review(period, delta):
        def step():
            c = fact_for(con, period)
            review.correct(con, tmp_path, c.id, {"value": c.value + delta}, who="Corrector B", reason="fix")
        return step

    steps = [
        ("person approves the total", approve_total),
        ("review.refresh", lambda: review.refresh(con, tmp_path)),
        ("ledger.edit Jan, then ledger.rebuild_computed", correct_via_ledger_then_rebuild("2025-01", 500)),
        ("review.refresh", lambda: review.refresh(con, tmp_path)),
        ("person approves the new total", approve_total),
        ("review.correct Feb (refresh -> rebuild_computed)", correct_via_review("2025-02", 300)),
        ("ledger.rebuild_computed (nothing changed)",
         lambda: ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con)))),
        ("review.refresh", lambda: review.refresh(con, tmp_path)),
    ]
    lost = []
    for name, step in steps:
        before = edit_rows(con)
        step()
        after = edit_rows(con)
        gone = [before[i] for i in before if i not in after]
        if gone or len(after) < len(before):
            lost.append(f"{name}: {len(before)} -> {len(after)} rows; deleted: "
                        + "; ".join(f"#{r['id']} {r['claim_id']} {r['field']} by {r['who']} ({r['reason']})" for r in gone))
    assert not lost, "EDITS TABLE IS NOT APPEND-ONLY: rows were deleted\n  " + "\n  ".join(lost)


def approved_then_rebuilt(con, tmp_path):
    """A person approves the 11-month total, then a correction of January changes its figure. Returns (old, new)."""
    build(con, tmp_path)
    old = comp(con)
    review.approve(con, tmp_path, old.id, who=WHO, reason=REASON)
    jan = fact_for(con, "2025-01")
    review.correct(con, tmp_path, jan.id, {"value": jan.value + 500}, who="Corrector B", reason="meter reading fix")
    new = comp(con)
    assert new.value != old.value, "setup: the correction should have changed the total"
    return old, new


def test_a_rebuilt_total_is_open_and_needs_a_decision_even_though_its_id_carries_an_old_approval(con, tmp_path):
    old, new = approved_then_rebuilt(con, tmp_path)
    assert new.id == old.id                       # same inputs, so the same id: the old approval row points at it
    assert [e for e in ledger.edit_log(con, new.id) if e["who"] == WHO], "the old approval should still be logged"
    claims = ledger.all_claims(con)
    assert new.status == "open", f"the rebuilt total must wait for a person, got {new.status}"
    assert review.states(claims)[new.id] == "needs", "the old approval must not make the rebuilt total look approved"
    assert new.id in [c.id for c in review.queue(claims)]


# --- places in review.py that read edits rows (step 1 a). These fail until review.py uses the figure snapshot. ------

def test_audit_rows_describe_an_old_approval_with_the_rebuilt_figure_instead_of_the_one_approved(con, tmp_path):
    old, new = approved_then_rebuilt(con, tmp_path)
    row = next(r for r in review.audit_rows(ledger.edit_log(con), ledger.all_claims(con))
               if r["Who"] == WHO and r["Reason"] == REASON)
    assert review.fmt_total(old.value) in row["Figure"] and review.fmt_total(new.value) not in row["Figure"], (
        f"AUDIT ROW MISSTATES WHAT WAS APPROVED: {WHO} approved {review.fmt_total(old.value, 'MWh')}, "
        f"but the audit log says {row['Figure']!r} (it looks the figure up by claim id, and the rebuilt total "
        f"reuses the id; the edits row's figure snapshot has the approved value)")


def test_history_of_a_rebuilt_open_total_ends_with_the_old_approval_as_if_it_still_held(con, tmp_path):
    old, new = approved_then_rebuilt(con, tmp_path)
    events = [e["what"] for e in review.timeline(ledger.edit_log(con), new)]
    assert not events[-1].startswith("Approved"), (
        f"HISTORY MAKES AN OPEN TOTAL LOOK DECIDED: the rebuilt total ({review.fmt_total(new.value, 'MWh')}, status "
        f"{new.status}) shows {events[-1]!r} as its latest event, with nothing saying the figure changed after it. "
        f"All events: {events}")


# --- the review layer shows the figure that was decided on --------------------------------------------------------

def test_audit_csv_row_for_an_old_approval_has_the_approved_figure_not_the_rebuilt_one(con, tmp_path):
    import csv
    import io
    old, new = approved_then_rebuilt(con, tmp_path)
    data = review.audit_csv(review.audit_rows(ledger.edit_log(con), ledger.all_claims(con))).decode("utf-8-sig")
    mine = [r for r in csv.DictReader(io.StringIO(data)) if r["Who"] == WHO and r["Reason"] == REASON]
    assert len(mine) == 1, mine
    line = ",".join(mine[0].values())
    assert review.fmt_total(old.value) in mine[0]["Figure"] and review.fmt_total(new.value) not in line, (
        f"the CSV row for {WHO}'s approval must show {review.fmt_total(old.value)}, got {mine[0]}")


def test_a_correction_shows_old_and_new_in_detail_and_the_corrected_figure(con, tmp_path):
    build(con, tmp_path)
    jan = fact_for(con, "2025-01")
    review.correct(con, tmp_path, jan.id, {"value": 1501.0}, who="Corrector B", reason="meter reading fix")
    row = next(r for r in review.audit_rows(ledger.edit_log(con), ledger.all_claims(con)) if r["Who"] == "Corrector B")
    assert row["Decision"] == "Corrected"
    assert row["Detail"] == f"value: {jan.value} → 1501.0", row["Detail"]
    assert row["Figure"] == "Site A · January 2025 · Electricity used 1 501 kWh", row["Figure"]
    assert row["Figure id"] == jan.id and row["Reason"] == "meter reading fix"


def test_approvals_return_nothing_for_a_rebuilt_open_total_and_the_new_decision_once_it_is_approved_again(con, tmp_path):
    old, new = approved_then_rebuilt(con, tmp_path)
    assert new.id == old.id and new.status == "open"
    assert new.id not in review.approvals(ledger.edit_log(con), ledger.all_claims(con)), \
        "a stale approval of the earlier figure was returned as the current decision"
    review.approve(con, tmp_path, new.id, who="Auditor C", reason="re-approved at the new figure")
    got = review.approvals(ledger.edit_log(con), ledger.all_claims(con))[new.id]
    assert (got["who"], got["reason"]) == ("Auditor C", "re-approved at the new figure")


def test_history_of_a_rebuilt_total_says_the_figure_changed_and_ends_with_its_current_state(con, tmp_path):
    old, new = approved_then_rebuilt(con, tmp_path)
    events = [e["what"] for e in review.timeline(ledger.edit_log(con), new)]
    assert events == [
        "Added up by code: 11.07 MWh",
        "Flagged by code: month missing",
        f"Approved by {WHO}: {REASON}",
        "Figure changed from 11.07 MWh to 11.57 MWh after an input changed; earlier decisions applied to the earlier figure",
        "Added up by code from 11 monthly figures",
        "Flagged by code: month missing",
    ], events


def test_history_says_what_the_figure_is_now_when_it_changed_after_the_last_log_row(con, tmp_path):
    build(con, tmp_path)
    old = comp(con)
    review.approve(con, tmp_path, old.id, who=WHO, reason=REASON)
    jan = fact_for(con, "2025-01")
    ledger.edit(con, jan.id, {"value": jan.value + 500}, who="Corrector B", reason="meter reading fix")
    ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con)))     # no checks yet: no row for it
    new = comp(con)
    events = [e["what"] for e in review.timeline(ledger.edit_log(con), new)]
    assert events[-1] == ("Figure is now 11.57 MWh after an input changed (added up by code from 11 monthly figures); "
                          "status: needs a decision"), events
    assert "Added up by code: 11.07 MWh" == events[0]


def test_history_of_a_figure_that_never_changed_is_as_before(con, tmp_path):
    build(con, tmp_path)
    total = comp(con)
    events = [e["what"] for e in review.timeline(ledger.edit_log(con), total)]
    assert events == ["Added up by code from 11 monthly figures", "Flagged by code: month missing"], events

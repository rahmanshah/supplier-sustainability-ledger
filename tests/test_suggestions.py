"""Suggestions (rule-based) for flagged figures: plain text built by code at render time from a claim's own fields.

A suggestion is never stored, exported or used to fill a form, and no model is called. Every ledger here lives in
tmp_path (the `con` fixture); data/ledger.sqlite is never opened.
"""
import hashlib
import inspect

import ledger
import review
from test_review import setup

STATES = ("needs", "approved", "checked", "left_out")       # the names review.states() gives


def test_no_suggestion_for_a_clean_approved_or_left_out_figure(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    pair = sorted((c for c in claims if c.type == "fact" and c.period == "2025-03"
                   and c.quantity == "electricity_consumed"), key=lambda c: c.source_file)
    review.approve(con, tmp_path, pair[1].id, "Reviewer R", "Checked the figure against the invoice page.")
    claims = ledger.all_claims(con)
    state = review.states(claims)
    by_state = {s: next(c for c in claims if state[c.id] == s) for s in ("checked", "approved", "left_out")}
    assert state[pair[1].id] == "approved" and state[pair[0].id] == "left_out", "setup: one copy approved"
    for s, c in by_state.items():
        assert review.suggestions(claims, c, s) == [], s


def test_suggestions_leave_claims_and_edits_unchanged(con, tmp_path):
    setup(con, tmp_path, skip=(8,), dup=(3,))
    path = tmp_path / "ledger.sqlite"

    def dump():
        rows = {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY id")] for t in ("claims", "edits")}
        return rows, hashlib.sha256(path.read_bytes()).hexdigest()

    before = dump()
    claims = ledger.all_claims(con)
    assert any(c.flags for c in claims), "setup: some figures should be flagged"
    for c in claims:
        for s in STATES:
            review.suggestions(claims, c, s)
    assert dump() == before
    assert not {"con", "path", "base"} & set(inspect.signature(review.suggestions).parameters)

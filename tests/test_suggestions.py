"""Suggestions (rule-based) for flagged figures: plain text built by code at render time from a claim's own fields.

A suggestion is never stored, exported or used to fill a form, and no model is called. Every ledger here lives in
tmp_path (the `con` fixture); data/ledger.sqlite is never opened.
"""
import hashlib
import inspect

import pytest

import checks
import ledger
import review
from claims import Flag
from conftest import fact, make_pdf
from test_review import setup

QUOTE = "Sähkön kulutus 12 345,67 kWh"       # on page 1 of the invoice_pdf fixture (tests/conftest.py)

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


# --- the fact checks: suggestions read from the flag's own detail ------------------------------------------------

def snapshot(con, tmp_path):
    """Everything a suggestion must not change: the claims rows, the edits rows and the ledger file itself."""
    rows = {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY id")] for t in ("claims", "edits")}
    return rows, hashlib.sha256((tmp_path / "ledger.sqlite").read_bytes()).hexdigest()


def flagged(con, tmp_path, claim):
    """Load one claim, run the real checks, and return (its suggestions, its state, its flags). The ledger is
    snapshotted around the call to review.suggestions and must be unchanged."""
    ledger.insert(con, [claim])
    checks.run_checks(con, tmp_path)
    claims = ledger.all_claims(con)
    c = next(x for x in claims if x.id == claim.id)
    state = review.states(claims)[c.id]
    before = snapshot(con, tmp_path)
    got = review.suggestions(claims, c, state)
    assert snapshot(con, tmp_path) == before, "review.suggestions changed the ledger"
    return got, state, c.flags


def lines_by_code(got):
    return [(s.code, s.lines) for s in got]


def test_source_missing_gives_the_expected_path(con, tmp_path, invoice_pdf):
    got, state, flags = flagged(con, tmp_path, fact(source_file="invoices/nope.pdf"))
    assert state == "needs" and [f.code for f in flags] == ["source_missing"]
    assert lines_by_code(got) == [("source_missing", ("The ledger expects the file at invoices/nope.pdf.",))]


def test_page_out_of_range_gives_the_page_count(con, tmp_path, invoice_pdf):
    got, state, flags = flagged(con, tmp_path, fact(page=9))
    assert state == "needs" and [f.code for f in flags] == ["page_out_of_range"]
    assert lines_by_code(got) == [("page_out_of_range", ("The file has 2 pages; this figure cites page 9.",))]


def test_quote_found_on_one_other_page_names_that_page_only(con, tmp_path, invoice_pdf):
    got, state, flags = flagged(con, tmp_path, fact(page=2))            # the quote is on page 1
    assert state == "needs" and [f.code for f in flags] == ["quote_not_found"]
    assert lines_by_code(got) == [("quote_not_found", (
        "The quote was found on page 1 of the same file. If that is the line, the page may need correcting to 1.",))]


def test_quote_found_on_several_pages_lists_them_and_picks_none(con, tmp_path):
    make_pdf(tmp_path / "several.pdf", [[QUOTE], [QUOTE], ["Laskun loppusumma 1 890,50 EUR"]])
    got, state, flags = flagged(con, tmp_path, fact(source_file="several.pdf", page=3))
    assert state == "needs" and [f.code for f in flags] == ["quote_not_found"]
    assert lines_by_code(got) == [("quote_not_found", (
        "The quote was found on pages 1, 2 of the same file; none of them is the cited page 3.",))]


def test_quote_found_nowhere_says_so(con, tmp_path, invoice_pdf):
    got, state, flags = flagged(con, tmp_path, fact(quote="Sähkön kulutus 99 999,00 kWh", value=99999.0))
    assert state == "needs" and [f.code for f in flags] == ["quote_not_found"]
    assert lines_by_code(got) == [("quote_not_found", (
        "The quote is not in the file's text. Compare it with the page shown in Step 2.",))]


def test_quote_ambiguous_gives_the_number_of_matching_lines(con, tmp_path):
    make_pdf(tmp_path / "twice.pdf", [[QUOTE, "Siirto", QUOTE]])
    got, state, flags = flagged(con, tmp_path, fact(source_file="twice.pdf", page=1))
    assert state == "needs" and [f.code for f in flags] == ["quote_ambiguous"]
    assert lines_by_code(got) == [("quote_ambiguous", (
        "The quote matches 2 lines on page 1. A longer quote that includes the line's label may match only one.",))]


def test_a_detail_in_an_unknown_format_gives_no_suggestion():
    odd = [Flag(code=code, detail="something the checks never write") for code in
           ("source_missing", "page_out_of_range", "quote_not_found", "quote_ambiguous")]
    good = Flag(code="page_out_of_range", detail="p.9 but site-a-2026-03.pdf has 2 pages")
    c = fact(page=9).model_copy(update={"flags": [*odd, good], "status": "open"})
    got = review.suggestions([c], c, "needs")                          # must not raise
    assert lines_by_code(got) == [("page_out_of_range", ("The file has 2 pages; this figure cites page 9.",))]
    blank = fact().model_copy(update={"flags": [Flag(code="quote_not_found", detail="")], "status": "open"})
    assert review.suggestions([blank], blank, "needs") == []


def test_detail_formats_the_suggestions_rely_on(con, tmp_path, invoice_pdf):
    """Pins the checks' wording: if checks.py changes a detail, the matching suggestion would silently disappear."""
    make_pdf(tmp_path / "several.pdf", [[QUOTE], [QUOTE], ["Laskun loppusumma 1 890,50 EUR"]])
    make_pdf(tmp_path / "twice.pdf", [[QUOTE, "Siirto", QUOTE]])
    cases = [                                       # (claim, flag code, the regex review.py reads it with)
        (fact(source_file="invoices/nope.pdf", period="2026-01"), "source_missing", review.SOURCE_MISSING_DETAIL),
        (fact(page=9, period="2026-02"), "page_out_of_range", review.PAGE_OUT_OF_RANGE_DETAIL),
        (fact(page=2, period="2026-04"), "quote_not_found", review.QUOTE_NOT_FOUND_DETAIL),
        (fact(source_file="several.pdf", page=3, period="2026-05"), "quote_not_found", review.QUOTE_NOT_FOUND_DETAIL),
        (fact(quote="Sähkön kulutus 99 999,00 kWh", value=99999.0, period="2026-06"), "quote_not_found",
         review.QUOTE_NOT_FOUND_DETAIL),
        (fact(source_file="twice.pdf", page=1, period="2026-07"), "quote_ambiguous", review.QUOTE_AMBIGUOUS_DETAIL),
    ]
    ledger.insert(con, [claim for claim, _, _ in cases])
    checks.run_checks(con, tmp_path)
    for claim, code, pattern in cases:
        detail = next(f.detail for f in ledger.get(con, claim.id).flags if f.code == code)
        assert pattern.match(detail), f"{code}: {detail!r} no longer matches {pattern.pattern!r}"


# --- value and unit not in the quote: the quote's own amount, beside the figure, without choosing -----------------

NOT_CHOOSING = ("correct", "is right", "should be", "wrong")


def assert_not_choosing(got):
    text = " ".join(line for s in got for line in s.lines).lower()
    assert not [w for w in NOT_CHOOSING if w in text], text


def test_value_not_in_quote_shows_the_quotes_number_and_the_figure_without_choosing(con, tmp_path, invoice_pdf):
    got, state, flags = flagged(con, tmp_path, fact(value=12354.67))      # the quote says 12 345,67 kWh
    assert state == "needs" and [f.code for f in flags] == ["value_not_in_quote"]
    assert lines_by_code(got) == [("value_not_in_quote", (
        "The last number with a unit in the quote is 12 345.67 kWh; the figure is 12 354.67 kWh.",))]
    assert_not_choosing(got)


def test_unit_not_in_quote_shows_the_quotes_unit(con, tmp_path, invoice_pdf):
    got, state, flags = flagged(con, tmp_path, fact(unit="MWh"))          # the quote says kWh
    assert state == "needs" and [f.code for f in flags] == ["unit_not_in_quote"]
    assert lines_by_code(got) == [("unit_not_in_quote", (
        "The last amount with a unit in the quote is 12 345.67 kWh; the figure's unit is MWh.",))]
    assert_not_choosing(got)


def test_no_number_in_the_quote_gives_no_suggestion(con, tmp_path):
    make_pdf(tmp_path / "nonum.pdf", [["Sähkön kulutus katso liite"]])
    got, state, flags = flagged(con, tmp_path, fact(source_file="nonum.pdf", quote="Sähkön kulutus katso liite",
                                                    value=100.0))
    assert state == "needs" and {"value_not_in_quote", "unit_not_in_quote"} <= {f.code for f in flags}
    assert not {"value_not_in_quote", "unit_not_in_quote"} & {s.code for s in got}


def test_manual_figures_get_no_value_or_unit_suggestion(con, tmp_path, invoice_pdf):
    manual = fact(value=12354.67).model_copy(update={"method": "manual"})   # a person's figure: the value check is skipped
    got, state, flags = flagged(con, tmp_path, manual)
    assert not {"value_not_in_quote", "unit_not_in_quote"} & {f.code for f in flags}
    claims = ledger.all_claims(con)
    c = next(x for x in claims if x.id == manual.id)
    assert got == [] and review.suggestions(claims, c, "needs") == []


def test_suggestions_are_empty_unless_the_state_is_needs(con, tmp_path, invoice_pdf):
    got, state, _ = flagged(con, tmp_path, fact(page=9))
    assert state == "needs" and got, "setup: a flagged figure that needs a decision has a suggestion"
    claims = ledger.all_claims(con)
    c = claims[0]
    for other in ("approved", "left_out", "checked"):
        assert review.suggestions(claims, c, other) == [], other

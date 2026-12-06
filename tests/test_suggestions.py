"""Suggestions (rule-based) for flagged figures: plain text built by code at render time from a claim's own fields.

A suggestion is never stored, exported or used to fill a form, and no model is called. Every ledger here lives in
tmp_path (the `con` fixture); data/ledger.sqlite is never opened.
"""
import hashlib
import inspect
import re
from datetime import datetime, timezone

import pytest

import checks
import export_json
import ledger
import review
from claims import Claim, Flag
from conftest import fact, make_pdf
from test_review import month_claims, setup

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


def flagged(con, tmp_path, claim, *others):
    """Load a claim (and any others it is checked against), run the real checks, and return (its suggestions, its
    state, its flags). The ledger is snapshotted around the call to review.suggestions and must be unchanged."""
    ledger.insert(con, [claim, *others])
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
           ("source_missing", "page_out_of_range", "quote_not_found", "quote_ambiguous",
            "unit_conflict", "value_conflict", "implausible_magnitude", "input_open", "month_unresolved")]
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
    mwh, kwh = unit_conflict_pair(tmp_path)
    low, high = value_conflict_pair(tmp_path)
    odd, months = year_with_one_mwh_month(tmp_path, site="Site Z", prefix="z")     # its own site: its own median
    cases += [(mwh, "unit_conflict", review.UNIT_CONFLICT_DETAIL), (kwh, "unit_conflict", review.UNIT_CONFLICT_DETAIL),
              (low, "value_conflict", review.VALUE_CONFLICT_DETAIL), (high, "value_conflict", review.VALUE_CONFLICT_DETAIL),
              (odd, "implausible_magnitude", review.IMPLAUSIBLE_MAGNITUDE_DETAIL)]
    waits = Claim.new(type="computed", method="computed", site="Site Q", period="2026", quantity="total_energy",
                      value=1.0, unit="MWh", inputs=[cases[0][0].id, cases[1][0].id])    # two open facts
    cases.append((waits, "input_open", review.INPUT_OPEN_DETAIL))
    ledger.insert(con, months)                                          # checked against, not pinned themselves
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


# --- the domain checks: two lines of one invoice that disagree, and a month far from the site's others ------------

def unit_conflict_pair(tmp_path, file="sep.pdf", period="2026-09", site="Site A"):
    """One invoice that gives the same figure in MWh on page 1 and in kWh on page 2."""
    make_pdf(tmp_path / file, [["Sähkön kulutus 43 325,32 MWh"], ["Kulutus jaksolla 43 325,32 kWh"]])
    return (fact(site=site, source_file=file, page=1, period=period, value=43325.32, unit="MWh",
                 quote="Sähkön kulutus 43 325,32 MWh"),
            fact(site=site, source_file=file, page=2, period=period, value=43325.32, unit="kWh",
                 quote="Kulutus jaksolla 43 325,32 kWh"))


def value_conflict_pair(tmp_path, file="two.pdf", period="2026-10"):
    """One invoice that gives two different values, in the same unit, on pages 1 and 2."""
    make_pdf(tmp_path / file, [["Sähkön kulutus 12 345,67 kWh"], ["Kulutus jaksolla 12 354,67 kWh"]])
    return (fact(source_file=file, page=1, period=period, value=12345.67, quote="Sähkön kulutus 12 345,67 kWh"),
            fact(source_file=file, page=2, period=period, value=12354.67, quote="Kulutus jaksolla 12 354,67 kWh"))


def year_with_one_mwh_month(tmp_path, site="Site A", prefix=""):
    """Eleven months of about 1 000 kWh and September printed as 1009,0 MWh: (the September fact, the other months)."""
    q = "Sähkön kulutus 1009,0 MWh"
    make_pdf(tmp_path / f"{prefix}09.pdf", [[q]])
    odd = fact(site=site, period="2025-09", value=1009.0, unit="MWh", source_file=f"{prefix}09.pdf", page=1, quote=q)
    return odd, month_claims(tmp_path, site=site, skip=(9,), name=prefix + "{m:02d}.pdf")


def test_unit_conflict_lists_both_lines_and_picks_neither(con, tmp_path):
    mwh, kwh = unit_conflict_pair(tmp_path)
    got, state, flags = flagged(con, tmp_path, mwh, kwh)
    assert state == "needs" and [f.code for f in flags] == ["unit_conflict"]
    assert lines_by_code(got) == [("unit_conflict", (
        "The invoice gives the same figure in different units: p.1: 43325.32 MWh; p.2: 43325.32 kWh. "
        "Compare those lines on the invoice.",))]
    assert_not_choosing(got)


def test_value_conflict_lists_both_values(con, tmp_path):
    a, b = value_conflict_pair(tmp_path)
    got, state, flags = flagged(con, tmp_path, a, b)
    assert state == "needs" and [f.code for f in flags] == ["value_conflict"]
    assert lines_by_code(got) == [("value_conflict", (
        "The invoice gives the same figure with different values: p.1: 12345.67 kWh; p.2: 12354.67 kWh. "
        "Compare those lines on the invoice.",))]
    assert_not_choosing(got)


def test_implausible_magnitude_gives_ratio_and_median(con, tmp_path):
    odd, months = year_with_one_mwh_month(tmp_path)
    got, state, flags = flagged(con, tmp_path, odd, *months)
    assert state == "needs" and [f.code for f in flags] == ["implausible_magnitude"]
    assert "; read as 1009.0 kWh it would fit" in flags[0].detail, "setup: the detail also has the other reading"
    assert lines_by_code(got) == [("implausible_magnitude", (
        "This figure is 1,002 times Site A's median month (1 006 kWh).",))]   # the "read as" part is in _problem
    assert_not_choosing(got)


def test_implausible_magnitude_far_below_the_median_gives_no_suggestion(con, tmp_path):
    """The check rounds the ratio to a whole number, so a month far below the median reads "0 times" in its detail.
    Repeating that would mislead, so there is no suggestion. The flag is real (made by the checks)."""
    q = "Sähkön kulutus 1,0 kWh"
    make_pdf(tmp_path / "05.pdf", [[q]])
    tiny = fact(period="2025-05", value=1.0, source_file="05.pdf", page=1, quote=q)
    got, state, flags = flagged(con, tmp_path, tiny, *month_claims(tmp_path, skip=(5,)))
    assert state == "needs" and [f.code for f in flags] == ["implausible_magnitude"]
    assert ", 0 times Site A's median month" in flags[0].detail, f"setup: {flags[0].detail!r}"
    assert "implausible_magnitude" not in [s.code for s in got]


def test_duplicate_estimated_and_input_missing_have_no_suggestion(con, tmp_path):
    """All three flags are real (made by the checks). The duplicate has no suggestion on purpose: any suggestion
    would favour one copy (the wording was made neutral on 6 Dec 2026)."""
    setup(con, tmp_path, dup=(3,))                                       # March in two files: duplicate_invoice
    q = "Sähkön kulutus (arvio) 1 234,00 kWh"
    make_pdf(tmp_path / "arvio.pdf", [[q]])
    estimate = fact(site="Site E", period="2025-05", value=1234.0, source_file="arvio.pdf", page=1, quote=q)
    ghost = Claim.new(type="computed", method="computed", site="Site G", period="2025", quantity="total_energy",
                      value=1.0, unit="MWh", inputs=["f:doesnotexist"])
    ledger.insert(con, [estimate, ghost])
    checks.run_checks(con, tmp_path)
    claims = ledger.all_claims(con)
    state = review.states(claims)
    before = snapshot(con, tmp_path)
    for code in ("duplicate_invoice", "estimated_reading", "input_missing"):
        with_flag = [c for c in claims if code in [f.code for f in c.flags]]
        assert with_flag, f"setup: no real {code} flag"
        for c in with_flag:
            assert state[c.id] == "needs", (code, state[c.id])
            assert code not in [s.code for s in review.suggestions(claims, c, "needs")], code
    assert snapshot(con, tmp_path) == before


# --- computed claims: what has to be decided first ----------------------------------------------------------------

def suggest_for(con, tmp_path, claims, c):
    """review.suggestions for c in its real state; the ledger must be unchanged around the call."""
    state = review.states(claims)[c.id]
    before = snapshot(con, tmp_path)
    got = review.suggestions(claims, c, state)
    assert snapshot(con, tmp_path) == before, "review.suggestions changed the ledger"
    return got, state


def test_input_open_names_the_open_inputs_in_plain_words(con, tmp_path, invoice_pdf):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    scope2 = next(c for c in claims if c.quantity == "scope2_location_based")
    assert [f.code for f in scope2.flags] == ["input_open"], "setup: Scope 2 waits for its total"
    got, state = suggest_for(con, tmp_path, claims, scope2)
    assert state == "needs"
    assert lines_by_code(got) == [("input_open", ("Decide these first: Total electricity · Site A · 2025.",))]
    assert_not_choosing(got)

    # A total whose own month figures are open: the yearly totals the code builds never count an open month, so this
    # total is hand-built (as in tests/test_checks.py); its input_open flag comes from the real checks.
    # Its own site, so these months are not judged against Site A's 2025 months (that would flag `ok` too).
    ok = fact(site="Site T", period="2026-03")
    bad = fact(site="Site T", value=1.0, period="2026-04")                   # value not in its quote, so open
    total = Claim.new(type="computed", method="computed", site="Site T", period="2026", quantity="total_energy",
                      value=12.34667, unit="MWh", inputs=[ok.id, bad.id])
    ledger.insert(con, [ok, bad, total])
    checks.run_checks(con, tmp_path)
    claims = ledger.all_claims(con)
    total = next(c for c in claims if c.id == total.id)
    assert total.flags[0].code == "input_open" and bad.id in total.flags[0].detail
    got, state = suggest_for(con, tmp_path, claims, total)
    assert state == "needs" and got[0] == review.Suggestion(
        code="input_open", lines=("Decide these first: Electricity used · Site T · April 2026.",))
    assert_not_choosing(got)


def test_month_unresolved_lists_each_waiting_month_with_its_reason(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3, 6))                # March and June are each in two files
    total = next(c for c in claims if c.quantity == "total_energy")
    assert "month_unresolved" in [f.code for f in total.flags]
    got, state = suggest_for(con, tmp_path, claims, total)
    assert state == "needs"
    assert [s for s in got if s.code == "month_unresolved"] == [review.Suggestion(code="month_unresolved", lines=(
        "These months are not counted until a person decides:",
        "March: 2 claims and none is person-approved",
        "June: 2 claims and none is person-approved"))]
    assert_not_choosing(got)


def test_month_unresolved_agrees_with_the_flag_detail(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3, 6))
    total = next(c for c in claims if c.quantity == "total_energy")
    detail = next(f.detail for f in total.flags if f.code == "month_unresolved")
    named = re.findall(r"(\d{4}-\d{2}) \(", detail)                     # "2025-03 (2 claims and ...)"
    got, _ = suggest_for(con, tmp_path, claims, total)
    lines = next(s.lines for s in got if s.code == "month_unresolved")
    assert named == ["2025-03", "2025-06"]
    assert [line.split(":")[0] for line in lines[1:]] == [review.month_name(p) for p in named]


def test_input_open_with_ids_not_in_claims_gives_no_suggestion():
    total = Claim.new(type="computed", method="computed", site="Site A", period="2025", quantity="total_energy",
                      value=1.0, unit="MWh", inputs=["f:doesnotexist"])
    total = total.model_copy(update={"status": "open", "flags": [
        Flag(code="input_open", detail="inputs still open: f:doesnotexist, f:alsonothere")]})
    assert review.suggestions([total], total, "needs") == []               # must not raise


# --- a missing month: a request to the supplier, from a fixed template --------------------------------------------

def request_text(site, when, to, sender="[your name]"):
    """The template, written out line by line here so the test does not share code with review.supplier_request."""
    return "\n".join([
        f"Subject: Missing electricity invoice: {site}, {when}",
        "",
        f"To: {to}",
        "",
        "Hello,",
        "",
        f"We cannot find the electricity invoice for {site} for {when}. Could you send us the missing invoice, "
        "or tell us if none was issued for that period?",
        "",
        f"Site: {site}",
        "Metering point ID: [add the metering point ID]",
        f"Period: {when}",
        "",
        "Thank you.",
        sender,
    ])


def test_supplier_request_is_the_fixed_template():
    assert review.supplier_request("Site B", "2025", ["2025-08"]) == request_text("Site B", "August 2025",
                                                                               "[supplier name]")
    assert review.supplier_request("Site B", "2025", ["2025-08"], "Example Energy Oy") == request_text(
        "Site B", "August 2025", "Example Energy Oy")
    assert not review.supplier_request("Site B", "2025", ["2025-08"]).endswith("\n")


def test_supplier_request_joins_several_months():
    text = review.supplier_request("Site B", "2025", ["2025-06", "2025-07", "2025-08"])
    assert text == request_text("Site B", "June, July and August 2025", "[supplier name]")
    assert text.splitlines()[0] == "Subject: Missing electricity invoice: Site B, June, July and August 2025"
    assert "Period: June, July and August 2025" in text.splitlines()


def test_supplier_name_is_collapsed_to_one_line():
    text = review.supplier_request("Site B", "2025", ["2025-08"], "  Example\n Energy    Oy \n")
    assert "To: Example Energy Oy" in text.splitlines()
    assert review.supplier_request("Site B", "2025", ["2025-08"], " \n\t ") == request_text(
        "Site B", "August 2025", "[supplier name]")                          # only whitespace: the placeholder


def test_supplier_request_uses_the_sender_name():
    assert review.supplier_request("Site B", "2025", ["2025-08"], "Example Energy Oy", "Shah Rahman") == request_text(
        "Site B", "August 2025", "Example Energy Oy", sender="Shah Rahman")
    for blank in ("", " \n\t "):                                           # no name typed: the placeholder stays
        assert review.supplier_request("Site B", "2025", ["2025-08"], "Example Energy Oy", blank) == request_text(
            "Site B", "August 2025", "Example Energy Oy")
    text = review.supplier_request("Site B", "2025", ["2025-08"], "", "  Shah\n   Rahman \n")
    assert text.splitlines()[-1] == "Shah Rahman" and text == request_text("Site B", "August 2025", "[supplier name]",
                                                                            sender="Shah Rahman")


def test_month_missing_suggestion_lists_the_missing_periods(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,))                              # Site A has no August invoice
    total = next(c for c in claims if c.quantity == "total_energy")
    assert "month_missing" in [f.code for f in total.flags]
    got, state = suggest_for(con, tmp_path, claims, total)
    assert state == "needs"
    assert [s for s in got if s.code == "month_missing"] == [review.Suggestion(
        code="month_missing", lines=("Ask the supplier for the missing invoice for August.",), missing=("2025-08",))]
    assert_not_choosing(got)
    others = [c for c in claims if c.id != total.id]                       # month figures, Scope 2, the factor
    assert not any(s.code == "month_missing" for c in others for s in review.suggestions(claims, c, "needs"))
    assert review.suggestions(claims, total, "approved") == []


def test_supplier_request_is_pure(con, tmp_path):
    assert not {"con", "path", "base"} & set(inspect.signature(review.supplier_request).parameters)
    setup(con, tmp_path, skip=(8,))
    before = snapshot(con, tmp_path)
    review.supplier_request("Site A", "2025", ["2025-08"], "Example Energy Oy")
    assert snapshot(con, tmp_path) == before


# --- nothing a suggestion says reaches an export ----------------------------------------------------------------------

EXPORT_NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)      # as in tests/test_export_json.py
TEMPLATE_SENTENCES = ("We cannot find the electricity invoice", "Metering point ID: [add the metering point ID]")


def exports(con, year="2025"):
    """The three downloads, built as the app builds them: the JSON export, the figures CSV and the audit CSV."""
    claims, edits = ledger.all_claims(con), ledger.edit_log(con)
    return {"json": export_json.to_bytes(export_json.figures_json(claims, edits, year, now=EXPORT_NOW)),
            "figures csv": review.figures_csv(review.in_year(claims, year)),
            "audit csv": review.audit_csv(review.audit_rows(edits, claims))}


def found_in(downloads, texts):
    """(download, text) for every whole text that appears in a download."""
    return sorted({(name, t) for name, data in downloads.items() for t in texts if t in data.decode("utf-8-sig")})


def every_suggestion_line(claims):
    return {line for c in claims for state in STATES for s in review.suggestions(claims, c, state) for line in s.lines}


def test_no_suggestion_text_reaches_any_export(con, tmp_path):
    setup(con, tmp_path, skip=(8,), dup=(3,))                            # Site A: March twice, no August
    make_pdf(tmp_path / "q.pdf", [[QUOTE], ["Siirto"]])
    not_there = fact(site="Site Q", period="2025-02", source_file="q.pdf", page=2)     # quote is on page 1
    ledger.insert(con, [not_there, *unit_conflict_pair(tmp_path, file="u.pdf", period="2025-09", site="Site U")])
    review.refresh(con, tmp_path)
    original = next(c for c in ledger.all_claims(con) if c.source_file == "03.pdf")
    review.approve(con, tmp_path, original.id, "Reviewer R", "Checked the figure against the invoice page.")
    claims = ledger.all_claims(con)
    codes = {s.code for c in claims for s in review.suggestions(claims, c, "needs")}
    assert {"quote_not_found", "unit_conflict", "month_missing", "input_open"} <= codes, f"setup: {codes}"

    first = exports(con)
    assert b"Reviewer R" in first["audit csv"], "setup: the audit CSV has a decision"
    lines = every_suggestion_line(claims)
    request = review.supplier_request("Site B", "2025", ["2025-08"], "Example Energy Oy", "Sender Nobody")
    assert lines and request
    assert exports(con) == first                                            # byte-identical after all those calls
    assert found_in(first, [*lines, request, *TEMPLATE_SENTENCES, "Example Energy Oy", "Sender Nobody"]) == []


def test_the_export_leak_check_can_fail(con, tmp_path):
    """Control: put one real suggestion line into a claim's notes (as a leak would) and the check finds it."""
    claims = setup(con, tmp_path, skip=(8,))
    line = next(iter(every_suggestion_line(claims)))
    january = next(c for c in claims if c.source_file == "01.pdf")
    ledger.edit(con, january.id, {"notes": line}, who="Reviewer R", reason="control: a leaked suggestion")
    # Found in the JSON (the claim's notes) and in the audit CSV (the edit's Detail column records the new notes).
    assert found_in(exports(con), [line]) == [("audit csv", line), ("json", line)]


def test_suggestions_are_empty_unless_the_state_is_needs(con, tmp_path, invoice_pdf):
    got, state, _ = flagged(con, tmp_path, fact(page=9))
    assert state == "needs" and got, "setup: a flagged figure that needs a decision has a suggestion"
    claims = ledger.all_claims(con)
    c = claims[0]
    for other in ("approved", "left_out", "checked"):
        assert review.suggestions(claims, c, other) == [], other

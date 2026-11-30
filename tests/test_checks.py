import ledger
import checks
from claims import Claim
from conftest import fact


def codes(con, claim_id):
    return [f.code for f in ledger.get(con, claim_id).flags]


def setup(con, tmp_path, invoice_pdf, *claims):
    ledger.insert(con, list(claims))
    checks.run_checks(con, tmp_path)


def test_good_fact_becomes_code_checked(con, tmp_path, invoice_pdf):
    c = fact()
    setup(con, tmp_path, invoice_pdf, c)
    got = ledger.get(con, c.id)
    assert got.status == "code-checked" and got.flags == []


def test_wrong_value_unit_and_quote_are_flagged(con, tmp_path, invoice_pdf):
    bad_value = fact(value=12354.67)
    bad_unit = fact(quantity="electricity_consumed", unit="MWh", page=1, period="2026-04")
    bad_quote = fact(quote="Sähkön kulutus 99 999,00 kWh", value=99999.0, period="2026-05")
    wrong_page = fact(page=2, period="2026-06")
    setup(con, tmp_path, invoice_pdf, bad_value, bad_unit, bad_quote, wrong_page)
    assert codes(con, bad_value.id) == ["value_not_in_quote"]
    assert "unit_not_in_quote" in codes(con, bad_unit.id)   # also implausible: 12 345 MWh among 12 345 kWh months
    assert codes(con, bad_quote.id) == ["quote_not_found"]
    assert codes(con, wrong_page.id)[0] == "quote_not_found"
    assert "found on p.1" in ledger.get(con, wrong_page.id).flags[0].detail
    assert all(ledger.get(con, c.id).status == "open" for c in (bad_value, bad_unit, bad_quote, wrong_page))


def test_credit_note_is_not_mistaken_for_consumption(con, tmp_path, invoice_pdf):
    # The extractor drops the minus sign of "Hyvitys -120 kWh" on page 2.
    c = fact(value=120.0, page=2, quote="Hyvitys -120 kWh")
    setup(con, tmp_path, invoice_pdf, c)
    assert codes(con, c.id) == ["value_not_in_quote"]


def test_missing_file_and_page_out_of_range(con, tmp_path, invoice_pdf):
    gone = fact(source_file="nope.pdf")
    far = fact(page=9, period="2026-04")
    setup(con, tmp_path, invoice_pdf, gone, far)
    assert codes(con, gone.id) == ["source_missing"]
    assert codes(con, far.id) == ["page_out_of_range"]


def test_person_approval_overrides_flags_but_flags_stay_visible(con, tmp_path, invoice_pdf):
    c = fact(value=12354.67)
    setup(con, tmp_path, invoice_pdf, c)
    ledger.approve(con, c.id, who="shah")
    checks.run_checks(con, tmp_path)
    got = ledger.get(con, c.id)
    assert got.status == "person-approved" and [f.code for f in got.flags] == ["value_not_in_quote"]


def test_edited_claim_skips_value_check_but_quote_must_still_exist(con, tmp_path, invoice_pdf):
    c = fact(value=12354.67)
    setup(con, tmp_path, invoice_pdf, c)
    ledger.edit(con, c.id, {"value": 12345.67}, who="shah", reason="typo in extraction")
    checks.run_checks(con, tmp_path)
    got = ledger.get(con, c.id)
    assert got.method == "manual" and got.flags == [] and got.status == "person-approved"
    ledger.edit(con, c.id, {"quote": "Sähkön kulutus 1 kWh"}, who="shah", reason="x")
    checks.run_checks(con, tmp_path)
    assert codes(con, c.id) == ["quote_not_found"]


def test_computed_follows_its_inputs(con, tmp_path, invoice_pdf):
    ok, bad = fact(), fact(value=1.0, period="2026-04")
    total_ok = Claim.new(type="computed", method="computed", site="Site A", period="2026",
                         quantity="total_energy", value=12.34567, unit="MWh", inputs=[ok.id])
    total_bad = Claim.new(type="computed", method="computed", site="Site A", period="2026",
                          quantity="total_energy", value=12.34567, unit="MWh", inputs=[ok.id, bad.id])
    ghost = Claim.new(type="computed", method="computed", site="Site B", period="2026",
                      quantity="total_energy", value=1.0, unit="MWh", inputs=["f:doesnotexist"])
    scope2 = Claim.new(type="computed", method="computed", site="Site A", period="2026",
                       quantity="scope2_location_based", value=0.3, unit="tCO2e", inputs=[total_bad.id])
    setup(con, tmp_path, invoice_pdf, ok, bad, total_ok, total_bad, ghost, scope2)
    # a "yearly" total built from one month is also flagged month_missing (see totals.total_flags); `bad` is flagged,
    # so Site A's April is unresolved (not counted until a person approves it) and both Site A totals say so
    assert codes(con, total_ok.id) == ["month_missing", "month_unresolved"]
    assert codes(con, total_bad.id) == ["input_open", "month_missing", "month_unresolved"]
    assert codes(con, ghost.id) == ["input_missing"]
    assert codes(con, scope2.id) == ["input_open"]  # open propagates through a chain of computed claims


def test_assumption_is_code_checked(con, tmp_path, invoice_pdf):
    a = Claim.new(type="assumption", method="reference", period="2025", quantity="grid_emission_factor",
                  value=26.0, unit="gCO2/kWh", source_file="https://www.fingrid.fi/", notes="Fingrid 2025 average")
    setup(con, tmp_path, invoice_pdf, a)
    assert ledger.get(con, a.id).status == "code-checked"


def test_rerun_after_fix_clears_flags_and_log_records_both(con, tmp_path, invoice_pdf):
    c = fact()
    ledger.insert(con, [c])
    (tmp_path / "site-a-2026-03.pdf").rename(tmp_path / "moved.pdf")
    checks.run_checks(con, tmp_path)
    assert codes(con, c.id) == ["source_missing"]
    (tmp_path / "moved.pdf").rename(tmp_path / "site-a-2026-03.pdf")
    checks.run_checks(con, tmp_path)
    assert ledger.get(con, c.id).flags == [] and ledger.get(con, c.id).status == "code-checked"
    assert [r["field"] for r in ledger.edit_log(con, c.id)] == ["flags", "status", "flags"]  # starts open: only flags change first

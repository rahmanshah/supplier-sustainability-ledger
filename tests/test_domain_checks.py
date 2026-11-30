import json
from pathlib import Path

import pytest

import checks
import domain_checks
import ledger
import sources
from conftest import fact, make_pdf
from domain_checks import claim_flags, findings, to_kwh


def codes(flags, c):
    return [f.code for f in flags.get(c.id, [])]


def months(site="Site A", unit="kWh", value=45000.0, n=6, file="inv-{m}.pdf"):
    """n ordinary months of consumption for one site."""
    return [fact(site=site, period=f"2025-{m:02d}", value=value + m * 100, unit=unit, source_file=file.format(m=m),
                 quote=f"Sähkön kulutus {value + m * 100:,.2f} {unit}".replace(",", " ").replace(".", ","))
            for m in range(1, n + 1)]


def test_units_are_normalised_to_kwh():
    assert to_kwh(10.772, "MWh") == pytest.approx(10772.0)
    assert to_kwh(5, "kWh") == 5


def test_ordinary_months_have_no_flags():
    assert claim_flags(months()) == {}


def test_a_legitimate_invoice_printed_in_mwh_is_not_flagged():
    cs = months() + [fact(period="2025-07", value=45.8, unit="MWh", source_file="inv-07.pdf",
                          quote="Sähköenergia 45,800 MWh")]
    assert claim_flags(cs) == {}


def test_a_mislabelled_unit_is_flagged_on_both_lines_and_on_magnitude():
    mwh = fact(period="2025-07", value=43325.32, unit="MWh", source_file="inv-07.pdf", page=1,
               quote="Sähkön kulutus 43 325,32 MWh")
    kwh = fact(period="2025-07", value=43325.32, unit="kWh", source_file="inv-07.pdf", page=2,
               quote="Kulutus jaksolla 43 325,32 kWh")
    flags = claim_flags(months() + [mwh, kwh])
    assert codes(flags, mwh) == ["unit_conflict", "implausible_magnitude"]
    assert codes(flags, kwh) == ["unit_conflict"]
    assert "read as 43325.32 kWh it would fit" in flags[mwh.id][1].detail      # full digits, not 43325.3
    assert "p.1: 43325.32 MWh" in flags[mwh.id][0].detail and "p.2: 43325.32 kWh" in flags[mwh.id][0].detail


def test_two_values_in_one_invoice_are_a_value_conflict():
    a = fact(period="2025-07", value=44000.0, source_file="inv-07.pdf", page=1, quote="Sähkön kulutus 44 000,00 kWh")
    b = fact(period="2025-07", value=45000.0, source_file="inv-07.pdf", page=2, quote="Kulutus jaksolla 45 000,00 kWh")
    flags = claim_flags([a, b])
    assert codes(flags, a) == codes(flags, b) == ["value_conflict"]


def test_the_same_figure_in_two_files_is_a_duplicate_and_names_the_other_file():
    a = fact(period="2025-03", source_file="inv-03.pdf")
    b = fact(period="2025-03", source_file="inv-03 (1).pdf")
    other = fact(period="2025-04", value=111.0, source_file="inv-04.pdf", quote="Sähkön kulutus 111,00 kWh")
    flags = claim_flags([a, b, other])
    assert codes(flags, a) == codes(flags, b) == ["duplicate_invoice"]
    assert "inv-03 (1).pdf" in flags[a.id][0].detail and "inv-03.pdf" in flags[b.id][0].detail
    assert other.id not in flags


def test_same_value_for_two_different_sites_is_not_a_duplicate():
    a = fact(site="Site A", period="2025-03", source_file="a.pdf")
    b = fact(site="Site B", period="2025-03", source_file="b.pdf")
    assert claim_flags([a, b]) == {}


@pytest.mark.parametrize("quote", ["Sähkön kulutus (arvio) 46 887,93 kWh", "Sähkön kulutus (arvioitu) 46 887,93 kWh",
                                   "Consumption (estimated) 46 887,93 kWh"])
def test_estimate_markers_are_flagged(quote):
    c = fact(period="2025-11", value=46887.93, quote=quote, source_file="inv-11.pdf")
    assert codes(claim_flags([c]), c) == ["estimated_reading"]


def test_the_word_arviointi_in_another_context_is_still_only_a_flag_a_person_can_clear():
    # \barvio\w* also matches "arviointi"; that is acceptable: a flag asks a person to look, it never blocks.
    c = fact(period="2025-11", quote="Arviointi 46 887,93 kWh", value=46887.93)
    assert codes(claim_flags([c]), c) == ["estimated_reading"]


def test_too_few_months_means_no_magnitude_judgement():
    odd = fact(period="2025-03", value=99999999.0, unit="MWh", quote="Sähkön kulutus 99 999 999,00 MWh")
    assert claim_flags(months(n=2) + [odd]) == {}


def test_a_missing_month_is_a_finding_per_site_and_year():
    a = months(site="Site A", n=12)
    b = [c for c in months(site="Site B", n=12) if c.period != "2025-08"]
    [f] = findings(a + b)
    assert (f.code, f.site, f.period) == ("month_missing", "Site B", "2025-08")
    assert "11 of 12" in f.detail


def test_a_duplicate_does_not_hide_a_missing_month_or_fake_a_present_one():
    cs = [c for c in months(n=12) if c.period != "2025-05"] + [fact(period="2025-04", source_file="inv-04 (1).pdf")]
    assert [f.period for f in findings(cs)] == ["2025-05"]


# --- the checks that need the PDF ----------------------------------------------------------------------

def test_a_bare_quote_that_appears_several_times_on_its_page_is_ambiguous(con, tmp_path):
    make_pdf(tmp_path / "a.pdf", [["Sähköenergia 43 325,32 kWh", "Sähkönsiirto 43 325,32 kWh", "Sähkövero 43 325,32 kWh",
                                   "Sähkön kulutus 43 325,32 kWh"]])
    bare = fact(period="2025-07", value=43325.32, source_file="a.pdf", quote="43 325,32 kWh")
    labelled = fact(period="2025-08", value=43325.32, source_file="a.pdf", quote="Sähkön kulutus 43 325,32 kWh")
    ledger.insert(con, [bare, labelled])
    checks.run_checks(con, tmp_path)
    assert [f.code for f in ledger.get(con, bare.id).flags] == ["quote_ambiguous"]
    assert "4 times" in ledger.get(con, bare.id).flags[0].detail   # energy, transfer, tax and the labelled line
    assert ledger.get(con, labelled.id).flags == []


def test_count_bounded_ignores_matches_inside_longer_numbers():
    page = sources.normalise("Summa 143 325,32 kWh ja 43 325,32 kWh")
    assert sources.count_bounded(page, "43 325,32 kWh") == 1


def test_run_checks_adds_the_domain_flags_and_a_person_approval_still_overrides_them(con, tmp_path):
    make_pdf(tmp_path / "a.pdf", [["Sähkön kulutus (arvio) 12 345,67 kWh"]])
    c = fact(period="2025-11", value=12345.67, source_file="a.pdf", quote="Sähkön kulutus (arvio) 12 345,67 kWh")
    ledger.insert(con, [c])
    checks.run_checks(con, tmp_path)
    got = ledger.get(con, c.id)
    assert got.status == "open" and [f.code for f in got.flags] == ["estimated_reading"]
    ledger.approve(con, c.id, who="shah", reason="supplier confirmed the estimate")
    checks.run_checks(con, tmp_path)
    got = ledger.get(con, c.id)
    assert got.status == "person-approved" and [f.code for f in got.flags] == ["estimated_reading"]


# --- the real Curator files, against what was planted -------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
REAL = [(ROOT / "data/gaik_curator/site_a.json", "Site A"), (ROOT / "data/gaik_curator/site_b.json", "Site B")]


@pytest.mark.skipif(not (all(p.exists() for p, _ in REAL) and any((ROOT / "data/invoices").rglob("*.pdf"))),
                    reason="needs data/gaik_curator/*.json and the generated invoices (make_invoices.py)")
def test_every_planted_problem_is_flagged_and_nothing_else_is(con):
    from load_curator import _resolver, curator_claims
    resolve = _resolver(ROOT / "data/invoices", ROOT)
    for path, site in REAL:
        ledger.insert(con, curator_claims(json.loads(path.read_text(encoding="utf-8")), site, resolve).claims)
    checks.run_checks(con, ROOT)
    got: dict[str, set[str]] = {}
    for c in ledger.all_claims(con):
        for f in c.flags:
            got.setdefault(Path(c.source_file).name, set()).add(f.code)
    assert got == {
        "A_Sahkolasku_2025-03.pdf": {"duplicate_invoice"},
        "A_Sahkolasku_2025-03 (1).pdf": {"duplicate_invoice"},
        # the mislabelled unit: both lines conflict, the MWh one is 1000 times too big, and the bare kWh quote
        # ("43 325,32 kWh", no label) appears three times on its page
        "A_Sahkolasku_2025-09.pdf": {"unit_conflict", "implausible_magnitude", "quote_ambiguous"},
        "A_Sahkolasku_2025-11.pdf": {"estimated_reading"},
    }, got
    assert [(f.site, f.period) for f in findings(ledger.all_claims(con))] == [("Site B", "2025-08")]

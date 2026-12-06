import json
from pathlib import Path

import pytest

import checks
import compare_to_key
import ledger
from conftest import make_pdf
from load_curator import curator_claims, parse_amount, parse_period


def unit(i, topic, quote, period="01.03.2026 - 31.03.2026", file="a.pdf", locator="page 1"):
    return {"id": f"t-{i:02d}", "topic": topic, "time_qualifier": period, "summary": "x", "quote": quote,
            "source": {"file": file, "locator": locator}, "source_class": "primary", "confidence": "high"}


# --- parsing -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("01.01.2025 - 31.01.2025", "2025-01"),
    ("1.2.2025 - 28.2.2025", "2025-02"),
    ("1.2.2024 - 29.2.2024", "2024-02"),     # leap year
    ("1.10.2025 - 31.10.2025", "2025-10"),
    ("01.01.2025 - 15.01.2025", None),        # not a whole month
    ("2.1.2025 - 31.1.2025", None),
    ("1.1.2025 - 28.2.2025", None),           # spans two months
    ("1.2.2025 - 31.2.2025", None),           # not a real end of February
    ("", None), ("January", None),
])
def test_parse_period(text, expected):
    assert parse_period(text) == expected


@pytest.mark.parametrize("quote,expected", [
    ("Sähkön kulutus\n49 370,08 kWh", (49370.08, "kWh")),
    ("Sähköenergia 10,772 MWh", (10.772, "MWh")),
    ("10,772 MWh", (10.772, "MWh")),
    ("Laskun loppusumma 6 738,18 EUR", (6738.18, "EUR")),
    ("Maksettava yhteensä 1 977,73 EUR", (1977.73, "EUR")),
    ("Sähkön kulutus 49 370,08 kWh", (49370.08, "kWh")),   # non-breaking space
    ("Lukema alku 410 873,63 kWh", (410873.63, "kWh")),
    ("Sähkön kulutus 3 123,50 kwh", (3123.50, "kWh")),         # unit case is normalised
    ("Sähkön kulutus 49 370,08 kWh 8,04 snt/kWh", (49370.08, "kWh")),
])
def test_parse_amount(quote, expected):
    assert parse_amount(quote) == expected


@pytest.mark.parametrize("quote", ["Laskutuskausi 1.1.2025", "Sähkön kulutus", "kWh 123", "49 370,08 kWhx", ""])
def test_parse_amount_none_when_there_is_no_number_with_unit(quote):
    assert parse_amount(quote) is None


def test_a_number_inside_a_longer_one_is_not_taken():
    # "3 123,50" must be read as 3123.50, never as 123,50
    assert parse_amount("Summa 3 123,50 EUR") == (3123.50, "EUR")


# --- loading -----------------------------------------------------------------------------------------

def test_consumption_and_total_become_facts_and_the_period_unit_does_not():
    data = {"units": [
        unit(1, "laskutuskausi", "Laskutuskausi\n01.03.2026 - 31.03.2026"),
        unit(2, "sähkönkulutus", "Sähkön kulutus\n12 345,67 kWh"),
        unit(3, "laskun loppusumma", "Laskun loppusumma\n1 890,50 EUR"),
    ]}
    r = curator_claims(data, "Site A", lambda n: f"invoices/{n}")
    assert [(c.quantity, c.value, c.unit, c.period, c.page, c.source_file) for c in r.claims] == [
        ("electricity_consumed", 12345.67, "kWh", "2026-03", 1, "invoices/a.pdf"),
        ("invoice_total_eur", 1890.50, "EUR", "2026-03", 1, "invoices/a.pdf")]
    assert r.skipped == []
    c = r.claims[0]
    assert c.type == "fact" and c.method == "extracted" and c.status == "open" and c.site == "Site A"
    assert c.quote == "Sähkön kulutus 12 345,67 kWh"      # line breaks collapsed
    assert "GAIK Knowledge Curator" in c.method_detail


def test_english_topic_names_are_accepted():
    data = {"units": [unit(1, "electricity consumption", "Sähköenergia 14 317,75 kWh", locator="page 2"),
                      unit(2, "invoice total", "Maksettava yhteensä 1 977,73 EUR")]}
    r = curator_claims(data, "Site B")
    assert [c.quantity for c in r.claims] == ["electricity_consumed", "invoice_total_eur"]
    assert r.claims[0].page == 2


def test_other_topics_and_unusable_units_are_skipped_with_a_reason():
    data = {"units": [
        unit(1, "meter-reading unit on electricity invoice", "Lukema alku 410 873,63 kWh"),
        unit(2, "sähkönkulutus", "Sähkön kulutus 100,00 kWh", period="01.03.2026 - 15.03.2026"),
        unit(3, "sähkönkulutus", "Sähkön kulutus (arvio)"),
        unit(4, "sähkönkulutus", "Sähkön kulutus 100,00 kWh", file=""),
        unit(5, "laskun loppusumma", "Laskun loppusumma 100,00 kWh"),   # unit not allowed for a total
    ]}
    r = curator_claims(data, "Site A")
    assert r.claims == []
    assert [s.reason for s in r.skipped] == ["topic_not_loaded", "period_not_one_month",
                                             "no_number_with_unit_in_quote", "no_file_or_page", "claim_rejected"]


def test_unit_mislabel_keeps_both_lines_as_separate_claims():
    data = {"units": [
        unit(1, "sähkönkulutus", "Sähkön kulutus\n43 325,32 MWh", period="01.09.2025 - 30.09.2025"),
        unit(2, "sähkönkulutus", "Kulutus jaksolla\n43 325,32 kWh", period="01.09.2025 - 30.09.2025", locator="page 2"),
    ]}
    r = curator_claims(data, "Site A")
    assert [(c.unit, c.page) for c in r.claims] == [("MWh", 1), ("kWh", 2)]
    assert r.claims[0].id != r.claims[1].id


def test_estimate_marker_stays_in_the_quote():
    data = {"units": [unit(1, "sähkönkulutus", "Sähkön kulutus (arvio)\n46 887,93 kWh")]}
    assert "(arvio)" in curator_claims(data, "Site A").claims[0].quote


def test_curator_conflict_becomes_a_note_not_a_flag():
    data = {"units": [
        unit(1, "laskutuskausi", "Laskutuskausi 01.03.2026 - 31.03.2026"),
        unit(2, "sähkönkulutus", "Sähkön kulutus 43 325,32 MWh"),
        unit(3, "sähkönkulutus", "Kulutus jaksolla 43 325,32 kWh", locator="page 2"),
    ], "conflicts": [{"topic": "sähkönkulutus", "description": "MWh on page 1, kWh on page 2",
                      "status": "unresolved", "unit_ids": ["t-01", "t-02"]}]}   # t-01 is the period, not a claim
    r = curator_claims(data, "Site A")
    assert [bool(c.notes) for c in r.claims] == [True, False]
    assert "hint only" in r.claims[0].notes and "MWh on page 1" in r.claims[0].notes
    assert all(c.flags == [] for c in r.claims)


def test_same_unit_twice_in_the_input_is_loaded_once():
    u = unit(1, "sähkönkulutus", "Sähkön kulutus 100,00 kWh")
    r = curator_claims({"units": [u, {**u, "id": "t-02"}]}, "Site A")
    assert len(r.claims) == 1 and r.skipped[0].reason == "duplicate_in_input"


# --- through the ledger and the code checks ---------------------------------------------------------

def test_loaded_claims_pass_the_code_checks_against_the_real_pdf(con, tmp_path):
    make_pdf(tmp_path / "a.pdf", [
        ["Laskutuskausi 01.03.2026 - 31.03.2026", "Sähkön kulutus 12 345,67 kWh", "Laskun loppusumma 1 890,50 EUR"],
        ["Hyvitys -120 kWh"]])
    data = {"units": [
        unit(1, "sähkönkulutus", "Sähkön kulutus\n12 345,67 kWh"),
        unit(2, "laskun loppusumma", "Laskun loppusumma\n1 890,50 EUR"),
        unit(3, "sähkönkulutus", "Sähkön kulutus\n99 999,00 kWh", period="01.04.2026 - 30.04.2026"),   # not in the PDF
    ]}
    ledger.insert(con, curator_claims(data, "Site A").claims)
    checks.run_checks(con, tmp_path)
    claims = {c.value: c for c in ledger.all_claims(con)}
    assert claims[12345.67].status == "code-checked" and claims[1890.50].status == "code-checked"
    assert [f.code for f in claims[99999.0].flags] == ["quote_not_found"]


# --- comparison with the answer key ------------------------------------------------------------------

def key_for(*invoices):
    return {"invoices": list(invoices)}


def inv(file="a.pdf", value=100.0, unit="kWh", total=50.0, planted=None):
    return {"file": f"x/{file}", "site": "Site A", "period": "2026-03", "planted": planted,
            "consumption": {"page": 1, "printed_value": value, "printed_unit": unit},
            "invoice_total": {"page": 1, "value": total, "unit": "EUR"}}


def test_comparison_reports_ok_wrong_and_missing():
    data = {"units": [unit(1, "sähkönkulutus", "Sähkön kulutus 100,00 kWh"),
                      unit(2, "laskun loppusumma", "Laskun loppusumma 51,00 EUR"),
                      unit(3, "sähkönkulutus", "Sähkön kulutus 7,00 kWh", file="c.pdf", locator="page 2")]}
    rows = compare_to_key.compare(curator_claims(data, "Site A").claims,
                                  key_for(inv("a.pdf"), inv("b.pdf"), inv("c.pdf", value=7.0)))
    assert [(r.file, r.consumption, r.total) for r in rows] == [
        ("a.pdf", "ok", "wrong_value"), ("b.pdf", "missing", "missing"), ("c.pdf", "wrong_page", "missing")]


def test_comparison_counts_the_extra_consumption_claim_of_a_mislabelled_invoice():
    data = {"units": [unit(1, "sähkönkulutus", "Sähkön kulutus 100,00 MWh"),
                      unit(2, "sähkönkulutus", "Kulutus jaksolla 100,00 kWh", locator="page 2")]}
    [row] = compare_to_key.compare(curator_claims(data, "Site A").claims,
                                   key_for(inv(value=100.0, unit="MWh", planted="unit_mislabelled")))
    assert row.consumption == "ok" and row.extra_consumption_claims == 1


# --- the real Curator files, when they and the synthetic invoices are in the repo -----------------------

ROOT = Path(__file__).resolve().parent.parent
REAL = [(ROOT / "data/gaik_curator/site_a.json", "Site A"), (ROOT / "data/gaik_curator/site_b.json", "Site B")]
KEY = ROOT / "data/invoices/answer_key.json"


@pytest.mark.skipif(not (all(p.exists() for p, _ in REAL) and KEY.exists()
                         and any((ROOT / "data/invoices").rglob("*.pdf"))),
                    reason="needs data/gaik_curator/*.json and the generated invoices (make_invoices.py)")
def test_real_curator_output_matches_the_answer_key_and_every_quote_checks_out(con):
    from load_curator import _resolver
    resolve = _resolver(ROOT / "data/invoices", ROOT)
    claims = []
    for path, site in REAL:
        claims += curator_claims(json.loads(path.read_text(encoding="utf-8")), site, resolve).claims
    ledger.insert(con, claims)
    checks.run_checks(con, ROOT)
    loaded = ledger.all_claims(con)
    # every quote is found with its value and unit; the planted problems are flagged by domain_checks
    basic = {"source_missing", "page_out_of_range", "quote_not_found", "value_not_in_quote", "unit_not_in_quote"}
    assert [c.source_file for c in loaded if basic & {f.code for f in c.flags}] == []
    rows = compare_to_key.compare(loaded, json.loads(KEY.read_text(encoding="utf-8")))
    assert [r for r in rows if r.consumption != "ok" or r.total != "ok"] == []


# --- the command: which ledger file it opens, creates or leaves alone ---------------------------------------

def run_load(monkeypatch, tmp_path, path, *extra):
    data = {"units": [unit(1, "laskutuskausi", "Laskutuskausi 01.03.2026 - 31.03.2026"),
                      unit(2, "sähkönkulutus", "Sähkön kulutus 12 345,67 kWh"),
                      unit(3, "laskun loppusumma", "Laskun loppusumma 1 890,50 EUR")]}
    src = tmp_path / "curator.json"
    src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    import sys
    import load_curator
    monkeypatch.setattr(sys, "argv", ["load_curator.py", str(src), "--site", "Site A", "--invoices", str(tmp_path),
                                      "--base", str(tmp_path), "--ledger", str(path), *extra])
    return load_curator.main()


def test_load_curator_creates_the_schema_in_an_existing_empty_file_and_loads(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "ledger.sqlite"
    sqlite3.connect(path).close()                  # what a bare sqlite3.connect (e.g. an old compare_to_key) leaves
    assert path.exists() and path.stat().st_size == 0
    assert run_load(monkeypatch, tmp_path, path) == 0
    con = ledger.connect(path)
    assert sorted(c.quantity for c in ledger.all_claims(con)) == ["electricity_consumed", "invoice_total_eur"]
    con.close()


def test_load_curator_appends_to_a_ledger_with_claims_and_keeps_its_claims_and_log(tmp_path, monkeypatch):
    from conftest import fact
    path = tmp_path / "ledger.sqlite"
    con = ledger.create(path)
    earlier = fact(source_file="earlier.pdf")
    ledger.insert(con, [earlier])
    ledger.approve(con, earlier.id, who="shah", reason="kept")
    log_before = ledger.edit_log(con)
    con.close()
    assert run_load(monkeypatch, tmp_path, path) == 0
    con = ledger.connect(path)
    claims = {c.id: c for c in ledger.all_claims(con)}
    assert len(claims) == 3 and claims[earlier.id].status == "person-approved"
    assert ledger.edit_log(con) == log_before
    assert run_load(monkeypatch, tmp_path, path) == 0          # again: nothing new is added, nothing is lost
    assert len(ledger.all_claims(con)) == 3 and ledger.edit_log(con) == log_before
    con.close()


def test_load_curator_dry_run_creates_no_file(tmp_path, monkeypatch):
    path = tmp_path / "ledger.sqlite"
    assert run_load(monkeypatch, tmp_path, path, "--dry-run") == 0
    assert not path.exists()


def test_load_curator_still_refuses_a_ledger_with_the_old_schema(tmp_path, monkeypatch):
    from test_ledger import old_schema_file
    path = old_schema_file(tmp_path / "ledger.sqlite")
    before = path.read_bytes()
    with pytest.raises(ledger.OldSchemaError):
        run_load(monkeypatch, tmp_path, path)
    assert path.read_bytes() == before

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
    assert r.claims[0].notes == HINT and "MWh on page 1" not in r.claims[0].notes    # fixed text, not the model's
    assert all(c.flags == [] for c in r.claims)


# --- no model-written text reaches the ledger (CLAUDE.md: only value, unit, quote, file and page, plus the fixed
# load_curator.CONFLICT_HINT in notes for an unresolved Curator conflict) ------------------------------------------

HINT = "GAIK Curator reported an unresolved conflict for this figure (hint only)."
ROOT = Path(__file__).resolve().parent.parent
CURATOR = ROOT / "data" / "gaik_curator"
MODEL_TEXT = {                       # sentences a model might write; none may be stored, not even in part
    "period summary": "The model believes this billing period covers the whole of March without any gaps",
    "consumption summary": "The model thinks this consumption looks entirely trustworthy and needs no review",
    "second line summary": "Here the model explains in its own words why the second line is the better one",
    "total summary": "According to the model the invoice total was paid on time by the customer",
    "unresolved conflict": "Model note: page one says megawatt hours while page two says kilowatt hours",
    "resolved conflict": "Model note on a resolved disagreement that nobody should ever store anywhere",
    "resolved by": "Resolved by the model choosing the second line because it looked more official",
    "missing": "The model could not find the meter reading date anywhere in this particular invoice",
}


def stored_text(con) -> list[str]:
    """Every non-empty value in every column of the claims and edits tables, as text."""
    return [str(v) for table in ("claims", "edits") for row in con.execute(f"SELECT * FROM {table}")
            for v in tuple(row) if v not in (None, "")]


def pieces(sentence: str, n: int = 20) -> set[str]:
    return {sentence[i:i + n] for i in range(len(sentence) - n + 1)} or {sentence}


def test_no_model_written_text_from_the_curator_json_reaches_any_claim_column(con):
    data = {"section_id": "electricity_invoices", "units": [
        {**unit(1, "laskutuskausi", "Laskutuskausi 01.03.2026 - 31.03.2026"), "summary": MODEL_TEXT["period summary"]},
        {**unit(2, "sähkönkulutus", "Sähkön kulutus 43 325,32 MWh"), "summary": MODEL_TEXT["consumption summary"]},
        {**unit(3, "sähkönkulutus", "Kulutus jaksolla 43 325,32 kWh", locator="page 2"),
         "summary": MODEL_TEXT["second line summary"]},
        {**unit(4, "laskun loppusumma", "Laskun loppusumma 1 890,50 EUR"), "summary": MODEL_TEXT["total summary"]},
    ], "missing": [{"topic": "lukeman päivä", "description": MODEL_TEXT["missing"]}],
       "conflicts": [
        {"topic": "sähkönkulutus", "description": MODEL_TEXT["unresolved conflict"], "status": "unresolved",
         "unit_ids": ["t-02", "t-03"], "preferred_unit_ids": ["t-03"], "resolved_by": None},
        {"topic": "laskun loppusumma", "description": MODEL_TEXT["resolved conflict"], "status": "resolved",
         "unit_ids": ["t-04"], "preferred_unit_ids": ["t-04"], "resolved_by": MODEL_TEXT["resolved by"]},
    ]}
    ledger.insert(con, curator_claims(data, "Site A", lambda n: f"invoices/{n}").claims)
    stored = stored_text(con)
    leaked = [(name, piece) for name, sentence in MODEL_TEXT.items() for piece in pieces(sentence)
              if any(piece in text for text in stored)]
    assert leaked == [], f"model-written text reached the ledger: {leaked[:3]}"
    notes = {c.quote: c.notes for c in ledger.all_claims(con)}
    assert notes == {"Sähkön kulutus 43 325,32 MWh": HINT, "Kulutus jaksolla 43 325,32 kWh": HINT,
                     "Laskun loppusumma 1 890,50 EUR": None}             # which claims get the hint is unchanged


def real_files():
    files = {"Site A": CURATOR / "site_a.json", "Site B": CURATOR / "site_b.json"}
    if not all(p.exists() for p in files.values()):
        pytest.skip("data/gaik_curator/site_a.json or site_b.json is missing")
    return {site: json.loads(p.read_text(encoding="utf-8")) for site, p in files.items()}


def real_claims(files):
    from load_curator import _resolver
    resolve = _resolver(ROOT / "data" / "invoices", ROOT)
    return {site: curator_claims(data, site, resolve).claims for site, data in files.items()}


def test_no_curator_summary_or_conflict_text_from_the_real_files_reaches_the_ledger(con):
    files = real_files()
    model_text = {t for data in files.values() for t in
                  [u.get("summary") for u in data.get("units", [])]
                  + [c.get("description") for c in data.get("conflicts", [])]
                  + [c.get("resolved_by") for c in data.get("conflicts", [])]
                  + [json.dumps(m, ensure_ascii=False) if not isinstance(m, str) else m for m in data.get("missing", [])]
                  if isinstance(t, str) and t.strip()}
    assert any(c.get("status") == "unresolved" for d in files.values() for c in d.get("conflicts", [])), \
        "setup: the real Site A file should hold an unresolved conflict"
    ledger.insert(con, [c for claims in real_claims(files).values() for c in claims])
    stored = stored_text(con)
    leaked = sorted(t for t in model_text if any(t in s for s in stored))
    assert leaked == [], f"{len(leaked)} Curator sentences reached the ledger, e.g. {leaked[0][:80]!r}"
    with_notes = [c for c in ledger.all_claims(con) if c.notes]
    assert [(c.site, c.period, c.quantity) for c in with_notes] == [("Site A", "2025-09", "electricity_consumed")]
    assert with_notes[0].notes == HINT


# The ids the loader gave the real files before the conflict note was changed (6 Dec 2026), with the paths the
# command line stores (data/invoices/... relative to the repo root). A note must never change an id.
REAL_IDS = {
    "Site A": ['f:02a4083991', 'f:09982f1f19', 'f:20f0eebabf', 'f:23905e459f', 'f:281d2aa4b8', 'f:28deb2102f',
               'f:4b11f73633', 'f:4b7a970ef9', 'f:5d6f744179', 'f:6e986e2c61', 'f:7016acbe7c', 'f:71a3a3714a',
               'f:8134725deb', 'f:8f1e073707', 'f:8fc525969e', 'f:9c79476d2c', 'f:a0fab6ee79', 'f:a54a334758',
               'f:af8ecd3d84', 'f:c4ebf02a55', 'f:c529efc86c', 'f:cd2b2ae817', 'f:ce6c25ab6b', 'f:e78d9d6959',
               'f:edd77a99ad', 'f:ef61e4a5b4', 'f:f61a1e1fdd'],
    "Site B": ['f:1db76f0c78', 'f:2131a5fc03', 'f:28e68295d4', 'f:4608b33a9d', 'f:54630f400c', 'f:5595da6f42',
               'f:642c5603fa', 'f:65841f10ee', 'f:74d6d8dbd3', 'f:80f63c7ce1', 'f:82c713b43f', 'f:84bc0fce29',
               'f:84dde99427', 'f:91019ecc82', 'f:9307e81741', 'f:a49927aca4', 'f:a5f19715f0', 'f:bd9ed4e568',
               'f:cae9086912', 'f:d7233ebd91', 'f:e254934e55', 'f:e27eaeb49d'],
}


def test_claim_ids_from_the_real_files_are_unchanged():
    files = real_files()
    if not (ROOT / "data" / "invoices" / "site-a").is_dir():
        pytest.skip("data/invoices is missing, so the stored paths (and ids) would differ")
    got = {site: sorted(c.id for c in claims) for site, claims in real_claims(files).items()}
    assert got == REAL_IDS


def test_a_note_is_not_part_of_a_claim_id():
    from conftest import fact
    assert fact(notes="anything at all").id == fact().id == fact(notes=HINT).id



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


def text_file(path):
    path.write_text("hello, this is not a database\n", encoding="utf-8")
    return path


def other_tables_file(path):
    import sqlite3
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE something (x)")
    raw.commit()
    raw.close()
    return path


@pytest.mark.parametrize("make", [text_file, other_tables_file], ids=["text-file", "sqlite-other-tables"])
def test_load_curator_says_a_file_is_not_a_ledger_and_leaves_it_alone(tmp_path, monkeypatch, capsys, make):
    path = make(tmp_path / "ledger.sqlite")
    before = path.read_bytes()
    assert run_load(monkeypatch, tmp_path, path) == 1                # returns: no exception, so no traceback
    assert capsys.readouterr().err == f"Not a ledger file: {path}. Nothing was changed.\n"
    assert path.read_bytes() == before


def test_load_curator_creates_a_ledger_at_a_missing_path(tmp_path, monkeypatch, capsys):
    path = tmp_path / "new" / "ledger.sqlite"
    assert run_load(monkeypatch, tmp_path, path) == 0
    assert capsys.readouterr().err == ""
    con = ledger.connect(path)
    assert len(ledger.all_claims(con)) == 2
    con.close()


def test_load_curator_still_refuses_a_ledger_with_the_old_schema(tmp_path, monkeypatch):
    from test_ledger import old_schema_file
    path = old_schema_file(tmp_path / "ledger.sqlite")
    before = path.read_bytes()
    with pytest.raises(ledger.OldSchemaError):
        run_load(monkeypatch, tmp_path, path)
    assert path.read_bytes() == before

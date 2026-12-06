"""The JSON export of a year's figures (src/export_json.py). Every ledger lives in tmp_path; data/ledger.sqlite is
never opened."""
import csv
import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

import export_json
import ledger
import review
import totals
from conftest import fact
from test_audit_trail import REASON, WHO, approved_then_rebuilt
from test_review import REF, setup

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)


def export(con, year="2025"):
    return export_json.figures_json(ledger.all_claims(con), ledger.edit_log(con), year, now=NOW)


def reviewed_year(con, tmp_path):
    """Twelve months for Site A with March in two files; a person approves the original, so nothing is left to do."""
    claims = setup(con, tmp_path, dup=(3,))
    march = next(c for c in claims if c.type == "fact" and c.source_file == "03.pdf")
    review.approve(con, tmp_path, march.id, "Reviewer R", "Checked the figure against the invoice page.")
    return ledger.all_claims(con)


def figure(doc, claim_id):
    return next(f for f in doc["figures"] if f["id"] == claim_id)


def test_a_fully_reviewed_year_is_complete_and_its_totals_are_those_the_code_builds(con, tmp_path):
    claims = reviewed_year(con, tmp_path)
    assert review.queue(claims) == [], "setup: nothing should be left to decide"
    doc = export(con)
    assert doc["schema_version"] == 1 and doc["year"] == 2025 and doc["complete"] is True
    assert doc["exported_at"] == "2026-12-06T12:00:00+00:00"
    assert doc["emission_factor"]["value"] == 26.0 and doc["emission_factor"]["reference"] == REF

    built = {(c.site, c.quantity): c for c in totals.build_totals(claims)}
    [site] = doc["sites"]
    total = site["total_electricity"]
    assert site["site"] == "Site A" and total["value"] == built[("Site A", "total_energy")].value
    assert total["months_counted"] == [ledger.get(con, i).period for i in built[("Site A", "total_energy")].inputs]
    assert total["months_counted"] == [f"2025-{m:02d}" for m in range(1, 13)]
    assert total["months_waiting"] == [] and total["months_left_out"] == ["2025-03"]
    assert site["scope2"]["value"] == built[("Site A", "scope2_location_based")].value
    assert site["scope2"]["inputs"] == [total["claim_id"], doc["emission_factor"]["claim_id"]]

    counted_ids = set(built[("Site A", "total_energy")].inputs)
    monthly = [f for f in doc["figures"] if f["type"] == "fact" and f["quantity"] == "electricity_consumed"]
    assert len(monthly) == 13
    assert all(f["counted"] is (f["id"] in counted_ids) for f in monthly)          # true or false, never null
    assert all(f["counted"] is None for f in doc["figures"] if f not in monthly)
    copy = next(f for f in monthly if f["source"]["file"] == "03 (1).pdf")
    assert copy["counted"] is False and copy["state"] == "left_out"


def test_a_year_with_decisions_pending_is_not_complete(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    doc = export(con)
    assert doc["complete"] is False
    pending = {c.id for c in review.queue(claims)}
    assert pending and {f["id"] for f in doc["figures"] if f["state"] == "needs"} == pending
    waiting = doc["sites"][0]["total_electricity"]["months_waiting"]
    assert [w["period"] for w in waiting] == ["2025-03"] and waiting[0]["reason"]
    assert "2025-08" not in doc["sites"][0]["total_electricity"]["months_counted"]


def test_the_figures_are_the_rows_of_the_figures_csv(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    year = review.in_year(claims, "2025")
    rows = list(csv.DictReader(io.StringIO(review.figures_csv(year).decode("utf-8-sig"))))
    doc = export(con)
    assert [f["id"] for f in doc["figures"]] == [c.id for c in review.queue(year, only_attention=False)]
    assert len(rows) == len(doc["figures"])
    for row, f in zip(rows, doc["figures"]):
        assert (row["Site"], row["Period"], float(row["Value"]), row["Unit"]) == (f["site"] or "", f["period"], f["value"], f["unit"])
        assert isinstance(f["value"], float)                                     # a number, not a formatted string


def test_every_fact_carries_its_source_and_the_quote_survives_verbatim(con, tmp_path):
    setup(con, tmp_path)
    quote = "Laskun loppusumma 1 890,50 € (sähkö ja siirto, lisätöö)"
    ledger.insert(con, [fact(period="2025-04", quantity="invoice_total_eur", value=1890.5, unit="EUR",
                             source_file="04.pdf", page=1, quote=quote)])
    review.refresh(con, tmp_path)
    claims = {c.id: c for c in ledger.all_claims(con)}
    doc = json.loads(export_json.to_bytes(export(con)))
    facts = [f for f in doc["figures"] if f["type"] == "fact"]
    assert len(facts) == 13
    for f in facts:
        assert f["source"]["file"] and f["source"]["page"] >= 1
        assert f["source"]["quote"] and f["source"]["quote"] == claims[f["id"]].quote
    assert any(f["source"]["quote"] == quote for f in facts)
    assert all(f["source"] is None for f in doc["figures"] if f["type"] != "fact")
    assert "€".encode("utf-8") in export_json.to_bytes(export(con))              # written as is, not €


def test_decisions_keep_the_figure_that_was_decided_on(con, tmp_path):
    old, new = approved_then_rebuilt(con, tmp_path)
    doc = export(con)
    approval = next(d for d in doc["decisions"] if d["who"] == WHO)
    assert (approval["claim_id"], approval["decision"], approval["reason"]) == (old.id, "approved", REASON)
    assert approval["figure"]["value"] == old.value != new.value                 # the snapshot, not the current total
    assert approval["figure"]["quantity"] == "total_energy" and approval["changes"] == []
    assert figure(doc, new.id)["value"] == new.value and figure(doc, new.id)["state"] != "approved"
    assert doc["sites"][0]["total_electricity"]["value"] == new.value
    fix = next(d for d in doc["decisions"] if d["who"] == "Corrector B")
    assert fix["decision"] == "corrected"
    assert {"field": "value", "old": 1001.0, "new": 1501.0} in fix["changes"]     # numbers, not text
    assert [d["at"] for d in doc["decisions"]] == sorted(d["at"] for d in doc["decisions"])


def test_a_claim_of_another_year_is_not_exported(con, tmp_path):
    setup(con, tmp_path)
    q = "Sähkön kulutus 999,0 kWh"
    other = fact(period="2024-12", value=999.0, source_file="2024-12.pdf", page=1, quote=q)
    ledger.insert(con, [other])
    review.refresh(con, tmp_path)
    review.approve(con, tmp_path, other.id, "Reviewer R", "December 2024 checked")
    assert review.years(ledger.all_claims(con)) == ["2024", "2025"], "setup: two years in the ledger"
    doc = export(con)
    assert other.id not in {f["id"] for f in doc["figures"]}
    assert all(f["period"].startswith("2025") for f in doc["figures"])
    assert all(d["figure"]["period"].startswith("2025") for d in doc["decisions"])
    assert not any(d["claim_id"] == other.id for d in doc["decisions"])
    assert [s["site"] for s in doc["sites"]] == ["Site A"] and doc["sites"][0]["total_electricity"]["claim_id"]
    assert export_json.figures_json(ledger.all_claims(con), ledger.edit_log(con), 2025, now=NOW) == doc   # int or str


def test_the_same_input_gives_the_same_bytes_and_valid_json(con, tmp_path):
    reviewed_year(con, tmp_path)
    first = export_json.to_bytes(export(con))
    second = export_json.to_bytes(export_json.figures_json(ledger.all_claims(con), ledger.edit_log(con), "2025", now=NOW))
    assert first == second and first.endswith(b"}\n")
    doc = json.loads(first, parse_constant=lambda name: pytest.fail(f"{name} in the export"))
    assert doc == export(con)

    def numbers(x):
        if isinstance(x, dict):
            return [n for v in x.values() for n in numbers(v)]
        if isinstance(x, list):
            return [n for v in x for n in numbers(v)]
        return [x] if isinstance(x, float) else []
    assert all(math.isfinite(n) for n in numbers(doc))
    with pytest.raises(ValueError):
        export_json.to_bytes({"value": float("nan")})                             # refused, never written as NaN


def test_checks_run_by_code_are_not_decisions(con, tmp_path):
    reviewed_year(con, tmp_path)
    edits = ledger.edit_log(con)
    assert any(e["who"] == "code" for e in edits), "setup: the checks should have logged rows"
    doc = export(con)
    assert doc["decisions"] and all(d["who"] != "code" for d in doc["decisions"])
    assert [d["who"] for d in doc["decisions"]] == ["Reviewer R"]

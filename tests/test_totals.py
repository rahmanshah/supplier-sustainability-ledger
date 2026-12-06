import json
import sys
from pathlib import Path

import pytest

import checks
import compute_totals
import ledger
import totals
from claims import Claim
from conftest import fact

REF = "https://example.org/factor.pdf"


def month(site, m, value, unit="kWh", file=None, **kw):
    kw.setdefault("status", "code-checked")      # the code found nothing to flag; "open" means flagged or unchecked
    return fact(site=site, period=f"2025-{m:02d}", value=value, unit=unit, source_file=file or f"{site[-1]}-{m:02d}.pdf",
                quote=f"Sähkön kulutus {value} {unit}", **kw)


def year(site="Site A", skip=(), value=1000.0):
    return [month(site, m, value + m) for m in range(1, 13) if m not in skip]


def settle(con, base):
    """What compute_totals.py and the review screen do: check the figures, count those that may count, check again."""
    checks.run_checks(con, base)
    ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con)))
    checks.run_checks(con, base)


def factor(value=26.0):
    return totals.factor_claim("2025", value, REF, "test factor")


# --- which claim counts ----------------------------------------------------------------------------------

def test_a_clean_claim_counts_and_a_flagged_or_unchecked_one_waits_for_a_person():
    chosen, unresolved = totals.choose(year())
    assert len(chosen) == 12 and unresolved == {}
    cs = year()
    cs[2] = month("Site A", 3, 1003.0, status="open")                    # flagged (or not checked yet)
    chosen, unresolved = totals.choose(cs)
    assert ("Site A", "2025-03") not in chosen and len(chosen) == 11
    assert "open" in unresolved[("Site A", "2025-03")] and "no person has approved" in unresolved[("Site A", "2025-03")]
    cs[2] = cs[2].model_copy(update={"status": "person-approved"})       # a person decides: it counts
    assert ("Site A", "2025-03") in totals.choose(cs)[0]
    cs[2] = cs[2].model_copy(update={"status": "judge-approved"})        # checked and judged: it counts
    assert ("Site A", "2025-03") in totals.choose(cs)[0]


def test_two_claims_for_a_month_are_unresolved_until_exactly_one_is_approved():
    a = month("Site A", 3, 1000.0, file="A-03.pdf")
    b = month("Site A", 3, 1000.0, file="A-03 (1).pdf")
    _, unresolved = totals.choose([a, b])
    assert unresolved == {("Site A", "2025-03"): "2 claims and none is person-approved"}
    chosen, unresolved = totals.choose([a.model_copy(update={"status": "person-approved"}), b])
    assert chosen[("Site A", "2025-03")].id == a.id and unresolved == {}
    both = [c.model_copy(update={"status": "person-approved"}) for c in (a, b)]
    assert "2 claims are person-approved" in totals.choose(both)[1][("Site A", "2025-03")]


def test_sites_are_kept_apart():
    chosen, _ = totals.choose(year("Site A") + year("Site B"))
    assert len(chosen) == 24


# --- the computed claims -----------------------------------------------------------------------------------

def test_total_is_the_sum_in_mwh_with_units_normalised_and_scope2_follows():
    cs = year(value=1000.0)
    cs[4] = month("Site A", 5, 1.005, unit="MWh")      # 1,005 kWh printed in MWh
    f = factor(26.0)
    t, s = totals.build_totals(cs + [f])
    kwh = sum(1000.0 + m for m in range(1, 13)) - (1000.0 + 5) + 1005.0
    assert (t.quantity, t.unit, t.value) == ("total_energy", "MWh", round(kwh / 1000, 5))
    assert (s.quantity, s.unit, s.value) == ("scope2_location_based", "tCO2", round(t.value * 26 / 1000, 5))
    assert t.type == s.type == "computed" and t.method == "computed" and t.status == "open"
    assert len(t.inputs) == 12 and s.inputs == [t.id, f.id]
    assert t.notes.startswith("12 months counted")


def test_no_factor_means_no_scope2_and_no_months_means_no_total():
    assert [c.quantity for c in totals.build_totals(year())] == ["total_energy"]
    assert totals.build_totals([]) == []
    assert totals.build_totals([factor()]) == []


def test_a_total_not_covering_twelve_months_is_flagged_and_says_which():
    cs = year(skip=(8,))
    [t] = totals.build_totals(cs)
    flags = totals.total_flags(cs + [t])[t.id]
    assert [f.code for f in flags] == ["month_missing"]
    assert "2025-08" in flags[0].detail and "11 of 12" in flags[0].detail


def test_unresolved_months_are_left_out_and_named():
    cs = year(skip=(3,)) + [month("Site A", 3, 1000.0, file="x.pdf"), month("Site A", 3, 1000.0, file="y.pdf")]
    [t] = totals.build_totals(cs)
    assert len(t.inputs) == 11
    flags = totals.total_flags(cs + [t])[t.id]
    assert [f.code for f in flags] == ["month_unresolved"] and "2025-03" in flags[0].detail


def test_a_full_year_of_clean_claims_has_no_total_flags():
    cs = year()
    [t] = totals.build_totals(cs)
    assert totals.total_flags(cs + [t]) == {}


# --- ledger and checks ---------------------------------------------------------------------------------------

def test_rebuild_adds_keeps_unchanged_and_replaces_changed_totals(con):
    cs = year(skip=(12,))
    ledger.insert(con, cs + [factor()])
    t1, s1 = totals.build_totals(ledger.all_claims(con))
    assert ledger.rebuild_computed(con, [t1, s1]) == (2, 0)
    ledger.approve(con, t1.id, who="shah", reason="accepted 11 months for the test")
    assert ledger.rebuild_computed(con, [t1, s1]) == (0, 0)                    # nothing changed
    assert ledger.get(con, t1.id).status == "person-approved"                  # approval kept
    ledger.insert(con, [month("Site A", 12, 1012.0)])                          # a new figure arrives
    t2, s2 = totals.build_totals(ledger.all_claims(con))
    assert t2.id != t1.id
    assert ledger.rebuild_computed(con, [t2, s2]) == (2, 2)                    # old approval does not carry over
    with pytest.raises(KeyError):
        ledger.get(con, t1.id)
    assert ledger.get(con, t2.id).status == "open"
    old_log = ledger.edit_log(con, t1.id)                                      # the old total's log is kept
    assert [(e["who"], e["reason"]) for e in old_log if e["who"] != "code"] == [("shah", "accepted 11 months for the test")]
    assert {json.loads(e["figure"])["value"] for e in old_log} == {t1.value}    # and says which figure it was about


def test_rebuild_replaces_a_total_when_a_person_corrects_the_value_of_one_of_its_inputs(con):
    cs = year(value=1000.0)
    ledger.insert(con, cs + [factor()])
    ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con)))
    t1, s1 = [next(c for c in ledger.all_claims(con) if c.quantity == q) for q in ("total_energy", "scope2_location_based")]
    ledger.approve(con, t1.id, "test", "accepted")
    ledger.edit(con, cs[5].id, {"value": 2000.0}, "test", "the invoice says 2000")   # same claim ids, new figure
    added, removed = ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con)))
    assert (added, removed) == (2, 2)                                              # total and Scope 2 both rebuilt
    t2 = next(c for c in ledger.all_claims(con) if c.quantity == "total_energy")
    assert t2.value == pytest.approx(t1.value + (2000.0 - cs[5].value) / 1000) and t2.status == "open"
    approval = [e for e in ledger.edit_log(con, t1.id) if (e["who"], e["reason"]) == ("test", "accepted")]
    assert len(approval) == 1 and json.loads(approval[0]["figure"])["value"] == t1.value   # the approval of the old
    # figure stays in the log, recording that figure; it does not carry over to the new one (t2 is open, above)
    assert ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con))) == (0, 0)   # and now it is stable


def test_checks_keep_a_total_open_while_an_input_is_open_and_release_it_when_all_are_fine(con, tmp_path):
    from conftest import make_pdf
    for m in range(1, 13):
        make_pdf(tmp_path / f"A-{m:02d}.pdf", [[f"Sähkön kulutus {1000.0 + m} kWh"]])
    cs = [fact(site="Site A", period=f"2025-{m:02d}", value=1000.0 + m, source_file=f"A-{m:02d}.pdf", page=1,
               quote=f"Sähkön kulutus {1000.0 + m} kWh") for m in range(1, 13)]
    ledger.insert(con, cs + [factor()])
    settle(con, tmp_path)
    by_q = {c.quantity: c for c in ledger.all_claims(con) if c.type == "computed"}
    assert by_q["total_energy"].status == "code-checked" and by_q["scope2_location_based"].status == "code-checked"
    assert by_q["total_energy"].flags == []


def test_figures_that_fail_their_checks_are_not_counted_and_so_there_is_no_total(con, tmp_path):
    from conftest import make_pdf
    for m in range(1, 13):
        make_pdf(tmp_path / f"A-{m:02d}.pdf", [[f"Sähkön kulutus {1000.0 + m} kWh"]])
    cs = [fact(site="Site A", period=f"2025-{m:02d}", value=1000.0 + m, source_file=f"A-{m:02d}.pdf", page=1,
               quote=f"Sähkön kulutus {1000.0 + m} kWh") for m in range(1, 13)]
    cs[5] = fact(site="Site A", period="2025-06", value=1006.0, source_file="A-06.pdf", page=1,
                 quote="Sähkön kulutus 9999,0 kWh")                       # a quote that is not on the page
    ledger.insert(con, cs + [factor()])
    settle(con, tmp_path)
    t = next(c for c in ledger.all_claims(con) if c.type == "computed" and c.quantity == "total_energy")
    assert len(t.inputs) == 11 and "month_unresolved" in [f.code for f in t.flags] and t.status == "open"
    bad = next(c for c in ledger.all_claims(con) if c.type == "fact" and c.period == "2025-06")
    ledger.approve(con, bad.id, "test", "checked by hand against the invoice")
    settle(con, tmp_path)
    t = next(c for c in ledger.all_claims(con) if c.type == "computed" and c.quantity == "total_energy")
    assert len(t.inputs) == 12 and t.flags == []


def test_a_total_over_eleven_months_stays_open_and_so_does_its_scope2(con, tmp_path):
    cs = year(skip=(8,))
    ledger.insert(con, cs + [factor()])
    ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con)))
    checks.run_checks(con, tmp_path)           # source files do not exist here: every fact is flagged too
    comp = {c.quantity: c for c in ledger.all_claims(con) if c.type == "computed"}
    assert comp["total_energy"].status == "open"
    assert "month_missing" in [f.code for f in comp["total_energy"].flags]
    assert "input_open" in [f.code for f in comp["scope2_location_based"].flags]


def test_a_factor_without_a_reference_or_note_is_refused():
    with pytest.raises(ValueError):
        totals.factor_claim("2025", 26.0, "", "note")
    with pytest.raises(ValueError):
        totals.factor_claim("2025", 26.0, REF, "")


def test_cli_needs_a_source_for_the_factor(tmp_path, monkeypatch, capsys):
    path = tmp_path / "l.sqlite"
    ledger.create(path).close()
    monkeypatch.setattr(sys, "argv", ["compute_totals.py", "--ledger", str(path), "--year", "2025", "--factor", "26"])
    with pytest.raises(SystemExit):
        compute_totals.main()
    assert "factor without a source" in capsys.readouterr().err


# --- the real Curator files: a person resolves the problems, the totals reach the answer key ---------------------

ROOT = Path(__file__).resolve().parent.parent
REAL = [(ROOT / "data/gaik_curator/site_a.json", "Site A"), (ROOT / "data/gaik_curator/site_b.json", "Site B")]
KEY = ROOT / "data/invoices/answer_key.json"


@pytest.mark.skipif(not (all(p.exists() for p, _ in REAL) and KEY.exists()),
                    reason="needs data/gaik_curator/*.json and the generated invoices (make_invoices.py)")
def test_after_a_person_resolves_the_flagged_figures_the_totals_match_the_answer_key(con):
    from load_curator import _resolver, curator_claims
    resolve = _resolver(ROOT / "data/invoices", ROOT)
    for path, site in REAL:
        ledger.insert(con, curator_claims(json.loads(path.read_text(encoding="utf-8")), site, resolve).claims)
    ledger.insert(con, [totals.factor_claim("2025", 26.0, REF, "test factor")])

    def run():
        settle(con, ROOT)
        return {(c.site, c.quantity): c for c in ledger.all_claims(con) if c.type == "computed"}

    before = run()
    # nothing flagged is counted: Mar (duplicate), Sep (two units) and Nov (estimated) wait for a person; Aug is missing
    a = before[("Site A", "total_energy")]
    assert a.status == "open" and len(a.inputs) == 9
    assert {f.code for f in a.flags} == {"month_unresolved"}
    assert a.value == pytest.approx(401.07344, abs=1e-5)      # what the GAIK Wizard's own checks also gave before any decision
    assert {f.code for f in before[("Site B", "total_energy")].flags} == {"month_missing"}

    # a person decides: count the first March invoice, correct the Sep headline unit, accept the Nov estimate
    by = {(c.source_file.rsplit("/", 1)[-1], c.quantity, c.unit): c for c in ledger.all_claims(con) if c.type == "fact"}
    ledger.approve(con, by[("A_Sahkolasku_2025-03.pdf", "electricity_consumed", "kWh")].id, "test", "first copy counts")
    ledger.edit(con, by[("A_Sahkolasku_2025-09.pdf", "electricity_consumed", "MWh")].id, {"unit": "kWh"},
                "test", "the headline says MWh but the table and meter readings say kWh")
    nov = by[("A_Sahkolasku_2025-11.pdf", "electricity_consumed", "kWh")]
    ledger.approve(con, nov.id, "test", "supplier confirmed the estimate")
    after = run()
    key = json.loads(KEY.read_text(encoding="utf-8"))["expected_if_every_problem_is_handled_correctly"]["sites"]
    a = after[("Site A", "total_energy")]
    assert a.value == pytest.approx(key["Site A"]["total_mwh"], abs=1e-5) and len(a.inputs) == 12
    assert a.status == "code-checked" and a.flags == []
    s2a = after[("Site A", "scope2_location_based")]
    assert s2a.value == pytest.approx(key["Site A"]["scope2_tco2e"], abs=1e-4) and s2a.status == "code-checked"
    b = after[("Site B", "total_energy")]
    assert b.value == pytest.approx(key["Site B"]["total_mwh"], abs=1e-5) and b.status == "open"   # August still missing
    ledger.approve(con, b.id, "test", "no August invoice exists; 11 months accepted for this test")
    final = run()
    assert final[("Site B", "scope2_location_based")].value == pytest.approx(key["Site B"]["scope2_tco2e"], abs=1e-4)
    assert final[("Site B", "total_energy")].status == "person-approved"
    assert [f.code for f in final[("Site B", "total_energy")].flags] == ["month_missing"]          # the flag stays on record

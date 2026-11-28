import json

import make_invoices as mi
import numfmt
import sources


def gen(tmp_path, seed=2025):
    return mi.generate(tmp_path / "invoices", tmp_path, seed=seed)


def pages_of(tmp_path, entry):
    return sources.pdf_pages(tmp_path / entry["file"])


def test_files_and_planted_problems(tmp_path):
    key = gen(tmp_path)
    files = sorted((tmp_path / "invoices").rglob("*.pdf"))
    assert len(files) == 24 == len(key["invoices"])
    by_site = {}
    for e in key["invoices"]:
        by_site[e["site"]] = by_site.get(e["site"], 0) + 1
    assert by_site == {"Site A": 13, "Site B": 11}  # 12 + a duplicate, and 12 - a missing month
    assert sorted(p["kind"] for p in key["planted"]) == sorted(
        ["duplicate", "unit_mislabelled", "estimated_reading", "unit_mwh_legit", "missing_month"])
    assert (tmp_path / "invoices" / "answer_key.json").exists()


def test_deterministic(tmp_path):
    a = gen(tmp_path / "one")
    b = gen(tmp_path / "two")
    names = lambda k: [e["file"] for e in k["invoices"]]
    assert names(a) == names(b)
    assert a["expected_if_every_problem_is_handled_correctly"] == b["expected_if_every_problem_is_handled_correctly"]
    for e in a["invoices"]:
        assert (tmp_path / "one" / e["file"]).read_bytes() == (tmp_path / "two" / e["file"]).read_bytes()
    assert gen(tmp_path / "three", seed=7)["invoices"][0]["consumption"] != a["invoices"][0]["consumption"]


def test_answer_key_quotes_are_on_the_stated_page_and_pass_the_repo_checks(tmp_path):
    key = gen(tmp_path)
    for e in key["invoices"]:
        pages = pages_of(tmp_path, e)
        for part in ("consumption", "invoice_total"):
            p = e[part]
            assert p["page"] in sources.find_pages(pages, p["quote"]), (e["file"], part, p["quote"])
        c, t = e["consumption"], e["invoice_total"]
        assert numfmt.value_in_text(c["printed_value"], c["quote"]), (e["file"], c["quote"])
        assert c["printed_unit"] in c["quote"]
        assert numfmt.value_in_text(t["value"], t["quote"]) and t["quote"].endswith("EUR")


def test_every_page_says_it_is_synthetic(tmp_path):
    key = gen(tmp_path)
    for e in key["invoices"]:
        pages = pages_of(tmp_path, e)
        assert len(pages) == 2 and all("SYNTEETTINEN TESTILASKU" in p for p in pages)


def test_layouts_differ_between_sites(tmp_path):
    key = gen(tmp_path)
    a = next(e for e in key["invoices"] if e["site"] == "Site A" and e["period"] == "2025-01")
    b = next(e for e in key["invoices"] if e["site"] == "Site B" and e["period"] == "2025-01")
    assert (a["consumption"]["page"], b["consumption"]["page"]) == (1, 2)
    assert a["consumption"]["quote"].startswith("Sähkön kulutus")
    assert b["consumption"]["quote"].startswith("Sähköenergia")


def test_planted_cases_are_what_the_key_says(tmp_path):
    key = gen(tmp_path)
    inv = {(e["site"], e["period"], e["planted"]): e for e in key["invoices"]}

    est = inv[("Site A", "2025-11", "estimated_reading")]
    assert "(arvio)" in est["consumption"]["quote"] and est["reading_type"] == "estimated"
    assert any("Arvio" in p for p in pages_of(tmp_path, est))
    assert not any("arvio" in e["consumption"]["quote"] for e in key["invoices"] if e is not est)

    mis = inv[("Site A", "2025-09", "unit_mislabelled")]
    assert mis["consumption"]["printed_unit"] == "MWh"
    assert mis["consumption"]["printed_value"] == mis["consumption"]["true_kwh"] > 30_000  # absurd as MWh
    assert "kWh" in " ".join(pages_of(tmp_path, mis))  # the table rows still say kWh

    legit = inv[("Site B", "2025-05", "unit_mwh_legit")]
    assert legit["consumption"]["printed_unit"] == "MWh"
    assert round(legit["consumption"]["printed_value"] * 1000, 6) == legit["consumption"]["true_kwh"]

    original = inv[("Site A", "2025-03", None)]
    copy = inv[("Site A", "2025-03", "duplicate")]
    assert original["file"] != copy["file"] and copy["file"].endswith(" (1).pdf")
    assert original["invoice_number"] == copy["invoice_number"]
    assert original["invoice_total"] == copy["invoice_total"] and original["consumption"] == copy["consumption"]

    assert not any(e["site"] == "Site B" and e["period"] == "2025-08" for e in key["invoices"])
    assert {"site": "Site B", "period": "2025-08"} == {k: v for k, v in next(
        p for p in key["planted"] if p["kind"] == "missing_month").items() if k in ("site", "period")}


def test_expected_totals_count_each_unique_invoice_once_in_true_units(tmp_path):
    key = gen(tmp_path)
    exp = key["expected_if_every_problem_is_handled_correctly"]["sites"]
    for site, e in exp.items():
        uniq = [x for x in key["invoices"] if x["site"] == site and x["planted"] != "duplicate"]
        assert len(uniq) == e["months_covered"]
        assert abs(sum(x["consumption"]["true_kwh"] for x in uniq) - e["total_kwh"]) < 1e-6
        assert abs(e["total_mwh"] * 1000 - e["total_kwh"]) < 1e-6
    assert exp["Site A"]["months_missing"] == [] and exp["Site B"]["months_missing"] == ["2025-08"]


def test_key_is_valid_json_with_relative_paths(tmp_path):
    gen(tmp_path)
    key = json.loads((tmp_path / "invoices" / "answer_key.json").read_text(encoding="utf-8"))
    assert all(not e["file"].startswith("/") and (tmp_path / e["file"]).exists() for e in key["invoices"])

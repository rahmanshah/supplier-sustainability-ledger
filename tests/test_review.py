import pytest

import ledger
import review
import totals
from conftest import fact, make_pdf

REF = "https://example.org/factor.pdf"


def copy_name(name: str) -> str:
    """'03.pdf' -> '03 (1).pdf': the name a browser or file manager gives a second copy."""
    stem, dot, ext = name.rpartition(".")
    return f"{stem} (1).{ext}" if dot else f"{name} (1)"


def month_claims(tmp_path, site="Site A", skip=(), dup=(), name="{m:02d}.pdf", copy_first=False):
    """A year of invoices as real PDFs plus facts; `dup` months get a second invoice file with the same figure,
    named like a copy ('03 (1).pdf'). `name` is the file name pattern; `copy_first` adds the copy before the original."""
    out = []
    for m in range(1, 13):
        if m in skip:
            continue
        value = 1000.0 + m
        q = f"Sähkön kulutus {value} kWh".replace(".", ",")
        files = [name.format(m=m)] + ([copy_name(name.format(m=m))] if m in dup else [])
        for file in (reversed(files) if copy_first else files):
            (tmp_path / file).parent.mkdir(parents=True, exist_ok=True)
            make_pdf(tmp_path / file, [[q]])
            out.append(fact(site=site, period=f"2025-{m:02d}", value=value, source_file=file, page=1, quote=q))
    return out


def setup(con, tmp_path, **kw):
    ledger.insert(con, month_claims(tmp_path, **kw) + [totals.factor_claim("2025", 26.0, REF, "test factor")])
    review.refresh(con, tmp_path)
    return ledger.all_claims(con)


def comp(con, q="total_energy"):
    return next(c for c in ledger.all_claims(con) if c.type == "computed" and c.quantity == q)


# --- queue and labels ----------------------------------------------------------------------------------------

def test_queue_puts_open_facts_first_then_computed_and_hides_clean_claims(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    q = review.queue(claims)
    assert all(review.needs_attention(c) for c in q)
    kinds = [c.type for c in q]
    assert kinds == sorted(kinds, key=lambda k: k == "computed")           # facts, then computed
    assert {c.period for c in q if c.type == "fact"} == {"2025-03"}         # only the duplicate pair
    assert len(review.queue(claims, only_attention=False)) == len(claims)


COPY_NAMES = ["{m:02d}.pdf", "A_Sahkolasku_2025-{m:02d}.pdf", "B_Lasku_2025-{m:02d}.pdf", "lasku {m:02d}.PDF",
              "Site A - {m:02d}.pdf", "invoices/2025/{m:02d}.pdf"]


@pytest.mark.parametrize("copy_first", [False, True], ids=["original-added-first", "copy-added-first"])
@pytest.mark.parametrize("name", COPY_NAMES)
def test_queue_puts_the_original_before_its_copy(con, tmp_path, name, copy_first):
    claims = setup(con, tmp_path, dup=(3,), name=name, copy_first=copy_first)
    original = name.format(m=3)
    for only in (True, False):
        march = [c.source_file for c in review.queue(claims, only_attention=only)
                 if c.type == "fact" and c.period == "2025-03"]
        assert march == [original, copy_name(original)]


def test_with_nothing_selected_the_first_figure_is_the_original_not_its_copy(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,), name="A_Sahkolasku_2025-{m:02d}.pdf", copy_first=True)
    assert review.queue(claims)[0].source_file == "A_Sahkolasku_2025-03.pdf"


def test_queue_order_is_unchanged_when_no_file_is_a_copy(con, tmp_path):
    """Only a name ending in ' (n)' before the extension moves; brackets elsewhere in a name change nothing."""
    ledger.insert(con, month_claims(tmp_path, skip=(8,)) + month_claims(tmp_path, site="Site B", name="B (2025) {m:02d}.pdf")
                  + [totals.factor_claim("2025", 26.0, REF, "test factor")])
    review.refresh(con, tmp_path)
    claims = ledger.all_claims(con)
    before = sorted(claims, key=lambda c: (c.status != "open", c.type == "computed", c.site or "", c.period, c.quantity,
                                           c.source_file or "", c.id))        # the order before copies were handled
    state = review.states(claims)
    assert [c.id for c in review.queue(claims, only_attention=False)] == [c.id for c in before]
    assert [c.id for c in review.queue(claims)] == [c.id for c in before if state[c.id] == "needs"]


def test_the_duplicate_hint_names_both_files_and_recommends_neither(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,), name="A_Sahkolasku_2025-{m:02d}.pdf")
    original, copy = "A_Sahkolasku_2025-03.pdf", "A_Sahkolasku_2025-03 (1).pdf"
    pair = [c for c in claims if c.type == "fact" and c.period == "2025-03"]
    assert sorted(c.source_file for c in pair) == [copy, original]
    for c in pair:
        problem, todo, _ = review.explain(claims, c, "needs")
        assert original in todo and copy in todo                                    # both files named
        assert f"This figure was read from {c.source_file}." in todo                # which of the two this is
        assert "leaves the other out of the totals" in todo
        assert "check the file name in step 2" in todo.lower()
        for steer in ("recommend", "keep this one", "best", "approve this one", "prefer", "should approve"):
            assert steer not in (problem + " " + todo).lower(), steer


def test_label_names_figure_status_flags_and_file():
    c = fact(site="Site A", period="2025-03", value=12345.67, source_file="inv/a.pdf")
    assert review.label(c) == "Site A 2025-03 consumption: 12345.7 kWh [open] - a.pdf" or "12345.67" in review.label(c)
    assert "[open]" in review.label(c) and "a.pdf" in review.label(c) and "inv/" not in review.label(c)


def test_label_shows_the_full_value():
    assert "43325.32 MWh" in review.label(fact(value=43325.32, unit="MWh", quote="Sähkön kulutus 43 325,32 MWh"))


def test_others_for_month_lists_the_duplicate_and_nothing_across_sites(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    mar = [c for c in claims if c.type == "fact" and c.period == "2025-03"]
    assert [o.id for o in review.others_for_month(claims, mar[0])] == [mar[1].id]
    assert review.others_for_month(claims, comp(con)) == []


def test_counts_and_totals_rows(con, tmp_path):
    claims = setup(con, tmp_path)
    n = review.counts(claims)
    assert n["claims"] == len(claims) and n["open"] + n["code-checked"] == n["claims"]
    rows = review.totals_rows(claims)
    assert [r["figure"] for r in rows] == ["total energy", "Scope 2"] and rows[0]["value"].endswith("MWh")


# --- the source page --------------------------------------------------------------------------------------------

def test_render_page_returns_a_png_with_the_quote_outlined(tmp_path):
    make_pdf(tmp_path / "a.pdf", [["Sähkön kulutus 12 345,67 kWh", "Laskun loppusumma 1 890,50 EUR"]])
    png, note = review.render_page(tmp_path / "a.pdf", 1, "Sähkön kulutus 12 345,67 kWh")
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and note == ""


def test_highlight_boxes_find_the_quote_and_not_a_quote_that_is_absent(tmp_path):
    import pdfplumber
    make_pdf(tmp_path / "a.pdf", [["Sähkön kulutus 12 345,67 kWh"]])
    with pdfplumber.open(tmp_path / "a.pdf") as pdf:
        page = pdf.pages[0]
        [(x0, top, x1, bottom)] = review.highlight_boxes(page, "Sähkön kulutus 12 345,67 kWh")
        assert x1 > x0 and bottom > top
        assert review.highlight_boxes(page, "Sähkön kulutus 99 999,00 kWh") == []
        assert review.highlight_boxes(page, "Sähkön … kWh") == []           # several fragments: no highlight


def test_render_page_says_what_it_could_not_show(tmp_path):
    make_pdf(tmp_path / "a.pdf", [["Hello"]])
    png, note = review.render_page(tmp_path / "a.pdf", 1, "not on the page")
    assert png[:4] == b"\x89PNG" and "could not be located" in note
    assert review.render_page(tmp_path / "missing.pdf", 1, "x") == (None, "missing.pdf was not found")
    assert review.render_page(tmp_path / "a.pdf", 5, "x")[0] is None


# --- actions -------------------------------------------------------------------------------------------------------

def test_approving_one_of_two_invoices_makes_its_month_count_and_clears_the_total(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    assert comp(con).status == "open" and len(comp(con).inputs) == 11            # March is not counted yet
    mar = next(c for c in claims if c.type == "fact" and c.period == "2025-03" and c.source_file == "03.pdf")
    review.approve(con, tmp_path, mar.id, "shah", "first copy counts")
    t = comp(con)
    assert len(t.inputs) == 12 and "month_unresolved" not in [f.code for f in t.flags]
    assert ledger.get(con, mar.id).status == "person-approved"
    assert [(e["who"], e["reason"]) for e in review.history(con, mar.id)] == [("shah", "first copy counts")]


def test_a_person_approved_claim_leaves_the_queue_but_keeps_its_flags(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    mar = next(c for c in claims if c.type == "fact" and c.period == "2025-03" and c.source_file == "03.pdf")
    assert review.needs_attention(mar)
    review.approve(con, tmp_path, mar.id, "shah", "first copy counts")
    got = ledger.get(con, mar.id)
    assert got.flags and got.status == "person-approved"                    # the flag stays on record
    assert not review.needs_attention(got)
    assert got.id not in [c.id for c in review.queue(ledger.all_claims(con))]


def test_approving_needs_a_name(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    with pytest.raises(ValueError, match="name"):
        review.approve(con, tmp_path, claims[0].id, "  ", "")


def test_correcting_a_figure_rebuilds_the_total(con, tmp_path):
    claims = setup(con, tmp_path)
    before = comp(con).value
    jun = next(c for c in claims if c.type == "fact" and c.period == "2025-06")
    review.correct(con, tmp_path, jun.id, {"value": 2000.0, "unit": "kWh", "page": 1,
                                           "quote": jun.quote}, "shah", "typo on the invoice")
    got = ledger.get(con, jun.id)
    assert (got.value, got.method, got.status) == (2000.0, "manual", "person-approved")
    assert comp(con).value == pytest.approx(before + (2000.0 - jun.value) / 1000)
    assert comp(con).id != next(c for c in claims if c.type == "computed").id    # new inputs, new claim


def test_correct_refuses_without_a_reason_a_name_or_a_change(con, tmp_path):
    claims = setup(con, tmp_path)
    c = next(x for x in claims if x.type == "fact")
    same = {"value": c.value, "unit": c.unit, "page": c.page, "quote": c.quote}
    with pytest.raises(ValueError, match="reason"):
        review.correct(con, tmp_path, c.id, {**same, "value": 5.0}, "shah", " ")
    with pytest.raises(ValueError, match="name"):
        review.correct(con, tmp_path, c.id, {**same, "value": 5.0}, "", "why")
    with pytest.raises(ValueError, match="nothing"):
        review.correct(con, tmp_path, c.id, same, "shah", "why")


def test_correct_passes_on_what_the_claim_rules_refuse(con, tmp_path):
    claims = setup(con, tmp_path)
    c = next(x for x in claims if x.type == "fact")
    with pytest.raises(ValueError):
        review.correct(con, tmp_path, c.id, {"unit": "gCO2/kWh"}, "shah", "wrong unit on purpose")


# --- plain wording, list labels, totals cards ----------------------------------------------------------------

def test_numbers_are_shown_whole_with_thin_grouping():
    assert review.fmt_value(47453.27, "kWh") == "47 453.27 kWh"
    assert review.fmt_value(538.73996, "MWh") == "538.73996 MWh"
    assert review.fmt_value(100.0) == "100" and review.fmt_value(0.0, "EUR") == "0 EUR"
    assert review.period_label("2025-03") == "March 2025" and review.period_label("2025") == "2025"


def test_every_flag_code_the_checks_can_raise_has_plain_wording():
    import re
    from pathlib import Path
    src = Path(review.__file__).parent
    codes = set()
    for name in ("checks.py", "domain_checks.py", "totals.py"):
        codes |= set(re.findall(r'code="([a-z_]+)"', (src / name).read_text(encoding="utf-8")))
    assert codes and codes <= set(review.FLAG_PLAIN), f"no plain wording for {sorted(codes - set(review.FLAG_PLAIN))}"


def test_list_labels_are_unique_and_tell_the_copies_apart(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    labels = review.list_labels(review.queue(claims, only_attention=False))
    assert len(set(labels.values())) == len(labels)
    march = [t for t in labels.values() if "Mar 2025" in t]
    assert len(march) == 2 and all("same figure in another file" in t for t in march)
    assert any("03 (1).pdf" in t for t in march) and any(t.endswith("03.pdf") for t in march)


def test_totals_cards_say_how_many_months_count_and_what_is_wrong(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    card = next(c for c in review.totals_cards(claims) if "total electricity" in c["label"])
    assert card["count"] == 10 and card["count_text"] == "10 of 12 months counted"
    assert card["warn"] and "March" in card["note"]
    assert card["badge"] == ("● Needs a decision", "orange") and card["value"] == "10.07 MWh"
    labels = {m["label"]: m["flag"] for m in card["months"]}
    assert labels["Mar ?"] and labels["Aug ?"] and not labels["Jan"]


# --- the figure states, rows, wording and messages of the README screen ---------------------------------------

def test_the_other_copy_of_an_approved_figure_is_left_out_not_work_to_do(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    pair = [c for c in claims if c.period == "2025-03" and c.type == "fact" and c.unit == "kWh"]
    assert len(pair) == 2 and {review.states(claims)[c.id] for c in pair} == {"needs"}
    review.approve(con, tmp_path, pair[0].id, "shah", "first copy counts")
    claims = ledger.all_claims(con)
    state = review.states(claims)
    assert (state[pair[0].id], state[pair[1].id]) == ("approved", "left_out")
    assert pair[1].id not in [c.id for c in review.queue(claims)]
    assert review.counts(claims)["left out"] == 1
    summary = review.summary(claims)
    assert summary["approved"] == 1 and summary["left_out"] == 1 and 0 < summary["progress"] < 1


def test_explaining_a_figure_is_one_sentence_of_problem_and_one_of_what_to_do(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    dup = next(c for c in claims if c.period == "2025-03" and "duplicate_invoice" in [f.code for f in c.flags])
    problem, todo, extras = review.explain(claims, dup, "needs")
    assert problem == "The same March figure was read from two files, so it may be one invoice saved twice."
    assert todo and isinstance(extras, list)
    row = review.list_row(claims, dup, "needs", {})
    assert row["badge"] == ("● Needs a decision", "orange") and row["title"] and row["note"]
    assert "2025-03" not in row["title"]                              # plain wording, no codes


@pytest.mark.parametrize("kw, want", [
    ({"dup": (3,)}, "March is undecided, so 11 of 12 months"),
    ({"dup": (3, 9)}, "March and September are undecided, so 10 of 12 months"),
    ({"dup": (3, 9, 11)}, "March, September and November are undecided, so 9 of 12 months"),
    ({"skip": (8,)}, "August has no invoice, so 11 of 12 months"),
    ({"skip": (7, 8)}, "July and August have no invoice, so 10 of 12 months"),
    ({"skip": (3, 7, 8)}, "March, July and August have no invoice, so 9 of 12 months"),
], ids=["one-undecided", "two-undecided", "three-undecided", "one-missing", "two-missing", "three-missing"])
def test_a_totals_row_note_agrees_with_the_number_of_months(con, tmp_path, kw, want):
    claims = setup(con, tmp_path, **kw)
    total = comp(con)
    assert review.row_note(claims, total, "needs", {}) == want


@pytest.mark.parametrize("dup, want", [
    ((3,), "Decide that month's figure (approve exactly one), and the total updates."),
    ((3, 9), "Decide each month's figure (approve exactly one per month), and the total updates."),
    ((3, 9, 11), "Decide each month's figure (approve exactly one per month), and the total updates."),
], ids=["one-waiting", "two-waiting", "three-waiting"])
def test_advice_for_undecided_months_agrees_with_the_number_of_months(con, tmp_path, dup, want):
    claims = setup(con, tmp_path, dup=dup)
    total = comp(con)
    assert total.flags[0].code == "month_unresolved"
    _, todo, _ = review.explain(claims, total, "needs")
    assert todo == want


def test_a_decision_message_says_what_happened_to_the_total(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    before = review.snapshot(claims)
    target = review.queue(claims)[0]
    got = review.approve(con, tmp_path, target.id, "shah", "ok")
    head, effect = review.decision_message("Approved", got, before, review.in_year(ledger.all_claims(con), "2025"))
    assert head.startswith("Approved and written to the log")
    assert "Site A total:" in effect and "months counted" in effect


def test_pick_next_moves_on_to_the_next_figure_or_the_first_one(con, tmp_path):
    assert review.pick_next(["a", "b", "c"], "a", ["b", "c"]) == "b"
    assert review.pick_next(["a", "b", "c"], "b", ["a", "c"]) == "c"      # next one after it
    assert review.pick_next(["a", "b", "c"], "c", ["a", "b"]) == "a"      # wraps round
    assert review.pick_next(["a"], "a", []) is None


def test_quotes_are_shown_with_the_figure_highlighted_and_markdown_escaped(con, tmp_path):
    claims = setup(con, tmp_path)
    c = next(x for x in claims if x.type == "fact")
    md = review.quote_markdown(c)
    assert ":orange-background[" in md
    assert review.md_escape("a*b_c[d]") != "a*b_c[d]" and "\\*" in review.md_escape("a*b")


def test_the_months_table_lists_all_twelve_months_with_their_source(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,))
    total = next(c for c in claims if c.quantity == "total_energy")
    rows = review.month_rows(claims, total)
    assert len(rows) == 12 and rows[0]["Month"].startswith("Jan")
    aug = next(r for r in rows if r["Month"].startswith("Aug"))
    assert aug["kWh"] == "—" and aug["Status"] == "● No invoice"


def test_years_and_year_filter(con, tmp_path):
    claims = setup(con, tmp_path)
    assert review.years(claims) == ["2025"]
    assert len(review.in_year(claims, "2025")) == len(claims) and review.in_year(claims, "2024") == []


def test_totals_show_two_decimals_with_spaces_for_thousands():
    assert review.fmt_total(1234567.891, "kWh") == "1\u202f234\u202f567.89 kWh".replace("\u202f", review.fmt_total(1000, "kWh")[1])


def test_the_audit_log_lists_every_human_decision_newest_first_and_downloads_as_csv(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    a, b = review.queue(claims)[:2]
    review.approve(con, tmp_path, a.id, "shah", "first reason")
    review.approve(con, tmp_path, b.id, "shah", "second, with comma")
    claims = ledger.all_claims(con)
    edits = ledger.edit_log(con)
    rows = review.audit_rows(edits, claims)
    assert [r["Reason"] for r in rows][0] in ("first reason", "second, with comma") and len(rows) == 2
    assert all(r["Who"] == "shah" and r["Decision"] == "✓ Approved" for r in rows)
    assert rows[0]["At"] >= rows[1]["At"]
    data = review.audit_csv(rows)
    assert data.startswith(b"\xef\xbb\xbf") and b"second, with comma" in data
    assert review.approvals(edits, claims)[a.id]["reason"] == "first reason"
    assert len(review.timeline(edits, a)) >= 1


def test_the_figures_csv_has_one_row_per_figure_with_its_source(con, tmp_path):
    claims = setup(con, tmp_path)
    data = review.figures_csv(claims).decode("utf-8-sig")
    lines = data.strip().splitlines()
    assert lines[0].startswith("Site,Period,Figure,Value,Unit,State") and len(lines) > 1
    assert "Electricity used" in data


def test_pages_with_several_matches_get_numbered_boxes(tmp_path):
    import io
    from PIL import Image
    make_pdf(tmp_path / "one.pdf", [["Energy 1 003 kWh", "Other line"]])
    make_pdf(tmp_path / "two.pdf", [["Energy 1 003 kWh", "Energy 1 003 kWh"]])
    one, _ = review.render_page(tmp_path / "one.pdf", 1, "Energy 1 003 kWh", resolution=100)
    two, _ = review.render_page(tmp_path / "two.pdf", 1, "Energy 1 003 kWh", resolution=100)

    def discs(png):                                    # pixels of the numbered disc colour
        img = Image.open(io.BytesIO(png)).convert("RGB")
        raw = img.tobytes()
        return sum(1 for i in range(0, len(raw), 3) if raw[i:i + 3] == bytes((194, 106, 18)))
    assert discs(one) == 0 and discs(two) > 0


# --- search ---------------------------------------------------------------------------------------------------

def found(claims, text):
    return review.search(claims, text)


def test_search_understands_site_month_and_flag_words(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    r = found(claims, "show me site a march duplicates")
    assert {c.period for c in r.claims} == {"2025-03"} and len(r.claims) == 2
    assert r.understood == ["Site A", "March", "same figure in another file"]
    assert len(found(claims, "march").claims) == 2 and len(found(claims, "2025-03").claims) == 2
    assert found(claims, "site b").claims == []                    # no such site
    assert found(claims, "august").claims == []                    # August has no figure at all
    assert [c.period for c in found(claims, "sept").claims] == ["2025-09"]


def test_search_words_of_one_kind_are_alternatives_and_different_kinds_must_all_hold(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    assert {c.period for c in found(claims, "january february").claims} == {"2025-01", "2025-02"}
    assert found(claims, "january duplicates").claims == []        # January is not a duplicate
    assert len(found(claims, "kwh").claims) == 12                  # 11 months with March twice, no totals


def test_search_knows_quantities_status_and_the_computed_figures(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,), dup=(3,))
    assert [c.quantity for c in found(claims, "total energy").claims] == ["total_energy"]
    assert [c.quantity for c in found(claims, "scope 2").claims] == ["scope2_location_based"]
    assert [c.quantity for c in found(claims, "emission factor").claims] == ["grid_emission_factor"]
    assert all(c.status == "open" for c in found(claims, "open").claims) and found(claims, "open").claims
    assert found(claims, "approved").claims == []
    attention = {c.id for c in review.queue(claims)}
    assert {c.id for c in found(claims, "which figures need attention").claims} == attention


def test_search_matches_other_words_against_file_names_and_numbers(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    assert [c.source_file for c in found(claims, "11.pdf").claims] == ["11.pdf"]
    assert [c.period for c in found(claims, "1005").claims] == ["2025-05"]


def test_search_drops_words_it_cannot_match_and_says_so(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    r = found(claims, "march zzz")
    assert len(r.claims) == 2 and r.unmatched == ["zzz"]
    r = found(claims, "zzz")                                       # nothing to go on: nothing shown
    assert r.claims == [] and r.unmatched == ["zzz"]
    assert len(found(claims, "  ").claims) == len(claims)          # an empty box means everything


def test_search_finds_an_approved_claim_that_the_queue_no_longer_shows(con, tmp_path):
    claims = setup(con, tmp_path, dup=(3,))
    mar = next(c for c in claims if c.type == "fact" and c.period == "2025-03" and c.source_file == "03.pdf")
    review.approve(con, tmp_path, mar.id, "shah", "first copy counts")
    claims = ledger.all_claims(con)
    assert mar.id not in [c.id for c in review.queue(claims)]
    assert [c.id for c in found(claims, "approved").claims] == [mar.id]
    assert review.plain_label(ledger.get(con, mar.id)).startswith("🟢")


def test_approving_a_total_as_incomplete_says_so_and_the_badge_stays_short(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,))
    total = next(c for c in claims if c.quantity == "total_energy")
    before = review.snapshot(claims)
    got = review.approve(con, tmp_path, total.id, "shah", "closed in August")
    claims = ledger.all_claims(con)
    head, effect = review.decision_message("Approved", got, before, claims)
    assert effect == "Site A total approved as 11 of 12 months. The number stays the same."
    card = next(c for c in review.totals_cards(claims) if "total electricity" in c["label"])
    assert card["badge"] == ("✓ Approved", "green") and card["note"].endswith("(approved by a person)")


def test_every_figure_says_what_it_feeds_in_the_sustainability_report(con, tmp_path):
    claims = setup(con, tmp_path, skip=(8,)) + [totals.factor_claim("2025", 26.0, REF, "test factor")]
    by = {}
    for c in claims:
        by.setdefault(c.quantity, c)
    assert "total electricity" in review.feeds(by["electricity_consumed"]) and "Site A" in review.feeds(by["electricity_consumed"])
    euro = by["electricity_consumed"].model_copy(update={"quantity": "invoice_total_eur", "unit": "EUR"})
    assert "Not part of the totals" in review.feeds(euro)
    assert "VSME B3" in review.feeds(by["total_energy"]) and "Scope 2" in review.feeds(by["total_energy"])
    assert "assumption" in review.feeds(by["grid_emission_factor"])
    assert all(review.feeds(c) for c in claims)                  # no figure is left without an explanation
    assert "Scope 2" in review.CONTEXT and "MWh" in review.CONTEXT and "VSME B3" in review.CONTEXT


def test_scope2_is_labelled_co2_only_everywhere_it_is_shown(con, tmp_path):
    claims = setup(con, tmp_path) + [totals.factor_claim("2025", 26.0, REF, "test factor")]
    review.refresh(con, tmp_path)
    claims = ledger.all_claims(con)
    s2 = next(c for c in claims if c.quantity == "scope2_location_based")
    assert s2.unit == "tCO2"
    assert "CO2 only" in review.feeds(s2) and "CO2 only" in review.feeds(next(c for c in claims if c.quantity == "grid_emission_factor"))
    card = next(c for c in review.totals_cards(claims) if "Scope 2" in c["label"])
    assert card["value"].endswith("tCO2") and card["note"] == "Location-based, CO2 only"

"""Smoke test of src/app.py without Streamlit: a stand-in module records every call the screen makes and plays the
reviewer (types a name, presses a button). This proves the screen's own code runs and drives the ledger; it does not
prove how real Streamlit draws it. For that, run `uv run streamlit run src/app.py` and look."""
import csv
import hashlib
import io
import json
import runpy
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import re

import ledger
import review
import totals
from conftest import fact, make_pdf
from test_review import REF, month_claims

APP = Path(__file__).resolve().parent.parent / "src" / "app.py"


class Rerun(Exception):
    """What st.rerun() does in Streamlit: stop this run and start a new one."""


def make_stub(inputs=None, submit=(), state=None):
    st = MagicMock(name="streamlit")
    st.session_state = dict(state or {})
    inputs = inputs or {}
    value = lambda key, default: inputs.get(key, default)          # what the reviewer typed, else the default

    def selectbox(label, options, *args, **kw):
        options = list(options)
        return value(kw.get("key"), options[kw.get("index", 0)] if options else None)

    def rerun():
        raise Rerun()

    # A keyed box is typed into by its key; a box with no key (the supplier name) by its label.
    st.text_input.side_effect = lambda label, *a, **kw: value(kw["key"] if "key" in kw else label, kw.get("value", ""))
    st.text_area.side_effect = lambda label, *a, **kw: value(kw.get("key"), kw.get("value", ""))
    st.number_input.side_effect = lambda label, *a, **kw: value(kw.get("key"), kw.get("value"))
    st.selectbox.side_effect = selectbox
    st.segmented_control.side_effect = lambda label, options, **kw: value(kw.get("key"), kw.get("default"))
    st.button.return_value = False
    st.form_submit_button.side_effect = lambda label, *a, **kw: label in submit and not kw.get("disabled")
    st.columns.side_effect = lambda spec, *a, **kw: [MagicMock() for _ in (range(spec) if isinstance(spec, int) else spec)]
    st.rerun.side_effect = rerun
    return st


def run_app(monkeypatch, st):
    monkeypatch.setitem(sys.modules, "streamlit", st)
    runpy.run_path(str(APP))


def texts(st, method):
    return [str(c.args[0]) for c in getattr(st, method).call_args_list if c.args]


def make_workspace(tmp_path, monkeypatch, **month_kw):
    claims = month_claims(tmp_path, **month_kw) + [totals.factor_claim("2025", 26.0, REF, "test factor")]
    (tmp_path / "data").mkdir()
    con = ledger.create(tmp_path / "data" / "ledger.sqlite")
    ledger.insert(con, claims)
    review.refresh(con, tmp_path)
    con.close()
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A year of invoices with March twice and August missing: figures that need a decision."""
    return make_workspace(tmp_path, monkeypatch, skip=(8,), dup=(3,))


def open_con(workspace):
    return ledger.connect(workspace / "data" / "ledger.sqlite")


def first_in_queue(workspace):
    con = open_con(workspace)
    first = review.queue(ledger.all_claims(con))[0]
    con.close()
    return first


def test_it_says_what_to_do_when_there_is_no_ledger(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    st = make_stub()
    run_app(monkeypatch, st)
    assert any("not found" in t for t in texts(st, "error"))
    st.dataframe.assert_not_called()


def test_it_shows_the_totals_the_list_the_evidence_and_the_decision(workspace, monkeypatch):
    st = make_stub()
    run_app(monkeypatch, st)
    assert not st.error.called
    metric_labels = [str(c.args[0]) for c in st.metric.call_args_list]           # totals row
    assert any("Site A · 2025 total electricity" in t for t in metric_labels)
    shown = " ".join(texts(st, "markdown") + texts(st, "caption"))
    for step in ("STEP 1 · PICK A FIGURE", "STEP 2 · CHECK THE EVIDENCE", "STEP 3 · DECIDE"):
        assert step in shown
    assert "10 of 12 months counted" in shown and "figures need a decision" in shown     # totals and 'Your review'
    assert any("tCO2" in t for t in texts(st, "markdown"))                               # Scope 2 sits in the site's card
    assert sum(c.args[0] == "Scope 2 emissions" for c in st.caption.call_args_list if c.args) == 1       # one Scope 2 part, not a card of its own
    assert "**0 of 4** decided" in " ".join(texts(st, "markdown"))                       # the numbers beside the bar
    assert any("width:0%" in str(c.args[0]) for c in st.markdown.call_args_list if c.args)  # and the bar itself
    assert sum("Electricity used · 1 003 kWh" in t for t in texts(st, "markdown")) == 2  # both March copies listed
    assert any("Selected" in t for t in texts(st, "markdown"))
    assert any(t == "Same figure also in 03.pdf" for t in texts(st, "caption"))
    assert any(t == "Same figure also in 03 (1).pdf" for t in texts(st, "caption"))
    assert any("What’s wrong" in t and "same March figure was read from two files" in t for t in texts(st, "warning"))
    assert any(":orange-background[" in t for t in texts(st, "markdown"))                # the figure, highlighted in the quote
    assert st.image.call_args.args[0][:8] == b"\x89PNG\r\n\x1a\n"                        # the page with the quote outlined
    assert "Type your name in the sidebar first." in texts(st, "caption")


def test_with_nothing_selected_the_screen_opens_on_the_original_not_its_copy(tmp_path, monkeypatch):
    make_workspace(tmp_path, monkeypatch, dup=(3,), name="A_Sahkolasku_2025-{m:02d}.pdf", copy_first=True)
    st = make_stub()
    run_app(monkeypatch, st)
    selected = ledger.get(open_con(tmp_path), st.session_state["selected"])
    assert selected.source_file == "A_Sahkolasku_2025-03.pdf"
    assert "Quote on **page 1** of `A_Sahkolasku_2025-03.pdf`" in texts(st, "caption")     # what Step 2 shows


FAVOURS_ONE = ("second copy", "keeping this one", "approve this one", "the copy", "original")


def test_nothing_shown_for_a_duplicate_pair_favours_one_of_the_files(workspace, monkeypatch):
    con = open_con(workspace)
    claims = ledger.all_claims(con)
    con.close()
    pair = [c for c in claims if c.type == "fact" and c.period == "2025-03"]
    assert len(pair) == 2
    labels = review.list_labels(pair)
    for c in pair:
        st = make_stub(state={"selected": c.id})
        run_app(monkeypatch, st)
        problem, hint, _ = review.explain(claims, c, "needs")
        placeholder = next(k.kwargs["placeholder"] for k in st.text_area.call_args_list if k.kwargs.get("key") == f"reason_{c.id}")
        note = review.row_note(claims, c, "needs", {})
        shown = {"problem line": problem, "hint": hint, "label": review.flag_short("duplicate_invoice"),
                 "flag sentence": review.flag_sentence("duplicate_invoice"), "list label": labels[c.id],
                 "row note": note, "placeholder": placeholder}
        assert any(problem in t and hint in t for t in texts(st, "warning"))       # these are what the screen showed
        assert note in texts(st, "caption")
        for what, text in shown.items():
            assert text, what
            for phrase in FAVOURS_ONE:
                assert phrase not in text.lower(), f"{what} says {phrase!r}: {text}"


def test_it_refreshes_the_checks_once_per_session(workspace, monkeypatch):
    st = make_stub()
    run_app(monkeypatch, st)
    assert st.session_state["refreshed"] is True and st.session_state["seen_intro"] is True


def test_the_search_box_narrows_the_list_and_says_how_it_understood_the_words(workspace, monkeypatch):
    st = make_stub(inputs={"query": "site a march duplicates"})
    run_app(monkeypatch, st)
    assert any(t.startswith("2 figures matching") for t in texts(st, "caption"))
    assert any(t.startswith("Understood as:") and "March" in t for t in texts(st, "caption"))
    st = make_stub(inputs={"query": "august"})                    # nothing for August: say so, no rows
    run_app(monkeypatch, st)
    assert any("No figure matches" in t for t in texts(st, "markdown"))
    assert not any("Electricity used" in t for t in texts(st, "markdown"))


def test_approving_is_disabled_until_a_name_is_typed(workspace, monkeypatch):
    target = first_in_queue(workspace)
    st = make_stub(inputs={f"reason_{target.id}": "first copy counts"}, submit={"Approve this figure"})
    run_app(monkeypatch, st)                                       # no Rerun: the button is disabled
    disabled = [c.kwargs.get("disabled") for c in st.form_submit_button.call_args_list if c.args[0] == "Approve this figure"]
    assert disabled == [True]
    assert not any(c.status == "person-approved" for c in ledger.all_claims(open_con(workspace)))


def test_approving_needs_a_reason(workspace, monkeypatch):
    st = make_stub(inputs={"who": "shah"}, submit={"Approve this figure"})
    run_app(monkeypatch, st)                                       # no Rerun: the error is shown instead
    assert "Write a reason to approve." in texts(st, "error")
    assert not any(c.status == "person-approved" for c in ledger.all_claims(open_con(workspace)))


def test_approving_logs_it_updates_the_total_says_so_and_moves_on(workspace, monkeypatch):
    target = first_in_queue(workspace)
    st = make_stub(inputs={"who": "shah", f"reason_{target.id}": "Both files are the same invoice."},
                   submit={"Approve this figure"})
    with pytest.raises(Rerun):
        run_app(monkeypatch, st)
    con = open_con(workspace)
    claims = ledger.all_claims(con)
    assert ledger.get(con, target.id).status == "person-approved"
    assert [(e["who"], e["reason"]) for e in review.history(con, target.id)] == [("shah", "Both files are the same invoice.")]
    other = next(c for c in claims if c.period == "2025-03" and c.id != target.id and c.type == "fact")
    assert review.states(claims)[other.id] == "left_out"                    # the other copy is left out, not work to do
    headline, effect = st.session_state["message"]
    assert headline.startswith("Approved and written to the log: Site A · March 2025")
    assert "Site A total:" in effect and "now 11 of 12 months counted" in effect
    nxt = st.session_state["selected"]
    assert nxt not in (target.id, other.id) and review.states(claims)[nxt] == "needs"     # on to the next figure
    assert st.session_state["before"]                                       # so the card can show the change


def test_a_total_can_be_approved_as_incomplete_with_a_reason(workspace, monkeypatch):
    con = open_con(workspace)
    total = next(c for c in ledger.all_claims(con) if c.quantity == "total_energy")
    con.close()
    st = make_stub(inputs={"who": "shah", f"reason_{total.id}": "Site was closed in August."},
                   submit={"Approve the total as 10 of 12 months"}, state={"selected": total.id})
    with pytest.raises(Rerun):
        run_app(monkeypatch, st)
    assert any(c.kwargs.get("type") == "primary" for c in st.form_submit_button.call_args_list)
    assert ledger.get(open_con(workspace), total.id).status == "person-approved"
    assert any(len(c.args[0]) == 12 for c in st.dataframe.call_args_list)   # the month-by-month table, 12 rows


def test_correcting_a_figure_needs_a_reason_and_then_rebuilds_the_total(workspace, monkeypatch):
    target = first_in_queue(workspace)
    typed = {"who": "shah", f"mode_{target.id}": "correct", f"v-{target.id}": 5555.0}
    st = make_stub(inputs=typed, submit={"Save correction"})
    run_app(monkeypatch, st)                                        # no reason given: refused, nothing changes
    assert any("reason" in t for t in texts(st, "error"))
    assert ledger.get(open_con(workspace), target.id).value == target.value
    st = make_stub(inputs={**typed, f"w-{target.id}": "typo on the invoice"}, submit={"Save correction"})
    with pytest.raises(Rerun):
        run_app(monkeypatch, st)
    got = ledger.get(open_con(workspace), target.id)
    assert (got.value, got.method, got.status) == (5555.0, "manual", "person-approved")
    assert st.session_state["message"][0].startswith("Correction saved and written to the log")


def test_the_audit_log_download_has_the_decisions(workspace, monkeypatch):
    con = open_con(workspace)
    review.approve(con, workspace, review.queue(ledger.all_claims(con))[0].id, "shah", "first copy counts")
    con.close()
    st = make_stub()
    run_app(monkeypatch, st)
    audit = next(c for c in st.download_button.call_args_list if c.args[0].startswith("Download audit log"))
    assert audit.kwargs["file_name"] == "audit-log.csv" and b"shah" in audit.kwargs["data"] and b"first copy counts" in audit.kwargs["data"]


def test_when_nothing_needs_a_decision_it_says_so_and_offers_the_figures(tmp_path, monkeypatch):
    make_workspace(tmp_path, monkeypatch)                           # twelve clean months
    st = make_stub()
    run_app(monkeypatch, st)
    assert any("Nothing needs a decision. All months are counted." in t for t in texts(st, "markdown"))
    figures = next(c for c in st.download_button.call_args_list if "figures" in c.args[0])
    assert figures.kwargs["file_name"] == "figures-2025.csv" and b"Electricity used" in figures.kwargs["data"]
    assert not any("STEP 1" in t for t in texts(st, "markdown"))    # the workflow is replaced, as in the design


def downloads(st):
    return {c.args[0]: c.kwargs for c in st.download_button.call_args_list if c.args}


def test_when_nothing_needs_a_decision_it_also_offers_the_figures_as_json(tmp_path, monkeypatch):
    make_workspace(tmp_path, monkeypatch)                           # twelve clean months
    st = make_stub()
    run_app(monkeypatch, st)
    got = downloads(st)
    js, csv_ = got["Download figures (JSON)"], got["Download the 2025 figures (CSV)"]
    assert js["file_name"] == "figures-2025.json" and js["mime"] == "application/json"
    doc = json.loads(js["data"])
    assert doc["year"] == 2025 and doc["complete"] is True and doc["totals_current"] is True
    rows = list(csv.DictReader(io.StringIO(csv_["data"].decode("utf-8-sig"))))
    assert len(doc["figures"]) == len(rows) == 15                   # 12 months, total, Scope 2, factor


def test_the_json_download_is_offered_only_where_the_csv_is(workspace, monkeypatch):
    st = make_stub()
    run_app(monkeypatch, st)                                        # figures still need a decision
    got = downloads(st)
    assert "Download figures (JSON)" not in got and not any("figures (CSV)" in k for k in got)


# --- Step 3: the suggestion (rule-based) box ------------------------------------------------------------------------

STEP_3 = ":blue[**STEP 3 · DECIDE**]"
SUPPLIER_LABEL = "Supplier name (not saved)"
NAME = "Example Energy Oy"


def make_review_workspace(tmp_path, monkeypatch, extra=()):
    """Site A's year: March in two files, no August invoice, and September printed as 1009,0 MWh (an unusual size).
    File names and quotes are plain, so nothing on screen comes from the data by chance. Returns (folder, September)."""
    q = "Sähkön kulutus 1009,0 MWh"
    make_pdf(tmp_path / "09.pdf", [[q]])
    september = fact(period="2025-09", value=1009.0, unit="MWh", source_file="09.pdf", page=1, quote=q)
    claims = month_claims(tmp_path, skip=(8, 9), dup=(3,)) + [september, *extra,
                                                             totals.factor_claim("2025", 26.0, REF, "test factor")]
    (tmp_path / "data").mkdir()
    con = ledger.create(tmp_path / "data" / "ledger.sqlite")
    ledger.insert(con, claims)
    review.refresh(con, tmp_path)
    con.close()
    monkeypatch.chdir(tmp_path)
    return tmp_path, september


def current(ws, claim_id):
    con = open_con(ws)
    claims = ledger.all_claims(con)
    con.close()
    return claims, next(c for c in claims if c.id == claim_id)


def first_index(st, name, test):
    """Position of the first st.<name>(...) call that passes `test`, in the order the screen made its calls."""
    return next(i for i, c in enumerate(st.mock_calls) if c[0] == name and test(c))


def strings(obj):
    """Every string passed to the screen, also inside lists and table rows."""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in strings(v)]
    if isinstance(obj, (list, tuple)):
        return [s for v in obj for s in strings(v)]
    return []


def rendered(st):
    return [s for c in st.mock_calls for s in strings(list(c[1]) + list(c[2].values()))]


def test_a_flagged_figure_shows_a_rule_based_suggestion_in_step_3(tmp_path, monkeypatch):
    ws, september = make_review_workspace(tmp_path, monkeypatch)
    claims, c = current(ws, september.id)
    [hint] = [s for s in review.suggestions(claims, c, "needs") if s.code == "implausible_magnitude"]
    assert hint.lines[0].startswith("This figure is ") and "median month" in hint.lines[0]
    st = make_stub(state={"selected": september.id})
    run_app(monkeypatch, st)
    assert st.session_state["selected"] == september.id
    step3 = first_index(st, "markdown", lambda c: c[1] and c[1][0] == STEP_3)
    label = first_index(st, "caption", lambda c: c[1] and c[1][0] == review.SUGGESTION_LABEL)
    line = first_index(st, "markdown", lambda c: c[1] and c[1][0] == review.md_escape(hint.lines[0]))
    control = first_index(st, "segmented_control", lambda c: c[2].get("key") == f"mode_{september.id}")
    assert step3 < label < line < control


def test_a_duplicate_shows_no_suggestion(tmp_path, monkeypatch):
    ws, _ = make_review_workspace(tmp_path, monkeypatch)
    claims, _ = current(ws, _.id)
    copy = next(c for c in claims if c.source_file == "03 (1).pdf")
    assert [f.code for f in copy.flags] == ["duplicate_invoice"]
    st = make_stub(state={"selected": copy.id})
    run_app(monkeypatch, st)
    assert st.session_state["selected"] == copy.id and STEP_3 in texts(st, "markdown")
    assert review.SUGGESTION_LABEL not in texts(st, "caption")


def test_a_checked_or_approved_figure_shows_no_suggestion_box(tmp_path, monkeypatch):
    ws, _ = make_review_workspace(tmp_path, monkeypatch)
    con = open_con(ws)
    claims = ledger.all_claims(con)
    original = next(c for c in claims if c.source_file == "03.pdf")
    review.approve(con, ws, original.id, "shah", "Checked the figure against the invoice page.")
    claims = ledger.all_claims(con)
    con.close()
    january = next(c for c in claims if c.source_file == "01.pdf")
    state = review.states(claims)
    assert (state[january.id], state[original.id]) == ("checked", "approved")
    for c in (january, original):
        st = make_stub(inputs={"filter": "all"}, state={"selected": c.id, "filter": "all"})
        run_app(monkeypatch, st)
        assert st.session_state["selected"] == c.id and STEP_3 in texts(st, "markdown")
        assert review.SUGGESTION_LABEL not in texts(st, "caption"), state[c.id]


def test_suggestion_text_is_escaped(tmp_path, monkeypatch):
    gone = fact(site="Site M", period="2025-01", source_file="inv_*march*_x.pdf")     # no such file: source_missing
    ws, _ = make_review_workspace(tmp_path, monkeypatch, extra=[gone])
    claims, c = current(ws, gone.id)
    [hint] = review.suggestions(claims, c, "needs")
    assert hint.lines == ("The ledger expects the file at inv_*march*_x.pdf.",)
    st = make_stub(state={"selected": gone.id})
    run_app(monkeypatch, st)
    shown = texts(st, "markdown")
    assert review.md_escape(hint.lines[0]) in shown and hint.lines[0] not in shown
    assert "inv\\_\\*march\\*\\_x.pdf" in review.md_escape(hint.lines[0])


def test_no_ai_or_agent_wording_on_screen(tmp_path, monkeypatch):
    ws, september = make_review_workspace(tmp_path, monkeypatch)
    claims, _ = current(ws, september.id)
    copy = next(c for c in claims if c.source_file == "03 (1).pdf")
    total = next(c for c in claims if c.quantity == "total_energy")
    assert {f.code for f in total.flags} >= {"month_missing", "month_unresolved"}
    seen = []
    for figure in (september, copy, total):
        st = make_stub(state={"selected": figure.id})
        run_app(monkeypatch, st)
        assert st.session_state["selected"] == figure.id
        seen += rendered(st)
    assert review.SUGGESTION_LABEL in seen, "setup: a suggestion box was shown"
    assert SUPPLIER_LABEL in seen and any(s.startswith("Subject: Missing electricity invoice") for s in seen), \
        "setup: the supplier request and its template were shown"
    found = sorted({s for s in seen if re.search(r"\bAI\b", s) or re.search(r"agent", s, re.IGNORECASE)})
    assert found == [], found


def test_suggestion_box_writes_nothing_to_session_state(tmp_path, monkeypatch):
    ws, september = make_review_workspace(tmp_path, monkeypatch)
    with_box = make_stub(state={"selected": september.id})
    run_app(monkeypatch, with_box)
    assert review.SUGGESTION_LABEL in texts(with_box, "caption"), "setup: the box was shown"
    monkeypatch.setattr(review, "suggestions", lambda *a, **k: [])
    without = make_stub(state={"selected": september.id})
    run_app(monkeypatch, without)
    assert review.SUGGESTION_LABEL not in texts(without, "caption")
    assert set(with_box.session_state) == set(without.session_state)


def test_correction_form_defaults_are_the_figures_own_fields(tmp_path, monkeypatch):
    ws, september = make_review_workspace(tmp_path, monkeypatch)
    claims, c = current(ws, september.id)
    lines = {line for s in review.suggestions(claims, c, "needs") for line in s.lines}
    assert lines, "setup: September has a suggestion"
    st = make_stub(inputs={f"mode_{c.id}": "correct"}, state={"selected": c.id})
    run_app(monkeypatch, st)

    def widget(name, key):
        return next(k.kwargs for k in getattr(st, name).call_args_list if k.kwargs.get("key") == key)

    defaults = {"value": widget("number_input", f"v-{c.id}")["value"],
                "unit": widget("selectbox", f"u-{c.id}")["index"],
                "page": widget("number_input", f"p-{c.id}")["value"],
                "quote": widget("text_input", f"q-{c.id}")["value"]}
    assert defaults == {"value": c.value, "unit": review.allowed_units(c).index(c.unit), "page": c.page,
                        "quote": c.quote}
    assert "value" not in widget("text_area", f"w-{c.id}") and "value" not in widget("text_input", "who")
    assert not {str(v) for v in defaults.values()} & lines
    st = make_stub(state={"selected": c.id})                                  # the approve form's reason, too
    run_app(monkeypatch, st)
    assert "value" not in widget("text_area", f"reason_{c.id}")


# --- the supplier request for a missing month: a fixed template, the name typed on screen and never kept -----------

def total_of(claims, site):
    return next(c for c in claims if c.quantity == "total_energy" and c.site == site)


def template_shown(st):
    return [c.args[0] for c in st.code.call_args_list if c.args and str(c.args[0]).startswith("Subject:")]


def supplier_boxes(st):
    return [c for c in st.text_input.call_args_list if c.args and c.args[0] == SUPPLIER_LABEL]


def spy_on_writers(monkeypatch):
    """Record every call to the functions that write a decision or a claim. Returns the list of calls."""
    seen = []
    for module, names in ((review, ("approve", "correct")),
                          (ledger, ("approve", "edit", "insert", "record_check", "rebuild_computed"))):
        for name in names:
            real = getattr(module, name)

            def spy(*a, _real=real, _name=f"{module.__name__}.{name}", **k):
                seen.append((_name, a, k))
                return _real(*a, **k)
            monkeypatch.setattr(module, name, spy)
    return seen


def test_supplier_request_shows_the_typed_name_and_does_not_keep_it(tmp_path, monkeypatch):
    ws, _ = make_review_workspace(tmp_path, monkeypatch)                 # Site A has no August invoice
    claims, _ = current(ws, _.id)
    total = total_of(claims, "Site A")
    assert "month_missing" in [f.code for f in total.flags]
    writes = spy_on_writers(monkeypatch)
    st = make_stub(inputs={SUPPLIER_LABEL: NAME}, state={"selected": total.id, "refreshed": True})
    run_app(monkeypatch, st)
    assert template_shown(st) == [review.supplier_request("Site A", "2025", ["2025-08"], NAME)]
    assert next(c for c in st.code.call_args_list if c.args[0] == template_shown(st)[0]).kwargs == {
        "language": None, "wrap_lines": True}                          # wrapped on screen; the copied text is the same
    [box] = supplier_boxes(st)
    assert "key" not in box.kwargs
    assert [c for c in st.expander.call_args_list if c.args and c.args[0] == "Supplier request (not saved)"] \
        and all(not c.kwargs.get("expanded") for c in st.expander.call_args_list
                if c.args and c.args[0] == "Supplier request (not saved)")                       # collapsed
    assert not [k for k in st.session_state if NAME in str(k)]
    assert not [k for k, v in st.session_state.items() if NAME in repr(v)]
    assert not [w for w in writes if NAME in repr(w)] and writes == []                 # nothing was written at all


def test_supplier_request_shows_the_sidebar_name(tmp_path, monkeypatch):
    ws, _ = make_review_workspace(tmp_path, monkeypatch)
    claims, _ = current(ws, _.id)
    total = total_of(claims, "Site A")
    ledger_file = ws / "data" / "ledger.sqlite"
    before = hashlib.sha256(ledger_file.read_bytes()).hexdigest()
    writes = spy_on_writers(monkeypatch)
    state = {"selected": total.id, "refreshed": True}

    st = make_stub(inputs={"who": "Shah Rahman", SUPPLIER_LABEL: NAME}, state=state)
    run_app(monkeypatch, st)
    assert template_shown(st) == [review.supplier_request("Site A", "2025", ["2025-08"], NAME, "Shah Rahman")]
    [box] = supplier_boxes(st)
    assert "key" not in box.kwargs
    assert not [k for k, v in st.session_state.items() if "Shah Rahman" in repr(v) or "Shah Rahman" in str(k)]

    nameless = make_stub(inputs={SUPPLIER_LABEL: NAME}, state=state)
    run_app(monkeypatch, nameless)
    [text] = template_shown(nameless)
    assert text.splitlines()[-1] == "[your name]"

    monkeypatch.setattr(review, "suggestions", lambda *a, **k: [])        # the same screen without the box
    plain = make_stub(inputs={"who": "Shah Rahman"}, state=state)
    run_app(monkeypatch, plain)
    assert template_shown(plain) == [] and set(st.session_state) == set(plain.session_state)  # no new key
    assert writes == [] and hashlib.sha256(ledger_file.read_bytes()).hexdigest() == before


def test_supplier_request_without_a_typed_name_shows_the_placeholder_text(tmp_path, monkeypatch):
    ws, _ = make_review_workspace(tmp_path, monkeypatch)
    claims, _ = current(ws, _.id)
    st = make_stub(state={"selected": total_of(claims, "Site A").id})
    run_app(monkeypatch, st)
    [text] = template_shown(st)
    assert "To: [supplier name]" in text.splitlines()


def test_supplier_box_placeholder_names_the_site(tmp_path, monkeypatch):
    site_b = month_claims(tmp_path, site="Site B", skip=(5,), name="B-{m:02d}.pdf")   # Site B has no May invoice
    ws, _ = make_review_workspace(tmp_path, monkeypatch, extra=site_b)
    claims, _ = current(ws, _.id)
    shown = {}
    for site in ("Site A", "Site B"):
        st = make_stub(state={"selected": total_of(claims, site).id})
        run_app(monkeypatch, st)
        [box] = supplier_boxes(st)
        shown[site] = (box.args[0], box.kwargs.get("placeholder"))
    assert shown == {"Site A": (SUPPLIER_LABEL, "Supplier for Site A"), "Site B": (SUPPLIER_LABEL, "Supplier for Site B")}


def test_no_supplier_box_when_no_month_is_missing(tmp_path, monkeypatch):
    site_c = month_claims(tmp_path, site="Site C", dup=(3,), name="C-{m:02d}.pdf")   # all twelve months, March twice
    ws, september = make_review_workspace(tmp_path, monkeypatch, extra=site_c)
    claims, _ = current(ws, september.id)
    total = total_of(claims, "Site C")
    assert [f.code for f in total.flags] == ["month_unresolved"]
    st = make_stub(state={"selected": total.id})
    run_app(monkeypatch, st)
    assert "These months are not counted until a person decides:" in texts(st, "markdown")
    assert supplier_boxes(st) == [] and template_shown(st) == []
    st = make_stub(state={"selected": september.id})                       # not a total
    run_app(monkeypatch, st)
    assert review.SUGGESTION_LABEL in texts(st, "caption")
    assert supplier_boxes(st) == [] and template_shown(st) == []


def test_rendering_suggestions_leaves_the_ledger_file_unchanged(tmp_path, monkeypatch):
    ws, _ = make_review_workspace(tmp_path, monkeypatch)
    claims, _ = current(ws, _.id)
    total = total_of(claims, "Site A")
    files = lambda: {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ws / "data").glob("ledger.sqlite*")}
    before = files()
    st = make_stub(inputs={SUPPLIER_LABEL: NAME}, state={"selected": total.id, "refreshed": True})
    run_app(monkeypatch, st)                                              # refreshed: the app's one-time refresh is skipped
    assert template_shown(st), "setup: the supplier request was shown"
    assert files() == before

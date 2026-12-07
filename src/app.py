"""Review screen (Streamlit) over the claim ledger: totals on top, then three steps left to right:
1 pick a figure, 2 check the evidence, 3 decide.

Run from the repo root:  uv run streamlit run src/app.py

All the logic and wording is in src/review.py (tested without a browser); this file only lays it out.
The ledger is data/ledger.sqlite (create it with load_curator.py and compute_totals.py first). Every approval and
correction is written to the ledger's edit log with your name, the time and your reason.
Colours and fonts come from .streamlit/config.toml.
"""
from pathlib import Path

import streamlit as st

import export_json
import ledger
import review

LEDGER = Path("data/ledger.sqlite")
BASE = Path(".")
# Fixed heights so the blocks line up (Streamlit columns do not stretch boxes). Content that does not fit scrolls
# inside its box. The list is as tall as the figure strip + the two panels + the 16 px gap between them.
HEIGHT_TOTALS = 450        # the site cards and the review card, all the same height (content measured: 410 at most)
HEIGHT_STRIP = 310         # the selected figure: value, status, what's wrong (content measured: 281)
HEIGHT_PANEL = 560         # step 2 (evidence) and step 3 (decide); the page image and the last expanders scroll
HEIGHT_LIST = HEIGHT_STRIP + HEIGHT_PANEL + 16

CSS = """
<style>
[data-testid="stMainBlockContainer"], .block-container { padding-top: 1.5rem; padding-bottom: 1rem; }
[class*="st-key-tot_"], .st-key-strip, .st-key-panel_evidence, .st-key-panel_decide, .st-key-list, [class*="st-key-row_"] { background: #FFFFFF; border-radius: 10px; }   /* white cards on the tinted page; delete this line to roll back */
.st-key-context { background: #DCEBF2; border-color: #A9C9D6 !important; border-radius: 10px; }
.st-key-selrow { border: 1px solid #2C5D6E !important; background: #EEF4F6; border-radius: 10px; }
</style>
"""

HOW_IT_WORKS = (
    "1. **A model reads each invoice** and proposes figures, e.g. “March: 47 453.27 kWh”.\n"
    "2. **Every figure shows its source:** the file, the page and the exact quote.\n"
    "3. **Code checks every figure** for second copies, estimates, unusual sizes and numbers missing from the quote.\n"
    "4. **You decide what was flagged.** Approve or correct it, with a reason. Your name and the time go to the log.\n"
    "5. **Totals only count checked or approved months.** Nothing is guessed."
)


def badge(state: str) -> str:
    text, colour = review.BADGE[state]
    return f":{colour}-badge[{text}]"


def pick(figure_id: str) -> None:
    st.session_state["selected"] = figure_id


def show_all() -> None:
    st.session_state["filter"] = "all"


# --- sidebar and header ---------------------------------------------------------------------------------------------

def sidebar(con, everything, edits):
    with st.sidebar:
        st.markdown("**Supplier sustainability ledger**")
        st.caption("Models read · rules decide · a person approves")
        who = st.text_input("Your name", key="who", placeholder="Type your name first")
        if ledger.reserved_name(who):                   # the checks' own name: treated as no name at all
            st.error(ledger.RESERVED_NAME_MESSAGE)
            who = ""
        st.caption("Written to the audit log with every decision.")
        with st.expander("How this works", expanded=not st.session_state.get("seen_intro", False)):
            st.markdown(HOW_IT_WORKS)
            for state in ("needs", "approved", "checked"):
                st.markdown(badge(state))
        st.session_state["seen_intro"] = True
        ys = review.years(everything) or [""]
        year = st.selectbox("Reporting year", ys, index=len(ys) - 1, key="year")
        if st.button("Re-run checks and totals", width="stretch"):
            review.refresh(con, BASE)
            st.rerun()
        st.download_button("Download audit log (CSV)", data=review.audit_csv(review.audit_rows(edits, everything)),
                           file_name="audit-log.csv", mime="text/csv", width="stretch")
        st.caption("All data shown is synthetic.")
    return who, year


def header(claims, year, message):
    left, right = st.columns([1, 3])
    with left:
        st.markdown("### Review figures")
        sites = " and ".join(sorted({c.site for c in claims if c.site}))
        st.caption(f"Electricity · {year}" + (f" · {sites}" if sites else ""))
    with right:
        if message:
            st.success(f"**{message[0]}**\n\n{message[1]}")
    with st.container(border=True, key="context"):                   # light grey box: people must read this
        st.markdown(f"**What this screen maps.** {review.CONTEXT}")


# --- totals row -----------------------------------------------------------------------------------------------------

def total_card(card):
    """The site's electricity total: label and badge, the figure, how many months count, and the month chips."""
    label, badge_col = st.columns([3, 2], vertical_alignment="center")
    with label:
        st.caption(card["label"])
    with badge_col:
        st.badge(card["badge"][0], color=card["badge"][1])
    st.metric(card["label"], card["value"], delta=card["delta"], label_visibility="collapsed")
    if card["count_text"] or card["note"]:
        colour = "orange" if card["warn"] else "gray"
        line = f"**{card['count_text']}**" if card["count_text"] else ""
        if card["note"]:
            line += (" · " if line else "") + f":{colour}[**{card['note']}**]"
        st.markdown(line)
    if card["months"]:
        st.markdown(" ".join(f":{'orange' if m['flag'] else 'gray'}-badge[{m['label']}]" for m in card["months"]))


def scope2_part(card):
    """The same site's Scope 2 result, under its electricity total (one card per site keeps the numbers readable)."""
    st.markdown('<hr style="margin:10px 0 6px 0">', unsafe_allow_html=True)
    label, badge_col = st.columns([3, 2], vertical_alignment="center")
    with label:
        st.caption("Scope 2 emissions")
    with badge_col:
        st.badge(card["badge"][0], color=card["badge"][1])
    st.markdown(f"#### {card['value']}")
    st.caption(card["note"] or "Location-based")


def site_cards(cards):
    """Group the totals by site: [(electricity card, Scope 2 card or None), ...]."""
    out = []
    for card in cards:
        site = card["key"].split("|")[0]
        if card["key"].endswith("|total_energy") or not out or out[-1][2] != site:
            out.append([card, None, site])
        else:
            out[-1][1] = card
    return [(energy, scope2) for energy, scope2, _ in out]


def bar(share: float) -> str:
    """A progress bar with a visible track (Streamlit's own bar is almost invisible on a white card)."""
    pct = round(max(0.0, min(1.0, share)) * 100)
    return ('<div style="background:#C9D9E2;border-radius:6px;height:10px;margin:2px 0 8px 0">'
            f'<div style="background:#2C5D6E;border-radius:6px;height:10px;width:{pct}%"></div></div>')


def review_card(summary):
    st.caption("Your review")
    n = summary["needs"]
    st.markdown(f"### :{'orange' if n else 'green'}[{n}] {'figure needs' if n == 1 else 'figures need'} a decision")
    decided, total = summary["approved"], summary["approved"] + n
    if total:
        st.markdown(f"**{decided} of {total}** decided")
    st.markdown(bar(summary["progress"]), unsafe_allow_html=True)
    st.caption(summary["line"])


def totals_row(claims, before):
    sites = site_cards(review.totals_cards(claims, before))
    columns = st.columns([1] * len(sites) + [0.78])
    for n, (column, (energy, scope2)) in enumerate(zip(columns, sites)):
        with column:
            with st.container(border=True, height=HEIGHT_TOTALS, key=f"tot_{n}"):
                total_card(energy)
                if scope2:
                    scope2_part(scope2)
    with columns[-1]:
        with st.container(border=True, height=HEIGHT_TOTALS, key="tot_review"):
            review_card(review.summary(claims))
    if not sites:
        st.caption("No totals yet. Run compute_totals.py (see the README).")


# --- step 1: pick a figure ---------------------------------------------------------------------------------------------

def pick_list(claims, needs, state, approved):
    """Search, filter and the list. Returns the figures shown and the one selected."""
    st.markdown(":blue[**STEP 1 · PICK A FIGURE**]")
    query = st.text_input("Search", key="query", label_visibility="collapsed",
                          placeholder="Search, e.g. “site a march”")
    st.session_state.setdefault("filter", "needs")
    labels = {"needs": f"Needs a decision ({len(needs)})", "all": f"All figures ({len(claims)})"}
    chosen = st.segmented_control("Show", list(labels), format_func=labels.get, key="filter",
                                  label_visibility="collapsed", width="stretch") or "needs"
    if query.strip():
        found = review.search(claims, query)
        shown = found.claims
        st.caption(f"{len(shown)} figures matching “{query}”")
        if found.understood:
            st.caption("Understood as: " + " · ".join(found.understood))
        if found.unmatched:
            st.caption("Nothing matched: " + ", ".join(found.unmatched) + ". Showing the rest.")
    elif chosen == "all":
        shown = review.queue(claims, only_attention=False)
        st.caption(f"{len(shown)} figures")
    else:
        shown = needs
        st.caption(f"{len(shown)} to decide · start with the first")

    ids = [c.id for c in shown]
    selected = st.session_state.get("selected")
    if selected not in ids:
        selected = ids[0] if ids else None
    st.session_state["selected"] = selected
    if not shown:
        st.markdown("No figure matches. Try other words or **All figures**.")
    for n, c in enumerate(shown):
        row = review.list_row(claims, c, state[c.id], approved)
        chosen_row = c.id == selected
        with st.container(border=True, key="selrow" if chosen_row else f"row_{n}"):
            text, action = st.columns([2.3, 1], vertical_alignment="center")
            with text:
                st.markdown(badge(row["state"]))
                st.caption(row["meta"])
                st.markdown(f"**{row['title']}**")
                st.caption(row["note"])
            with action:
                if chosen_row:
                    st.markdown(":blue[**Selected**]")
                else:
                    st.button("Review →", key=f"pick_{n}", type="tertiary", on_click=pick, args=(c.id,))
    return shown, selected


# --- the figure strip, step 2 and step 3 ---------------------------------------------------------------------------

def figure_strip(claims, c, state, approved):
    problem, todo, extras = review.explain(claims, c, state)
    value = review.fmt_total(c.value, c.unit) if c.type == "computed" else review.fmt_value(c.value, c.unit)
    with st.container(border=True, height=HEIGHT_STRIP, key="strip"):
        left, right = st.columns([0.4, 0.6])
        with left:
            st.caption(review.describe(c))
            st.markdown(f"### {value}")
            st.markdown(badge(state))
        with right:
            if state == "needs":
                also = ("\n\nAlso: " + " ".join(extras)) if extras else ""
                st.warning(f"**What’s wrong**\n\n**{problem}**\n\n{todo}{also}")
            elif state == "approved":
                a = approved.get(c.id)
                if a:
                    st.success(f"**Approved by {a['who']} at {review.fmt_clock(a['at'])}.**\n\nReason: {review.md_escape(a['reason'])}")
                else:
                    st.success("**Approved by a person.**")
            elif state == "left_out":
                st.info(f"**Left out**\n\n{problem} {todo}")
            else:
                st.info(f"**Checks**\n\n{problem}")
        if review.feeds(c):
            st.markdown(review.feeds(c))


def evidence(claims, c):
    st.markdown(":blue[**STEP 2 · CHECK THE EVIDENCE**]")
    if c.type == "fact":
        st.caption(f"Quote on **page {c.page}** of `{Path(c.source_file).name}`")
        st.markdown(review.quote_markdown(c))
        png, note = review.render_page(BASE / c.source_file, c.page, c.quote, resolution=120)
        if png:
            st.image(png)
        st.caption(note or "The outlined line is where the figure was read.")
    elif c.quantity == "total_energy":
        st.markdown("This total is **added up by code** from the monthly figures below. It is not read from a document.")
        rows = [{k: r[k] for k in ("Month", "kWh", "Status", "Source")} for r in review.month_rows(claims, c)]
        st.dataframe(rows, hide_index=True)                  # Status before Source: a long file name may be cut off
    else:
        st.markdown("This figure is **computed by code** from other figures. It is not read from a document.")


def approve_form(con, c, who, year, shown_ids, advance):
    ready = bool(who.strip())
    with st.form(f"approve_{c.id}", border=False):
        reason = st.text_area("Reason (required, goes to the log)", key=f"reason_{c.id}", height=96,
                              placeholder="e.g. Checked the figure against the invoice page.")
        total = c.type == "computed" and c.quantity == "total_energy" and bool(c.flags)
        n = sum(x["kind"] in ("counted", "approved") for x in review.months(ledger.all_claims(con), c)) if total else 0
        label = f"Approve the total as {n} of 12 months" if total else "Approve this figure"
        go = st.form_submit_button(label, type="primary", width="stretch", disabled=not ready)
        st.caption("Write a reason, then approve. " + f"Logged as {who.strip()} with today’s date and time."
                   if ready else "Type your name in the sidebar first.")
    if go:
        if not reason.strip():
            st.error("Write a reason to approve.")
        else:
            record(con, c, "Approved", lambda: review.approve(con, BASE, c.id, who, reason), year, shown_ids, advance)


def correct_form(con, c, who, year, shown_ids, advance):
    with st.form(f"correct_{c.id}", border=False):
        st.caption("Use this when the figure was read wrongly. The quote must appear on that page.")
        units = review.allowed_units(c)
        value_col, unit_col, page_col = st.columns([1.4, 0.8, 0.6])
        with value_col:
            value = st.number_input("Value", value=float(c.value), format="%.5f", key=f"v-{c.id}")
        with unit_col:
            unit = st.selectbox("Unit", units, index=units.index(c.unit), key=f"u-{c.id}")
        with page_col:
            page = st.number_input("Page", value=int(c.page), min_value=1, step=1, key=f"p-{c.id}")
        quote = st.text_input("Quote from the page", value=c.quote, key=f"q-{c.id}")
        why = st.text_area("Why are you correcting it? (required)", key=f"w-{c.id}", height=96,
                           placeholder="e.g. The model read the transfer line, not the energy line.")
        go = st.form_submit_button("Save correction", type="primary", width="stretch", disabled=not who.strip())
        st.caption("Type your name in the sidebar first." if not who.strip() else
                   f"Logged as {who.strip()} with today’s date and time.")
    if go:
        changes = {"value": float(value), "unit": unit, "page": int(page), "quote": quote}
        record(con, c, "Correction saved", lambda: review.correct(con, BASE, c.id, changes, who, why), year,
               shown_ids, advance)


def record(con, c, what, action, year, shown_ids, advance):
    """Do the decision, remember what to tell the reviewer after the reload, and move to the next figure."""
    before = review.snapshot(ledger.all_claims(con))
    try:
        got = action()
    except ValueError as e:
        st.error(str(e))
        return
    after = ledger.all_claims(con)
    st.session_state["before"] = before
    st.session_state["message"] = review.decision_message(what, got, before, review.in_year(after, year))
    if advance:
        nxt = review.pick_next(shown_ids, c.id, [x.id for x in review.queue(review.in_year(after, year))])
        st.session_state["selected"] = nxt
    st.rerun()


def suggestion_box(claims, c, state, who):
    """The suggestions (rule-based) for this figure, built by review.suggestions at render time. Shown only: nothing
    here is stored, sent to a decision, kept in session state or used to fill a form, and no widget has a key."""
    found = review.suggestions(claims, c, state)
    if not found:
        return
    st.caption(review.SUGGESTION_LABEL)
    for s in found:
        for line in s.lines:
            st.markdown(review.md_escape(line))
        if s.missing:
            # The supplier name is typed here and used only in the template below. No key: it is not put in
            # st.session_state, and the placeholder names the site so a name typed for one site does not carry over.
            with st.expander("Supplier request (not saved)"):
                supplier = st.text_input("Supplier name (not saved)", placeholder=f"Supplier for {c.site}")
                st.code(review.supplier_request(c.site, c.period, list(s.missing), supplier, who), language=None,
                        wrap_lines=True)


def decide(con, claims, edits, c, state, who, year, shown_ids, advance):
    st.markdown(":blue[**STEP 3 · DECIDE**]")
    suggestion_box(claims, c, state, who)
    if state == "left_out":
        st.info("Left out by a person: the other copy of this figure was approved, so this one does not count.")
    else:
        labels = {"approve": "Approve as it is" if state == "needs" else "Keep as it is", "correct": "Correct it"}
        mode = st.segmented_control("Decision", list(labels), format_func=labels.get, default="approve",
                                    key=f"mode_{c.id}", label_visibility="collapsed", width="stretch") or "approve"
        if mode == "correct":
            if c.type == "computed":
                st.info("Totals are added up by code, so they can’t be typed in. Correct the monthly figures instead, "
                        "or upload the missing invoice and re-run the checks.")
            else:
                correct_form(con, c, who, year, shown_ids, advance)
        elif state == "needs":
            approve_form(con, c, who, year, shown_ids, advance)
        elif state == "approved":
            st.info("Already approved. It counts towards the total.")
        else:
            st.info("Nothing to decide: the checks found no problem. This figure counts towards the total.")
    timeline = review.timeline(edits, c)
    with st.expander(f"History ({len(timeline)})"):
        for e in timeline:
            st.markdown(f"`{e['when']}` {review.md_escape(e['what'])}")
    with st.expander("Technical detail"):
        st.code("\n".join(f"{k:<12} {v}" for k, v in review.tech_rows(c, BASE)), language=None)


# --- nothing left to decide -------------------------------------------------------------------------------------------

def empty_state(claims, everything, edits, year):
    summary = review.summary(claims)
    energy = [card for card in review.totals_cards(claims) if card["count_text"]]
    complete = bool(energy) and all(card["count"] == 12 for card in energy)
    with st.container(border=True):
        _, middle, _ = st.columns([1, 3, 1])
        with middle:
            st.markdown("## :green[✓] Nothing needs a decision." + (" All months are counted." if complete else ""))
            st.markdown((f"All sites have 12 of 12 months for {year}. " if complete else
                         "Some months have no invoice and were approved as incomplete. See the totals above. ") +
                        f"{summary['approved']} figures were approved by a person and {summary['checked']} were checked "
                        f"by code. Every decision is in the audit log.")
            first, second, third = st.columns(3)
            with first:
                st.button("Show all figures", on_click=show_all, width="stretch")
            with second:
                st.download_button(f"Download the {year} figures (CSV)", data=review.figures_csv(claims),
                                   file_name=f"figures-{year}.csv", mime="text/csv", type="primary", width="stretch")
            with third:
                if year:                                    # no year only when the ledger has no figures at all
                    st.download_button("Download figures (JSON)",
                                       data=export_json.to_bytes(export_json.figures_json(everything, edits, year)),
                                       file_name=f"figures-{year}.json", mime="application/json", width="stretch")
        rows = review.audit_rows(edits, claims)[:6]
        if rows:
            st.markdown("**Latest decisions in the audit log**")
            st.dataframe([{k: r[k] for k in ("When", "Who", "Figure", "Decision", "Reason")} for r in rows], hide_index=True)


# --- the page ------------------------------------------------------------------------------------------------------------

def main():
    st.set_page_config(page_title="Supplier sustainability ledger: review", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)

    if not LEDGER.exists():
        st.error(f"{LEDGER} not found. Create it with load_curator.py and compute_totals.py first (see the README).")
        return
    con = ledger.connect(LEDGER)
    if "refreshed" not in st.session_state:
        review.refresh(con, BASE)
        st.session_state["refreshed"] = True
    everything = ledger.all_claims(con)
    edits = ledger.edit_log(con)

    who, year = sidebar(con, everything, edits)
    claims = review.in_year(everything, year) if year else everything
    message = st.session_state.pop("message", None)
    before = st.session_state.pop("before", None)

    header(claims, year, message)
    totals_row(claims, before)

    state = review.states(claims)
    approved = review.approvals(edits, everything)
    needs = review.queue(claims)
    if not needs and (st.session_state.get("filter") or "needs") == "needs" and not st.session_state.get("query", "").strip():
        empty_state(claims, everything, edits, year)
        return

    left, right = st.columns([0.32, 0.68])
    with left:
        with st.container(border=True, height=HEIGHT_LIST, key="list"):
            shown, selected = pick_list(claims, needs, state, approved)
    with right:
        if selected is None:
            st.info("Pick a figure on the left to see its evidence.")
            return
        c = next(x for x in claims if x.id == selected)
        advance = (st.session_state.get("filter") or "needs") == "needs" and not st.session_state.get("query", "").strip()
        shown_ids = [x.id for x in shown]
        figure_strip(claims, c, state[c.id], approved)
        evidence_col, decide_col = st.columns([1.12, 1])
        with evidence_col:
            with st.container(border=True, height=HEIGHT_PANEL, key="panel_evidence"):
                evidence(claims, c)
        with decide_col:
            with st.container(border=True, height=HEIGHT_PANEL, key="panel_decide"):
                decide(con, claims, edits, c, state[c.id], who, year, shown_ids, advance)


main()

"""Logic behind the review screen (src/app.py). No Streamlit in here, so it is tested without a browser.

The reviewer works through the claims that need attention, sees each one beside its source page with the quote
highlighted, and either approves it as it is or corrects it. Every approval and correction goes through
ledger.approve / ledger.edit, so it is logged with who, when and why. After each action the computed claims
(yearly totals, Scope 2) are rebuilt and every check is run again, so what the screen shows is always current.

How a month with several claims gets resolved: approve exactly one of them. That one counts toward the total;
the others stay in the ledger, flagged, and are not counted (see totals.choose).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import checks
import domain_checks
import ledger
import numfmt
import sources
import totals
from claims import QUANTITIES, Claim, Flag
from load_curator import parse_amount

QUANTITY_LABEL = {
    "electricity_consumed": "consumption",
    "invoice_total_eur": "invoice total",
    "total_energy": "total energy",
    "grid_emission_factor": "emission factor",
    "scope2_location_based": "Scope 2",
}


def needs_attention(c: Claim) -> bool:
    """True until a person has decided. A person-approved claim keeps its flags on record but is no longer work to do."""
    return c.status != "person-approved" and (c.status == "open" or bool(c.flags))


_COPY_MARKER = re.compile(r"^(.*) \((\d{1,3})\)(\.[^./\\ ]+)?$")     # 'March (1).pdf': a browser's second copy


def file_order(path: str | None) -> tuple[str, int]:
    """Sort key for a source file: a name whose only difference is a copy marker ' (n)' before the extension sorts
    right after its original ('03.pdf', then '03 (1).pdf'), not before it as plain text order would put it. This is
    order only: it says nothing about which copy is right, and the reviewer still decides."""
    m = _COPY_MARKER.match(path or "")
    return (m[1] + (m[3] or ""), int(m[2])) if m else (path or "", 0)


def queue(claims: list[Claim], only_attention: bool = True) -> list[Claim]:
    """Claims in review order: open before the rest, facts before the figures computed from them, then by site,
    period, quantity and file (an original before its copy). With only_attention, just those that still need a
    person's decision."""
    st = states(claims)
    shown = [c for c in claims if st[c.id] == "needs"] if only_attention else list(claims)
    return sorted(shown, key=lambda c: (c.status != "open", c.type == "computed", c.site or "", c.period, c.quantity,
                                        file_order(c.source_file), c.id))


def label(c: Claim) -> str:
    flags = f" - {len(c.flags)} flag{'s' if len(c.flags) != 1 else ''}" if c.flags else ""
    src = f" - {Path(c.source_file).name}" if c.source_file and c.type == "fact" else ""
    return f"{c.site or '-'} {c.period} {QUANTITY_LABEL.get(c.quantity, c.quantity)}: {c.value:.10g} {c.unit} [{c.status}]{flags}{src}"


def others_for_month(claims: list[Claim], c: Claim) -> list[Claim]:
    """The other facts for the same site, month and quantity: the duplicate, or the invoice's other line."""
    if c.type != "fact":
        return []
    return [x for x in claims if x.type == "fact" and x.id != c.id and (x.site, x.period, x.quantity) == (c.site, c.period, c.quantity)]


def counts(claims: list[Claim]) -> dict[str, int]:
    status = Counter(c.status for c in claims)
    st = Counter(states(claims).values())
    return {"claims": len(claims), "need attention": st["needs"], "left out": st["left_out"],
            **{s: status.get(s, 0) for s in ("open", "code-checked", "judge-approved", "person-approved")}}


def totals_rows(claims: list[Claim]) -> list[dict]:
    """One row per computed claim, for the totals table."""
    return [{"site": c.site, "year": c.period, "figure": QUANTITY_LABEL.get(c.quantity, c.quantity),
             "value": f"{c.value:.10g} {c.unit}", "status": c.status,
             "flags": "; ".join(f.code for f in c.flags)}
            for c in sorted((x for x in claims if x.type == "computed"), key=lambda x: (x.site or "", x.period, x.quantity != "total_energy", x.quantity))]


def set_findings(claims: list[Claim]) -> list[str]:
    return [f.detail for f in domain_checks.findings(claims)]


def allowed_units(c: Claim) -> tuple[str, ...]:
    return QUANTITIES[c.quantity][0]


# --- plain wording, labels and totals cards (what the screen says) ------------------------------------------------

STATUS_PLAIN = {
    "open": "Needs a decision",
    "code-checked": "Checked by code",
    "judge-approved": "Approved by a checking model",
    "person-approved": "Approved by a person",
}

METHOD_PLAIN = {
    "extracted": "Read from the document by a model",
    "manual": "Entered by a person",
    "computed": "Computed by code",
    "reference": "Taken from a published reference",
}

QUANTITY_PLAIN = {
    "electricity_consumed": "Electricity used",
    "invoice_total_eur": "Invoice total",
    "total_energy": "Total electricity",
    "grid_emission_factor": "Grid emission factor",
    "scope2_location_based": "Scope 2 emissions",
}

# What the tool is mapping, in sustainability-reporting terms (shown at the top of the screen), and for each kind of
# figure what it feeds. VSME B3 is the "energy and greenhouse gas emissions" disclosure of the EU's voluntary SME
# reporting standard: total energy in MWh (with the electricity part) and Scope 2 location-based emissions.
CONTEXT = ("Turns electricity invoices into the figures a sustainability report asks for: energy used (MWh) and "
           "location-based Scope 2 emissions (electricity × the grid emission factor). These are the energy and "
           "greenhouse gas figures of VSME B3, the EU's voluntary reporting standard for SMEs.")


def feeds(c: Claim) -> str:
    """One plain line: what this figure is used for in the sustainability report (or that it is not used)."""
    site = c.site or "the site"
    if c.quantity == "electricity_consumed":
        return f"Feeds: {site} total electricity (MWh), and from that its Scope 2 emissions."
    if c.quantity == "invoice_total_eur":
        return "Not part of the totals: euro amounts are kept as evidence, not as sustainability figures."
    if c.quantity == "total_energy":
        return f"Reported as: electricity used by {site} in {c.period} (MWh, VSME B3). Feeds its Scope 2 emissions."
    if c.quantity == "scope2_location_based":
        return (f"Reported as: location-based Scope 2 emissions of {site} in {c.period} = total electricity × grid emission "
                "factor. CO2 only: the factor does not cover other greenhouse gases, which VSME reports as CO2e.")
    if c.quantity == "grid_emission_factor":
        return ("Turns MWh into Scope 2 emissions. An assumption with a source, not read from an invoice. "
                "It is a CO2 factor, so the result is CO2 only.")
    return ""


# flag code -> (short phrase for lists, one plain sentence). The technical detail the check wrote is shown beneath.
FLAG_PLAIN = {
    "duplicate_invoice": ("same figure in another file", "The same figure was read from more than one file."),
    "estimated_reading": ("estimated reading", "The invoice says this reading is an estimate, not a meter reading."),
    "implausible_magnitude": ("unusual size", "This figure is far from the site's other months. It may be a wrong unit or a misread number."),
    "unit_conflict": ("units disagree", "The same invoice gives different units for this figure."),
    "value_conflict": ("values disagree", "The same invoice gives different values for this figure."),
    "quote_not_found": ("quote not on page", "The quoted text was not found on that page."),
    "quote_ambiguous": ("quote appears twice", "The quoted text appears more than once on the page, so it is unclear which line it is."),
    "value_not_in_quote": ("value not in quote", "The number does not appear in the quoted text."),
    "unit_not_in_quote": ("unit not in quote", "The unit does not appear in the quoted text."),
    "page_out_of_range": ("page missing", "The page number is outside the document."),
    "source_missing": ("file missing", "The source file could not be found."),
    "month_missing": ("month missing", "There is no invoice figure for at least one month, so the total covers fewer than 12."),
    "month_unresolved": ("month undecided", "At least one month is not counted yet. A person must approve exactly one figure for it."),
    "input_open": ("input undecided", "Some figures this is computed from are still open."),
    "input_missing": ("input missing", "A figure this is computed from no longer exists."),
}

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


def flag_short(code: str) -> str:
    return FLAG_PLAIN.get(code, (code.replace("_", " "), ""))[0]


def flag_sentence(code: str) -> str:
    return FLAG_PLAIN.get(code, ("", f"The check '{code}' raised a flag."))[1]


def fmt_value(v: float, unit: str = "") -> str:
    """47453.27 -> '47 453.27 kWh'. Up to 5 decimals, no trailing zeros, so nothing is rounded away on screen."""
    s = f"{v:,.5f}".rstrip("0").rstrip(".").replace(",", " ")
    return f"{s} {unit}".strip()


def period_label(period: str | None) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})", period or "")
    if m and 1 <= int(m[2]) <= 12:
        return f"{MONTHS[int(m[2]) - 1]} {m[1]}"
    return period or "-"


def describe(c: Claim) -> str:
    """'Electricity used - Site A - March 2025'"""
    return f"{QUANTITY_PLAIN.get(c.quantity, c.quantity)} · {c.site or 'All sites'} · {period_label(c.period)}"


def provenance(c: Claim) -> str:
    return METHOD_PLAIN.get(c.method, c.method) + (f" ({c.method_detail})" if c.method_detail else "")


def marker(c: Claim) -> str:
    if c.status == "person-approved":
        return "🟢"
    return "🟠" if needs_attention(c) else "⚪"


def plain_label(c: Claim) -> str:
    """One line for a list: 'Site A · Mar 2025 · Electricity used 47 453.27 kWh · same figure in another file'."""
    issue = ", ".join(dict.fromkeys(flag_short(f.code) for f in c.flags))
    when = period_label(c.period)
    if when[0].isalpha():                                  # 'March 2025' -> 'Mar 2025'
        when = when[:3] + when[when.index(" "):]
    return (f"{marker(c)} {c.site or 'All sites'} · {when}"
            f" · {QUANTITY_PLAIN.get(c.quantity, c.quantity)} {fmt_value(c.value, c.unit)}" + (f" · {issue}" if issue else ""))


def list_labels(claims: list[Claim]) -> dict[str, str]:
    """id -> label for the list. Two claims that would read the same (a duplicate invoice) get their file name added."""
    base = {c.id: plain_label(c) for c in claims}
    seen = Counter(base.values())
    out = {}
    for c in claims:
        label_ = base[c.id]
        if seen[label_] > 1:
            label_ += f" · {Path(c.source_file).name}" if c.source_file else f" · {c.id[:6]}"
        out[c.id] = label_
    return out




# --- what the reviewer sees for each figure: state, problem, evidence, decisions ------------------------------------

# state -> (badge text, Streamlit badge colour). Never colour alone: every state has a symbol and words.
BADGE = {
    "needs": ("● Needs a decision", "orange"),
    "approved": ("✓ Approved by a person", "green"),
    "checked": ("○ Checked by code", "gray"),
    "left_out": ("– Left out by a person", "gray"),
}
SHORT_MONTHS = tuple(m[:3] for m in MONTHS)


def left_out_ids(claims: list[Claim]) -> set[str]:
    """Facts for the same site, month and quantity as one a person approved, but not approved themselves: the other
    copy of a duplicate, the second reading of a figure. Only one counts (totals.choose), so the rest are left out
    and are no longer work to do. The claims stay in the ledger, flagged, as a record."""
    groups: dict[tuple, list[Claim]] = defaultdict(list)
    for c in claims:
        if c.type == "fact":
            groups[(c.site, c.period, c.quantity)].append(c)
    out: set[str] = set()
    for g in groups.values():
        if any(c.status == "person-approved" for c in g):
            out |= {c.id for c in g if c.status != "person-approved"}
    return out


def states(claims: list[Claim]) -> dict[str, str]:
    """claim id -> 'needs' | 'approved' | 'checked' | 'left_out'."""
    gone = left_out_ids(claims)
    out = {}
    for c in claims:
        if c.id in gone:
            out[c.id] = "left_out"
        elif c.status == "person-approved":
            out[c.id] = "approved"
        elif needs_attention(c):
            out[c.id] = "needs"
        else:
            out[c.id] = "checked"
    return out


def month_name(period: str | None) -> str:
    m = re.fullmatch(r"\d{4}-(\d{2})", period or "")
    return MONTHS[int(m[1]) - 1] if m and 1 <= int(m[1]) <= 12 else (period or "-")


def years(claims: list[Claim]) -> list[str]:
    return sorted({c.period[:4] for c in claims if re.match(r"\d{4}", c.period or "")})


def in_year(claims: list[Claim], year: str) -> list[Claim]:
    return [c for c in claims if (c.period or "").startswith(year)]


def months(claims: list[Claim], total: Claim) -> list[dict]:
    """The twelve months of a total's year: counted (by code or approved by a person), waiting for a decision (a
    figure exists but is not counted), or missing (no figure at all)."""
    by_id = {c.id: c for c in claims}
    counted = {by_id[i].period: by_id[i] for i in total.inputs if i in by_id}
    present: dict[str, list[Claim]] = defaultdict(list)
    for c in claims:
        if c.type == "fact" and c.quantity == "electricity_consumed" and c.site == total.site:
            present[c.period].append(c)
    out = []
    for m in range(1, 13):
        p = f"{total.period}-{m:02d}"
        if p in counted:
            kind, claim = ("approved" if counted[p].status == "person-approved" else "counted"), counted[p]
        elif present.get(p):
            kind, claim = "waiting", sorted(present[p], key=lambda c: file_order(c.source_file))[0]
        else:
            kind, claim = "missing", None
        out.append({"m": m, "period": p, "kind": kind, "claim": claim})
    return out


def _names(ms: list[dict], kind: str) -> list[str]:
    return [MONTHS[x["m"] - 1] for x in ms if x["kind"] == kind]


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def fmt_total(v: float, unit: str = "") -> str:
    """538.73996 -> '538.74 MWh'. Totals show two decimals; the exact figure is in the technical detail."""
    return (f"{v:,.2f}".replace(",", " ") + (f" {unit}" if unit else ""))


def totals_cards(claims: list[Claim], before: dict | None = None) -> list[dict]:
    """One card per computed claim for the top of the screen. `before` is a snapshot() from before a decision; a
    total that changed since then carries a delta."""
    before = before or {}
    cards = []
    for t in sorted((x for x in claims if x.type == "computed"),
                    key=lambda x: (x.site or "", x.period, x.quantity != "total_energy", x.quantity)):
        energy = t.quantity == "total_energy"
        ms = months(claims, t) if energy else []
        counted = sum(m["kind"] in ("counted", "approved") for m in ms)
        waiting, missing = _names(ms, "waiting"), _names(ms, "missing")
        decided = t.status == "person-approved"
        if not energy:
            note, warn = ("Location-based, CO2 only" if t.quantity == "scope2_location_based" else t.notes or ""), False
        elif waiting:
            note, warn = f"{_join(waiting)} {'is' if len(waiting) == 1 else 'are'} waiting for your decision", not decided
        elif missing:
            note, warn = f"{_join(missing)} {'has' if len(missing) == 1 else 'have'} no invoice", not decided
        else:
            note, warn = "", False
        if decided and energy and counted < 12:
            badge, note = ("✓ Approved", "green"), note + " (approved by a person)"
        elif not t.flags and (not energy or counted == 12):
            badge = ("✓ Complete", "green")
        else:
            badge = BADGE["needs"]
        key = f"{t.site}|{t.quantity}"
        delta = None
        if energy and key in before and abs(t.value - before[key]["value"]) > 1e-9:
            delta = f"{t.value - before[key]['value']:+,.2f} {t.unit}".replace(",", " ")
        cards.append({
            "id": t.id, "key": key,
            "label": (f"{t.site or 'All sites'} · {t.period} total electricity" if energy
                      else f"{QUANTITY_PLAIN.get(t.quantity, t.quantity)} · {t.period}"),
            "value": fmt_total(t.value, t.unit),
            "badge": badge, "count": counted, "count_text": f"{counted} of 12 months counted" if energy else "",
            "note": note, "warn": warn, "delta": delta,
            "months": [{"label": SHORT_MONTHS[m["m"] - 1] + (" ?" if m["kind"] in ("waiting", "missing") else ""),
                        "flag": m["kind"] in ("waiting", "missing")} for m in ms],
        })
    return cards


def summary(claims: list[Claim]) -> dict:
    """The 'Your review' card: how many figures still need a decision, and how far along the review is."""
    n = Counter(states(claims).values())
    done, todo = n["approved"], n["needs"]
    line = f"{done} approved by a person · {n['checked']} checked by code" + (f" · {n['left_out']} left out" if n["left_out"] else "")
    return {"needs": todo, "approved": done, "checked": n["checked"], "left_out": n["left_out"],
            "progress": done / (done + todo) if done + todo else 1.0, "line": line}


def snapshot(claims: list[Claim]) -> dict:
    """The yearly electricity totals as they are now, to compare after a decision."""
    return {f"{c.site}|{c.quantity}": {"value": c.value, "unit": c.unit, "count": len(c.inputs), "site": c.site}
            for c in claims if c.type == "computed" and c.quantity == "total_energy"}


def decision_message(what: str, c: Claim, before: dict, claims: list[Claim]) -> tuple[str, str]:
    """The two lines shown after a decision: what was logged, and what it did to the totals. `c` is the claim as
    it is after the decision."""
    value = fmt_total(c.value, c.unit) if c.type == "computed" else fmt_value(c.value, c.unit)
    head = (f"{what} and written to the log: {c.site or 'All sites'} · {period_label(c.period)} · "
            f"{QUANTITY_PLAIN.get(c.quantity, c.quantity)} {value}.")
    parts = []
    for key, now in snapshot(claims).items():
        was = before.get(key)
        if was and (abs(was["value"] - now["value"]) > 1e-9 or was["count"] != now["count"]):
            parts.append(f"{now['site']} total: {fmt_total(was['value'])} → {fmt_total(now['value'], now['unit'])}, "
                         f"now {now['count']} of 12 months counted.")
    if not parts and c.type == "computed" and c.quantity == "total_energy":
        parts.append(f"{c.site} total approved as {len(c.inputs)} of 12 months. The number stays the same.")
    elif not parts:
        parts.append("Totals unchanged: euro amounts are not part of the electricity totals."
                     if c.quantity == "invoice_total_eur" else "Totals unchanged.")
    return head, " ".join(parts)


def pick_next(before_ids: list[str], current: str, after_ids: list[str]) -> str | None:
    """After a decision, the next figure that still needs one: the next in the list, else the first."""
    keep = set(after_ids)
    if current in before_ids:
        for i in before_ids[before_ids.index(current) + 1:]:
            if i in keep:
                return i
    return after_ids[0] if after_ids else None


# --- problem and what to do, in one sentence each ------------------------------------------------------------------

# code -> (what is wrong, what to do). Duplicates, magnitude and the month flags are written in explain() because
# they name the month, the site or the figure.
FLAG_TEXT = {
    "estimated_reading": ("The invoice says this reading is an estimate, not a meter reading.",
                          "If a later invoice confirms it, approve it and say so in the reason. Otherwise correct it."),
    "quote_ambiguous": ("The number appears on more than one line of the page, so it is unclear which line it was read from.",
                        "Look at the outlined lines. If the electricity line is one of them, approve it; otherwise correct it."),
    "unit_conflict": ("The same invoice gives different units for this figure.",
                      "Check the page and correct the unit if it was read wrongly."),
    "value_conflict": ("The same invoice gives different values for this figure.",
                       "Check the page and correct the value if it was read wrongly."),
    "quote_not_found": ("The quoted text was not found on that page.",
                        "Correct the page or the quote so that it matches the invoice."),
    "value_not_in_quote": ("The number does not appear in the quoted text.",
                           "Correct the value or the quote so that they agree."),
    "unit_not_in_quote": ("The unit does not appear in the quoted text.",
                          "Correct the unit or the quote so that they agree."),
    "page_out_of_range": ("The page number is outside the document.", "Correct the page number."),
    "source_missing": ("The source file could not be found.", "Put the file back where the ledger expects it, then re-run the checks."),
    "input_open": ("Some figures this is computed from are still open.", "Decide those figures first; the total follows."),
    "input_missing": ("A figure this is computed from no longer exists.", "Re-run the checks and totals."),
}


def _problem(claims: list[Claim], c: Claim, flag) -> tuple[str, str]:
    """(what is wrong, what to do) for one flag of one claim."""
    code = flag.code
    mon, site = month_name(c.period), c.site or "this site"
    ms = months(claims, c) if c.type == "computed" and c.quantity == "total_energy" else []
    if code == "duplicate_invoice" and c.quantity == "invoice_total_eur":
        return ("The same invoice total appears in two files, so it may be one invoice uploaded twice.",
                f"Approve exactly one of the two {mon} invoice totals; the other is then left out. "
                f"Euro amounts do not change the electricity totals.")
    if code == "duplicate_invoice":
        copies = [x for x in others_for_month(claims, c)
                  if (x.value, x.unit) == (c.value, c.unit) and x.source_file != c.source_file]
        if not copies:
            return (f"The same {mon} figure was read from more than one file, so it may be one invoice saved more than once.",
                    f"Approving one of them leaves the others out of the totals, and {mon} then counts towards the {site} "
                    "total. Check the file name in Step 2 before you approve.")
        files = [Path(x.source_file).name for x in sorted([c, *copies], key=lambda x: file_order(x.source_file))]
        n, times = ("two", "twice") if len(files) == 2 else (str(len(files)), "more than once")
        return (f"The same {mon} figure was read from {n} files, so it may be one invoice saved {times}.",
                f"The files are {_join(files)}. "
                f"This figure was read from {Path(c.source_file).name}. "
                f"Approving one of them leaves the other{'' if len(files) == 2 else 's'} out of the totals, and {mon} "
                f"then counts towards the {site} total. Check the file name in Step 2 before you approve.")
    if code == "implausible_magnitude":
        fit = re.search(r"read as (.+?) it would fit", flag.detail)
        return ("This figure is far from the site's other months, so it may be a wrong unit or a misread number.",
                (f"Reading it as {fit[1]} would fit the other months. " if fit else "") +
                "If the unit or number was read wrongly, use Correct it; if it is right, approve it and say why.")
    if code == "month_missing" and ms:
        gone, n = _names(ms, "missing"), sum(x["kind"] in ("counted", "approved") for x in ms)
        return (f"No invoice was found for {_join(gone)}, so this total covers only {n} of 12 months.",
                f"Upload the missing invoice and re-run the checks, or approve the total as {n} of 12 months and say why.")
    if code == "month_unresolved" and ms:
        wait = _names(ms, "waiting")
        return (f"{_join(wait)} {'is' if len(wait) == 1 else 'are'} waiting for a decision, so this total leaves "
                f"{'it' if len(wait) == 1 else 'them'} out.",
                "Decide that month's figure (approve exactly one), and the total updates." if len(wait) == 1 else
                "Decide each month's figure (approve exactly one per month), and the total updates.")
    return FLAG_TEXT.get(code, (flag_sentence(code), "Look at the evidence, then approve or correct it."))


def explain(claims: list[Claim], c: Claim, state: str) -> tuple[str, str, list[str]]:
    """(what is wrong, what to do, other things the checks found). For 'needs' it is built from the flags."""
    if state == "left_out":
        return ("Left out: the other copy of this figure was approved.", "It does not count towards any total.", [])
    if state in ("checked", "approved") and not c.flags:
        return ("No problems found by the checks.", "Nothing to decide. You can still correct it if it was read wrongly.", [])
    if not c.flags:
        return ("This figure has not been checked yet.", "Re-run the checks, or approve it after looking at the evidence.", [])
    problem, todo = _problem(claims, c, c.flags[0])
    return problem, todo, [_problem(claims, c, f)[0] for f in c.flags[1:]]


# --- suggestions (rule-based): plain text built by code at render time, never stored, exported or used as a default --

@dataclass(frozen=True)
class Suggestion:
    code: str                          # the flag code it answers
    lines: tuple[str, ...]             # plain text, built by code from the claim's own fields
    missing: tuple[str, ...] = ()      # periods with no invoice (month_missing only)


SUGGESTION_LABEL = "Suggestion (rule-based)"

# The detail texts the checks write (checks.check_fact). A suggestion reads its numbers from these; when a detail
# does not match, that flag gets no suggestion. tests/test_suggestions.py pins them against the real checks.
SOURCE_MISSING_DETAIL = re.compile(r"^(?P<file>.+) not found$")
PAGE_OUT_OF_RANGE_DETAIL = re.compile(r"^p\.(?P<page>\d+) but (?P<file>.+) has (?P<n>\d+) pages$")
QUOTE_NOT_FOUND_DETAIL = re.compile(r"^quote not on p\.(?P<page>\d+) \((?:found on (?P<pages>p\.\d+(?:, p\.\d+)*)"
                                    r"|(?P<nowhere>found nowhere in the file))\): ")
QUOTE_AMBIGUOUS_DETAIL = re.compile(r"^quote appears (?P<n>\d+) times on p\.(?P<page>\d+), "
                                    r"so a reviewer cannot tell which line it is: ")
# ...and the ones domain_checks.claim_flags writes.
UNIT_CONFLICT_DETAIL = re.compile(r"^(?P<file>.+) gives different units for the same figure \((?P<where>.+)\)$")
VALUE_CONFLICT_DETAIL = re.compile(r"^(?P<file>.+) gives different values for the same figure \((?P<where>.+)\)$")
IMPLAUSIBLE_MAGNITUDE_DETAIL = re.compile(r"^\S+ \S+ = [\d ]+ kWh, (?P<ratio>[\d,]+) times (?P<site>.+)'s median month "
                                          r"\((?P<med>[\d ]+) kWh\)(?:; read as .+ kWh it would fit)?$")
# ...and checks.check_computed: the open inputs' ids, separated by ", ".
INPUT_OPEN_DETAIL = re.compile(r"^inputs still open: (?P<ids>.+)$")


def _suggest_source_missing(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    if not SOURCE_MISSING_DETAIL.match(flag.detail) or not c.source_file:
        return None
    return (f"The ledger expects the file at {c.source_file}.",)


def _suggest_page_out_of_range(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    m = PAGE_OUT_OF_RANGE_DETAIL.match(flag.detail)
    return (f"The file has {m['n']} pages; this figure cites page {m['page']}.",) if m else None


def _suggest_quote_not_found(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    m = QUOTE_NOT_FOUND_DETAIL.match(flag.detail)
    if not m:
        return None
    if m["nowhere"]:
        return ("The quote is not in the file's text. Compare it with the page shown in Step 2.",)
    pages = re.findall(r"p\.(\d+)", m["pages"])
    if len(pages) == 1:
        return (f"The quote was found on page {pages[0]} of the same file. If that is the line, the page may need "
                f"correcting to {pages[0]}.",)
    return (f"The quote was found on pages {', '.join(pages)} of the same file; none of them is the cited page "
            f"{m['page']}.",)


def _suggest_quote_ambiguous(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    m = QUOTE_AMBIGUOUS_DETAIL.match(flag.detail)
    if not m:
        return None
    return (f"The quote matches {m['n']} lines on page {m['page']}. A longer quote that includes the line's label "
            f"may match only one.",)


def _quote_amount(c: Claim) -> str | None:
    """The last amount with a unit in the quote, as load_curator reads it, formatted like other figures; None if none."""
    found = parse_amount(c.quote) if c.quote else None
    return fmt_value(*found) if found else None


def _suggest_value_not_in_quote(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    amount = _quote_amount(c)
    if amount is None:
        return None
    return (f"The last number with a unit in the quote is {amount}; the figure is {fmt_value(c.value, c.unit)}.",)


def _suggest_unit_not_in_quote(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    amount = _quote_amount(c)
    if amount is None:
        return None
    return (f"The last amount with a unit in the quote is {amount}; the figure's unit is {c.unit}.",)


def _suggest_unit_conflict(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    m = UNIT_CONFLICT_DETAIL.match(flag.detail)
    if not m:
        return None
    return (f"The invoice gives the same figure in different units: {m['where']}. Compare those lines on the invoice.",)


def _suggest_value_conflict(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    m = VALUE_CONFLICT_DETAIL.match(flag.detail)
    if not m:
        return None
    return (f"The invoice gives the same figure with different values: {m['where']}. Compare those lines on the invoice.",)


def _suggest_implausible_magnitude(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    """Only the ratio and the median: the "read as ... kWh" part is already in _problem's what-to-do text. The check
    rounds the ratio to a whole number, so a figure far below the median reads "0 times": no suggestion then."""
    m = IMPLAUSIBLE_MAGNITUDE_DETAIL.match(flag.detail)
    if not m or int(m["ratio"].replace(",", "")) == 0:
        return None
    return (f"This figure is {m['ratio']} times {m['site']}'s median month ({m['med']} kWh).",)


def _suggest_input_open(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    """The open inputs the flag names, in its order, described in plain words. Ids not in `claims` are skipped."""
    m = INPUT_OPEN_DETAIL.match(flag.detail)
    if not m:
        return None
    by_id = {x.id: x for x in claims}
    found = [by_id[i] for i in m["ids"].split(", ") if i in by_id]
    if not found:
        return None
    return (f"Decide these first: {'; '.join(describe(x) for x in found)}.",)


def _suggest_month_unresolved(claims: list[Claim], c: Claim, flag: Flag) -> tuple[str, ...] | None:
    """The total's waiting months with the counting rule's own reason, worked out from `claims` the same way
    totals.total_flags does (this site, months of this year)."""
    if c.type != "computed" or c.quantity != "total_energy":
        return None
    _, unresolved = totals.choose(claims)
    waiting = sorted((p, why) for (s, p), why in unresolved.items() if s == c.site and p.startswith(c.period))
    if not waiting:
        return None
    return ("These months are not counted until a person decides:", *(f"{month_name(p)}: {why}" for p, why in waiting))


# flag code -> rule. A flag whose code is not here gets no suggestion. duplicate_invoice, estimated_reading and
# input_missing have none on purpose (tests/test_suggestions.py says why).
_SUGGEST: dict[str, Callable[[list[Claim], Claim, Flag], tuple[str, ...] | None]] = {
    "source_missing": _suggest_source_missing,
    "page_out_of_range": _suggest_page_out_of_range,
    "quote_not_found": _suggest_quote_not_found,
    "quote_ambiguous": _suggest_quote_ambiguous,
    "value_not_in_quote": _suggest_value_not_in_quote,
    "unit_not_in_quote": _suggest_unit_not_in_quote,
    "unit_conflict": _suggest_unit_conflict,
    "value_conflict": _suggest_value_conflict,
    "implausible_magnitude": _suggest_implausible_magnitude,
    "input_open": _suggest_input_open,
    "month_unresolved": _suggest_month_unresolved,
}


def suggestions(claims: list[Claim], c: Claim, state: str) -> list[Suggestion]:
    """Suggestions for one figure, built by rules from its flags. Pure: it reads only its arguments, writes nothing
    and calls no model. Nothing it returns is stored in the ledger, exported or used to fill a form.

    Only a figure that needs a decision gets suggestions: one per flag that has a rule and whose detail the rule can
    read, in flag order. Other flags are skipped."""
    if state != "needs":
        return []
    out = []
    for flag in c.flags:
        if flag.code == "month_missing":                 # returns data (the missing periods) as well as a line
            missing = _missing_month_suggestion(claims, c)
            if missing:
                out.append(missing)
            continue
        rule = _SUGGEST.get(flag.code)
        lines = rule(claims, c, flag) if rule else None
        if lines:
            out.append(Suggestion(code=flag.code, lines=lines))
    return out


def _missing_month_suggestion(claims: list[Claim], c: Claim) -> Suggestion | None:
    """For a yearly total: the months with no invoice figure at all, from months() (not from the flag's detail)."""
    if c.type != "computed" or c.quantity != "total_energy":
        return None
    gone = [m["period"] for m in months(claims, c) if m["kind"] == "missing"]
    if not gone:
        return None
    return Suggestion(code="month_missing", missing=tuple(gone),
                      lines=(f"Ask the supplier for the missing invoice for {_join([month_name(p) for p in gone])}.",))


def supplier_request(site: str, year: str, periods: list[str], supplier: str = "", sender: str = "") -> str:
    """A request for a missing invoice, from a fixed template. Pure: the supplier name is whatever the person typed
    on screen and the sender is the name typed in the sidebar; each is put on one line and never stored. An empty
    one leaves its placeholder."""
    when = f"{_join([month_name(p) for p in periods])} {year}"
    to = " ".join(supplier.split()) or "[supplier name]"
    signed = " ".join(sender.split()) or "[your name]"
    return "\n".join([
        f"Subject: Missing electricity invoice: {site}, {when}",
        "",
        f"To: {to}",
        "",
        "Hello,",
        "",
        f"We cannot find the electricity invoice for {site} for {when}. Could you send us the missing invoice, "
        "or tell us if none was issued for that period?",
        "",
        f"Site: {site}",
        "Metering point ID: [add the metering point ID]",
        f"Period: {when}",
        "",
        "Thank you.",
        signed,
    ])


ROW_NOTE = {
    "estimated_reading": "Estimated reading",
    "implausible_magnitude": "Unusual size compared with the other months",
    "quote_ambiguous": "Quoted number appears on two lines",
    "unit_conflict": "Units disagree on the same invoice",
    "value_conflict": "Values disagree on the same invoice",
}


def row_note(claims: list[Claim], c: Claim, state: str, approved: dict) -> str:
    """The third line of a row in the list."""
    if state == "approved":
        a = approved.get(c.id)
        return f"Approved by {a['who']} at {fmt_clock(a['at'])}" if a else "Approved by a person"
    if state == "left_out":
        return "Left out: the other copy was approved"
    if state == "checked" or not c.flags:
        return "No problems found"
    code = c.flags[0].code
    if code == "duplicate_invoice":
        also = re.search(r"also in (.+)$", c.flags[0].detail)
        if not also:
            return "Same figure in more than one file"
        return f"Same {'total' if c.quantity == 'invoice_total_eur' else 'figure'} also in {also[1]}"
    if c.type == "computed" and code in ("month_missing", "month_unresolved"):
        ms = months(claims, c)
        gone = _names(ms, "missing" if code == "month_missing" else "waiting")
        n = sum(x["kind"] in ("counted", "approved") for x in ms)
        one = len(gone) == 1
        verb = ("has" if one else "have") + " no invoice" if code == "month_missing" else ("is" if one else "are") + " undecided"
        return f"{_join(gone)} {verb}, so {n} of 12 months"
    return ROW_NOTE.get(code) or flag_short(code).capitalize()


def list_row(claims: list[Claim], c: Claim, state: str, approved: dict) -> dict:
    """What one row of the list shows."""
    when = period_label(c.period)
    value = fmt_total(c.value, c.unit) if c.type == "computed" else fmt_value(c.value, c.unit)
    return {"id": c.id, "state": state, "badge": BADGE[state], "meta": f"{c.site or 'All sites'} · {when}",
            "title": f"{QUANTITY_PLAIN.get(c.quantity, c.quantity)} · {value}", "note": row_note(claims, c, state, approved)}


# --- evidence ----------------------------------------------------------------------------------------------------------

def quote_parts(c: Claim) -> tuple[str, str, str]:
    """The quote split around the figure, so the figure can be highlighted: (before, figure with its unit, after)."""
    q = c.quote or ""
    for form in sorted(numfmt.renderings(c.value), key=len, reverse=True):
        for cand in dict.fromkeys((form, form.replace(" ", " "))):
            i = q.find(cand)
            while i >= 0:
                end = i + len(cand)
                if not (i and q[i - 1].isdigit()) and not (end < len(q) and q[end].isdigit()):
                    unit = re.match(r"\s*(kWh|MWh|EUR|€)", q[end:], re.I)
                    end += unit.end() if unit else 0
                    return q[:i], q[i:end], q[end:]
                i = q.find(cand, i + 1)
    return q, "", ""


def md_escape(text: str) -> str:
    """Make quoted invoice text safe inside Streamlit markdown (brackets, asterisks and so on)."""
    return re.sub(r"([\\*_`\[\]$#<>~|])", r"\\\1", text)


def quote_markdown(c: Claim) -> str:
    before, hit, after = quote_parts(c)
    if not hit:
        return f"“{md_escape(c.quote or '')}”"
    return f"“{md_escape(before)}:orange-background[{md_escape(hit)}]{md_escape(after)}”"


def month_rows(claims: list[Claim], total: Claim) -> list[dict]:
    """Table behind a yearly total: each month, its figure in kWh, the file and its state."""
    label = {"approved": "✓ Approved", "counted": "○ Checked", "waiting": "● Waiting for a decision", "missing": "● No invoice"}
    out = []
    for x in months(claims, total):
        c = x["claim"]
        out.append({"Month": MONTHS[x["m"] - 1],
                    "kWh": fmt_value(domain_checks.to_kwh(c.value, c.unit)) if c else "—",
                    "Source": Path(c.source_file).name if c and c.source_file else "no file",
                    "Status": label[x["kind"]]})
    return out


def tech_rows(c: Claim, base: Path | str = ".") -> list[tuple[str, str]]:
    """Everything a specialist might want, kept out of the way: ids, check codes, reader, file hash, exact value."""
    digest = "-"
    if c.source_file and (Path(base) / c.source_file).exists():
        digest = hashlib.sha256((Path(base) / c.source_file).read_bytes()).hexdigest()
        digest = f"{digest[:8]}…{digest[-4:]}"
    return [("figure_id", c.id), ("checks", ", ".join(f.code for f in c.flags) or "none"),
            ("reader", c.method_detail or c.method), ("file sha256", digest), ("raw value", f"{c.value!r} {c.unit}")]


# --- the log: who decided what, and when ------------------------------------------------------------------------------

def fmt_when(iso: str | None, with_year: bool = False) -> str:
    """'2026-11-30T19:52:16+00:00' -> '30 Nov 21:52' in this computer's time zone."""
    try:
        dt = datetime.fromisoformat(iso).astimezone()
    except (TypeError, ValueError):
        return iso or ""
    return dt.strftime("%d %b %Y %H:%M" if with_year else "%d %b %H:%M").lstrip("0")


def fmt_clock(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return iso or ""


def snapshot_of(e: dict) -> dict:
    """The figure an edits row was about, as it was right after the change (ledger.figure_snapshot)."""
    return json.loads(e["figure"])


def figure_of(c: Claim) -> dict:
    """A claim's current figure, in the same form as an edits row's snapshot."""
    return json.loads(ledger.figure_snapshot(c))


def amount(f: dict) -> str:
    """'11.07 MWh' for a computed figure (two decimals), '47 453.27 kWh' for a read one."""
    return fmt_total(f["value"], f["unit"]) if f["type"] == "computed" else fmt_value(f["value"], f["unit"])


def figure_text(f: dict) -> str:
    """'Site A · 2025 · Total electricity 11.07 MWh' from a snapshot."""
    return f"{f['site'] or 'All sites'} · {period_label(f['period'])} · {QUANTITY_PLAIN.get(f['quantity'], f['quantity'])} {amount(f)}"


SAME_FIGURE = ("site", "period", "quantity", "value", "unit")


def same_figure(a: dict, b: dict) -> bool:
    return all(a[k] == b[k] for k in SAME_FIGURE)


def decisions(edits: list[dict]) -> list[dict]:
    """People's edits grouped into decisions (one approval or correction logs several rows at one time). Each
    decision carries `figure`: the snapshot of the figure it was about, as it was right after the decision."""
    groups: dict[tuple, dict] = {}
    for e in edits:
        if e["who"] == "code":
            continue
        g = groups.setdefault((e["claim_id"], e["at"], e["who"]),
                              {"claim_id": e["claim_id"], "at": e["at"], "who": e["who"], "reason": e["reason"], "rows": []})
        g["rows"].append(e)
    out = []
    for g in groups.values():
        content = [e for e in g["rows"] if e["field"] not in ("status", "method")]
        g["what"] = "Corrected" if content else "Approved"
        g["detail"] = "; ".join(f"{e['field']}: {e['old_value']} → {e['new_value']}" for e in content)
        g["figure"] = snapshot_of(g["rows"][-1])
        out.append(g)
    return out


def approvals(edits: list[dict], claims: list[Claim]) -> dict[str, dict]:
    """claim id -> who, when and why of the latest decision that still holds: the claim is person-approved now and
    the decision was about the figure it has now. A decision about an earlier figure (a total rebuilt under the same
    id after an input changed) is history, not the current decision, and is not returned."""
    now = {c.id: figure_of(c) for c in claims if c.status == "person-approved"}
    return {g["claim_id"]: {"who": g["who"], "at": g["at"], "reason": g["reason"]} for g in decisions(edits)
            if g["claim_id"] in now and same_figure(g["figure"], now[g["claim_id"]])}


def _flagged(codes) -> str:
    return "Flagged by code: " + ", ".join(dict.fromkeys(flag_short(code) for code in codes))


def timeline(edits: list[dict], c: Claim) -> list[dict]:
    """History of one figure for the screen: where it came from, what the checks found, then people's decisions.

    A computed claim is rebuilt under the same id when an input's value changes, so its log can span several
    figures. The log is split where the snapshot's value or unit changes without a person's value or unit edit in the
    same decision; each change gets an entry saying that earlier decisions applied to the earlier figure. The first
    entry then describes the first figure (with its own time), and "Added up by code from N monthly figures" is
    shown for the current figure only, with the time of its first log row. If the figure changed after the last log
    row, a final entry says what it is now and its status."""
    mine = [e for e in edits if e["claim_id"] == c.id]
    by_person = {(e["at"], e["who"]) for e in mine if e["field"] in ("value", "unit")}
    versions: list[list[dict]] = [[]]
    for e in mine:
        prev = versions[-1][-1] if versions[-1] else None
        if prev is not None and (snapshot_of(e)["value"], snapshot_of(e)["unit"]) != (snapshot_of(prev)["value"], snapshot_of(prev)["unit"]) \
                and (e["at"], e["who"]) not in by_person:
            versions.append([])
        versions[-1].append(e)
    now = figure_of(c)
    stale_tail = bool(mine) and (snapshot_of(mine[-1])["value"], snapshot_of(mine[-1])["unit"]) != (now["value"], now["unit"])
    changed = len(versions) > 1 or stale_tail

    if c.type == "computed":
        made = (f"Added up by code from {len(c.inputs)} monthly figures" if c.quantity == "total_energy"
                else "Computed by code from other figures")
        first_made = f"{'Added up' if c.quantity == 'total_energy' else 'Computed'} by code: {amount(snapshot_of(mine[0]))}" if changed else made
    else:
        made = f"Read by the model from page {c.page} of {Path(c.source_file).name}" if c.source_file else "Entered"
        first_made = made

    out = []
    for n, rows in enumerate(versions):
        start = fmt_when(rows[0]["at"]) if rows else fmt_when(None)
        current = n == len(versions) - 1 and not stale_tail
        if n == 0:
            out.append({"when": start, "what": first_made})
        else:
            was = snapshot_of(versions[n - 1][-1])
            out.append({"when": start, "what": f"Figure changed from {amount(was)} to {amount(snapshot_of(rows[0]))} "
                                               "after an input changed; earlier decisions applied to the earlier figure"})
            if current:
                out.append({"when": start, "what": made})
        if current and c.flags:
            out.append({"when": start, "what": _flagged(f.code for f in c.flags)})
        elif not current:                   # an earlier figure: the flags it had, as its last check wrote them
            last = next((json.loads(e["new_value"] or "[]") for e in reversed(rows) if e["field"] == "flags"), [])
            if last:
                out.append({"when": start, "what": _flagged(f["code"] for f in last)})
        for g in decisions(rows):
            out.append({"when": fmt_when(g["at"]), "what": f"{g['what']} by {g['who']}: {g['reason']}"})
    if stale_tail:
        if c.flags:
            out.append({"when": "", "what": _flagged(f.code for f in c.flags)})
        out.append({"when": "", "what": f"Figure is now {amount(now)} after an input changed ({made[0].lower() + made[1:]}); "
                                        f"status: {STATUS_PLAIN[c.status][0].lower() + STATUS_PLAIN[c.status][1:]}"})
    return out


def audit_rows(edits: list[dict], claims: list[Claim] | None = None) -> list[dict]:
    """Every decision people made, newest first. The first five columns are for the screen; the CSV has all.
    The Figure column comes from each edits row's own snapshot, never from the claim as it is now (a rebuilt total
    keeps its id, so the claim row may describe a later figure than the one decided on). `claims` is not used; it is
    accepted so existing callers need not change."""
    rows = []
    for g in reversed(decisions(edits)):
        figure = figure_text(g["figure"])
        rows.append({"When": fmt_when(g["at"], with_year=True), "Who": g["who"], "Figure": figure,
                     "Decision": "✓ Approved" if g["what"] == "Approved" else "Corrected", "Reason": g["reason"],
                     "Detail": g["detail"], "Figure id": g["claim_id"], "At": g["at"]})
    return rows


def audit_csv(rows: list[dict]) -> bytes:
    cols = ["When", "Who", "Figure", "Decision", "Reason", "Detail", "Figure id", "At"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return ("﻿" + buf.getvalue()).encode("utf-8")        # BOM so Excel opens the Finnish letters correctly


# --- search: plain words, no model. The words are matched by rules, so the same words always give the same list ----

STOP = {"show", "me", "the", "all", "what", "which", "is", "are", "was", "were", "why", "how", "find", "list", "give",
        "with", "for", "in", "of", "and", "any", "there", "that", "this", "these", "those", "please", "to", "a", "an",
        "from", "has", "have", "had", "do", "does", "can", "you", "i", "my", "our", "on", "at", "or", "be", "been",
        "site", "sites", "month", "months", "figure", "figures", "claim", "claims", "number", "numbers", "value",
        "values", "row", "rows", "year", "still", "not", "no", "only", "just", "where", "anything",
        "everything", "something"}
QUANTITY_WORDS = {
    "consumption": "electricity_consumed", "consumed": "electricity_consumed", "electricity": "electricity_consumed",
    "usage": "electricity_consumed", "used": "electricity_consumed",
    "invoice": "invoice_total_eur", "invoices": "invoice_total_eur", "bill": "invoice_total_eur",
    "bills": "invoice_total_eur", "cost": "invoice_total_eur", "price": "invoice_total_eur",
    "amount": "invoice_total_eur", "total": "total_energy", "totals": "total_energy", "yearly": "total_energy",
    "annual": "total_energy", "factor": "grid_emission_factor", "grid": "grid_emission_factor",
    "emission": "scope2_location_based", "emissions": "scope2_location_based", "scope": "scope2_location_based",
    "scope2": "scope2_location_based", "co2": "scope2_location_based", "carbon": "scope2_location_based",
}
UNIT_WORDS = {"kwh", "mwh", "eur", "gwh"}
STATUS_WORDS = {
    "attention": "attention", "pending": "attention", "todo": "attention", "review": "attention",
    "decision": "attention", "decide": "attention", "needs": "attention", "need": "attention",
    "undecided": "attention", "open": "open", "unchecked": "open", "approved": "approved",
    "checked": "checked", "flagged": "flagged", "flags": "flagged", "flag": "flagged", "problem": "flagged",
    "problems": "flagged", "issue": "flagged", "issues": "flagged", "wrong": "flagged", "clean": "clean",
    "unflagged": "clean", "left": "left_out", "excluded": "left_out",
}
FLAG_WORDS = {
    "duplicate": {"duplicate_invoice"}, "duplicates": {"duplicate_invoice"}, "copy": {"duplicate_invoice"},
    "copies": {"duplicate_invoice"}, "twice": {"duplicate_invoice"},
    "estimate": {"estimated_reading"}, "estimated": {"estimated_reading"}, "estimates": {"estimated_reading"},
    "implausible": {"implausible_magnitude"}, "unusual": {"implausible_magnitude"}, "odd": {"implausible_magnitude"},
    "outlier": {"implausible_magnitude"}, "outliers": {"implausible_magnitude"},
    "magnitude": {"implausible_magnitude"},
    "missing": {"month_missing", "input_missing", "source_missing"},
    "unresolved": {"month_unresolved"},
    "conflict": {"unit_conflict", "value_conflict"}, "conflicts": {"unit_conflict", "value_conflict"},
    "unit": {"unit_conflict", "unit_not_in_quote"}, "units": {"unit_conflict", "unit_not_in_quote"},
    "ambiguous": {"quote_ambiguous"},
}
_MONTH_WORDS = {**{m.lower(): i for i, m in enumerate(MONTHS, 1)}, **{m[:3].lower(): i for i, m in enumerate(MONTHS, 1)},
                "sept": 9}
_SITE = re.compile(r"\bsite[\s_-]*([a-z])\b")
_PERIOD = re.compile(r"\b(\d{4})-(\d{2})\b")


@dataclass
class SearchResult:
    claims: list[Claim]
    understood: list[str] = field(default_factory=list)       # what the words were taken to mean, for the screen
    unmatched: list[str] = field(default_factory=list)        # words that matched nothing and were dropped


def _haystack(c: Claim) -> str:
    parts = [c.site, c.period, c.quantity, QUANTITY_PLAIN.get(c.quantity), c.source_file, c.notes, c.quote,
             c.method_detail, fmt_value(c.value, c.unit), str(c.value), *[f.detail for f in c.flags]]
    return " ".join(p for p in parts if p).lower()


def search(claims: list[Claim], text: str) -> SearchResult:
    """Plain-words search over all claims, e.g. 'site a march duplicates', 'estimated', 'open scope 2', '47453'.

    Words of the same kind are alternatives (march september); different kinds all have to hold (site a AND march).
    Words it does not know must appear in the claim's text (file name, quote, notes); if that finds nothing the
    unknown words are dropped and listed so the screen can say so."""
    t = text.lower().strip()
    if not t:
        return SearchResult(queue(claims, only_attention=False))
    t = re.sub(r"invoice\s+totals?|total\s+invoices?", " invoice ", t)
    t = re.sub(r"emission\s+factors?", " factor ", t)
    t = re.sub(r"scope\s*2", " scope2 ", t)
    sites = {f"site {m[1]}" for m in _SITE.finditer(t)}
    t = _SITE.sub(" ", t)
    periods = {m[0] for m in _PERIOD.finditer(t)}
    t = _PERIOD.sub(" ", t)

    months, years, quantities, units, statuses, flag_codes, free = set(), set(), set(), set(), set(), set(), []
    said = [f"Site {s[-1].upper()}" for s in sorted(sites)] + sorted(periods)
    for w in (x.strip(".,;:!?()\"'") for x in t.split()):
        if not w or w in STOP:
            continue
        if w in _MONTH_WORDS:
            months.add(_MONTH_WORDS[w]); said.append(MONTHS[_MONTH_WORDS[w] - 1])
        elif re.fullmatch(r"(19|20)\d{2}", w):
            years.add(w); said.append(w)
        elif w in QUANTITY_WORDS:
            quantities.add(QUANTITY_WORDS[w]); said.append(QUANTITY_PLAIN[QUANTITY_WORDS[w]].lower())
        elif w in UNIT_WORDS:
            units.add(w); said.append({"kwh": "kWh", "mwh": "MWh", "gwh": "GWh", "eur": "EUR"}[w])
        elif w in STATUS_WORDS:
            statuses.add(STATUS_WORDS[w]); said.append({"attention": "needs a decision", "open": "open",
                                                        "approved": "approved by a person", "checked": "checked by code",
                                                        "flagged": "has flags", "clean": "no flags",
                                                        "left_out": "left out"}[STATUS_WORDS[w]])
        elif w in FLAG_WORDS:
            flag_codes |= FLAG_WORDS[w]; said.append(flag_short(sorted(FLAG_WORDS[w])[0]))
        else:
            free.append(w)

    state_of = states(claims)
    status_test = {"attention": lambda c: state_of[c.id] == "needs", "open": lambda c: c.status == "open",
                   "approved": lambda c: c.status == "person-approved",
                   "checked": lambda c: c.status == "code-checked", "flagged": lambda c: bool(c.flags),
                   "clean": lambda c: not c.flags, "left_out": lambda c: state_of[c.id] == "left_out"}

    def structured(c: Claim) -> bool:
        p = c.period or ""
        return ((not sites or (c.site or "").lower() in sites)
                and (not periods or p in periods)
                and (not months or (len(p) == 7 and int(p[5:]) in months))
                and (not years or p[:4] in years)
                and (not quantities or c.quantity in quantities)
                and (not units or c.unit.lower() in units)
                and all(status_test[s](c) for s in statuses)
                and (not flag_codes or any(f.code in flag_codes for f in c.flags)))

    found = [c for c in claims if structured(c)]
    hits = [c for c in found if all(w in _haystack(c) for w in free)]
    unmatched = []
    if free and not hits:
        has_filter = bool(sites or periods or months or years or quantities or units or statuses or flag_codes)
        if has_filter:
            hits, unmatched = found, free
        else:
            unmatched = free
    return SearchResult(queue(hits, only_attention=False), list(dict.fromkeys(said + [f"“{w}”" for w in free if w not in unmatched])), unmatched)


def figures_csv(claims: list[Claim]) -> bytes:
    """The year's figures as a CSV: value, unit, state, and where each was read."""
    state = states(claims)
    cols = ["Site", "Period", "Figure", "Value", "Unit", "State", "File", "Page", "Quote"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for c in queue(claims, only_attention=False):
        w.writerow({"Site": c.site or "", "Period": c.period, "Figure": QUANTITY_PLAIN.get(c.quantity, c.quantity),
                    "Value": c.value, "Unit": c.unit, "State": BADGE[state[c.id]][0],
                    "File": Path(c.source_file).name if c.source_file else "", "Page": c.page or "", "Quote": c.quote or ""})
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# --- the source page -------------------------------------------------------------------------------------------

def highlight_boxes(page, quote: str) -> list[tuple[float, float, float, float]]:
    """Boxes (x0, top, x1, bottom) around the quote on a pdfplumber page. Empty when it cannot be located
    (for example a quote made of several fragments); the page is then shown without a highlight."""
    if len(sources.fragments(quote)) != 1:
        return []
    tokens = sources.normalise(quote).split()
    if not tokens:
        return []
    try:
        hits = page.search(r"\s+".join(re.escape(t) for t in tokens), regex=True, case=True, return_chars=False)
    except Exception:
        return []
    return [(h["x0"], h["top"], h["x1"], h["bottom"]) for h in hits]


def render_page(path: str | Path, page_no: int, quote: str | None = None, resolution: int = 90) -> tuple[bytes | None, str]:
    """PNG of one PDF page with the quote outlined (numbered 1, 2... when it appears on several lines), and a note
    saying what could not be shown."""
    import pdfplumber

    p = Path(path)
    if not p.exists():
        return None, f"{p.name} was not found"
    with pdfplumber.open(p) as pdf:
        if not 1 <= page_no <= len(pdf.pages):
            return None, f"{p.name} has {len(pdf.pages)} pages, not {page_no}"
        page = pdf.pages[page_no - 1]
        boxes = highlight_boxes(page, quote) if quote else []
        image = page.to_image(resolution=resolution)
        if boxes:
            image.draw_rects(boxes, fill=(255, 235, 0, 70), stroke=(224, 138, 46, 255), stroke_width=2)
            if len(boxes) > 1:
                _number_boxes(image.annotated, boxes, resolution / 72)
        buf = io.BytesIO()
        image.save(buf, format="PNG")
    return buf.getvalue(), "" if boxes else "the quote could not be located on the page to highlight it"


def _number_boxes(img, boxes, scale: float) -> None:
    """Draw a small numbered disc left of each outlined line, so 'line 1' and 'line 2' can be told apart."""
    from PIL import ImageDraw, ImageFont

    draw = ImageDraw.Draw(img, "RGBA")
    try:
        font = ImageFont.load_default(size=14)
    except TypeError:                                        # older Pillow: no size argument
        font = ImageFont.load_default()
    for n, (x0, top, _x1, bottom) in enumerate(boxes, 1):
        cy, cx, r = (top + bottom) / 2 * scale, max(x0 * scale - 14, 12), 10
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(194, 106, 18, 255))
        draw.text((cx, cy), str(n), fill=(255, 255, 255, 255), font=font, anchor="mm")


# --- actions ------------------------------------------------------------------------------------------------------

def refresh(con, base: Path | str = ".") -> None:
    """Check the figures, rebuild the computed claims from those that count, and check everything again."""
    checks.run_checks(con, base)        # a figure counts only when it is checked clean or a person approved it
    ledger.rebuild_computed(con, totals.build_totals(ledger.all_claims(con)))
    checks.run_checks(con, base)


def approve(con, base, claim_id: str, who: str, reason: str) -> Claim:
    if not who.strip():
        raise ValueError("enter your name first (it is written to the log)")
    ledger.approve(con, claim_id, who=who.strip(), reason=reason.strip() or "accepted as extracted")
    refresh(con, base)
    return ledger.get(con, claim_id)


def correct(con, base, claim_id: str, changes: dict, who: str, reason: str) -> Claim:
    """Apply a person's correction (only the fields that actually differ) and rebuild. Raises ValueError with a
    message the screen can show: no name, no reason, nothing changed, or a value the claim rules refuse."""
    if not who.strip():
        raise ValueError("enter your name first (it is written to the log)")
    if not reason.strip():
        raise ValueError("a correction needs a reason")
    old = ledger.get(con, claim_id)
    changed = {k: v for k, v in changes.items() if getattr(old, k) != v}
    if not changed:
        raise ValueError("nothing was changed")
    ledger.edit(con, claim_id, changed, who=who.strip(), reason=reason.strip())
    refresh(con, base)
    return ledger.get(con, claim_id)


def history(con, claim_id: str) -> list[dict]:
    """The edit log of one claim, newest first, without the automated check runs."""
    return [e for e in reversed(ledger.edit_log(con, claim_id)) if e["who"] != "code"]

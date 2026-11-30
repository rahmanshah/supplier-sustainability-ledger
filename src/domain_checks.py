"""Domain checks across invoice facts: the problems a supplier's invoices actually contain.

checks.py asks, for each claim on its own, "is this quote on that page and does it hold this value and unit?".
This module asks questions that need other claims too. Code decides; a flag means "a person should look".

Flag codes (all on fact claims):
  unit_conflict        one invoice states the same quantity in different units (headline says MWh, table says kWh)
  value_conflict       one invoice states the same quantity with different values
  implausible_magnitude  consumption is far outside the site's other months once units are normalised;
                       the detail says if reading the figure in the other unit would fit
  duplicate_invoice    the same site, period, quantity, value and unit appear in two different files
  estimated_reading    the quote marks the figure as an estimate ("arvio", "estimate")

Findings (about the set, not one claim; there is nothing to attach a flag to):
  month_missing        a site has figures for some months of a year but none for this month

Units are normalised to kWh before comparing, so a legitimate invoice printed entirely in MWh (10,772 MWh)
is not a problem; only a figure that does not fit its neighbours is.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from claims import Claim, Flag

UNIT_TO_KWH = {"kWh": 1.0, "MWh": 1000.0}
BAND = (0.2, 5.0)        # consumption within 1/5 to 5 times the site's median passes
MIN_MONTHS = 4           # fewer months than this and there is no baseline to judge against
ESTIMATE = re.compile(r"\b(arvio\w*|estimat\w*)", re.IGNORECASE)

CONSUMPTION = "electricity_consumed"


@dataclass(frozen=True)
class Finding:
    code: str
    site: str
    period: str
    detail: str


def to_kwh(value: float, unit: str) -> float:
    return value * UNIT_TO_KWH[unit]


def _facts(claims: list[Claim]) -> list[Claim]:
    return [c for c in claims if c.type == "fact" and c.source_file]


def _fmt(n: float) -> str:
    return f"{n:,.0f}".replace(",", " ")


def claim_flags(claims: list[Claim]) -> dict[str, list[Flag]]:
    """Domain flags per claim id. Claims without a problem are absent."""
    out: dict[str, list[Flag]] = defaultdict(list)
    facts = _facts(claims)

    # one invoice, same quantity: do its own lines agree?
    by_invoice: dict[tuple, list[Claim]] = defaultdict(list)
    for c in facts:
        by_invoice[(c.site, c.period, c.source_file, c.quantity)].append(c)
    for (_, _, file, _), group in by_invoice.items():
        if len({c.unit for c in group}) > 1:
            where = "; ".join(f"p.{c.page}: {c.value} {c.unit}" for c in sorted(group, key=lambda c: (c.page, c.unit)))
            for c in group:
                out[c.id].append(Flag(code="unit_conflict", detail=f"{file} gives different units for the same figure ({where})"))
        elif len({c.value for c in group}) > 1:
            where = "; ".join(f"p.{c.page}: {c.value} {c.unit}" for c in sorted(group, key=lambda c: (c.page, c.value)))
            for c in group:
                out[c.id].append(Flag(code="value_conflict", detail=f"{file} gives different values for the same figure ({where})"))

    # the same figure in two files
    same: dict[tuple, list[Claim]] = defaultdict(list)
    for c in facts:
        same[(c.site, c.period, c.quantity, c.value, c.unit)].append(c)
    for group in same.values():
        files = sorted({c.source_file for c in group})
        if len(files) > 1:
            for c in group:
                others = ", ".join(f for f in files if f != c.source_file)
                out[c.id].append(Flag(code="duplicate_invoice",
                                      detail=f"same site, period, value and unit also in {others}"))

    # estimated readings
    for c in facts:
        if c.quantity == CONSUMPTION and (m := ESTIMATE.search(c.quote or "")):
            out[c.id].append(Flag(code="estimated_reading",
                                  detail=f"the quote marks the figure as an estimate ({m.group(0)!r}): {c.quote[:80]!r}"))

    # magnitude against the site's own months, in kWh
    by_site: dict[str, list[Claim]] = defaultdict(list)
    for c in facts:
        if c.quantity == CONSUMPTION and c.unit in UNIT_TO_KWH:
            by_site[c.site].append(c)
    for site, group in by_site.items():
        if len({c.period for c in group}) < MIN_MONTHS:
            continue
        med = median(to_kwh(c.value, c.unit) for c in group)
        for c in group:
            kwh = to_kwh(c.value, c.unit)
            ratio = kwh / med
            if BAND[0] <= ratio <= BAND[1]:
                continue
            detail = f"{c.value} {c.unit} = {_fmt(kwh)} kWh, {ratio:,.0f} times {site}'s median month ({_fmt(med)} kWh)"
            if c.unit == "MWh" and BAND[0] <= c.value / med <= BAND[1]:
                detail += f"; read as {c.value} kWh it would fit"
            out[c.id].append(Flag(code="implausible_magnitude", detail=detail))
    return dict(out)


def findings(claims: list[Claim]) -> list[Finding]:
    """Set-level findings: months without any consumption figure, per site and year."""
    months: dict[tuple[str, str], set[int]] = defaultdict(set)
    for c in _facts(claims):
        if c.quantity == CONSUMPTION:
            year, month = c.period.split("-")
            months[(c.site, year)].add(int(month))
    out = []
    for (site, year), have in sorted(months.items()):
        for m in range(1, 13):
            if m not in have:
                out.append(Finding("month_missing", site, f"{year}-{m:02d}",
                                   f"{site} has consumption figures for {len(have)} of 12 months of {year}, none for {year}-{m:02d}"))
    return out

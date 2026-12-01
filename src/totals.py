"""Yearly totals and location-based Scope 2, computed by code from the ledger's invoice facts.

A model never adds numbers here. Two kinds of computed claim are built:

  total_energy           per site and year, in MWh: the sum of that site's monthly electricity consumption
                         (kWh or MWh as printed, normalised to kWh), one claim counted per month
  scope2_location_based  per site and year, in tCO2 (CO2 only, as the factor is): total_energy x the year's grid emission factor
                         (an assumption claim with a named reference; see compute_totals.py)

Which claim counts for a month (choose):
  - exactly one person-approved claim for that site and month: it counts;
  - otherwise exactly one claim for the month and the code found nothing to flag in it (status code-checked or
    better): it counts;
  - otherwise the month is unresolved and is NOT counted: the month's one claim has flags (or has not been checked
    yet), or there are several claims (a duplicate invoice, or the same invoice stating two units), and no person
    has approved exactly one. A flagged figure waits for a person.
A claim that is not chosen stays in the ledger, flagged, and is simply not counted.

The totals are flagged when they are not for twelve counted months, so a total over 11 months is never mistaken
for a year (flag codes: month_missing, month_unresolved). A person may approve such a total knowingly; the flag
stays on record.
"""
from __future__ import annotations

from collections import defaultdict

from claims import Claim, Flag
from domain_checks import CONSUMPTION, UNIT_TO_KWH, to_kwh


def _by_site_month(claims: list[Claim]) -> dict[tuple[str, str], list[Claim]]:
    out: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for c in claims:
        if c.type == "fact" and c.quantity == CONSUMPTION and c.unit in UNIT_TO_KWH:
            out[(c.site, c.period)].append(c)
    return out


def choose(claims: list[Claim]) -> tuple[dict[tuple[str, str], Claim], dict[tuple[str, str], str]]:
    """({(site, month): the claim that counts}, {(site, month): why the month is unresolved})."""
    chosen: dict[tuple[str, str], Claim] = {}
    unresolved: dict[tuple[str, str], str] = {}
    for key, cands in sorted(_by_site_month(claims).items()):
        approved = [c for c in cands if c.status == "person-approved"]
        if len(approved) == 1:
            chosen[key] = approved[0]
        elif len(approved) > 1:
            unresolved[key] = f"{len(approved)} claims are person-approved; exactly one may count"
        elif len(cands) == 1 and cands[0].status != "open":
            chosen[key] = cands[0]
        elif len(cands) == 1:
            unresolved[key] = "its one claim is open (flagged, or not checked yet) and no person has approved it"
        else:
            unresolved[key] = f"{len(cands)} claims and none is person-approved"
    return chosen, unresolved


def _years(claims: list[Claim]) -> set[tuple[str, str]]:
    return {(site, period[:4]) for (site, period) in _by_site_month(claims)}


def build_totals(claims: list[Claim]) -> list[Claim]:
    """total_energy for every (site, year) with figures, and scope2_location_based where a factor claim for
    that year exists (a claim of type assumption, quantity grid_emission_factor)."""
    chosen, _ = choose(claims)
    factors = {c.period: c for c in claims if c.type == "assumption" and c.quantity == "grid_emission_factor"}
    out: list[Claim] = []
    for site, year in sorted(_years(claims)):
        months = {p: c for (s, p), c in chosen.items() if s == site and p.startswith(year)}
        if not months:
            continue
        kwh = round(sum(to_kwh(c.value, c.unit) for c in months.values()), 2)
        total = Claim.new(
            type="computed", method="computed", method_detail="sum of monthly electricity_consumed, kWh to MWh",
            site=site, period=year, quantity="total_energy", value=round(kwh / 1000, 5), unit="MWh",
            inputs=[months[p].id for p in sorted(months)],
            notes=f"{len(months)} months counted: {', '.join(p[5:] for p in sorted(months))}")
        out.append(total)
        if year in factors:
            f = factors[year]
            out.append(Claim.new(
                type="computed", method="computed",
                method_detail=f"total_energy x grid emission factor ({f.value:g} {f.unit}) / 1000",
                site=site, period=year, quantity="scope2_location_based",
                value=round(total.value * f.value / 1000, 5), unit="tCO2", inputs=[total.id, f.id]))
    return out


def total_flags(claims: list[Claim]) -> dict[str, list[Flag]]:
    """Flags for total_energy claims that do not cover twelve counted months."""
    chosen, unresolved = choose(claims)
    out: dict[str, list[Flag]] = {}
    for c in claims:
        if c.type != "computed" or c.quantity != "total_energy":
            continue
        year = c.period
        counted = {p for (s, p) in chosen if s == c.site and p.startswith(year)}
        stuck = {p: why for (s, p), why in unresolved.items() if s == c.site and p.startswith(year)}
        if not counted and not stuck:
            continue  # no invoice figures for this site and year at all: input_missing already says so
        flags = []
        absent = [f"{year}-{m:02d}" for m in range(1, 13) if f"{year}-{m:02d}" not in counted and f"{year}-{m:02d}" not in stuck]
        if absent:
            flags.append(Flag(code="month_missing", detail=f"no invoice figure for {', '.join(absent)}; "
                                                           f"the total covers {len(counted)} of 12 months"))
        if stuck:
            flags.append(Flag(code="month_unresolved", detail="not counted until a person approves it (exactly one claim per month): "
                                                              + "; ".join(f"{p} ({why})" for p, why in sorted(stuck.items()))))
        if flags:
            out[c.id] = flags
    return out


def factor_claim(year: str, value: float, reference: str, notes: str) -> Claim:
    """The grid emission factor as a labelled assumption: a reference is required, never a bare number."""
    return Claim.new(type="assumption", method="reference", period=year, quantity="grid_emission_factor",
                     value=value, unit="gCO2/kWh", source_file=reference, notes=notes)

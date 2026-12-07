"""Load GAIK Knowledge Curator output into the claim ledger.

The Curator (https://gaik.ai/, MIT) returns, per topic, a list of "units": a short summary, a verbatim quote,
the source file and a locator ("page 2"), plus the time period it applies to. It has no numeric field, so the
value and unit are parsed from the quote here and then re-checked by the code checks (checks.py), which also
re-find the quote in the PDF. Nothing the Curator says is trusted: it only proposes claims.

What is loaded:
  billing period      not a claim; its `time_qualifier` gives the month of the invoice's other figures
  electricity consumption  -> electricity_consumed (value and unit parsed from the quote, as printed)
  invoice total       -> invoice_total_eur
Any other topic is skipped and listed in the result (for example a remark about a meter reading).
Topic names differ between runs (Finnish or English), so both spellings are accepted.

The Curator's own `conflicts` are only hints. Its unit_ids were not always right in testing
(docs/gaik-curator-evaluation.md), so an unresolved conflict becomes a note on the claims it names, never a flag.
The note is a fixed text written by code (CONFLICT_HINT). Nothing the model wrote is stored: not the conflict's
description, not a unit's summary, not the `missing` list. Only the quote is kept, and the checks re-find it in the PDF.

Usage: uv run python src/load_curator.py data/gaik_curator/site_a.json --site "Site A"
         [--invoices data/invoices] [--ledger data/ledger.sqlite] [--model "GPT-6 Luna (GAIK demo)"] [--dry-run]
"""
from __future__ import annotations

import argparse
import calendar
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import ledger
import sources
from claims import Claim

CONSUMPTION = ("sähkönkulutus", "electricity consumption")
TOTAL = ("laskun loppusumma", "invoice total")
PERIOD = ("laskutuskausi", "billing period")
QUANTITY_BY_TOPIC = {**{t: "electricity_consumed" for t in CONSUMPTION}, **{t: "invoice_total_eur" for t in TOTAL}}

_DATE_RANGE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\s*[-–]\s*(\d{1,2})\.(\d{1,2})\.(\d{4})")
# A Finnish number (space thousands, decimal comma) or a plain one, then a unit.
_AMOUNT = re.compile(r"(?<![\d,.])(-?\d{1,3}(?: \d{3})+(?:,\d+)?|-?\d+(?:,\d+)?)\s*(kWh|MWh|EUR)(?![A-Za-z])",
                     re.IGNORECASE)
_UNIT_CANON = {"kwh": "kWh", "mwh": "MWh", "eur": "EUR"}
_PAGE = re.compile(r"(\d+)")
# The note a claim gets when the Curator lists it in an unresolved conflict. Written here, by code: the Curator's own
# description of the conflict is model-written text and is never stored (CLAUDE.md: no model-written text next to
# a figure).
CONFLICT_HINT = "GAIK Curator reported an unresolved conflict for this figure (hint only)."


@dataclass(frozen=True)
class Skipped:
    unit_id: str
    topic: str
    reason: str
    detail: str = ""


@dataclass
class LoadResult:
    claims: list[Claim] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)


def parse_period(text: str) -> str | None:
    """'01.01.2025 - 31.01.2025' or '1.2.2025 - 28.2.2025' -> '2025-01'; None unless it is exactly one calendar month."""
    m = _DATE_RANGE.search(text or "")
    if not m:
        return None
    d1, m1, y1, d2, m2, y2 = map(int, m.groups())
    if not (1 <= m1 <= 12 and (y1, m1) == (y2, m2) and d1 == 1 and d2 == calendar.monthrange(y1, m1)[1]):
        return None
    return f"{y1:04d}-{m1:02d}"


def parse_amount(quote: str) -> tuple[float, str] | None:
    """The last 'number unit' in a quote, as printed: '... 49 370,08 kWh' -> (49370.08, 'kWh')."""
    found = _AMOUNT.findall(sources.normalise(quote or ""))
    if not found:
        return None
    number, unit = found[-1]
    return float(number.replace(" ", "").replace(",", ".")), _UNIT_CANON[unit.lower()]


def _topic(u: dict) -> str:
    return (u.get("topic") or "").strip().casefold()


def curator_claims(data: dict, site: str, resolve: Callable[[str], str] = lambda name: name,
                   model: str = "GPT-6 Luna (GAIK demo)") -> LoadResult:
    """Turn one Curator JSON file into claims. `resolve` maps a file name to the path stored in the claim
    (relative to the folder the checks use as base)."""
    out = LoadResult()
    by_unit_id: dict[str, Claim] = {}
    for u in data.get("units", []):
        uid, topic = u.get("id", "?"), _topic(u)

        def skip(reason: str, detail: str = "") -> None:
            out.skipped.append(Skipped(uid, u.get("topic", ""), reason, detail))

        if topic in PERIOD:
            continue  # not a claim; the month comes from time_qualifier on the other units
        quantity = QUANTITY_BY_TOPIC.get(topic)
        if quantity is None:
            skip("topic_not_loaded", (u.get("quote") or "")[:80])
            continue
        period = parse_period(u.get("time_qualifier", ""))
        if period is None:
            skip("period_not_one_month", u.get("time_qualifier", ""))
            continue
        amount = parse_amount(u.get("quote", ""))
        if amount is None:
            skip("no_number_with_unit_in_quote", (u.get("quote") or "")[:80])
            continue
        value, unit = amount
        src = u.get("source") or {}
        page = _PAGE.search(src.get("locator", ""))
        if not src.get("file") or not page:
            skip("no_file_or_page", json.dumps(src, ensure_ascii=False))
            continue
        try:
            claim = Claim.new(type="fact", method="extracted", method_detail=f"GAIK Knowledge Curator, {model}",
                              site=site, period=period, quantity=quantity, value=value, unit=unit,
                              source_file=resolve(src["file"]), page=int(page.group(1)),
                              quote=sources.normalise(u["quote"]))
        except ValueError as e:  # e.g. a unit the quantity does not allow
            skip("claim_rejected", str(e)[:120])
            continue
        if any(c.id == claim.id for c in out.claims):
            skip("duplicate_in_input", claim.id)
            continue
        out.claims.append(claim)
        by_unit_id[uid] = claim

    for conflict in data.get("conflicts", []):
        if conflict.get("status") != "unresolved":
            continue
        for uid in conflict.get("unit_ids", []):
            c = by_unit_id.get(uid)
            if c is not None:
                by_unit_id[uid] = c.model_copy(update={"notes": CONFLICT_HINT})
                out.claims = [by_unit_id[uid] if x.id == c.id else x for x in out.claims]
    return out


def _resolver(invoices: Path, base: Path) -> Callable[[str], str]:
    """Find a file name under the invoices folder; store its path relative to base."""
    def resolve(name: str) -> str:
        hit = next(iter(sorted(invoices.rglob(name))), None)
        path = hit if hit is not None else invoices / name  # not found: the source check will flag it
        try:
            return path.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            return path.as_posix()
    return resolve


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("json_file")
    ap.add_argument("--site", required=True, help='site name for every claim in this file, e.g. "Site A"')
    ap.add_argument("--invoices", default="data/invoices", help="folder holding the PDFs (searched recursively)")
    ap.add_argument("--base", default=".", help="folder the stored source paths are relative to")
    ap.add_argument("--ledger", default=str(ledger.DB))
    ap.add_argument("--model", default="GPT-6 Luna (GAIK demo)")
    ap.add_argument("--dry-run", action="store_true", help="show what would be loaded; write nothing")
    args = ap.parse_args()

    data = json.loads(Path(args.json_file).read_text(encoding="utf-8"))
    result = curator_claims(data, args.site, _resolver(Path(args.invoices), Path(args.base)), args.model)
    print(f"{len(result.claims)} claims from {len(data.get('units', []))} Curator units for {args.site}")
    for reason, n in Counter(s.reason for s in result.skipped).most_common():
        print(f"  skipped {n}: {reason}")
        for s in [s for s in result.skipped if s.reason == reason][:3]:
            print(f"    {s.unit_id} [{s.topic}] {s.detail}")
    if args.dry_run:
        return 0

    path = Path(args.ledger)
    try:
        con = ledger.open_or_create(path)
    except ledger.NotALedgerError:
        print(f"Not a ledger file: {path}. Nothing was changed.", file=sys.stderr)
        return 1
    have = {r["id"] for r in con.execute("SELECT id FROM claims")}
    new = [c for c in result.claims if c.id not in have]
    if new:
        ledger.insert(con, new)
    print(f"added {len(new)} to {path}" + (f", {len(result.claims) - len(new)} already there" if len(new) < len(result.claims) else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

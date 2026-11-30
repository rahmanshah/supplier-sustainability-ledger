"""Compute yearly totals and location-based Scope 2 from the ledger, then run the checks and print the result.

Usage:
  uv run python src/compute_totals.py --year 2025 --factor 26 \\
      --reference "https://www.fingrid.fi/globalassets/dokumentit/en/annual-report/2025/fingrid-oyj-sasb-en-2025.pdf" \\
      --note "Fingrid volume-weighted 2025 average of the real-time emission factor of electricity consumed in Finland (SASB IF-EU-110a.2). Stated as g CO2/kWh, not CO2e."
  uv run python src/compute_totals.py            # later runs: the factor claim is already in the ledger

The factor is stored as an assumption claim with its reference; the totals are computed claims (see src/totals.py).
Run it again after approving or correcting figures: unchanged totals keep a person's approval, changed ones are rebuilt.
"""
import argparse
import sys
from pathlib import Path

import checks
import ledger
import totals


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ledger", default=str(ledger.DB))
    ap.add_argument("--base", default=".", help="folder the claims' source_file paths are relative to")
    ap.add_argument("--year", help="year of the grid emission factor (with --factor, --reference, --note)")
    ap.add_argument("--factor", type=float, help="grid emission factor, gCO2/kWh")
    ap.add_argument("--reference", help="where the factor comes from (URL or document); required with --factor")
    ap.add_argument("--note", help="what the factor is and why it is used; required with --factor")
    args = ap.parse_args()
    if not Path(args.ledger).exists():
        print(f"{args.ledger} not found; load invoice figures first (load_curator.py)")
        return 2
    con = ledger.connect(Path(args.ledger))

    if args.factor is not None:
        if not (args.year and args.reference and args.note):
            ap.error("--factor needs --year, --reference and --note: a factor without a source is not accepted")
        c = totals.factor_claim(args.year, args.factor, args.reference, args.note)
        existing = {x.id: x for x in ledger.all_claims(con)}
        if c.id in existing:
            old = existing[c.id]
            print(f"factor for {args.year} already in the ledger: {old.value} {old.unit}"
                  + (f" (you passed {args.factor}; edit it in the ledger, with a reason, to change it)" if old.value != args.factor else ""))
        else:
            ledger.insert(con, [c])
            print(f"added factor {c.value} {c.unit} for {c.period}, reference: {c.source_file}")

    checks.run_checks(con, args.base)   # first: whether a figure counts depends on its checked status
    claims = ledger.all_claims(con)
    added, removed = ledger.rebuild_computed(con, totals.build_totals(claims))
    checks.run_checks(con, args.base)
    claims = ledger.all_claims(con)
    print(f"computed claims: {added} added, {removed} removed")
    for c in (x for x in claims if x.type == "computed"):
        flags = "; ".join(f"{f.code}: {f.detail}" for f in c.flags)
        print(f"\n{c.site} {c.period}  {c.quantity}  {c.value} {c.unit}  [{c.status}]")
        if c.notes:
            print(f"  {c.notes}")
        if flags:
            print(f"  flags: {flags}")
    if not any(x.quantity == "scope2_location_based" for x in claims):
        print("\nno Scope 2: there is no grid emission factor claim yet (pass --year, --factor, --reference, --note)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

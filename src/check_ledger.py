"""Run the code checks on data/ledger.sqlite and print where things stand.

Usage: uv run python src/check_ledger.py [--base DIR] [--strict]
  --base DIR  folder the claims' source_file paths are relative to (default: current folder)
  --strict    exit 1 if any claim is still open (default: flags are findings, not failures)
"""
import argparse
import sys
from collections import Counter

import checks
import domain_checks
import ledger


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", default=".")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()
    if not ledger.DB.exists():
        print(f"{ledger.DB} not found; create it first")
        return 2
    con = ledger.connect()
    checks.run_checks(con, args.base)
    claims = ledger.all_claims(con)
    print(f"Checked {len(claims)} claims")
    for field in ("status", "type", "method"):
        print(f"\nClaims per {field}:")
        for k, n in Counter(getattr(c, field) for c in claims).most_common():
            print(f"  {k:<16} {n}")
    flagged = [c for c in claims if c.flags]
    if flagged:
        print(f"\n{len(flagged)} claim(s) with flags:")
        for c in flagged:
            for f in c.flags:
                print(f"  {c.id} [{c.status}] {c.site} {c.period} {c.quantity}: {f.code}: {f.detail}")
    found = domain_checks.findings(claims)
    if found:
        print(f"\n{len(found)} finding(s) about the set:")
        for f in found:
            print(f"  {f.code}: {f.site} {f.period}: {f.detail}")
    n_open = sum(c.status == "open" for c in claims)
    print(f"\n{n_open} open" if n_open else "\nNo open claims.")
    return 1 if args.strict and n_open else 0


if __name__ == "__main__":
    sys.exit(main())

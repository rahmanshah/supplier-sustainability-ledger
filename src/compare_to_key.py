"""Compare the ledger's invoice facts with the generator's answer key (synthetic data only).

For every invoice in answer_key.json: is there a fact for that file whose value and unit equal what the invoice
prints (consumption) or the amount payable (total), and is it cited on the right page? Extra facts for a file are
counted, not errors: the mislabelled-unit invoice rightly has two consumption claims.

This measures extraction on synthetic invoices. It says nothing about real ones.

Usage: uv run python src/compare_to_key.py [--ledger data/ledger.sqlite] [--key data/invoices/answer_key.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import ledger
from claims import Claim


@dataclass
class Row:
    file: str
    site: str
    period: str
    planted: str | None
    consumption: str   # "ok", "wrong_value", "wrong_page" or "missing"
    total: str
    extra_consumption_claims: int


def _match(claims: list[Claim], value: float, unit: str, page: int) -> str:
    same_value = [c for c in claims if abs(c.value - value) < 1e-6 and c.unit == unit]
    if not same_value:
        return "wrong_value" if claims else "missing"
    return "ok" if any(c.page == page for c in same_value) else "wrong_page"


def compare(claims: list[Claim], key: dict) -> list[Row]:
    by_file: dict[str, list[Claim]] = {}
    for c in claims:
        if c.type == "fact" and c.source_file:
            by_file.setdefault(Path(c.source_file).name, []).append(c)
    rows = []
    for inv in key["invoices"]:
        name = Path(inv["file"]).name
        mine = by_file.get(name, [])
        cons = [c for c in mine if c.quantity == "electricity_consumed"]
        tot = [c for c in mine if c.quantity == "invoice_total_eur"]
        k, t = inv["consumption"], inv["invoice_total"]
        rows.append(Row(
            file=name, site=inv["site"], period=inv["period"], planted=inv.get("planted"),
            consumption=_match(cons, k["printed_value"], k["printed_unit"], k["page"]),
            total=_match(tot, t["value"], t["unit"], t["page"]),
            extra_consumption_claims=max(0, len(cons) - 1)))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ledger", default=str(ledger.DB))
    ap.add_argument("--key", default="data/invoices/answer_key.json")
    args = ap.parse_args()
    if not Path(args.ledger).exists():
        print(f"{args.ledger} not found; load invoice figures first (load_curator.py)")
        return 2
    key = json.loads(Path(args.key).read_text(encoding="utf-8"))
    rows = compare(ledger.all_claims(ledger.connect(Path(args.ledger))), key)
    bad = [r for r in rows if r.consumption != "ok" or r.total != "ok"]
    print(f"{len(rows)} invoices in the key; consumption ok {sum(r.consumption == 'ok' for r in rows)}, "
          f"total ok {sum(r.total == 'ok' for r in rows)}")
    for r in rows:
        if r in bad or r.planted or r.extra_consumption_claims:
            extra = f", +{r.extra_consumption_claims} extra consumption claim(s)" if r.extra_consumption_claims else ""
            print(f"  {r.file:<30} {r.planted or '-':<18} consumption {r.consumption}, total {r.total}{extra}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

"""Code checks on the claim ledger. Code decides; a flag means "a person should look", never "wrong".

Adapted from Lingonberry (junction26-lingonberry-equal-care, MIT, Copyright (c) 2026 Shah Rahman),
src/check_claims.py: every quote is re-found in its source at the cited location, and the checker
re-reads the source rather than trusting the extractor.

Checks per claim type (flag codes in brackets):
  fact        source file exists [source_missing]; page exists [page_out_of_range];
              quote is on the cited page [quote_not_found]; the value appears in the quote
              [value_not_in_quote]; the unit appears in the quote [unit_not_in_quote].
              The last two are skipped once a person has edited the claim (method "manual").
  computed    every input exists [input_missing] and none is still open [input_open];
              a yearly total not covering twelve counted months [month_missing, month_unresolved].
  assumption  nothing to re-read; its fields are validated by claims.Claim.

  Quotes that appear more than once on their page are flagged [quote_ambiguous].
Checks that need other claims (units that disagree within an invoice, duplicates, estimated readings,
implausible magnitude, missing months) are in domain_checks.py; run_checks adds their flags.

Status after a run (run_checks): flags -> "open"; no flags -> at least "code-checked". A judge-approved
claim stays judge-approved if it still has no flags. A person-approved claim keeps its status whatever
the flags say (the person decided); its flags are still refreshed so the review screen shows them.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

import ledger
from claims import Claim, Flag
import domain_checks
import numfmt
import sources
import totals

UNIT_ALIASES = {"kWh": ("kwh",), "MWh": ("mwh",), "EUR": ("eur", "€")}

PagesLoader = Callable[[str], "list[str] | None"]


def unit_in_text(unit: str, text: str) -> bool:
    aliases = UNIT_ALIASES.get(unit)
    if aliases is None:
        return True  # no alias known: do not flag what we cannot check
    low = sources.normalise(text).lower()
    return any(re.search(rf"(?<![a-z]){re.escape(a)}(?![a-z])", low) for a in aliases)


def check_fact(c: Claim, load_pages: PagesLoader) -> list[Flag]:
    pages = load_pages(c.source_file)
    if pages is None:
        return [Flag(code="source_missing", detail=f"{c.source_file} not found")]
    if not 1 <= c.page <= len(pages):
        return [Flag(code="page_out_of_range", detail=f"p.{c.page} but {c.source_file} has {len(pages)} pages")]
    flags = []
    found = sources.find_pages(pages, c.quote)
    if c.page not in found:
        where = f"found on p.{', p.'.join(map(str, found))}" if found else "found nowhere in the file"
        flags.append(Flag(code="quote_not_found", detail=f"quote not on p.{c.page} ({where}): {c.quote[:80]!r}"))
    if c.page in found and len(sources.fragments(c.quote)) == 1:
        n = sources.count_bounded(pages[c.page - 1], sources.normalise(c.quote))
        if n > 1:
            flags.append(Flag(code="quote_ambiguous",
                              detail=f"quote appears {n} times on p.{c.page}, so a reviewer cannot tell which line it is: {c.quote[:80]!r}"))
    if c.method != "manual":
        if not numfmt.value_in_text(c.value, c.quote):
            flags.append(Flag(code="value_not_in_quote", detail=f"{c.value} does not appear in {c.quote[:80]!r}"))
        if not unit_in_text(c.unit, c.quote):
            flags.append(Flag(code="unit_not_in_quote", detail=f"unit {c.unit} does not appear in {c.quote[:80]!r}"))
    return flags


def check_computed(c: Claim, by_id: dict[str, Claim]) -> list[Flag]:
    flags = []
    missing = [i for i in c.inputs if i not in by_id]
    if missing:
        flags.append(Flag(code="input_missing", detail=f"no such claim: {', '.join(missing)}"))
    still_open = [i for i in c.inputs if i in by_id and by_id[i].status == "open"]
    if still_open:
        flags.append(Flag(code="input_open", detail=f"inputs still open: {', '.join(still_open)}"))
    return flags


def check_claim(c: Claim, by_id: dict[str, Claim], load_pages: PagesLoader) -> list[Flag]:
    if c.type == "fact":
        return check_fact(c, load_pages)
    if c.type == "computed":
        return check_computed(c, by_id)
    return []


def next_status(current: str, flags: list[Flag]) -> str:
    if current == "person-approved":
        return current
    if flags:
        return "open"
    return current if current in ("code-checked", "judge-approved") else "code-checked"


def run_checks(con, base_dir: Path | str = ".", who: str = "code") -> dict[str, list[Flag]]:
    """Check every claim, store flags and status, log what changed. Returns {claim_id: flags}.
    Source files are resolved relative to base_dir."""
    base = Path(base_dir)
    cache: dict[str, list[str] | None] = {}

    def load_pages(rel: str) -> list[str] | None:
        if rel not in cache:
            cache[rel] = sources.pdf_pages(base / rel)
        return cache[rel]

    by_id = {c.id: c for c in ledger.all_claims(con)}
    domain = domain_checks.claim_flags(list(by_id.values()))
    total_flags = totals.total_flags(list(by_id.values()))
    results: dict[str, list[Flag]] = {}

    def apply(c: Claim, flags: list[Flag]) -> None:
        results[c.id] = flags
        status = next_status(c.status, flags)
        ledger.record_check(con, c.id, status, flags, who=who)
        by_id[c.id] = c.model_copy(update={"status": status, "flags": flags})

    for c in list(by_id.values()):
        if c.type != "computed":
            apply(c, check_claim(c, by_id, load_pages) + domain.get(c.id, []))
    # Computed claims can depend on other computed claims: repeat until nothing changes.
    computed = [c for c in by_id.values() if c.type == "computed"]
    for _ in range(len(computed) + 1):
        before = {c.id: (by_id[c.id].status, by_id[c.id].flags) for c in computed}
        for c in computed:
            apply(by_id[c.id], check_computed(by_id[c.id], by_id) + total_flags.get(c.id, []))
        if before == {c.id: (by_id[c.id].status, by_id[c.id].flags) for c in computed}:
            break
    return results

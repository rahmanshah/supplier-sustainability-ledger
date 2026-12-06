"""The year's figures as one JSON document: every figure with where it was read and its state, the yearly totals with
the months they count, the emission factor, and every decision a person made (with the figure as it was decided on).

A pure function: claims and edits rows in, a dict out. Nothing is computed here that the ledger, totals.py or
review.py do not already decide; this module only lays their answers out. The figures are the same rows, in the same
order, as the figures CSV (review.figures_csv); `complete` uses the same rule the review screen uses before it offers
that CSV (nothing in the year needs a decision).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import review
import totals
from claims import Claim

SCHEMA_VERSION = 1
CONSUMPTION = "electricity_consumed"
_NUMERIC_FIELDS = {"value": float, "page": int}        # edits rows store old and new values as text


def _flags(c: Claim) -> list[dict]:
    return [{"code": f.code, "detail": f.detail} for f in c.flags]


def _value(field: str, text: str | None):
    if text is None:
        return None
    try:
        return _NUMERIC_FIELDS.get(field, str)(text)
    except ValueError:
        return text


def _total(c: Claim, claims: list[Claim], left_out: set[str], unresolved: dict) -> dict:
    ms = review.months(claims, c)
    return {
        "claim_id": c.id, "value": c.value, "unit": c.unit, "status": c.status, "flags": _flags(c),
        "months_counted": [m["period"] for m in ms if m["kind"] in ("counted", "approved")],
        "months_waiting": [{"period": m["period"], "reason": unresolved.get((c.site, m["period"]), "")}
                           for m in ms if m["kind"] == "waiting"],
        "months_left_out": sorted({x.period for x in claims if x.id in left_out and x.type == "fact"
                                   and x.quantity == CONSUMPTION and x.site == c.site}),
    }


def _scope2(c: Claim) -> dict:
    return {"claim_id": c.id, "value": c.value, "unit": c.unit, "status": c.status, "flags": _flags(c),
            "inputs": list(c.inputs)}


def figures_json(claims: list[Claim], edits: list[dict], year, now: datetime | None = None) -> dict:
    """The export for one year. `claims` and `edits` may cover several years; only `year` is exported."""
    year = str(year)
    claims = review.in_year(claims, year)
    state = review.states(claims)
    left_out = review.left_out_ids(claims)
    _, unresolved = totals.choose(claims)
    computed = {(c.site, c.quantity): c for c in claims if c.type == "computed" and c.period == year}
    counted = {i for c in claims if c.type == "computed" and c.quantity == "total_energy" for i in c.inputs}

    factors = [c for c in claims if c.type == "assumption" and c.quantity == "grid_emission_factor" and c.period == year]
    used = {i for c in claims if c.quantity == "scope2_location_based" for i in c.inputs}
    factor = next((f for f in factors if f.id in used), factors[-1] if factors else None)

    figures = [{
        "id": c.id, "site": c.site, "period": c.period, "quantity": c.quantity, "value": c.value, "unit": c.unit,
        "type": c.type, "status": c.status, "state": state[c.id],
        "counted": (c.id in counted) if c.type == "fact" and c.quantity == CONSUMPTION else None,
        "flags": _flags(c), "method": c.method, "inputs": list(c.inputs), "notes": c.notes,
        "source": {"file": c.source_file, "page": c.page, "quote": c.quote} if c.type == "fact" else None,
    } for c in review.queue(claims, only_attention=False)]          # the figures CSV's rows, in its order

    sites = []
    for site in sorted({c.site for c in claims if c.site}):
        total, scope2 = computed.get((site, "total_energy")), computed.get((site, "scope2_location_based"))
        sites.append({"site": site,
                      "total_electricity": _total(total, claims, left_out, unresolved) if total else None,
                      "scope2": _scope2(scope2) if scope2 else None})

    decisions = []
    for g in sorted(review.decisions(edits), key=lambda g: g["at"]):    # people only: who="code" rows are dropped
        if not (g["figure"].get("period") or "").startswith(year):
            continue
        decisions.append({
            "claim_id": g["claim_id"], "at": g["at"], "who": g["who"], "decision": g["what"].lower(),
            "reason": g["reason"],
            "changes": [{"field": e["field"], "old": _value(e["field"], e["old_value"]),
                         "new": _value(e["field"], e["new_value"])}
                        for e in g["rows"] if e["field"] not in ("status", "method")],
            "figure": g["figure"],                                       # the stored snapshot, never the claim now
        })

    now = now or datetime.now(timezone.utc)
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": now.isoformat(timespec="seconds"),
        "year": int(year),
        "complete": not review.queue(claims),
        "emission_factor": {"claim_id": factor.id, "value": factor.value, "unit": factor.unit,
                            "reference": factor.source_file, "notes": factor.notes} if factor else None,
        "sites": sites,
        "figures": figures,
        "decisions": decisions,
    }


def to_bytes(doc: dict) -> bytes:
    """UTF-8 JSON, indented, with ä, ö and € written as they are. NaN or Infinity raise ValueError."""
    return (json.dumps(doc, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")

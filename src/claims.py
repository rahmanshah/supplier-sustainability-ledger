"""The claim record: one row per figure the tool reports, with where it came from and how far it is trusted.

Adapted from Lingonberry (junction26-lingonberry-equal-care, MIT, Copyright (c) 2026 Shah Rahman),
src/ledger.py. Lingonberry's record described a statement in a report; this one describes a figure
read from, or computed from, a supplier's own documents.

  type    what kind of figure it is
            fact        read from a source document: needs source_file, page and a verbatim quote
            computed    calculated by our code from other claims (`inputs`): totals, Scope 2
            assumption  a labelled input that is not in the supplier's documents (e.g. the grid
                        emission factor): needs a reference in source_file and a note saying why
  method  how we got it
            extracted   a model read it from the source (method_detail names the model/tool)
            manual      a person entered or corrected it in the review screen (every edit is logged)
            computed    our code calculated it
            reference   taken from a named public reference
          Allowed pairs: fact = extracted | manual, computed = computed, assumption = reference | manual.
  status  how far it is trusted, weakest first
            open            not checked yet, or a check raised a flag; needs attention
            code-checked    passed every code check that applies to its type
            judge-approved  reserved for an LLM validator that is not built yet; no code sets it. If set, the
                            checks keep it while the claim has no flags, and totals count it like code-checked
            person-approved a person accepted or corrected it; this is the only status that overrides flags
  flags   list of {code, detail}: what the checks found. Cleared by a re-run when the problem is gone.
  inputs  claim ids a computed claim is calculated from. A computed claim is never better than its inputs.

`period` is a month ("2026-03") for invoice figures and a year ("2026") for totals, Scope 2 and
factors. `site` is required except for assumptions that apply everywhere.

The id is a hash of what identifies the claim (type, site, period, quantity, source, page, quote,
inputs). It is fixed when the claim is created and does NOT change when a person edits the claim.
"""
from __future__ import annotations

import hashlib
import re
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

ClaimType = Literal["fact", "computed", "assumption"]
Method = Literal["extracted", "manual", "computed", "reference"]
Status = Literal["open", "code-checked", "judge-approved", "person-approved"]

TYPES = get_args(ClaimType)
METHODS = get_args(Method)
STATUSES = get_args(Status)  # weakest first
STATUS_RANK = {s: i for i, s in enumerate(STATUSES)}

METHODS_BY_TYPE = {
    "fact": ("extracted", "manual"),
    "computed": ("computed",),
    "assumption": ("reference", "manual"),
}

# quantity -> (allowed units, period kind). Extend here when a new figure is added.
QUANTITIES: dict[str, tuple[tuple[str, ...], str]] = {
    "electricity_consumed": (("kWh", "MWh"), "month"),   # as printed on the invoice; code normalises
    "invoice_total_eur": (("EUR",), "month"),             # needed for the duplicate-invoice check
    "total_energy": (("MWh",), "year"),
    "grid_emission_factor": (("gCO2/kWh",), "year"),
    "scope2_location_based": (("tCO2",), "year"),   # CO2 only: the grid factor is a CO2 factor, not CO2e
}
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
YEAR = re.compile(r"^\d{4}$")


class Flag(BaseModel):
    model_config = ConfigDict(frozen=True)
    code: str
    detail: str = ""


class Claim(BaseModel):
    id: str
    site: str | None = None
    period: str
    quantity: str
    value: float
    unit: str
    source_file: str | None = None
    page: int | None = Field(default=None, ge=1)  # 1-based PDF page
    quote: str | None = None
    method: Method
    method_detail: str | None = None
    type: ClaimType
    status: Status = "open"
    flags: list[Flag] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)
    notes: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "Claim":
        def need(cond: bool, msg: str) -> None:
            if not cond:
                raise ValueError(f"{self.id}: {msg}")

        need(self.quantity in QUANTITIES, f"unknown quantity {self.quantity!r}; add it to claims.QUANTITIES")
        units, kind = QUANTITIES[self.quantity]
        need(self.unit in units, f"unit {self.unit!r} not allowed for {self.quantity} (allowed: {', '.join(units)})")
        pattern = MONTH if kind == "month" else YEAR
        need(bool(pattern.match(self.period)), f"period {self.period!r} for {self.quantity} must be "
                                                f"{'YYYY-MM' if kind == 'month' else 'YYYY'}")
        need(self.method in METHODS_BY_TYPE[self.type],
             f"a {self.type} claim cannot have method {self.method!r} (allowed: {', '.join(METHODS_BY_TYPE[self.type])})")
        if self.type != "assumption":
            need(bool((self.site or "").strip()), "site is required for facts and computed claims")
        if self.type == "fact":
            need(bool(self.source_file) and self.page is not None and bool((self.quote or "").strip()),
                 "a fact needs source_file, page and quote")
        elif self.type == "computed":
            need(len(self.inputs) >= 1, "a computed claim needs inputs (the claim ids it is calculated from)")
            need(self.id not in self.inputs, "a computed claim cannot use itself as an input")
        else:
            need(bool(self.source_file), "an assumption needs source_file (the reference it comes from)")
            need(bool((self.notes or "").strip()), "an assumption needs a note saying what it is and why it is used")
        return self

    @classmethod
    def new(cls, **fields) -> "Claim":
        """Create a claim; the id is derived from what identifies it."""
        fields["id"] = make_id(fields["type"], fields.get("site"), fields["period"], fields["quantity"],
                               fields.get("source_file"), fields.get("page"), fields.get("quote"),
                               fields.get("inputs") or ())
        return cls(**fields)


def make_id(type_: str, site: str | None, period: str, quantity: str, source_file: str | None = None,
            page: int | None = None, quote: str | None = None, inputs=()) -> str:
    prefix = {"fact": "f", "computed": "c", "assumption": "a"}[type_]
    key = "|".join(str(x) for x in (site, period, quantity, source_file, page, quote, ",".join(inputs)))
    return f"{prefix}:{hashlib.sha1(key.encode('utf-8')).hexdigest()[:10]}"

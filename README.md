# Supplier sustainability ledger

An open-source tool that turns an SME's energy invoices into sustainability figures where **every figure is linked to the page and quote it came from, checked by code, and approved by a person**.

Large companies ask their suppliers for sustainability data. Tools exist to fill in the forms; this one produces the evidence-backed answers that go into them. Design principle: **LLMs read, rules decide.** A model extracts facts; code checks and computes; a claim ledger records the source, method and status of every figure; ambiguity goes to a person, never guessed.

**Status: early build** (started 23 November 2026). Not usable yet. See "What was built when" below.

## What it will do (scope for the 3 December demo)

- Read a year of **electricity** invoices (text PDFs) for two sites of a **fictional** company.
- Store each invoice figure in the claim ledger with file, page, quote and status.
- Catch, in code: a kWh/MWh mix-up, a missing month, a duplicate invoice, an estimated reading.
- Compute total energy (MWh) per site and year, and location-based Scope 2 = MWh × grid emission factor (the factor is a labelled assumption with its source), in code.
- A review screen: flagged figures beside their source, accept or edit, every edit logged; JSON export.

Out of scope until that works end to end: district heating, fuel, water, waste, scanned PDFs, the EFRAG VSME Digital Template export.

## The claim record

One row per figure (`src/claims.py`):

| field | meaning |
|---|---|
| id | hash of what identifies the claim; stable when a person edits it |
| site, period | site name; month (`2026-03`) for invoice figures, year (`2026`) for totals |
| quantity, value, unit | e.g. `electricity_consumed`, 12345.67, `kWh` (units are checked against the quantity) |
| source_file, page, quote | where it was read; the quote must be on that page |
| method | `extracted` (model), `manual` (a person), `computed` (code), `reference` |
| type | `fact` (read from a source), `computed` (from other claims, listed in `inputs`), `assumption` (labelled, with a reference) |
| status | `open` → `code-checked` → `judge-approved` → `person-approved` |
| flags | what the checks found: `quote_not_found`, `value_not_in_quote`, `unit_not_in_quote`, `source_missing`, `input_open`, … |

A flag means "a person should look". Only a person's approval overrides a flag, and every edit is written to an append-only log (who, when, field, old and new value, why).

## Run

```
uv sync
uv run pytest
uv run python src/check_ledger.py [--base DIR] [--strict]
```

## What was built when

The AAIF Community Helsinki hackathon (3 December 2026) has no prizes or judging and nothing limits building beforehand. For transparency, this section says what existed before the event and what was done on the day.

| When | What |
|---|---|
| 23 Nov (before the event) | Repo set up. Claim record, SQLite ledger with edit log, quote-in-PDF check, value/unit-in-quote checks, computed-claim propagation, tests (adapted from Lingonberry, see below). |
| 24–28 Nov (before the event) | Synthetic invoice generator (24 PDFs plus answer key). GAIK Knowledge Curator tried on the synthetic invoices through the hosted demo; results in docs/gaik-curator-evaluation.md. |
| 3 Dec (on the day) | _to be filled in_ |

All invoices in this repository are **synthetic**. Results on synthetic data are not real results.

## Credits and licence

MIT. Built on **Lingonberry**, the team's Junction 2026 project for AstraZeneca's "Equal Care Across Finland" challenge ([junction26-lingonberry-equal-care](https://github.com/rahmanshah/junction26-lingonberry-equal-care)). The claim ledger, quote checking and the model wrapper (Lingonberry's Gemini wrapper, ported to the OpenAI SDK) are adapted from it; each adapted file's header names the original. Copyright (c) 2026 Shah Rahman, as in Lingonberry's LICENSE.

GAIK toolkit ([gaik.ai](https://gaik.ai/), MIT): the Knowledge Curator has been evaluated on the synthetic invoices (see [docs/gaik-curator-evaluation.md](docs/gaik-curator-evaluation.md)). Integration is planned behind the extraction interface, so GAIK's Extractor and Validator can be swapped in.

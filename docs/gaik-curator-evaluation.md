# GAIK Knowledge Curator: evaluation on the synthetic invoices (28 November 2026)

**Question:** can the GAIK Knowledge Curator be the extraction step behind this tool's `extract()` interface,
giving each figure a verbatim quote, a file and a page that our own code can re-check?

**Short answer:** on the synthetic set, yes. Every quote was found in its PDF on the page the Curator gave, and
every figure matched the answer key. This is a first test on clean text PDFs with one run per set, not a
reliability figure.

## What was run

- GAIK demo site (hosted trial account, 30 runs a day for 72 hours), server model **GPT-6 Luna**.
- Step 1, **Source Normalizer**: the PDFs were converted to Markdown with PyMuPDFParser (no model call). The
  output keeps the file name and puts a `[Page N]` line before each page.
- Step 2, **Knowledge Curator**: one topic, `electricity_invoices`, with three required items (billing period,
  electricity consumption with unit, invoice total in EUR). "Primary sources outrank secondary" left off.
- Data: the 24 synthetic PDFs made by `src/make_invoices.py` (seed 2025): Site A 13 files (12 invoices plus a
  duplicate of March), Site B 11 files (no August). Only synthetic files were uploaded.
- Run in batches of at most 20 files (the Normalizer's limit): a 3-file pilot, then Site A (13), then Site B (11).

### Instruction text, version 1 (3-file pilot and Site A)

> For each invoice, report the billing period, the electricity consumption for that period exactly as printed
> with its unit, and the invoice total in EUR. Quote the printed text exactly. Ignore meter readings and last
> year's comparison figures. If a figure is marked as an estimate, or the unit differs between places in the
> document, say so.

### Instruction text, version 2 (Site B rerun)

> For each invoice, report the billing period, the electricity consumption for that period exactly as printed
> with its unit, and the invoice total in EUR (the amount payable including VAT, not the net amount). Quote the
> printed text exactly. Each quote must include the line label and the value together, for example
> "Sähköenergia 14 317,75 kWh" or "Maksettava yhteensä 1 977,73 EUR". Use the quantity line for the invoice
> period, not the meter readings or last year's comparison figures. If a figure is marked as an estimate, or the
> unit differs between places in the document, say so.

## How it was scored

Each fact's quote was re-found in the PDF with this repo's own `sources.find_pages` (whitespace collapsed,
whole-number matching), and each value and unit was compared with `answer_key.json` through `numfmt.value_in_text`.
The scoring used throwaway scripts that are not in the repo; the adapter will include a repeatable comparison.

## Results

| Run | Files | Facts | Quote found on the claimed page | Values correct vs key |
|---|---|---|---|---|
| Pilot (Site A Jan, Sep; Site B May) | 3 | 10 | 10 / 10 | 10 / 10 |
| Site A, instructions v1 | 13 | 40 | 40 / 40 | 13 / 13 consumption, 13 / 13 totals |
| Site B, instructions v1 | 11 | 33 | 33 / 33 | 11 / 11, 11 / 11 (but see "bare quotes") |
| Site B, instructions v2 | 11 | 34 | 34 / 34 | 11 / 11, 11 / 11 |

Planted errors:

| Planted | What the Curator did | Who must catch it |
|---|---|---|
| Site A Sep: headline says MWh, table and meter say kWh | Reported both lines as two facts (MWh on page 1, kWh on page 1 or 2) and listed an unresolved conflict | Our unit check (`unit_conflict` and `implausible_magnitude` in `domain_checks.py`). The conflict's `unit_ids` were right in the pilot but pointed at the billing-period fact in the Site A run, so they are a hint only |
| Site A Nov: estimated reading | The quote includes "Sähkön kulutus (arvio)" | Our estimated-reading check can read "arvio" in the quote |
| Site A Mar: duplicate invoice (two files) | Two identical sets of facts, not noticed as a duplicate | Our duplicate check (same site, period, invoice number and figures) |
| Site B Aug: no invoice | Not detected, and cannot be: it only sees the files it is given | Our missing-month check |
| Site B May: all in MWh (legitimate) | Kept as 10,772 MWh, no false conflict | Our unit normalisation |
| Site B has a net total and a payable total | Payable total chosen for all 11 | Our value check against the quote |

## Findings that change what we build

1. **Bare quotes are weak evidence.** With instructions v1 the Site B consumption quotes were just
   "14 317,75 kWh". Each appears three times on page 2 (energy, transfer and tax rows), so a reviewer cannot tell
   which line it is. Instructions v2 fixed it: no quote repeated on its page. Site A's quotes carried their labels in
   39 of 40 facts; the exception was the Sep kWh line ("43 325,32 kWh", which appears three times on page 1). The
   code now flags a quote that appears more than once on its page (`quote_ambiguous`, in `checks.py`).
2. **The conflict list is not reliable enough to depend on.** Detection was right, the references were not
   always. Our rules decide; the Curator's conflicts are only hints, kept in a claim's `notes`.
3. **Asking the model to comment adds noise.** The v2 phrase "if the unit differs between places" produced an extra
   fact under a fourth topic ("meter-reading unit on electricity invoice", Site B May). It is a real quote but not
   an error. The adapter loads only the three expected topics and logs what it skipped.
4. **Topic names change between runs** (Finnish in Site A, English in Site B). The adapter maps both.
5. **No numeric field.** The Curator returns a summary and a quote, not a value and unit. We parse them from the
   quote and then check them with `numfmt`.

## Limits

- Clean synthetic text PDFs. Real invoices vary; none were tested.
- One run per set (two for Site B), so run-to-run variation is not measured. The Site A conflict references
  differed from the pilot, so variation exists.
- One cheap model (GPT-6 Luna). No comparison with other models or with our own OpenAI extractor yet.
- The hosted demo is a trial: 30 runs a day, 72 hours. For repeatable use, use the `gaik` Python package.

## What to say in the demo

"On synthetic invoices, GAIK's Knowledge Curator returned quotes that our code could find in the PDFs, with the
right page and the right figures, for all 24 files. Our code then checked units, totals and duplicates, and a
person approved each figure." Do not call it validated on real invoices.

## Files

- `data/gaik_curator/site_a.json`: Curator output for Site A (instructions v1).
- `data/gaik_curator/site_b.json`: Curator output for Site B (instructions v2).
- The first Site B run (instructions v1, bare quotes) is not kept; its result is in the table above.

Update (6 Dec 2026):
- The loader no longer stores the Curator's conflict sentence. A claim named in an unresolved conflict gets a fixed hint written by code: "GAIK Curator reported an unresolved conflict for this figure (hint only)."
- Our duplicate check groups by site, period, quantity, value and unit; it does not use the invoice number.
- There is no `extract()` interface or OpenAI extractor in `src/`; extraction runs in the Knowledge Curator.
- The repeatable comparison now exists as `src/compare_to_key.py`.

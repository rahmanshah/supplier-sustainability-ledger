# Supplier sustainability ledger

An open-source tool that turns an SME's energy invoices into sustainability figures where **every figure is linked to the page and quote it came from, checked by code, and approved by a person**.

Large companies ask their suppliers for sustainability data. Tools exist to fill in the forms; this one produces the evidence-backed answers that go into them. Design principle: **LLMs read, rules decide.** A model extracts facts; code checks and computes; a claim ledger records the source, method and status of every figure; ambiguity goes to a person, never guessed.

**Status: early build** (started 23 November 2026). Works end to end on synthetic electricity invoices: load the extracted figures, check, compute totals, review, approve. See "What was built when" below.

## Hackathon submission

- Use case specification (GenAI Product Canvas, users, limits, responsible AI): [docs/use-case-specification.md](docs/use-case-specification.md)
- Filled GenAI Product Canvas (table form and canvas form): [docs/GenAI_Product_Canvas_Supplier_Sustainability_Ledger.pptx](docs/GenAI_Product_Canvas_Supplier_Sustainability_Ledger.pptx)
- Sample outputs from a full review of the synthetic data: [docs/sample-outputs/](docs/sample-outputs/) ([figures-2025.csv](docs/sample-outputs/figures-2025.csv), [audit-log.csv](docs/sample-outputs/audit-log.csv), [review-complete.PNG](docs/sample-outputs/review-complete.PNG))
- Demo video (1 min 47 s, unlisted): [https://youtu.be/eYkYu9z4TjE](https://youtu.be/eYkYu9z4TjE)
- GAIK Knowledge Curator evaluation: [docs/gaik-curator-evaluation.md](docs/gaik-curator-evaluation.md)
- Context data (synthetic invoices): [data/invoices/](data/invoices/)

## Why this exists

Large customers, banks and investors increasingly ask their suppliers for sustainability figures. The EU calls this the "trickle-down effect" and recommends one common format: VSME, the Voluntary Sustainability Reporting Standard for non-listed SMEs, written by EFRAG and endorsed in Commission Recommendation (EU) 2025/1710.

This tool covers the energy and emissions part, module B3: energy used (MWh) and location-based Scope 2 emissions (CO2 only; electricity × grid emission factor), taken from electricity invoices. Each figure is traced to a page and a verbatim quote, checked by code and approved by a person.

It is not a full VSME report and does not make a company VSME-compliant. All data in this repo is synthetic.

## What it does (scope for the 3 December demo)

- Reads a year of **electricity** invoices (text PDFs) for two sites of a **fictional** company. The model output comes from the GAIK Knowledge Curator and is loaded with `src/load_curator.py`; nothing the model says is trusted.
- Stores each invoice figure in the claim ledger with file, page, quote and status.
- Catches, in code: a kWh/MWh mix-up, a missing month, a duplicate invoice, an estimated reading.
- Computes total electricity (MWh) per site and year, and location-based Scope 2 = MWh × grid emission factor (the factor is a labelled assumption with its source), in code. A month counts only if it is clean or a person approved it (see `src/totals.py`).
- A review screen (Streamlit): totals on top, then pick a figure, check the evidence (quote and the PDF page with the line outlined), decide. Approve or correct with a reason; every decision is logged with name and time; the audit log downloads as CSV. The name "code" (in any case) is reserved for the automatic checks and is refused as a reviewer name. Plain-word search over the figures (rule-based, no model). Step 3 can show a suggestion (rule-based) for a flagged figure; it is not stored. The figures for the year download as CSV only when nothing is left to decide. Opening the app writes to the ledger: once per session it runs the checks and rebuilds the totals.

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
| status | `open` → `code-checked` → `person-approved`. `judge-approved` (between the last two) is reserved for a validator that is not built yet; no code sets it |
| flags | what the checks found: `quote_not_found`, `value_not_in_quote`, `unit_not_in_quote`, `source_missing`, `input_open`, … |

A flag means "a person should look". Only a person's approval overrides a flag, and every edit is written to an append-only log (who, when, field, old and new value, why, and a snapshot of the figure right after the change: site, period, quantity, type, value, unit). No code deletes or rewrites a log row. The audit log and each figure's History show the figure that was decided on, not the figure as it is now.

When an input of a total changes (for example, a person corrects a month), code recomputes the total. If only its value changes, it keeps its id, but an approval applies only to the figure it was given on: the recomputed figure is checked again like a new one, and if it is flagged, a person must decide again. Its History says "Figure changed from X to Y after an input changed; earlier decisions applied to the earlier figure".

## Run

```
uv sync
uv run pytest
uv run python src/load_curator.py data/gaik_curator/site_a.json --site "Site A"
uv run python src/load_curator.py data/gaik_curator/site_b.json --site "Site B"
uv run python src/check_ledger.py
uv run python src/compare_to_key.py
uv run python src/compute_totals.py --year 2025 --factor 26 --reference "https://www.fingrid.fi/globalassets/dokumentit/en/annual-report/2025/fingrid-oyj-sasb-en-2025.pdf" --note "Fingrid volume-weighted 2025 average of the real-time emission factor of electricity consumed in Finland (SASB IF-EU-110a.2). Stated as g CO2/kWh, not CO2e."
uv run streamlit run src/app.py
```

Once Streamlit is running, open http://localhost:8501. If port 8501 is busy, Streamlit picks the next free port (8502, ...) and prints the URL it uses.

Everything here is synthetic. Running `load_curator.py` again on an existing ledger adds only figures not already in it.

A ledger created before the edit log had its figure snapshot cannot be opened: the code raises `OldSchemaError`. There is no migration. Move `data/ledger.sqlite` aside and load again with the commands above.

- `load_curator.py` loads the GAIK Curator's extracted figures for one site into the ledger as claims.
- `check_ledger.py` runs the code checks and prints a summary of statuses and flags.
- `compare_to_key.py` compares the figures in the ledger with the synthetic answer key.
- `compute_totals.py` sums the chosen monthly figures per site and year and computes Scope 2 from the emission factor, which is stored as an assumption with its reference; later runs need no arguments.

`data/invoices/` (the synthetic PDFs and answer key) is generated by `uv run python src/make_invoices.py`. In the answer key, the field named `scope2_tco2e` holds a CO2-only figure in tCO2, like the rest of the code; the name was kept as generated.

## Export

The year's figures can be exported as one JSON file in two ways. In the review screen, use the "Download figures (JSON)" button; it is offered next to the figures CSV when nothing needs a decision. On the command line, run `uv run python src/export_json.py --ledger data/ledger.sqlite --year 2025 --out figures-2025.json`, which reads the ledger without changing it. Fields, exit codes and limits are in [docs/json-export.md](docs/json-export.md).

## What was built when

The AAIF Community Helsinki hackathon (3 December 2026) does not limit building beforehand. For transparency, this section says what existed before the event, what was done on the day, and what changed after it.

| When | What |
|---|---|
| 23 Nov (before the event) | Repo set up. Claim record, SQLite ledger with edit log, quote-in-PDF check, value/unit-in-quote checks, computed-claim propagation, tests (adapted from Lingonberry, see below). |
| 24–28 Nov (before the event) | Synthetic invoice generator (24 PDFs plus answer key). GAIK Knowledge Curator tried on the synthetic invoices through the hosted demo; results in docs/gaik-curator-evaluation.md. |
| 28–30 Nov (before the event) | Curator adapter (load_curator.py), comparison with the answer key, domain checks: duplicate invoices, units that disagree within an invoice, estimated readings, implausible magnitude after unit normalisation, missing months. Yearly totals and location-based Scope 2 computed in code, with the grid emission factor as a labelled assumption with a source. |
| 30 Nov (before the event) | EU AI Act self-screening, preliminary and not legal advice; see [docs/ai-act-screening/](docs/ai-act-screening/). |
| 30 Nov (before the event) | Tried GAIK Solution Wizard V2 (hosted demo) on the same use case. It reached the same structure and, after corrections we asked for, matched ours (model reads, code checks and calculates, person approves); on one run over the 24 synthetic invoices its figures matched our answer key and its flags caught the planted faults. See [docs/gaik-wizard-trial.md](docs/gaik-wizard-trial.md). |
| 30 Nov (before the event) | Stricter counting rule: a month counts only when it is clean or a person approved it; a total is replaced when one of its inputs is corrected. |
| 30 Nov (before the event) | Review screen (Streamlit) rebuilt to the Claude Design handoff: totals on top, then pick a figure, check the evidence, decide; every decision logged; audit log and figures as CSV. |
| 3 Dec (on the day) | Filled in the GenAI Product Canvas and wrote the use case specification. Ran a full review of the synthetic data (6 figures approved by a person, 3 left out) and saved the sample outputs. Found and fixed a Windows checkout problem: git rewrote the PDF line endings and the app crashed on load. A `.gitattributes` rule now prevents it. |
| 6 Dec (after the event) | Edit log made append-only: each row stores a snapshot of the figure as decided, rebuilding a total no longer deletes decisions, and the audit log and History show the figure that was decided on. A ledger made before this change cannot be opened; there is no migration. |
| 6 Dec (after the event) | Review screen opens on the original of a duplicate invoice (a " (n)" copy sorts after it), and the wording for duplicate invoices no longer favours either file. |
| 6 Dec (after the event) | `compare_to_key.py` stops with a message when there is no ledger, instead of creating an empty file; `load_curator.py` can load into an empty file. |
| 6 Dec (after the event) | Docs corrected: `judge-approved` is reserved and no code sets it; extraction runs outside the repo; opening the app writes to the ledger. |
| 6 Dec (after the event) | Test suite: 212 tests, all passing. |
| 6 Dec (after the event) | JSON export of the year's figures: a download button in the review screen and a read-only command-line tool (`src/export_json.py`); see [docs/json-export.md](docs/json-export.md). Test suite: 231 tests, all passing. |
| 6 Dec (after the event) | Rule-based suggestions (no model) in Step 3 of the review screen, built by code from a figure's flags and shown on screen only: never stored, exported or used to fill a form. For a total with a missing month, a supplier request template (English; the supplier name and your name are typed on screen and not saved; the metering point ID is left as a placeholder). Duplicates, estimated readings and missing inputs get no suggestion on purpose. Test suite: 280 tests, all passing. |

All invoices in this repository are **synthetic**. Results on synthetic data are not real results.

## Next (not built yet)

- Model-based proposals and supplier-request drafts (a model writes the text): not started and not decided. They would need the rule in CLAUDE.md (no model-written text is stored or shown next to figures) to be changed openly, together with the README and the AI Act note, before any code is written.

## What the GAIK Wizard trial showed

Given this project's use case, GAIK Solution Wizard V2 reached the same structure, and after corrections we asked for (for example no year inferred from the invoice date, code steps shown as code and not AI, a rejected figure does not end the run, and a plausibility check) it matched ours: the model only copies, code checks and calculates, a person approves flagged figures, and every figure carries a page and quote.
On one run over the 24 synthetic invoices, its figures matched our answer key on all 24 records, and its flags caught the planted faults (duplicate invoice, kWh labelled as MWh, estimated reading, missing month).
What this repo adds: a saved claim ledger with history, approvals with a name and a reason, and totals that follow their inputs.
Limits: it was one run on clean synthetic invoices, so it shows nothing about variance or real invoice layouts.
The run used an unnamed Azure OpenAI deployment, not `gpt-6-luna`, and the Wizard's own generated documents had defaults that did not match its package.
Details in [docs/gaik-wizard-trial.md](docs/gaik-wizard-trial.md); the Wizard's output, verbatim, in [docs/gaik-wizard-v2/wizard-output.txt](docs/gaik-wizard-v2/wizard-output.txt).

## Who should use this, and its limits

- The tool proposes figures and checks them. A person must approve every flagged figure.
- A model can misread an invoice. The checks only catch what they are written to catch.
- Results shown here are on synthetic invoices and say nothing about real ones.
- The emission factor is a labelled assumption with a named source; a different published factor gives a different Scope 2 figure.
- Do not send real invoices to an AI service before redacting personal data.
- The audit log is append-only in the code, but the SQLite file is not tamper-proof: anyone with access to the file can edit it by hand.
- Suggestions are rule-based and exist for some flags only; the supplier request is English only. Whether they help a reviewer is not measured.

## EU AI Act

The files in [docs/ai-act-screening/](docs/ai-act-screening/) are a screening tool's preliminary output from 30 Nov 2026, including a risk result, and are not legal advice. This project makes no EU AI Act classification and claims none; corrections to the answers that screening was based on are in [docs/ai-act-screening/update-2026-12-06.md](docs/ai-act-screening/update-2026-12-06.md).
The tool generates and stores no free-text summaries, and no text written by a model is stored: for each invoice figure it keeps the value, unit, exact quote, file, page and how the figure was obtained. The only other text is a fixed hint written by code in the figure's notes (`load_curator.CONFLICT_HINT`), added when the GAIK Curator reported an unresolved conflict for that figure.

## Credits and licence

MIT. Built on **Lingonberry**, the team's Junction 2026 project for AstraZeneca's "Equal Care Across Finland" challenge ([junction26-lingonberry-equal-care](https://github.com/rahmanshah/junction26-lingonberry-equal-care)). The claim ledger, quote checking and the model wrapper (Lingonberry's Gemini wrapper, ported to the OpenAI SDK) are adapted from it; each adapted file's header names the original. Copyright (c) 2026 Shah Rahman, as in Lingonberry's LICENSE.

GAIK toolkit ([gaik.ai](https://gaik.ai/), MIT): the Knowledge Curator has been evaluated on the synthetic invoices (see [docs/gaik-curator-evaluation.md](docs/gaik-curator-evaluation.md)). Extraction runs outside this repo, in the Knowledge Curator; the repo loads its JSON output with `src/load_curator.py`. There is no extraction interface in `src/`. `src/openai_client.py` is a small OpenAI SDK wrapper, used only by the manual smoke test `src/smoke_openai.py`.

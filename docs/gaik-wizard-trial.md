# GAIK Solution Wizard V2: trial notes (30 Nov 2026)

One session of about 70 minutes in the hosted demo, with a description of this project's use case. Its output is in
`docs/gaik-wizard-v2/wizard-output.txt` (README and five generated documents, verbatim) and its run results are
described below. Synthetic data only. No API key was given to the wizard. The hosted test run did call a model (the wizard itself had said it could not).
According to the wizard's own run report, OpenAI had no credentials there and the run fell back to the sandbox's default
Azure OpenAI deployment, with the model name dropped, so the synthetic invoice text went to Azure OpenAI and the model was
not `gpt-6-luna`. This is a rule in the package's `provider_config.py` (`_azure_instead`) that applies only when
`AZURE_API_KEY` and `AZURE_ENDPOINT` are set, as in the wizard's sandbox; on a machine without them the run stops and asks
for `OPENAI_API_KEY`. It is separate from `allow_provider_fallback`, which is off. Do not use real invoices in this tool.

## What it produced

Requirements (13/13 completeness points), extraction rules, a schema design, a seven-step workflow (diagram and BPMN),
a proof-of-concept package (`run_poc.py`, `invoice_logic.py`, `report_builder.py`, `config.yaml`) and five documents.
Components it chose: `PyMuPDFParser` (local text-layer parsing, page markers) and `Extractor` (structured output against a
schema, the only model call). It did not choose Knowledge Curator, which we used. It left out SourceTracing and LLMJudge.

## One run on the 24 synthetic invoices

All 24 invoices (both sites, planted faults included) were run once through its package. Compared with our answer key by
script: 24 of 24 records match on consumption value, unit, page, invoice number, period, invoice total, total page and reading type,
and each consumption quote is part of the key's quote (whether each quote sits on its cited page was not re-checked here).

| Planted fault | Wizard run | Our run |
|---|---|---|
| Site A March duplicate | `DUPLICATE_MONTH` on both copies; month excluded | flagged, month excluded |
| Site A September "MWh" that is kWh | `IMPLAUSIBLE_LEVEL` (43 325 320 kWh against a median of 45 750) | unit conflict, implausible, ambiguous quote |
| Site A November estimated reading | `ESTIMATED_READING`; month excluded | flagged; month counted, total left open |
| Site B August missing | `MISSING_MONTH`; total marked incomplete | same |
| Site B May, legitimately in MWh | not flagged | not flagged |

Totals: Site B 130 381.53 kWh and 3 389.92 kg CO2, identical to ours. Site A before any decision: 401 073.44 kWh over 9 months
(March, September and November unresolved). Adding March once (47 453.27), September as kWh (43 325.32) and November
(46 887.93) gives 538 739.96 kWh, which is the key's figure.

Counting rule: it leaves every flagged figure out of the total until a person decides. Our rule (`totals.choose`) counts a
single flagged claim, with the total left open. The stricter rule follows the requirement "no flagged figure is reported
without approval" more literally. Decision pending: adopt it (a month counts when person-approved, or when its one claim has no flags).

Update (30 Nov, aaeb994): adopted. A month counts when person-approved, or when its one claim has no flags.

This is one run on clean synthetic invoices, with a model we cannot name, so it shows nothing about variance, real layouts or
the model chosen in the config.

## Where its design and ours agree

- The model only copies; code checks and calculates; a person approves flagged figures.
- Every figure carries page and quote; the quote is searched on the cited page.
- Same flags, same totals logic for missing, duplicate and rejected months, same factor handling (source URL, CO2 not CO2e).

## What the trial changed in its design (our corrections)

We asked for changes before approval, and it made them: no year inferred from the invoice date; page and quote required for
every figure, with reading-type evidence; a code check that each number equals the number in its quote; a rejected figure
does not end the run; code steps shown as code, not AI; a plausibility check; no model-written text in the report.

## What it lacks compared with this repo

- No stored record: figures are files; approvals are a JSON file edited by hand ("no review screen yet").
- Its own documents require an audit log ("audit log required: yes") but the design has none. Our edit log has who, when, why.
- No stable claim ids and no totals that follow their inputs.
- Quotes are sometimes bare ("47 453,27 kWh", "Mitattu"), and nothing checks whether a bare quote appears several times.
  Ours flags this as `quote_ambiguous`.
- Free-text site name and address vary between invoices of one site ("Varasto, Tampere" or "Varasto" with the city in the
  address). The metering point ID stayed stable, which supports using it as the site key.
- Unused stages in its config (transcription, embedding, answer, judge). Status text for the combined row names sites, not reasons.

## What it has that we do not (candidates)

- Site key from the metering point ID, with a flag when it is not. Our site comes from the batch loaded, so a file in the
  wrong folder would be counted for the wrong site. A cross-check: every file of a site shows the same ID.
- A review queue listing the sites a person must confirm.
- The stricter counting rule above.
- GAIK's `extraction_eval` (`ExtractionEvaluator`: field-level precision, recall, F1, hallucination rate) for our evaluation.

## How far to trust it

- It said its sandbox had no model access and a run would stop at extraction. That was wrong; the run worked. Its statements about
  itself needed checking each time: changes reported before the page showed them (a stale display), a scaffolder re-run that
  overwrote its own wiring (then restored), and a word changed in one document copy (corrected by it later).
- Its generated documents contain defaults that do not match the package (regenerating schema, a missing file, temperature
  stated both ways, RAG and audio boilerplate in the README).
- Its test-run gate approves on a successful run; the handover documents and download unlock only after one.

## GAIK Python interface seen in the downloaded package (gaik 0.12)

Install `gaik[extract]` and `gaik[parser-cpu]` (`>=0.12.0,<0.13`). Parsing: `PyMuPDFParser().parse_document(path,
use_markdown=False)["text_content"]` returns text with page markers. Extraction: `DataExtractor(config=...).extract(
extraction_model=<pydantic class>, requirements=<ExtractionRequirements>, user_requirements=<text>, documents=[text])`,
one call per invoice, with `ExtractionRequirements` from `gaik.software_components.extractor.schema`. The model and
provider are set per stage in `config.yaml`. This package's code compiles (all 11 Python files parse) and its generated PDF
report is code-built with a source file and page for every number. The package was not run again outside the wizard.

## Conclusion

A useful design check and a fast route to a working proof of concept. From the same description it reached the same
structure, and on one clean run its figures agree with the key, which supports the principle (LLMs read, rules decide).
What this repo adds is the saved, auditable record: claims with history, approvals with a name and a reason, and totals that
follow their inputs.

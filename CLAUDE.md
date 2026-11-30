# Supplier sustainability ledger

Open-source tool: an SME's energy invoices in, sustainability figures out, every figure linked to the
page and quote it came from, checked by code, approved by a person. Built on Lingonberry's engine
(claim ledger, code validation) and the GAIK toolkit. Demo: AAIF Community Helsinki, 3 Dec 2026.

## Rules
- "LLMs read, rules decide": a model extracts facts; code checks and computes; ambiguity goes to a person, never guessed.
- Every number is a row in the claim ledger (src/claims.py). Totals and Scope 2 are computed in code, never by a model.
- A flag means "a person should look". Only a person's approval overrides a flag, and every edit is logged.
- Synthetic invoices only in the repo. Real invoices go in data/private/ (gitignored), and only redacted or
  anonymised copies are ever sent to an AI service. Never present synthetic results as real.
- Never commit .env or data/model_calls/. Never print or log API keys.
- Scope until the whole path works end to end: electricity invoices (text PDFs), two sites, one year.
- MIT licence. Code adapted from Lingonberry keeps its header naming the source and copyright holder.
- Avoid GPL/AGPL code and non-commercial (NC) data.
- Hosted GAIK demo: synthetic files only. Curator output kept in data/gaik_curator/ is from synthetic invoices.
- No model-written summaries are stored or shown next to figures: only value, unit, quote, file and page (the EU AI Act screening in docs/ai-act-screening/ turned on this).
- Never run the hosted Wizard or any hosted GAIK tool with real invoices; synthetic data only.

## Stack and commands
- Python 3.12, uv: `uv sync`, `uv run pytest`, `uv run python src/check_ledger.py`
- Flat modules in src/ (like Lingonberry); tests put src/ on the path (pyproject).
- pydantic, pdfplumber, openai (OpenAI SDK), streamlit (review screen, later)

## Layout
- src/claims.py   the claim record and its rules
- src/ledger.py   SQLite ledger + append-only edit log (edit, approve, record_check)
- src/sources.py  find a quote in a PDF page (whole-token matching, keeps minus signs)
- src/numfmt.py   does a value appear in a quote (Finnish and English number formats)
- src/checks.py   code checks that set flags and status
- src/check_ledger.py  CLI that runs the checks and prints a summary
- src/domain_checks.py  flags that need other claims, plus set-level findings
- src/load_curator.py  GAIK Curator JSON to claims
- src/compare_to_key.py  ledger vs the synthetic answer key
- src/totals.py  yearly totals and Scope 2 as computed claims; which claim counts for a month
- src/compute_totals.py  CLI: factor assumption, totals, checks, printout
- src/openai_client.py  structured OpenAI call, raw responses saved (adapted from Lingonberry's gemini.py)
- docs/gaik-curator-evaluation.md  how the GAIK Knowledge Curator was tested and what it found
- docs/gaik-wizard-trial.md  how GAIK Solution Wizard V2 was tried on the same use case and what it showed
- docs/gaik-wizard-v2/  the Wizard's output, verbatim (README and five generated documents)

## Open decisions and candidates (from the Wizard trial)
- Counting rule: the Wizard leaves every flagged figure out of totals until a person decides; ours (totals.choose) counts a single flagged claim and leaves the total open. Proposed: a month counts when person-approved, or when its one claim has no flags. Status: decision pending, not implemented.
- Site cross-check: add a check that every file of a site shows the same metering point ID (candidate, not this week).
- Use GAIK extraction_eval (ExtractionEvaluator) in our evaluation (candidate).
- GAIK Extractor (DataExtractor) as an alternative to Knowledge Curator for a fixed field set (candidate; interface is in docs/gaik-wizard-trial.md).

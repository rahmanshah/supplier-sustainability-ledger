# Supplier sustainability ledger

Open-source tool: an SME's energy invoices in, sustainability figures out, every figure linked to the
page and quote it came from, checked by code, approved by a person. Built on Lingonberry's engine
(claim ledger, code validation) and the GAIK toolkit. Demo: AAIF Community Helsinki, 3 Dec 2026.

## Rules
- "LLMs read, rules decide": a model extracts facts; code checks and computes; ambiguity goes to a person, never guessed.
- Every number is a row in the claim ledger (src/claims.py). Totals and Scope 2 are computed in code, never by a model.
- A flag means "a person should look". Only a person's approval overrides a flag, and every edit is logged.
- The edits table is append-only: never delete or update its rows. rebuild_computed replaces computed claims but
  never touches edits.
- Every edits row is written by ledger._write, so the figure snapshot (site, period, quantity, type, value, unit)
  is always stored. Do not add another writer.
- "code" is the checks' own name in edits.who (ledger.record_check). A person may not use it: ledger.approve and
  ledger.edit refuse any name for which ledger.reserved_name is true (stripped, any case; "Codey" is fine), and the
  review screen treats it as no name. Existing rows are not changed.
- Do not infer "approved" from edits rows; use claims.status. review.approvals() also requires the decision's
  snapshot to match the claim's current figure.
- A computed claim keeps its id when only its value changes; earlier decisions applied to the earlier figure. The
  audit log and History show the snapshot, not the current claim.
- A ledger created before the snapshot column cannot be opened (ledger.OldSchemaError). No migration: move it aside
  and load again.
- Synthetic invoices only in the repo. Real invoices go in data/private/ (gitignored), and only redacted or
  anonymised copies are ever sent to an AI service. Never present synthetic results as real.
- Never commit .env or data/model_calls/. Never print or log API keys.
- Scope until the whole path works end to end: electricity invoices (text PDFs), two sites, one year.
- MIT licence. Code adapted from Lingonberry keeps its header naming the source and copyright holder.
- Avoid GPL/AGPL code and non-commercial (NC) data.
- Hosted GAIK demo: synthetic files only. Curator output kept in data/gaik_curator/ is from synthetic invoices.
- No model-written text is stored or shown next to figures: an invoice figure keeps only value, unit, quote, file and page, plus the fixed code-written hint load_curator.CONFLICT_HINT in notes when the Curator reported an unresolved conflict for it (the EU AI Act screening in docs/ai-act-screening/ turned on this).
- Suggestions (review.suggestions, review.supplier_request) are pure functions computed at render time: never written
  to the ledger, the audit log, an export or the app's session state, never used as a form default, no model call.
  Streamlit holds typed text (the supplier name) only while its box is on screen. The UI says 'Suggestion
  (rule-based)' and never 'AI' or 'agent'. The rule about model-written text above is unchanged.
- Never run the hosted Wizard or any hosted GAIK tool with real invoices; synthetic data only.
- data/ledger.sqlite and data/ledger.backup.sqlite are never committed (they match data/ledger*.sqlite in .gitignore).
- The JSON export CLI (src/export_json.py main) opens the ledger with ledger.connect(path, read_only=True) and must never
  write to it, run the checks or rebuild totals.
- The export's "figures" are the same rows, in the same order, as the figures CSV (review.figures_csv, both via
  review.queue(..., only_attention=False)): change both together.
- Bump export_json.SCHEMA_VERSION when the export's fields or the set of exported figures change, and update
  docs/json-export.md.

## Stack and commands
- Python 3.12, uv. Flat modules in src/ (like Lingonberry); tests put src/ on the path (pyproject).
- Dependencies (pyproject): openai (OpenAI SDK), pdfplumber, pydantic, python-dotenv, streamlit (the review screen,
  working: src/app.py). Dev: pytest, reportlab (synthetic invoices and PDF fixtures).
- Commands, run from the repo root:
  - `uv sync`
  - `uv run pytest`
  - `uv run python src/load_curator.py data/gaik_curator/site_a.json --site "Site A"`
  - `uv run python src/load_curator.py data/gaik_curator/site_b.json --site "Site B"`
  - `uv run python src/compute_totals.py --year 2025 --factor 26 --reference "https://www.fingrid.fi/globalassets/dokumentit/en/annual-report/2025/fingrid-oyj-sasb-en-2025.pdf" --note "Fingrid volume-weighted 2025 average of the real-time emission factor of electricity consumed in Finland (SASB IF-EU-110a.2). Stated as g CO2/kWh, not CO2e."`
    (later runs: `uv run python src/compute_totals.py`, the factor claim is already in the ledger)
  - `uv run python src/check_ledger.py`
  - `uv run python src/compare_to_key.py`
  - `uv run streamlit run src/app.py`, then open http://localhost:8501
  - `uv run python src/export_json.py --ledger data/ledger.sqlite --year 2025 --out figures-2025.json`
    (read-only; add `--require-complete` to write nothing unless the year is complete)

## Layout
- src/claims.py   the claim record: one row per figure, with where it came from and how far it is trusted
- src/ledger.py   claim ledger: data/ledger.sqlite with the claims table and an append-only edit log (edits: each
  row has a JSON snapshot of the figure after the change; no foreign key to claims)
- src/sources.py  find a quote in a source PDF, page by page (whole-token matching, keeps minus signs)
- src/numfmt.py   does a number appear in a piece of text, however the invoice formats it (Finnish and English)
- src/checks.py   code checks on the claim ledger; a flag means "a person should look", never "wrong"
- src/domain_checks.py  domain checks across invoice facts (unit and value conflicts, duplicates, estimates,
  implausible magnitude), plus set-level findings (missing months)
- src/check_ledger.py  run the code checks on data/ledger.sqlite and print where things stand
- src/load_curator.py  load GAIK Knowledge Curator output into the claim ledger
- src/totals.py  yearly totals and location-based Scope 2, computed by code from the ledger's invoice facts
- src/compute_totals.py  compute yearly totals and Scope 2 from the ledger, then run the checks and print the result
- src/compare_to_key.py  compare the ledger's invoice facts with the generator's answer key (synthetic data only)
- src/make_invoices.py  generate synthetic Finnish-style electricity invoices for the demo, plus an answer key
- src/openai_client.py  thin wrapper around the OpenAI SDK: one structured call, raw response saved to disk
  (used only by smoke_openai.py; extraction itself runs outside the repo, in the GAIK Knowledge Curator)
  (adapted from Lingonberry's gemini.py)
- src/smoke_openai.py  manual smoke test for openai_client: one real API call with a synthetic invoice line
- src/review.py  logic behind the review screen (no Streamlit, tested without a browser)
- src/app.py  the review screen: totals on top, then 1 pick a figure, 2 check the evidence, 3 decide
- src/export_json.py  the year's figures as JSON (figures_json, to_bytes) and a read-only CLI (main); fields in
  docs/json-export.md
- docs/gaik-curator-evaluation.md  how the GAIK Knowledge Curator was tested and what it found
- docs/gaik-wizard-trial.md  how GAIK Solution Wizard V2 was tried on the same use case and what it showed
- docs/gaik-wizard-v2/wizard-output.txt  the Wizard's output, verbatim: one file holding its README and five generated
  documents (Canvas, Technical Specification, User Guide, Developer Guide, Evaluation Plan)
- docs/use-case-specification.md  the hackathon use case specification (GenAI Product Canvas, users, limits)
- docs/GenAI_Product_Canvas_Supplier_Sustainability_Ledger.pptx  the filled GenAI Product Canvas
- docs/sample-outputs/  figures CSV, audit log CSV and a screenshot from a full review of the synthetic data
- docs/json-export.md  the JSON export: how to get it, exit codes, field reference, limits, a real excerpt

## Review screen
- The logic and wording live in src/review.py (tested without a browser); src/app.py only lays them out.
- The Streamlit theme is in .streamlit/config.toml. Fixed heights are constants at the top of src/app.py.
- Scope 2 is stored as tCO2 (CO2 only, not tCO2e), because the grid factor is a CO2 factor.
- Step 3 shows a "Suggestion (rule-based)" box above the decision control for a figure that needs a decision and has
  a rule (review.suggestions, drawn by app.suggestion_box). It is built at render time, never stored, exported or used
  as a form default, and its lines go through md_escape. For a total with a missing month, Step 3 also shows a
  collapsed "Supplier request (not saved)" box with a fixed English template (review.supplier_request): the supplier
  name is typed in an unkeyed box, the sender is the sidebar name, the metering point ID stays a placeholder, and none
  of it is stored.

## Open decisions and candidates (from the Wizard trial)
- Counting rule: implemented (30 Nov, aaeb994) in totals.choose: a month counts when a person approved exactly one figure for it, or when its one claim is not open (a claim the checks never ran on is still open); flagged claims wait for a person.
- Site cross-check: add a check that every file of a site shows the same metering point ID (candidate, not this week).
- Use GAIK extraction_eval (ExtractionEvaluator) in our evaluation (candidate).
- GAIK Extractor (DataExtractor) as an alternative to Knowledge Curator for a fixed field set (candidate; interface is in docs/gaik-wizard-trial.md).

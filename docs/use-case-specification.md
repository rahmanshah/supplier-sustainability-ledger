# Use case specification: Supplier sustainability ledger

Submission to AAIF Community Helsinki #12, 3 December 2026. Built on the GAIK toolkit (Knowledge Curator and Source Normalizer). All data is synthetic.

Repository: https://github.com/rahmanshah/supplier-sustainability-ledger (MIT licence)

## 1. GenAI Product Canvas

| Field | Content |
|---|---|
| **Name** | Supplier sustainability ledger |
| **Task** | Turning electricity invoices into traced, checked energy and Scope 2 figures |
| **Knowledge work** | Knowledge capture + Knowledge synthesis |
| **Business need** | Customers and banks ask suppliers for energy and emissions figures. Today the figures are copied by hand from PDF invoices: errors slip in and nobody can show where a figure came from. |
| **Solution** | An AI model reads each invoice into figures, each with file, page and a verbatim quote. Code checks the figures (unit mix-up, duplicate file, estimated reading, missing month). A person approves or corrects what is flagged. Totals use only clean or approved figures. |
| **User/-s** | Finance or sustainability staff at a small supplier. Customers and banks receive the figures. |
| **Input** | 1. Electricity invoices as text PDFs (two sites, 12 months). 2. Grid emission factor: Fingrid 2025 average, 26 g CO2/kWh (a labelled assumption). 3. Extraction instructions for the AI (topic, required items, quote rules). 4. Answer key for tests. |
| **Output** | Electricity (MWh) and location-based Scope 2 (tCO2) per site and year, each traced to a page and quote. Figures CSV and audit log CSV. |
| **Expected benefits / value** | 1. Every figure traced to its page and quote. 2. Mistakes caught before they reach a report. 3. Who approved what, and why, is logged. 4. Less hand copying (time not yet measured). |
| **Workflow & Human-AI cooperation** | 1. A customer or bank asks for figures; the supplier collects the year's invoices. 2. The Source Normalizer turns the PDFs into text with page markers (no model). 3. The AI (Knowledge Curator) extracts facts, each with a quote, file and page. 4. The code stores the facts as claims, checks them and computes totals and Scope 2. 5. The person reviews flagged figures against quote and page, then approves or corrects. 6. Figures export as CSV; every decision is logged. The AI never approves. |

The filled canvas is also supplied as `GenAI_Product_Canvas_Supplier_Sustainability_Ledger.pptx` (table form and canvas form).

## 2. Principle

**LLMs read. Rules decide. A person approves.**

- The model only proposes facts. It never decides whether a figure is correct and never approves one.
- Rules in code decide what is clean and what needs a person.
- A person approves, or corrects with a written reason. Their name is recorded.

## 3. Users and context

- **Primary user:** the person who prepares sustainability figures at a small supplier, usually in finance. They have invoices but no sustainability tooling.
- **Recipients:** customers and banks that ask for the figures, for example under the VSME standard (module B3, energy and greenhouse gas emissions). The app shows the VSME B3 context next to the figures.
- **Setting:** once a year, or when a customer asks. A local web app (Streamlit) over a SQLite ledger; no cloud service is needed for the review step.

## 4. How it works

1. **Normalize.** The GAIK Source Normalizer (PyMuPDF, no model) converts invoices to text with `[Page N]` markers.
2. **Extract.** The GAIK Knowledge Curator extracts facts with topic `electricity_invoices` and three required items: billing period, electricity consumption with unit, invoice total in EUR. Each fact has a quote, file and page.
3. **Load.** `load_curator.py` turns the Curator JSON into claims in the ledger. A claim is a `fact`, a `computed` value or an `assumption`.
4. **Check.** Code checks each claim. Status moves from `open` to `code-checked`, and finally `person-approved`. A further status, `judge-approved`, is reserved for a validator that is not built yet; no code sets it. A person's decision is always the last step.
5. **Decide.** The person works through the figures that need a decision: Step 1 pick a figure, Step 2 see the evidence (quote and the PDF page with the line outlined), Step 3 approve as it is or correct it with a required reason.
6. **Compute.** Scope 2 = MWh × 26 g CO2/kWh, shown in tCO2. This is CO2 only and location-based. The factor is the Fingrid 2025 volume-weighted average (SASB IF-EU-110a.2) and is stored as an assumption with its source.
7. **Export.** The figures CSV (offered when nothing is left to decide) and the audit log CSV.

Counting rule: a month counts toward a site's total only if exactly one claim for that month is person-approved, or its single claim is no longer open. A month still waiting for a decision is not counted, and the app says so.

## 5. GAIK components used

| Component | Use | Configuration |
|---|---|---|
| Source Normalizer | PDF to text with page markers | PyMuPDFParser, no model, up to 20 files per batch |
| Knowledge Curator | Extraction of facts with quotes | Topic `electricity_invoices`; required items: billing period, consumption with unit, invoice total in EUR; "Primary sources outrank secondary" off |
| GenAI Product Canvas | This specification | Business layer of the toolkit |

Integration: the Curator output (`section_id`, `units[]` with quote and source, `missing`, `conflicts`) is loaded by `load_curator.py`. Curator results are kept in `data/gaik_curator/site_a.json` and `site_b.json`. The evaluation is in `docs/gaik-curator-evaluation.md`.

## 6. What the data contains

Synthetic Finnish electricity invoices for 2025, two sites, 12 months each, with planted problems so the checks have something to find:

| Planted problem | Where |
|---|---|
| Unit conflict (MWh against kWh) | Site A, September |
| Estimated reading, marked "(arvio)" | Site A, November |
| Duplicate file | Site A, March |
| Missing invoice | Site B, August |

## 7. What is measured

Measured on the synthetic data, against the answer key, in the Curator runs kept in `data/gaik_curator/` (model GPT-6 Luna):

- **Site A:** 13 files, 40 facts, 40 of 40 quotes found in the source text, 13 of 13 consumption values and 13 of 13 invoice totals correct.
- **Site B:** 11 files, 34 facts, 34 of 34 quotes found in the source text, 11 of 11 consumption values and 11 of 11 invoice totals correct (instructions v2; one extra fact under an unexpected topic was skipped by the loader).
- **Tests:** 170 automated tests in the repository.
- **Full-year Site A after every flagged figure is reviewed:** 538.74 MWh, 14.01 tCO2.

**Not measured:** time saved, accuracy on real invoices, other suppliers' invoice layouts, other languages, other models. The benefit "less hand copying" is a hypothesis until someone times it.

## 8. What works, what is simulated, what is not built

| Status | Item |
|---|---|
| **Works** | Normalize, extract, load, check, review in the app, Scope 2 calculation, edit with reason, audit log, figures CSV, audit log CSV, tests |
| **Simulated** | The invoices (synthetic), the two suppliers' sites, the planted errors |
| **Not built** | Agents that propose fixes or draft supplier requests (approval would stay with a person); JSON export; other utilities (gas, heat, water); real invoices; scanned PDFs without text (no OCR); market-based Scope 2; other greenhouse gases |

## 9. Limits and assumptions

- Text PDFs only. Scanned invoices need OCR, which is not included.
- One emission factor for the whole year (Fingrid 2025 average). It is location-based and CO2 only, not CO2e. A real report needs the factor that fits the supplier's reporting rules.
- Tested on one family of invoice layouts. A new layout may extract differently, which is why the checks and the person stay in the loop.
- The tool covers the energy and Scope 2 part of VSME B3. It does not make a complete VSME report.
- A person approving a wrong figure is still possible. The tool makes the evidence easy to see and the decision traceable; it does not guarantee a correct decision.

## 10. Responsible AI

- **Human oversight:** the AI cannot approve. Every figure that is flagged needs a named person and, if corrected, a reason. All decisions are in the audit log.
- **Traceability:** every figure keeps file, page and a verbatim quote, so a reviewer, customer or auditor can check it against the source.
- **Verification:** quotes are checked against the source text (74 of 74 found across both sites in the evaluation). Units, duplicates, estimated readings and missing months are caught by code, not by the model.
- **Privacy and data location:** this submission uses synthetic data only. The organisers state that the hosted demo runs on CSC Rahti in Finland, while GPT and Claude models are reached through Azure in Sweden and may process data outside the EU. CSC Aitta models run in Finland. Real invoices can contain names, addresses and customer numbers, so a real deployment should use a model hosting arrangement the company has approved, for example a CSC-hosted model in Finland, and should remove personal data where possible.
- **Risks:** wrong extraction, a wrong approval, a wrong emission factor, over-trust in a figure that looks traced. Mitigations are the checks above, the visible evidence, the labelled assumption and the audit log.
- **EU AI Act:** this is a document-extraction and decision-support tool that does not profile people. No formal classification or conformity assessment has been done, and none is claimed.
- **Open source:** MIT licence; the logic is in plain code that can be read and tested.

## 11. Adoption and next steps

First users would be small suppliers who answer customer or bank requests once or twice a year. To measure value, time a person doing one site's year by hand against the same year in the tool, and count the corrections made at review.

Next, not built yet: agents that propose fixes and draft supplier requests for missing invoices (approval stays with a person), and JSON export.

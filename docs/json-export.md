# JSON export

The year's figures as one JSON file. It holds every figure with the file, page and quote it was read from and its state in the review. It also holds each site's yearly totals with the months they count, the grid emission factor, and every decision a person made. The code is in `src/export_json.py`.

## Two ways to get it

- **In the review screen:** the "Download figures (JSON)" button, which saves `figures-<year>.json`. It is offered in the same place and under the same condition as the figures CSV: only when nothing in the year needs a decision. The app runs the checks and rebuilds the totals when it opens and after every decision, so its export reflects that.
- **On the command line:**

  ```
  uv run python src/export_json.py --ledger data/ledger.sqlite --year 2025 --out figures-2025.json
  ```

  `--year` is required. Without `--out`, the JSON goes to stdout as UTF-8 without a BOM. `--out` replaces an existing file without asking. Add `--require-complete` to write nothing unless the year is complete.

The command-line tool is read-only. It opens the ledger in SQLite's read-only mode and never runs the checks, rebuilds the totals or changes anything. It exports the ledger as it is:
- If the totals are out of date, the file says so: `totals_current` and `complete` are false.
- Status and flags are exported as they were last stored. The tool does not run the checks again, so run `compute_totals.py` first if anything changed.

When the year is not complete, the tool still writes the file (unless `--require-complete` is given) and prints one line to stderr, for example:

```
11 figures still need a decision; the export has complete=false
```

If the totals are out of date, the same line adds "the totals were not rebuilt after the last change (run compute_totals.py)".

Exit codes:

| code | when |
|---|---|
| 0 | the file was written, including when `complete` is false and `--require-complete` was not given |
| 1 | `--require-complete` was given and the year is not complete; nothing was written |
| 2 | the ledger file does not exist (no file is created), or it was made with the old ledger format (the `OldSchemaError` message is printed). Command-line usage errors, such as a missing `--year`, also exit with 2 |

**Windows:** in Windows PowerShell 5.1, `> figures-2025.json` re-encodes the output as UTF-16, so ä, ö and € come out wrong. Use `--out`, which writes the UTF-8 bytes directly.

## Fields

Top level:

- `schema_version`: 1.
- `exported_at`: when the file was made, in UTC, ISO 8601 to the second.
- `year`: the reporting year, as a number. Only figures whose period is in this year are exported.
- `complete`: true when nothing in the year needs a decision (the rule the review screen uses before it offers the downloads) **and** `totals_current` is true.
- `totals_current`: true when the stored totals and Scope 2 for the year have the same ids and values as the code would build now from the year's facts and factor, with none missing and none extra. False means a figure changed after the totals were last rebuilt.
- `emission_factor`: the year's grid emission factor (`claim_id`, `value`, `unit`, `reference`, `notes`), or null if there is none. If the ledger holds several for the year, this is the one a stored Scope 2 was computed with, or else the last one in the ledger.
- `sites`: one entry per site, sorted by name:
  - `site`: the site name.
  - `total_electricity`: the stored yearly total (`claim_id`, `value`, `unit` = MWh, `status`, `flags`), or null if none is stored. It also has:
    - `months_counted`: the months the total adds up (its inputs), such as `"2025-01"`.
    - `months_waiting`: months that have a figure that is not counted yet, each with `period` and `reason` (why the counting rule does not count it).
    - `figures_left_out`: facts (`claim_id`, `period`) that are not counted because a person approved another figure for the same month. That month itself is in `months_counted`.

    A month with no figure at all appears in none of these lists.
  - `scope2`: the stored location-based Scope 2 (`claim_id`, `value`, `unit` = tCO2, CO2 only, `status`, `flags`, and `inputs`: the total and the factor), or null.
- `figures`: the same rows, in the same order, as the figures CSV: every figure of the year, including the totals, Scope 2 and the factor. Each has `id`, `site` (null for the factor), `period`, `quantity`, `value`, `unit`, `type`, `method`, `inputs`, `notes` and `flags` (each with `code` and `detail`), plus:
  - `status`: as stored in the ledger: `open`, `code-checked`, `judge-approved` (reserved; no code sets it) or `person-approved`.
  - `state`: what the review screen shows:
    - `needs`: needs a decision.
    - `approved`: approved by a person.
    - `checked`: checked by code, nothing to decide.
    - `left_out`: a person approved another figure for that month. The left-out figure keeps its stored `status`.
  - `counted`: for a monthly electricity figure, true if the stored total counts it and false if not. Null for every other figure.
  - `notes`:
    - For a yearly total, which months it counts (written by code).
    - For Scope 2, null.
    - For the factor, the note given with it when it was added.
    - For an invoice figure, null or the fixed text "GAIK Curator reported an unresolved conflict for this figure (hint only)." written by the loader. The Curator's own description of the conflict is not stored.

    A ledger loaded before 6 Dec 2026 can still hold the Curator's own conflict sentence in a figure's notes, because loading again does not change figures already in the ledger.
  - `source`: `file`, `page` and `quote` for a figure read from an invoice. Null for totals, Scope 2 and the factor; the factor's reference is in `emission_factor.reference`.
- `decisions`: every decision a person made about a figure of this year, oldest first. Each has:
  - `claim_id`, `at`, `who` and `reason`.
  - `decision`: `approved` or `corrected`.
  - `changes`: for a correction, each changed field with `field`, `old` and `new`, where `value` and `page` are numbers. Empty for an approval.
  - `figure`: the snapshot stored with the decision (site, period, quantity, type, value, unit). This is the figure as it was decided on, not as it is now.

  Rows written by the automated checks (`who` = `code`) are left out.

Values are JSON numbers as stored in the ledger. The file never contains NaN or Infinity.

## What it does not do

- It holds no PDFs. `source.file` is the path as stored in the ledger; for the synthetic data that is relative to the repo root.
- It has no history of the code checks, only each figure's current status and flags.
- It is not a VSME report or the EFRAG VSME Digital Template, and it is not checked against any external standard or schema.
- It contains only what the ledger holds. The command-line tool does not run the checks or store anything. The only thing it computes is `totals_current`: it builds the totals in memory to compare them with the stored ones.
- Quotes are copied verbatim. With real invoices they can contain personal data such as names, addresses or customer numbers. Decisions contain the reviewers' names and the reasons they typed. Handle the file as carefully as the ledger.
- It holds no suggestions; they are shown on screen only.

## Version

`schema_version` is 1. It will be raised when the fields or the set of exported figures change.

## Excerpt

Excerpt, synthetic data, year not yet reviewed (complete=false).

Made with a scratch ledger built by the load and totals commands in the README (Run): `src/export_json.py --year 2025 --out …` was run on it, and the output was cut to Site A and three of its 54 figures. Long lists and flag details are cut at "…".

```json
{
  "schema_version": 1,
  "exported_at": "2026-12-06T14:19:58+00:00",
  "year": 2025,
  "complete": false,
  "totals_current": true,
  "emission_factor": {
    "claim_id": "a:f5083a5242",
    "value": 26.0,
    "unit": "gCO2/kWh",
    "reference": "https://www.fingrid.fi/globalassets/dokumentit/en/annual-report/2025/fingrid-oyj-sasb-en-2025.pdf",
    "notes": "Fingrid volume-weighted 2025 average of the real-time emission factor of electricity consumed in Finland (SASB IF-EU-110a.2). Stated as g CO2/kWh, not CO2e."
  },
  "sites": [
    {
      "site": "Site A",
      "total_electricity": {
        "claim_id": "c:9a26718c81",
        "value": 401.07344,
        "unit": "MWh",
        "status": "open",
        "flags": [
          {
            "code": "month_unresolved",
            "detail": "not counted until a person approves it (exactly one claim pe…"
          }
        ],
        "months_counted": [
          "2025-01",
          "2025-02",
          "2025-04",
          …
        ],
        "months_waiting": [
          {
            "period": "2025-03",
            "reason": "2 claims and none is person-approved"
          },
          {
            "period": "2025-09",
            "reason": "2 claims and none is person-approved"
          },
          {
            "period": "2025-11",
            "reason": "its one claim is open (flagged, or not checked yet) and no person has approved it"
          }
        ],
        "figures_left_out": []
      },
      "scope2": {
        "claim_id": "c:508fa498cf",
        "value": 10.42791,
        "unit": "tCO2",
        "status": "open",
        "flags": [
          {
            "code": "input_open",
            "detail": "inputs still open: c:9a26718c81"
          }
        ],
        "inputs": [
          "c:9a26718c81",
          "a:f5083a5242"
        ]
      }
    }
  ],
  "figures": [
    {
      "id": "f:c529efc86c",
      "site": "Site A",
      "period": "2025-03",
      "quantity": "electricity_consumed",
      "value": 47453.27,
      "unit": "kWh",
      "type": "fact",
      "status": "open",
      "state": "needs",
      "counted": false,
      "flags": [
        {
          "code": "duplicate_invoice",
          "detail": "same site, period, value and unit also in data/invoices/site…"
        }
      ],
      "method": "extracted",
      "inputs": [],
      "notes": null,
      "source": {
        "file": "data/invoices/site-a/A_Sahkolasku_2025-03.pdf",
        "page": 1,
        "quote": "Sähkön kulutus 47 453,27 kWh"
      }
    },
    …,
    {
      "id": "c:9a26718c81",
      "site": "Site A",
      "period": "2025",
      "quantity": "total_energy",
      "value": 401.07344,
      "unit": "MWh",
      "type": "computed",
      "status": "open",
      "state": "needs",
      "counted": null,
      "flags": [
        {
          "code": "month_unresolved",
          "detail": "not counted until a person approves it (exactly one claim pe…"
        }
      ],
      "method": "computed",
      "inputs": [
        "f:28deb2102f",
        "f:c4ebf02a55",
        …
      ],
      "notes": "9 months counted: 01, 02, 04, 05, 06, 07, 08, 10, 12",
      "source": null
    },
    …,
    {
      "id": "f:28deb2102f",
      "site": "Site A",
      "period": "2025-01",
      "quantity": "electricity_consumed",
      "value": 49370.08,
      "unit": "kWh",
      "type": "fact",
      "status": "code-checked",
      "state": "checked",
      "counted": true,
      "flags": [],
      "method": "extracted",
      "inputs": [],
      "notes": null,
      "source": {
        "file": "data/invoices/site-a/A_Sahkolasku_2025-01.pdf",
        "page": 1,
        "quote": "Sähkön kulutus 49 370,08 kWh"
      }
    },
    …
  ],
  "decisions": []
}
```

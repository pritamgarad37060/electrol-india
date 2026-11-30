# UP 2022 Assembly election pipeline

This standalone Python job uses the ECI [Detailed Results PDF](https://www.eci.gov.in/eci-backend/public/api/download?url=LMAhAK6sOPBp%2FNFF0iRfXbEB1EVSLT41NNLRjYNJJP1KivrUxbfqkDatmHy12e%2FzVx8fLfn2ReU7TfrqYobgItW4eTUyTFD%2BDUyB1G1fBKOuW00SdZqELiEOB05oPhRO74%2F4p%2BuSikD0u7%2BVrCmQyhaJANaxWi%2FXMLUEuMmRVRLJ2%2BdBIBswoUnKE3KB7EMq) for the 403 Uttar Pradesh Assembly constituencies. It writes the workbook independently of the website. A Supabase upsert populates the import table and a Playwright run operates the form you provide.

## First run

Install Python 3.12 and run these commands from the repository root.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

In Windows PowerShell, activate the environment with `.\.venv\Scripts\Activate.ps1`. Set `GEMINI_API_KEY` and `TAVILY_API_KEY` in your shell environment. Both providers are called during a dry run and may consume quota. The Python CLI reads shell variables directly.

```bash
python scripts/pipeline.py
python scripts/pipeline.py --pdf "/path/to/2-List of Successful Candidates.pdf" --limit 5 --dry-run
python scripts/pipeline.py --limit 403 --dry-run
```

The default run downloads the detailed ECI report and processes AC numbers 1–5. Use `--pdf` to choose a local file or HTTPS URL and `--excel` to choose a different workbook. The successful-candidates PDF may omit runner-up, vote totals, margin and symbol. Those fields remain blank when unavailable.

## Review the Excel workbook

Open `data/up_2022_election.xlsx` after the run.

| Sheet | Contents |
| --- | --- |
| Master_Queue | Every recorded seat and its latest automated status |
| Verified_Data | Seats with corroborated constituency, winner and party |
| Needs_Review | Missing information, insufficient evidence or conflicts, with reasons |

`source_urls` contains PDF page references and web URLs on separate lines. Gemini reads selectable text or high-resolution page images, then evaluates the quotes returned by Tavily. Verification requires one independent ECI web result or two matching publisher domains. Candidate spelling differences or contradictory claims can require review. The status covers the constituency, winner and winning party. Vote totals, symbols and runner-ups are extracted from the PDF. The pipeline checks margin arithmetic when both candidates' totals are available.

Rows are keyed by election year and AC number. The pipeline preserves existing custom columns and manual cell edits. It owns the identity keys and automated verification status. Use a custom column such as `reviewed_by` for review decisions. Manual spreadsheet edits stay in the workbook. External writes use the verified data from the current run. Keep Excel closed while running the pipeline. An incomplete seat range returns an error and skips external writes. The workbook retains the records the run completed.

## Optional Supabase upsert

Apply [supabase/up-2022-assembly-results.sql](../supabase/up-2022-assembly-results.sql) through the SQL Editor in the target Supabase project. If the table already exists, confirm that its columns and unique key `(election_year, ac_name)` match the SQL. Set `SUPABASE_URL` and a server-side `SUPABASE_KEY` with insert and update access. Begin with a staging project. The existing website would need to read this table or use its own existing import workflow to display these rows.

```bash
python scripts/pipeline.py --autofill-mode supabase
python scripts/pipeline.py --limit 5 --no-dry-run --autofill-mode supabase
```

The second command enables the live upsert for the verified rows from the five-seat run.

## Optional Playwright autofill

Install Chromium once with `python -m playwright install chromium`. Pass the authorized election result-entry URL. The form must expose controls for `ac_name`, `winner_name` and `party`. Matching names, IDs or `data-election-field` attributes also allow the pipeline to fill the other workbook fields. For a form requiring login, set `PLAYWRIGHT_STORAGE_STATE` to an authenticated Playwright storage-state JSON outside version control. You can capture it locally with `python -m playwright codegen --save-storage=playwright-state.json <form-url>`.

```bash
python scripts/pipeline.py --autofill-mode playwright --form-url "$FORM_URL"
python scripts/pipeline.py --no-dry-run --autofill-mode playwright --form-url "$FORM_URL"
```

In the second command, the browser opens, fills the matching controls, checks the values, and pauses at each record. You can review and submit manually before continuing in the terminal. To enable automatic submission, add `--auto-submit` and ensure the form has one submit control and a success marker that appears only after a successful save. If the marker times out, check whether the record was saved before retrying. Forms that save on input or blur should be adapted to submit on the explicit save action before live use.

## GitHub Actions

After merging the workflow into the default branch, go to **Settings → Secrets and variables → Actions** and add the required secrets. In **Actions → UP 2022 Assembly election pipeline → Run workflow**, leave `limit = 5` and `dry_run = true` for the first run. Choose `autofill_mode = supabase` to preview upsert payloads. To enable an actual upsert, choose Supabase and clear `dry_run` in the same manual dispatch.

The weekly job is scheduled for Monday at 08:53 IST and processes five constituencies in dry-run mode. The workflow commits the workbook when it changes. The branch must allow the workflow's automatically issued `GITHUB_TOKEN` to push workbook commits. Branch protection can block write-back. Use a writable branch for manual runs or configure a repository-approved write-back rule. Playwright runs locally.

| Name | Where to configure | Required for |
| --- | --- | --- |
| `GEMINI_API_KEY` | Local environment and GitHub secret | PDF extraction and evaluation of search evidence |
| `TAVILY_API_KEY` | Local environment and GitHub secret | Web search |
| `SUPABASE_URL` | Local environment and GitHub secret | Live Supabase only |
| `SUPABASE_KEY` | Local environment and GitHub secret | Live Supabase only |
| `GEMINI_MODEL` | Local environment or GitHub Actions variable | Optional model override (default `gemini-3.5-flash`) |
| `ELECTION_FORM_SELECTOR` | Local environment | Optional form CSS selector (default `form`) |
| `ELECTION_SUCCESS_SELECTOR` | Local environment | Optional success CSS selector (default `[data-election-submit-success]`) |
| `PLAYWRIGHT_STORAGE_STATE` | Local environment | Optional authenticated Playwright session file |
| `FORM_URL` | Shell variable in the examples above | Substitute the exact URL or set locally. The script uses `--form-url`. |

"""Workbook updates and explicitly enabled external writes."""

from copy import copy
import json
import logging
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

LOG = logging.getLogger("election_pipeline")
SHEETS = ("Master_Queue", "Verified_Data", "Needs_Review")
COLUMNS = (
    "election_year", "ac_number", "ac_name", "winner_name", "runner_up_name",
    "party", "votes_secured", "margin", "symbol", "pdf_page",
    "verification_status", "review_notes", "source_urls",
)
SNAPSHOT = "_last_pipeline_values"
SYSTEM_COLUMNS = {"election_year", "ac_number", "verification_status"}
TABLE = "up_2022_assembly_results"


def workbook_revision(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


class ElectionSheet:
    def __init__(self, workbook, name):
        self.sheet = workbook[name] if name in workbook else workbook.create_sheet(name)
        self.columns = {}
        self.rows = {}
        self.changed = False
        for cell in self.sheet[1]:
            if cell.value is not None:
                if cell.value in self.columns:
                    raise ValueError(f"Duplicate header {cell.value!r} in {name}.")
                self.columns[cell.value] = cell.column
        if not self.columns:
            self.sheet.freeze_panes = "C2"
        for field in (*COLUMNS, SNAPSHOT):
            self.ensure_column(field)
        key_columns = [self.columns[field] - 1 for field in ("election_year", "ac_number")]
        for number, values in enumerate(self.sheet.iter_rows(min_row=2, values_only=True), 2):
            year, ac = (values[column] for column in key_columns)
            if year is None or ac is None:
                continue
            try:
                key = (int(str(year)), int(str(ac)))
            except ValueError as error:
                raise ValueError(f"Invalid election_year or ac_number in {name} row {number}.") from error
            if key in self.rows:
                raise ValueError(f"Duplicate seat {key} in {name}.")
            self.rows[key] = number

    def ensure_column(self, field):
        if field in self.columns:
            return self.columns[field]
        column = max(self.columns.values(), default=0) + 1
        self.columns[field] = column
        cell = self.sheet.cell(1, column, field)
        cell.fill = PatternFill("solid", fgColor="173A52")
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(vertical="center")
        letter = get_column_letter(column)
        self.sheet.column_dimensions[letter].width = {
            "ac_name": 27, "winner_name": 30, "runner_up_name": 30, "symbol": 23,
            "verification_status": 24, "review_notes": 59, "source_urls": 70,
        }.get(field, 18)
        if field == SNAPSHOT:
            self.sheet.column_dimensions[letter].hidden = True
        self.changed = True
        return column

    def write(self, record):
        key = record["election_year"], record["ac_number"]
        row = self.rows.get(key)
        existed = row is not None
        if not existed:
            row = self.sheet.max_row + 1
            self.rows[key] = row
        snapshot_cell = self.sheet.cell(row, self.columns[SNAPSHOT])
        previous = json.loads(snapshot_cell.value) if snapshot_cell.value else {}
        values = {name: record[name] for name in COLUMNS}
        values["source_urls"] = "\n".join(record["source_urls"])
        for field, value in values.items():
            cell = self.sheet.cell(row, self.columns[field])
            manual = (cell.value != previous[field] if field in previous else cell.value is not None)
            if existed and field not in SYSTEM_COLUMNS and manual:
                # Keep the last machine value as the baseline for a persistent manual edit.
                continue
            if cell.value != value:
                cell.value = value
                if isinstance(value, str):
                    cell.data_type = "s"
                self.changed = True
            previous[field] = value
        snapshot = json.dumps(previous, ensure_ascii=False, sort_keys=True)
        if snapshot_cell.value != snapshot:
            snapshot_cell.value = snapshot
            self.changed = True

    def move_to(self, key, target):
        old_row = self.rows.pop(key, None)
        if old_row is None:
            return
        new_row = target.rows.get(key)
        source_snapshot = self.sheet.cell(old_row, self.columns[SNAPSHOT])
        previous = json.loads(source_snapshot.value) if source_snapshot.value else {}
        if new_row is None:
            new_row = target.sheet.max_row + 1
            target.rows[key] = new_row
        for field, column in self.columns.items():
            cell = self.sheet.cell(old_row, column)
            if cell.value is None and cell.comment is None and field not in previous:
                continue
            destination = target.sheet.cell(new_row, target.ensure_column(field))
            if destination.value is None:
                destination.value = cell.value
                destination.data_type = cell.data_type
                destination._style = copy(cell._style)
                destination.hyperlink = copy(cell.hyperlink)
            elif field not in {*SYSTEM_COLUMNS, SNAPSHOT} and cell.value != destination.value:
                # Retain distinct manual values when a legacy workbook lists a seat on both tabs.
                if field not in COLUMNS or cell.value != previous.get(field):
                    retained = target.sheet.cell(new_row, target.ensure_column(f"{field} ({self.sheet.title})"))
                    retained.value = cell.value
                    retained.data_type = cell.data_type
            if cell.comment is not None and destination.comment is None:
                destination.comment = copy(cell.comment)
            cell.value = None
            cell.comment = None
            cell.hyperlink = None
        self.changed = target.changed = True

    def set_filter(self):
        if self.changed:
            last_column = max(column for field, column in self.columns.items() if field != SNAPSHOT)
            last_row = max(self.rows.values(), default=1)
            self.sheet.auto_filter.ref = f"A1:{get_column_letter(last_column)}{last_row}"


def update_workbook(path, records):
    old_revision = workbook_revision(path)
    workbook = load_workbook(path) if old_revision else Workbook()
    try:
        if not old_revision:
            workbook.remove(workbook.active)
        master, verified, review = (ElectionSheet(workbook, name) for name in SHEETS)
        for record in records:
            key = record["election_year"], record["ac_number"]
            target, other = (verified, review) if record["verification_status"] == "VERIFIED" else (review, verified)
            master.write(record)
            other.move_to(key, target)
            target.write(record)
        if not any(sheet.changed for sheet in (master, verified, review)):
            return False
        for sheet in (master, verified, review):
            sheet.set_filter()
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            workbook.save(temporary)
            if workbook_revision(path) != old_revision:
                raise RuntimeError("The workbook changed during this run. Retry with the updated workbook.")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return True
    finally:
        workbook.close()


def validate_destination(args, required_env):
    if args.auto_submit and (args.dry_run or args.autofill_mode != "playwright"):
        raise ValueError("--auto-submit requires --no-dry-run --autofill-mode playwright.")
    if args.autofill_mode == "playwright":
        url = urlsplit(args.form_url or "")
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if not url.hostname or url.username or url.password or not (url.scheme == "https" or url.scheme == "http" and local):
            raise ValueError("Playwright requires an HTTPS --form-url (HTTP is allowed for local testing).")
        if not args.dry_run and not args.auto_submit and not sys.stdin.isatty():
            raise ValueError("Playwright review mode needs an interactive terminal.")
    if args.autofill_mode == "supabase" and not args.dry_run:
        required_env("SUPABASE_URL")
        required_env("SUPABASE_KEY")


def fill_form(form, record):
    filled = []
    for field, value in record.items():
        control = form.locator(f'[name="{field}"], [data-election-field="{field}"], #{field}')
        if not control.count():
            control = form.get_by_label(re.compile(rf"^{field.replace('_', '[ _-]')}$", re.I))
        if not control.count():
            if field in {"ac_name", "winner_name", "party"}:
                raise ValueError(f"Required form control not found: {field}")
            continue
        if control.count() != 1:
            raise ValueError(f"Ambiguous form control: {field}")
        expected = "\n".join(value) if isinstance(value, list) else "" if value is None else str(value)
        if control.evaluate("(element) => element.tagName") == "SELECT":
            options = control.locator("option").evaluate_all(
                "(options) => options.map(option => [option.value, option.label])"
            )
            matching = [option_value for option_value, label in options if expected in (option_value, label)]
            if len(set(matching)) != 1:
                raise ValueError(f"No unique dropdown option for {field}: {expected!r}")
            expected = matching[0]
            control.select_option(value=expected)
        elif control.is_editable():
            control.fill(expected)
        filled.append((field, control, expected))
    for field, control, expected in filled:
        if control.input_value() != expected:
            raise ValueError(f"Read-back failed for {field}. Review the form mapping.")


def playwright_fill(args, records):
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

    selector = os.environ.get("ELECTION_FORM_SELECTOR") or "form"
    submitted_selector = os.environ.get("ELECTION_SUCCESS_SELECTOR") or "[data-election-submit-success]"
    storage_state = os.environ.get("PLAYWRIGHT_STORAGE_STATE") or None
    destination = urlsplit(args.form_url)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=args.auto_submit)
        try:
            page = browser.new_context(storage_state=storage_state).new_page()
            page.set_default_timeout(10_000)
            for record in records:
                page.goto(args.form_url, wait_until="domcontentloaded")
                actual = urlsplit(page.url)
                if (actual.scheme, actual.netloc) != (destination.scheme, destination.netloc):
                    raise ValueError("The form redirected to a different origin. Check the URL and session.")
                form = page.locator(selector)
                form.first.wait_for(state="visible")
                if form.count() != 1:
                    raise ValueError("Set ELECTION_FORM_SELECTOR to identify one result-entry form.")
                fill_form(form, record)
                LOG.info("Filled and confirmed form values for AC %d.", record["ac_number"])
                if args.auto_submit:
                    success = page.locator(submitted_selector)
                    if success.is_visible():
                        raise ValueError("The success marker was already visible before submission.")
                    button = form.locator('button[type="submit"], button:not([type]), input[type="submit"]')
                    if button.count() != 1:
                        raise ValueError("The result-entry form needs exactly one submit control.")
                    button.click()
                    try:
                        success.wait_for(state="visible")
                    except PlaywrightTimeoutError as error:
                        raise RuntimeError(f"Submission for AC {record['ac_number']} is unconfirmed. "
                                           "Check the destination before retrying.") from error
                    LOG.info("Confirmed form submission for AC %d.", record["ac_number"])
                else:
                    print("Review the browser. Submit manually if intended, then press Enter for the next seat.",
                          flush=True)
                    if input("Press Enter to continue or type q to stop: ").strip().lower() == "q":
                        break
        finally:
            browser.close()


def autofill(args, records, required_env):
    if args.autofill_mode == "none":
        return
    if not records:
        LOG.info("No verified rows are available for %s autofill.", args.autofill_mode)
        return
    if args.dry_run:
        for record in records:
            LOG.info("Dry run would %s %s", "upsert into " + TABLE if args.autofill_mode == "supabase"
                     else "fill " + args.form_url, json.dumps(record, ensure_ascii=False))
        return
    if args.autofill_mode == "playwright":
        playwright_fill(args, records)
        return
    from supabase import create_client

    keys = {(record["election_year"], record["ac_name"].casefold().strip()) for record in records}
    if len(keys) != len(records):
        raise ValueError("Verified records contain duplicate constituency names. Review them before upserting.")
    client = create_client(required_env("SUPABASE_URL"), required_env("SUPABASE_KEY"))
    client.table(TABLE).upsert(records, on_conflict="election_year,ac_name", returning="minimal").execute()
    LOG.info("Upserted %d verified rows into %s.", len(records), TABLE)

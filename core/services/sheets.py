"""Named Google Sheets gateway for configured workflow projections.

Clients remain scoped by spreadsheet/tab. SheetSchema declares logical fields,
ownership and explicit aliases; NamedColumns resolves their current physical
positions and rejects missing, duplicate or ambiguous headers. Writes recheck
the observed header layout and preserve fields not owned by that operation.

Django owns workflow state. Complaint append retries use the configured row key;
updates target that key's existing row. Google cannot atomically compare a schema
and write cells, so pause structural edits during publication and cleanup.
"""
import logging
import time
from contextvars import ContextVar
from functools import wraps
from datetime import date, datetime
from typing import Optional
from urllib.parse import urlparse
from requests.exceptions import Timeout
from django.conf import settings
from core.services.sheet_columns import REGISTER_DATE_PATTERN
from core.services.sheet_schema import SheetSchema
from core.services.miniapp_deletion_sheets import guarded_publication

logger = logging.getLogger(__name__)

COMPLAINT_STATUS_FORMATS = {
    'OPEN': {'backgroundColor': {'red': 0.996, 'green': 0.953, 'blue': 0.780}, 'textFormat': {'foregroundColor': {'red': 0.573, 'green': 0.251, 'blue': 0.055}, 'bold': True}},
    'REOPENED': {'backgroundColor': {'red': 1.0, 'green': 0.929, 'blue': 0.835}, 'textFormat': {'foregroundColor': {'red': 0.604, 'green': 0.204, 'blue': 0.071}, 'bold': True}},
    'CLOSED': {'backgroundColor': {'red': 0.863, 'green': 0.988, 'blue': 0.906}, 'textFormat': {'foregroundColor': {'red': 0.086, 'green': 0.396, 'blue': 0.204}, 'bold': True}},
}

COMPLAINT_UPPERCASE_FIELDS = frozenset({
    'complaint_id', 'status', 'customer_name', 'county', 'sub_county',
    'village', 'branch_region', 'reported_by', 'complaint_category',
})
COMPLAINT_DATE_NUMBER_FORMAT = {
    'numberFormat': {'type': 'DATE', 'pattern': REGISTER_DATE_PATTERN},
}


_sheet_calls = ContextVar('sheet_calls', default=None)


class InvalidBatch(ValueError):
    """Rejected before submitting a write."""


def measure_sheet_calls(function):
    @wraps(function)
    def measured(operation, *args, **kwargs):
        from django.utils import timezone
        started = time.monotonic()
        counts = {'reads': 0, 'writes': 0}
        token = _sheet_calls.set(counts)
        try:
            from sheet_publications.quota import metered
            with metered():
                return function(operation, *args, **kwargs)
        finally:
            _sheet_calls.reset(token)
            if any(counts.values()):
                logger.info('Sheet publication type=%s reads=%d writes=%d duration_ms=%.1f age_s=%.1f',
                            operation.operation_type, counts['reads'], counts['writes'],
                            (time.monotonic()-started)*1000, (timezone.now()-operation.created_at).total_seconds())
    return measured


def _set_google_client_timeout(client) -> None:
    """Keep one degraded Google call below the free web-worker budget.

    Publication retries are persisted and resumed by later authenticated Mini
    App requests.  A client must therefore fail promptly rather than occupying
    the only Render web worker until Gunicorn kills the request.
    """
    timeout = max(1, int(getattr(settings, 'API_REQUEST_TIMEOUT', 10) or 10))
    try:
        client.http_client.timeout = timeout
        session = client.http_client.session
        if not getattr(session, '_portal_budget_wrapped', False):
            request = session.request
            def budgeted_request(*args, **kwargs):
                from core.services.external_resilience import remaining_external_seconds
                kwargs['timeout'] = remaining_external_seconds(timeout)
                counts = _sheet_calls.get()
                from sheet_publications.quota import reserve, record_response
                method = kwargs.get('method', args[0] if args else '')
                mode = 'reads' if str(method).upper() == 'GET' else 'writes'
                reserve(mode)
                if counts is not None:
                    counts[mode] += 1
                response = request(*args, **kwargs)
                record_response(response)
                return response
            session.request = budgeted_request
            session._portal_budget_wrapped = True
    except (AttributeError, TypeError):
        logger.debug('This gspread client does not expose an HTTP timeout.')

_google_sheets_available = False
_google_sheets_api_available = False
try:
    import gspread
    from google.oauth2.service_account import Credentials
    _google_sheets_available = True
    try:
        from googleapiclient.discovery import build
        _google_sheets_api_available = True
    except ImportError:
        logger.warning(
            "googleapiclient not installed. "
            "Dropdown validation (API v4) will be disabled."
        )
except ImportError:
    logger.warning(
        "gspread not installed. Google Sheets features will be disabled."
    )


class GoogleSheetsService:
    """
    Service for interacting with a specific Google Sheet.

    Instances are cached per sheet_id so that each tenant's sheet gets
    its own authenticated gspread client.  Use get_instance(sheet_id)
    rather than constructing directly.

    Safety guarantees
    -----------------
    • NEVER write to [0, 20]   — formula columns
    • NEVER write to [14-19]   — human workflow columns
    • ALWAYS write to [1-13]   — bot-controlled safe zone
    • ALWAYS append new rows   — never update existing rows
    """

    # ── Per-sheet instance cache ──────────────────────────────────────
    _instances: dict = {}

    SCOPES = [
        'https://www.googleapis.com/auth/spreadsheets',
        'https://www.googleapis.com/auth/drive',
    ]

    SHEET_COLUMNS = [
        'Complaint ID',                                   # [0]  formula
        'message_id',                                     # [1]  dedup key
        'Date Reported', 'Customer Name',                 # [2-3]
        'Customer ID / Account', 'Phone Number',          # [4-5]
        'JBL Reported By', 'Branch / Region',            # [6-7]
        'Complaint Category', 'Complaint Description',    # [8-9]
        'raw_message', 'gps_link',                        # [10-11]
        'image_flag', 'source',                           # [12-13]
        'Loan Status', 'Loan at Risk',                    # [14-15] human
        'Risk Level', 'Status',                           # [16-17] human
        'Resolution Details', 'Date Resolved',            # [18-19] human
        'Days Open',                                      # [20]  formula
    ]

    FORMULA_COLUMNS = {'Complaint ID', 'Days Open'}
    DATE_COLUMNS = {'Date Reported'}
    BOT_WRITABLE_COLUMNS = {
        'message_id',
        'Date Reported',
        'Customer Name',
        'Customer ID / Account',
        'Phone Number',
        'JBL Reported By',
        'Branch / Region',
        'Complaint Description',
        'raw_message',
        'gps_link',
        'image_flag',
        'source',
    }
    CASE_UPDATE_WRITABLE_COLUMNS = {
        'Status',
        'Resolution Details',
        'Date Resolved',
        'Risk Level',
        'Loan at Risk',
    }

    # ------------------------------------------------------------------
    # Construction / caching
    # ------------------------------------------------------------------

    @classmethod
    def get_instance(
        cls,
        sheet_id: str = None,
        sheet_name: str = None,
        sheet_schema: dict = None,
    ) -> "GoogleSheetsService":
        """
        Return the cached service instance for *sheet_id* and *sheet_name*.

        If *sheet_id* is None, falls back to settings.GOOGLE_SHEET_ID.
        If *sheet_name* is None, falls back to settings.GOOGLE_SHEET_TAB_NAME.
        """
        effective_id = sheet_id or getattr(settings, 'GOOGLE_SHEET_ID', '')
        effective_name = sheet_name or getattr(settings, 'GOOGLE_SHEET_TAB_NAME', '')
        cache_key = (
            effective_id,
            effective_name,
            SheetSchema.fingerprint(sheet_schema),
        )
        if cache_key not in cls._instances:
            cls._instances[cache_key] = cls(
                sheet_id=effective_id,
                sheet_name=effective_name,
                sheet_schema=sheet_schema,
            )
        return cls._instances[cache_key]

    @classmethod
    def clear_instances(cls):
        """Flush the instance cache (useful in tests)."""
        cls._instances.clear()

    def __init__(
        self,
        sheet_id: str = None,
        sheet_name: str = None,
        sheet_schema: dict = None,
    ):
        """
        Initialise the service for a specific *sheet_id*.

        Prefer get_instance() over constructing directly.
        """
        self._initialized = False
        self.availability_failure = {}
        self._api_initialized = False
        self._sheet_id = sheet_id or getattr(settings, 'GOOGLE_SHEET_ID', '')
        self._sheet_name = sheet_name or getattr(settings, 'GOOGLE_SHEET_TAB_NAME', '')
        self.schema = SheetSchema.from_config(sheet_schema)
        self.sheet_columns = self.schema.columns
        self.header_row = self.schema.header_row
        self.data_start_row = self.header_row + 1
        self.formula_columns = self.schema.formula_headers
        self.bot_writable_columns = self.schema.bot_writable_headers
        self.case_update_writable_columns = self.schema.case_update_headers
        self.date_columns = self.schema.date_headers
        self._credentials_file = getattr(
            settings, 'GOOGLE_SERVICE_ACCOUNT_FILE', 'credentials.json'
        )
        self._sheets_api_service = None

        if not _google_sheets_available:
            logger.warning("Google Sheets service unavailable (gspread not installed)")
            return
        self._client = None
        self._sheet = None

    @property
    def _is_strict_complaint_register(self) -> bool:
        return bool(self.schema.strict_headers and self.schema.row_key_field == 'complaint_id')

    def _canonical_field_for_header(self, normalized_header: str) -> str:
        for field, header in self.schema.field_headers.items():
            if self._normalize_header(header) == normalized_header:
                return field
        return ''

    @staticmethod
    def _complaint_date_serial(value):
        """Return a locale-independent Google Sheets date serial."""
        if value in (None, ''):
            return ''
        parsed = value
        if isinstance(parsed, datetime):
            if parsed.tzinfo is not None:
                from django.utils import timezone
                parsed = timezone.localtime(parsed)
            parsed = parsed.date()
        elif not isinstance(parsed, date):
            text = str(parsed).strip()
            for pattern in ('%d-%m-%y', '%d/%m/%Y', '%d-%b-%Y', '%d-%B-%Y', '%Y-%m-%d'):
                try:
                    parsed = datetime.strptime(text, pattern).date()
                    break
                except ValueError:
                    continue
            if not isinstance(parsed, date):
                return value
        return (parsed - date(1899, 12, 30)).days

    def _complaint_projection_value(self, normalized_header: str, value):
        """Normalize only values leaving Django for a strict Complaint sheet."""
        if not self._is_strict_complaint_register:
            return value
        field = self._canonical_field_for_header(normalized_header)
        if field in self.schema.date_fields:
            return self._complaint_date_serial(value)
        if field == 'gps_link':
            text = str(value or '').strip()
            return text if urlparse(text).scheme.casefold() in {'http', 'https'} else ''
        if field in COMPLAINT_UPPERCASE_FIELDS and isinstance(value, str):
            return value.upper()
        return value

    def _sheet_input_option(self, normalized_header: str) -> str:
        if normalized_header in {
            self._normalize_header(column) for column in self.date_columns
        }:
            return 'USER_ENTERED'
        if (
            self._is_strict_complaint_register
            and self._canonical_field_for_header(normalized_header) == 'gps_link'
        ):
            return 'USER_ENTERED'
        return 'RAW'

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    def _initialize(self):
        """Lazy initialisation of the gspread client for this sheet."""
        if self._initialized:
            return

        if not _google_sheets_available:
            return

        if not self._sheet_id:
            self.availability_failure = {'phase': 'configuration'}
            logger.warning(
                "GoogleSheetsService: no sheet_id configured — skipping init"
            )
            return

        try:
            creds = Credentials.from_service_account_file(
                self._credentials_file,
                scopes=self.SCOPES,
            )
            self._client = gspread.authorize(creds)
            _set_google_client_timeout(self._client)

            if self._sheet_name:
                self._sheet = (
                    self._client.open_by_key(self._sheet_id)
                    .worksheet(self._sheet_name)
                )
            else:
                self._sheet = self._client.open_by_key(self._sheet_id).sheet1

            # Smoke-test only the configured header row.  Sheets are a
            # publication surface, so availability checks must not download
            # operational data rows merely to establish connectivity.
            self._sheet.row_values(self.header_row)

            # Optional: Google Sheets API v4 for dropdown metadata
            if _google_sheets_api_available:
                try:
                    import httplib2
                    from google_auth_httplib2 import AuthorizedHttp
                    from core.services.external_resilience import budget_google_http
                    timeout = max(1, int(getattr(settings, 'API_REQUEST_TIMEOUT', 10) or 10))
                    self._sheets_api_service = build(
                        'sheets', 'v4', http=AuthorizedHttp(creds, http=budget_google_http(httplib2.Http(timeout=timeout), timeout)),
                        cache_discovery=False,
                    )
                    self._api_initialized = True
                    logger.debug(
                        f"Sheets API v4 ready for sheet {self._sheet_id}"
                    )
                except Exception as exc:
                    logger.warning(
                        f"Could not init Sheets API v4 for {self._sheet_id}: {exc}"
                    )

            self._initialized = True
            self.availability_failure = {}
            logger.info(
                f"GoogleSheetsService initialised for sheet {self._sheet_id}"
            )

        except FileNotFoundError:
            self.availability_failure = {'phase': 'configuration'}
            logger.error(
                f"Credentials file not found: {self._credentials_file}"
            )
        except Exception as exc:
            response = getattr(exc, 'response', None)
            provider_status = getattr(response, 'status_code', None) or getattr(exc, 'status_code', None)
            try:
                provider_status = int(provider_status) if provider_status else None
            except (TypeError, ValueError):
                provider_status = None
            configuration = provider_status in {400, 401, 403, 404} or type(exc).__name__ in {'WorksheetNotFound', 'SpreadsheetNotFound', 'DefaultCredentialsError', 'RefreshError'}
            self.availability_failure = {'phase': 'configuration' if configuration else 'connection', 'provider_status': provider_status}
            logger.error(
                f"Failed to initialise Google Sheets ({self._sheet_id}): {exc}",
                exc_info=True,
            )

    def is_available(self) -> bool:
        """Return True if the service is ready to write."""
        if not _google_sheets_available:
            self.availability_failure = {'phase': 'configuration'}
            return False
        try:
            self._initialize()
            return self._initialized
        except Exception:
            return False

    def get_or_create_worksheet(self, title: str, *, rows: int = 100, cols: int = 20):
        """Return a workbook tab, creating it only when it is explicitly needed.

        Support tabs such as ``TAT TARGETS`` cannot be opened through the
        normal worksheet-specific initialiser until they exist. This helper is
        deliberately opt-in so normal case writes never create a tab by typo.
        """
        if not _google_sheets_available or not self._sheet_id:
            return None
        try:
            creds = Credentials.from_service_account_file(
                self._credentials_file,
                scopes=self.SCOPES,
            )
            client = gspread.authorize(creds)
            _set_google_client_timeout(client)
            workbook = client.open_by_key(self._sheet_id)
            try:
                worksheet = workbook.worksheet(title)
            except gspread.exceptions.WorksheetNotFound:
                worksheet = workbook.add_worksheet(title=title, rows=rows, cols=cols)
                logger.info('Created support worksheet %s in %s.', title, self._sheet_id)
            if self._sheet_name == title:
                self._client = client
                self._sheet = worksheet
                self._initialized = True
            return worksheet
        except Exception as exc:
            logger.warning('Could not create or open worksheet %s in %s: %s', title, self._sheet_id, exc)
            return None

    # ------------------------------------------------------------------
    # Validation helpers
    # ------------------------------------------------------------------

    def validate_sheet_structure(self) -> tuple:
        """
        Validate that the Google Sheet contains the expected schema headers.

        Returns (is_valid: bool, error_message: str).
        ABORTS the append if invalid (fail-safe).
        """
        if not self.is_available():
            return False, "Google Sheets not available"

        try:
            actual_header = self._upgrade_complaint_headers()
            self._operation_headers = tuple(actual_header)
            if not actual_header:
                return False, f"Sheet header row {self.header_row} is empty"

            normalized_header = [self._normalize_header(h) for h in actual_header]
            expected_header = [self._normalize_header(h) for h in self.sheet_columns]

            duplicates = sorted({
                h for h in normalized_header
                if h and normalized_header.count(h) > 1
            })
            if duplicates:
                error = (
                    f"Duplicate sheet header(s): {duplicates}. "
                    "Header names must be unique for safe column lookup."
                )
                logger.error(f"Sheet structure validation failed: {error}")
                return False, error

            missing = [
                expected
                for expected, normalized in zip(self.sheet_columns, expected_header)
                if normalized not in normalized_header
            ]

            if missing:
                error = (
                    "Missing required sheet column(s): "
                    + ", ".join(missing[:5])
                    + self._sheet_diagnostics(actual_header, missing)
                )
                logger.error(f"Sheet structure validation failed: {error}")
                return False, error

            logger.debug(
                f"Sheet structure OK for sheet {self._sheet_id}"
            )
            return True, ""

        except Exception as exc:
            error = f"Failed to validate sheet structure: {exc}"
            logger.error(error, exc_info=True)
            return False, error

    def _upgrade_complaint_headers(self):
        """Upgrade only the known Complaint register contract, without moving data."""
        headers = self._header_values()
        if not self._is_strict_complaint_register or 'addressed_to' not in self.schema.field_headers:
            return headers
        aliases = {'jbl reported by': 'Reported By', 'jbl verification comments': 'JBL Comments',
                   'verification comments': 'JBL Comments'}

        def proposed(current):
            renamed = [aliases.get(str(value).strip().lower(), value) for value in current]
            normalized = [self._normalize_header(value) for value in renamed if value]
            required = {self._normalize_header(value) for value in self.sheet_columns if value != self.schema.header('addressed_to')}
            if len(normalized) != len(set(normalized)):
                raise ValueError('Duplicate Complaint header aliases; review the register before publication.')
            if not required.issubset(normalized):
                return current
            if self._normalize_header('Addressed To') not in normalized:
                # Append beyond every existing column; even unnamed cells below survive.
                renamed += [''] * max(0, self._sheet.col_count - len(renamed))
                renamed.append('Addressed To')
            return renamed

        if proposed(headers) == headers:
            return headers
        from core.services.miniapp_deletion_sheets import sheet_mutation
        with sheet_mutation():
            headers = self._header_values()
            target = proposed(headers)
            if target != headers:
                if len(target) > self._sheet.col_count:
                    self._sheet.add_cols(len(target) - self._sheet.col_count)
                updates = [{'range': f'{self._column_letter(index)}{self.header_row}', 'values': [[value]]}
                           for index, value in enumerate(target, 1)
                           if value and (index > len(headers) or value != headers[index - 1])]
                self._sheet.batch_update(updates, value_input_option='RAW')
                actual = self._header_values()
                if actual != target:
                    raise ValueError('Complaint header upgrade could not be verified; retry publication.')
                return actual
            return headers

    def get_valid_complaint_categories(self) -> list:
        """
        Fetch valid Complaint Category values from the sheet's dropdown rules.
        Uses Google Sheets API v4 metadata.  Returns [] if unavailable.
        """
        if not self.is_available():
            return []

        if not getattr(self, '_api_initialized', False):
            logger.debug(
                "Sheets API v4 not initialised — skipping category validation"
            )
            return []

        try:
            category_index = self._header_index(
                self.schema.header('complaint_category')
            )
            if not category_index:
                return []
            category_index -= 1

            metadata = (
                self._sheets_api_service.spreadsheets()
                .get(
                    spreadsheetId=self._sheet_id,
                    fields='sheets.data(rowData(values(dataValidation)))',
                )
                .execute()
            )

            valid_categories = []
            for sheet in metadata.get('sheets', []):
                title = sheet.get('properties', {}).get('title', '')
                if self._sheet_name and title != self._sheet_name:
                    continue

                for row_idx, row in enumerate(
                    sheet.get('data', [{}])[0].get('rowData', [])
                ):
                    if row_idx == self.header_row - 1:
                        continue  # skip header
                    values = row.get('values', [])
                    if len(values) > category_index:
                        dv = values[category_index].get('dataValidation', {})
                        if dv.get('type') == 'LIST':
                            cats = dv.get('condition', {}).get('values', [])
                            if cats:
                                valid_categories.extend(cats)
                                return list(set(valid_categories))

            return valid_categories

        except Exception as exc:
            logger.warning(
                f"Error fetching complaint categories via API v4: {exc}",
                exc_info=True,
            )
            return []

    def validate_complaint_category(self, category: str) -> tuple:
        """
        Validate *category* against the sheet's dropdown list.
        Empty values are always allowed (staff fills in later).
        Returns (is_valid: bool, message: str).
        """
        if not category or not category.strip():
            return True, ""

        category = category.strip()
        valid = self.get_valid_complaint_categories()

        if valid and category not in valid:
            msg = (
                f"Complaint category {category!r} not in valid list: {valid}. "
                "May cause Google Sheets validation error."
            )
            logger.warning(msg)
            return False, msg

        return True, ""

    # ------------------------------------------------------------------
    # Write operations
    # ------------------------------------------------------------------

    def append_row(
        self,
        row: list,
        message_id: str = None,
        skip_validation: bool = False,
    ) -> bool:
        """
        Append a single 21-column row to the sheet.

        Safety checks (in order):
        1. Sheet structure validation   — ABORT on mismatch
        2. Idempotency check            — skip if message_id already exists
        3. Row length validation        — ABORT if wrong length
        4. Category validation          — WARN and continue if invalid
        """
        if not self.is_available():
            logger.warning(
                f"Google Sheets unavailable for sheet {self._sheet_id}, "
                "skipping append"
            )
            return False

        try:
            # ── 1. Structure validation ───────────────────────────────
            if not skip_validation:
                is_valid, error_msg = self.validate_sheet_structure()
                if not is_valid:
                    logger.error(
                        f"ABORT: structure validation failed for sheet "
                        f"{self._sheet_id}: {error_msg}"
                    )
                    return False

            # ── 2. Idempotency ────────────────────────────────────────
            if message_id and self._message_exists(message_id):
                logger.info(
                    f"Message {message_id} already in sheet {self._sheet_id}, skipping"
                )
                return True

            # ── 3. Row length ─────────────────────────────────────────
            if len(row) != len(self.sheet_columns):
                logger.error(
                    f"Row length mismatch for sheet {self._sheet_id}: "
                    f"expected {len(self.sheet_columns)}, got {len(row)}"
                )
                return False

            # ── 4. Category validation (defensive — warn only) ────────
            category_header = self.schema.header('complaint_category')
            category_index = next(
                (
                    idx for idx, column in enumerate(self.sheet_columns)
                    if self._normalize_header(column)
                    == self._normalize_header(category_header)
                ),
                None,
            )
            complaint_category = (
                row[category_index]
                if category_index is not None and len(row) > category_index
                else ""
            )
            cat_valid, cat_msg = self.validate_complaint_category(
                complaint_category
            )
            if not cat_valid:
                logger.warning(
                    f"Category validation warning for sheet {self._sheet_id}: "
                    f"{cat_msg}"
                )

            # ── 5. Write ──────────────────────────────────────────────
            written_row = self._write_row_to_next_case_slot(row)
            status_header = self.schema.header('status')
            if status_header in self.sheet_columns:
                self._format_complaint_status_rows([
                    (written_row, row[self.sheet_columns.index(status_header)]),
                ])
            self._format_complaint_date_rows([written_row])
            logger.info(
                f"Wrote row {written_row} to sheet {self._sheet_id}: "
                f"message_id={message_id or 'unknown'}"
            )
            return True

        except Exception as exc:
            logger.error(
                f"Failed to append row to sheet {self._sheet_id}: {exc}",
                exc_info=True,
            )
            return False

    def append_rows(self, rows: list, message_ids: list = None) -> dict:
        """
        Append multiple rows to the sheet.

        The case register has formula and human-owned columns, so this does not
        use Google Sheets append semantics. It reads existing message IDs once,
        computes the next available case row once, and writes bot-owned columns
        in chunked batch updates with quota-safe retry.
        """
        result = {
            'success_count': 0,
            'failed_count': 0,
            'errors': [],
            'synced_message_ids': [],
            'failure_details': {},
        }

        if not self.is_available():
            logger.warning(
                f"Google Sheets unavailable for sheet {self._sheet_id}"
            )
            result['failed_count'] = len(rows)
            result['errors'].append("Google Sheets service unavailable")
            return result

        try:
            existing = self._get_existing_message_ids() if message_ids else set()
        except Exception:
            result['failed_count'] = len(rows)
            result['errors'].append('Could not verify existing Sheet IDs. Retry publication.')
            return result
        pending = []
        for i, row in enumerate(rows):
            mid = message_ids[i] if message_ids and i < len(message_ids) else None

            if mid and mid in existing:
                logger.info(
                    f"Message {mid} already in sheet {self._sheet_id}, skipping"
                )
                result['success_count'] += 1
                result['synced_message_ids'].append(mid)
                continue

            if len(row) != len(self.sheet_columns):
                logger.error(
                    f"Row {i+1} length mismatch for sheet {self._sheet_id}"
                )
                result['failed_count'] += 1
                result['errors'].append(f"Invalid row length for row {i + 1}")
                if mid:
                    result['failure_details'][mid] = 'Invalid row length'
                continue

            pending.append((i, row, mid))
            if mid:
                existing.add(mid)

        if pending:
            try:
                self._write_rows_to_case_slots_bulk([row for _, row, _ in pending])
                result['success_count'] += len(pending)
                result['synced_message_ids'].extend(
                    mid for _, _, mid in pending if mid
                )
            except Exception as exc:
                err = str(exc)
                logger.error(
                    f"Bulk append to sheet {self._sheet_id} failed: {err}",
                    exc_info=True,
                )
                result['failed_count'] += len(pending)
                result['errors'].append(err)
                for i, _, mid in pending:
                    if mid:
                        result['failure_details'][mid] = err
                    else:
                        result['errors'].append(f"Failed to append row {i + 1}")

        logger.info(
            f"Batch append to {self._sheet_id}: "
            f"{result['success_count']} ok, {result['failed_count']} failed"
        )
        return result

    def _case_requests(self, headers, row_number, columns, link_runs):
        plain, requests = [], []
        for column, value, option in columns:
            field = self._canonical_field_for_header(self._normalize_header(headers[column - 1]))
            runs = (link_runs or {}).get(field) if field in ('resolution_details', 'resolution_history', 'resolution_comments', 'jbl_verification_comments') else None
            if not self._is_strict_complaint_register and not runs:
                plain.append((column, value, option))
                continue
            # One atomic write per snapshot, including dates, links and status colours.
            entered = {'numberValue': value} if isinstance(value, (int, float)) else {'stringValue': '' if value is None else str(value)}
            cell = {'userEnteredValue': entered}
            fields = ['userEnteredValue']
            if runs:
                cell['textFormatRuns'] = runs
                fields.append('textFormatRuns')
            style = None
            if field in self.schema.date_fields:
                style = COMPLAINT_DATE_NUMBER_FORMAT
            elif field == 'status':
                style = COMPLAINT_STATUS_FORMATS.get(value)
            elif field == 'gps_link' and value:
                cell['textFormatRuns'] = [{'startIndex': 0, 'format': {'link': {'uri': value}}}]
                fields.append('textFormatRuns')
            if style:
                cell['userEnteredFormat'] = style
                fields.extend(f'userEnteredFormat.{key}' for key in style)
            requests.append({'updateCells': {
                'start': {'sheetId': self._sheet.id, 'rowIndex': row_number - 1, 'columnIndex': column - 1},
                'rows': [{'values': [cell]}], 'fields': ','.join(fields),
            }})
        return plain, requests

    def write_complaint_snapshots(self, snapshots):
        """One validated register and a single verified write per batch."""
        from core.services.sheet_columns import NamedColumns, assert_columns_unchanged, verify_values
        if not self._is_strict_complaint_register or not 1 <= len(snapshots) <= 25:
            raise ValueError('Invalid complaint batch.')
        headers = self._operation_headers
        layout = NamedColumns(headers)
        key = layout.column(self.schema.header('complaint_id')) - 1
        create = any(initial is not None for _, _, initial in snapshots.values())
        if create:
            if len(snapshots) > 10:
                raise ValueError('Too many new complaints.')
            rows = self._sheet.get_all_values()
            keys = [row[key] if key < len(row) else '' for row in rows]
            next_row = self._next_case_row_from_values(headers, rows)
        else:
            letter = self._column_letter(key + 1)
            head, ids = self._sheet.batch_get([f'{self.header_row}:{self.header_row}', f'{letter}:{letter}'])
            if not head or NamedColumns(head[0]).fingerprint != layout.fingerprint:
                raise ValueError('Complaint headers changed.')
            keys = [row[0] if row else '' for row in ids]
        positions = {}
        for number, ref in enumerate(keys[self.header_row:], self.data_start_row):
            if ref in snapshots:
                if ref in positions:
                    raise InvalidBatch('Duplicate Complaint ID.')
                positions[ref] = number
        requests, expected = [], {}
        for ref, (updates, runs, initial) in snapshots.items():
            if not ref:
                raise InvalidBatch('Missing Complaint ID.')
            number = positions.get(ref)
            allowed = list(self.case_update_writable_columns)
            values = {}
            if number is None:
                if initial is None or next_row in expected:
                    raise InvalidBatch('Missing published Complaint row.')
                number = next_row
                next_row += 1
                allowed.extend(self.bot_writable_columns)
                values.update(initial)
                values[self.schema.normalize(self.schema.header('row_number'))] = str(number - self.header_row)
            values.update(self.schema.update_values_by_header(updates))
            owned = {self.schema.normalize(h) for h in allowed}
            columns = [(i+1, self._complaint_projection_value(h, values[h]), 'RAW')
                       for i, h in enumerate(layout.fingerprint) if h in owned and h in values]
            _, changes = self._case_requests(headers, number, columns, runs)
            requests.extend(changes)
            expected[number] = {i-1: value for i, value, _ in columns}
            expected[number][key] = ref
        if create:
            capacity = max(len(rows), getattr(self._sheet, 'row_count', next_row))
            if len(positions) < len(snapshots) and next_row - 1 > capacity:
                requests.insert(0, {'appendDimension': {
                    'sheetId': self._sheet.id, 'dimension': 'ROWS', 'length': next_row - 1 - capacity,
                }})
            assert_columns_unchanged(self._sheet, layout, header_row=self.header_row)
        if len(snapshots) > 1:
            import json
            if len(json.dumps(requests).encode()) > 1_800_000:
                raise InvalidBatch('Split oversized register batch.')
        self._sheet.spreadsheet.batch_update({'requests': requests})
        pages = self._sheet.batch_get([f'A{n}:{self._column_letter(len(headers))}{n}' for n in expected],
                                      value_render_option='UNFORMATTED_VALUE')
        for page, wanted in zip(pages, expected.values(), strict=True):
            verify_values(page[0] if page else [], wanted)

    def update_case_row(self, record_key: str, updates: dict, *, link_runs=None) -> bool:
        """
        Update allowlisted canonical columns for an existing case row.

        The row is located by the configured Complaint ID header. The schema
        owns the allowlist; identifiers and unrelated cells survive.
        """
        if not record_key:
            logger.error("Cannot update case row without a Complaint ID")
            return False
        if not self.is_available():
            logger.warning(
                f"Google Sheets unavailable for sheet {self._sheet_id}, "
                f"cannot update case {record_key}"
            )
            return False

        try:
            is_valid, error_msg = self.validate_sheet_structure()
            if not is_valid:
                logger.error(
                    f"ABORT: structure validation failed for case update "
                    f"{self._sheet_id}: {error_msg}"
                )
                return False

            headers = self._operation_headers
            row_number = self._row_number_for_record_key(record_key)
            if not row_number:
                logger.warning(
                    f"Could not find Complaint ID={record_key} in sheet "
                    f"{self._sheet_id}"
                )
                return False

            writable = {
                self._normalize_header(column)
                for column in self.case_update_writable_columns
            }
            values_by_header = {
                header: self._complaint_projection_value(header, value)
                for header, value in self.schema.update_values_by_header(updates or {}).items()
            }

            columns = []
            for zero_idx, header in enumerate(headers):
                normalized = self._normalize_header(header)
                if normalized not in writable or normalized not in values_by_header:
                    continue
                input_option = self._sheet_input_option(normalized)
                columns.append((
                    zero_idx + 1,
                    values_by_header.get(normalized, ''),
                    input_option,
                ))

            if not columns:
                logger.info(f"No allowed case update fields for {record_key}")
                return True

            plain, requests = self._case_requests(headers, row_number, columns, link_runs)
            if requests:
                self._assert_header_freshness()
                self._sheet.spreadsheet.batch_update({'requests': requests})
            for group in self._group_consecutive_columns(plain):
                start_col = group[0][0]
                end_col = group[-1][0]
                values = [[value for _, value, _ in group]]
                range_name = (
                    f"{self._column_letter(start_col)}{row_number}:"
                    f"{self._column_letter(end_col)}{row_number}"
                )
                self._update_range(
                    range_name,
                    values,
                    value_input_option=group[0][2],
                )

            status_value = (updates or {}).get('status')
            if plain and status_value is not None:
                self._format_complaint_status_rows([(row_number, status_value)])

            from core.services.sheet_columns import verify_cells
            verify_cells(self._sheet, row_number, {column - 1: value for column, value, _ in columns})

            logger.info(
                f"Updated case row {row_number} in sheet {self._sheet_id}: "
                f"complaint_id={record_key}"
            )
            return True
        except (Timeout, TimeoutError):
            logger.warning("Complaint Sheet update timed out for %s. Publication remains unverified.", record_key)
            return False
        except Exception as exc:
            logger.error(
                f"Failed to update case {record_key} in sheet "
                f"{self._sheet_id}: {exc}",
                exc_info=True,
            )
            return False

    def fetch_rows(self) -> list[dict]:
        """
        Read all non-empty data rows from the sheet using the live headers.

        Returns a list of dicts:
        {
            "row_number": 2,
            "values": {"message_id": "MSG_...", ...}
        }
        Header names are normalized with the same rules used for writes, so
        column reordering in Sheets does not break the import.
        """
        if not self.is_available():
            logger.warning(
                f"Google Sheets unavailable for sheet {self._sheet_id}, "
                "cannot fetch rows"
            )
            return []

        values = self._sheet.get_all_values()
        if not values:
            return []

        if len(values) < self.header_row:
            return []

        headers = values[self.header_row - 1]
        from core.services.sheet_columns import NamedColumns
        columns = NamedColumns(headers, sheet_name=self._sheet_name)
        rows = []
        for row_number, row in enumerate(
            values[self.header_row:],
            start=self.data_start_row,
        ):
            if not any(str(cell or '').strip() for cell in row):
                continue
            columns.validate_row(row)

            values_by_header = {}
            for idx, header in enumerate(headers):
                key = self._normalize_header(header)
                if not key or key in values_by_header:
                    continue
                values_by_header[key] = row[idx] if idx < len(row) else ''

            rows.append({
                'row_number': row_number,
                'values': values_by_header,
            })

        return rows

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _message_exists(self, message_id: str) -> bool:
        return message_id in self._column_values_by_header(self.schema.header(self.schema.row_key_field))

    def _get_existing_message_ids(self) -> set:
        return set(self._column_values_by_header(self.schema.header(self.schema.row_key_field)))

    def _row_number_for_record_key(self, message_id: str) -> Optional[int]:
        from core.services.sheet_columns import NamedColumns
        key_column = NamedColumns(self._operation_headers).column(self.schema.header(self.schema.row_key_field))
        keys = self._sheet.col_values(key_column)
        matches = [i for i, key in enumerate(keys, 1) if i > self.header_row and key == message_id]
        if len(matches) > 1:
            raise ValueError('Duplicate Sheet reference. Review the register before publication.')
        return matches[0] if matches else None

    @staticmethod
    def _normalize_header(header: str) -> str:
        from core.services.sheet_columns import normalize_column_name
        return normalize_column_name(header)

    def _sheet_diagnostics(self, headers: list, missing: list = None) -> str:
        found = [str(header or '').strip() for header in (headers or []) if str(header or '').strip()]
        configured = [
            f"{field}={header}"
            for field, header in sorted((self.schema.field_headers or {}).items())
        ]
        sheet_id = str(self._sheet_id or '')
        sanitized_id = (
            f"{sheet_id[:6]}...{sheet_id[-4:]}"
            if len(sheet_id) > 12 else sheet_id
        )
        parts = [
            f"; spreadsheet={sanitized_id or 'not configured'}",
            f" worksheet={self._sheet_name or 'default'}",
            f" header_row={self.header_row}",
            f" headers_found={found[:30]}",
        ]
        if missing:
            parts.append(f" missing={missing[:30]}")
        parts.append(f" configured_mappings={configured[:30]}")
        return ''.join(parts)

    def _header_values(self) -> list:
        from core.services.sheet_columns import NamedColumns
        headers = self._sheet.row_values(self.header_row)
        NamedColumns(headers, sheet_name=self._sheet_name)
        return headers

    def _header_index(self, header_name: str) -> Optional[int]:
        """Return the 1-based column index for a header name."""
        from core.services.sheet_columns import NamedColumns
        return NamedColumns(self._header_values(), sheet_name=self._sheet_name).column(header_name)

    def _column_values_by_header(self, header_name: str) -> list:
        column_index = self._header_index(header_name)
        if not column_index:
            return []
        return self._sheet.col_values(column_index)

    def _format_row_for_current_headers(self, row: list) -> list:
        """
        Reorder the internal row to match the sheet's current header order.

        This keeps appends safe when staff move columns around. Unknown extra
        sheet columns are left blank.
        """
        headers = self._header_values()

        values_by_header = {
            self._normalize_header(column): row[idx]
            for idx, column in enumerate(self.sheet_columns)
        }
        return [
            values_by_header.get(self._normalize_header(header), '')
            for header in headers
        ]

    def _write_rows_to_case_slots_bulk(self, rows: list[list]) -> None:
        """Write many case rows with one sheet read and chunked batch updates."""
        if not rows:
            return
        headers = self._header_values()
        self._operation_headers = tuple(headers)
        if not isinstance(headers, list) or not headers:
            raise ValueError("Sheet headers are not available")

        sheet_values = self._sheet.get_all_values()
        target_row = self._next_case_row_from_values(headers, sheet_values)
        writable = {
            self._normalize_header(column)
            for column in self.bot_writable_columns
        }
        columns = []
        for zero_idx, header in enumerate(headers):
            normalized = self._normalize_header(header)
            if normalized in writable:
                input_option = self._sheet_input_option(normalized)
                columns.append((zero_idx + 1, normalized, input_option))
        column_groups = self._group_consecutive_columns(columns)
        if not column_groups:
            raise ValueError('No bot-writable columns found in sheet headers')

        chunk_size = int(getattr(settings, 'CASE_BATCH_SHEET_CHUNK_SIZE', 100) or 100)
        chunk_size = max(1, min(chunk_size, 300))
        for offset in range(0, len(rows), chunk_size):
            chunk = rows[offset:offset + chunk_size]
            start_row = target_row + offset
            self._write_case_slot_chunk(column_groups, chunk, start_row)

    def _write_case_slot_chunk(
        self,
        column_groups: list,
        rows: list[list],
        start_row: int,
    ) -> None:
        values_by_row = []
        for row_offset, row in enumerate(rows):
            values = {
                self._normalize_header(column): self._complaint_projection_value(
                    self._normalize_header(column), row[idx],
                )
                for idx, column in enumerate(self.sheet_columns)
            }
            values[self._normalize_header(self.schema.header('row_number'))] = str(
                start_row + row_offset - self.header_row
            )
            values_by_row.append(values)

        ranges_by_option = {}
        for group in column_groups:
            start_col = group[0][0]
            end_col = group[-1][0]
            input_option = group[0][2]
            range_name = (
                f"{self._column_letter(start_col)}{start_row}:"
                f"{self._column_letter(end_col)}{start_row + len(rows) - 1}"
            )
            values = []
            for values_by_header in values_by_row:
                values.append([
                    values_by_header.get(normalized_header, '')
                    for _, normalized_header, _ in group
                ])
            ranges_by_option.setdefault(input_option, []).append({
                'range': range_name,
                'values': values,
            })

        for input_option, payload in ranges_by_option.items():
            self._batch_update_with_retry(payload, input_option)
        status_header = self._normalize_header(self.schema.header('status'))
        self._format_complaint_status_rows([
            (start_row + offset, values.get(status_header, ''))
            for offset, values in enumerate(values_by_row)
        ])
        self._format_complaint_date_rows([
            start_row + offset for offset in range(len(values_by_row))
        ])

    def _format_complaint_status_rows(self, rows: list[tuple[int, object]]) -> None:
        """Colour projected status cells without making formatting authoritative."""
        if self.schema.row_key_field != 'complaint_id' or not rows:
            return
        headers = self._header_values()
        normalized_status = self._normalize_header(self.schema.header('status'))
        try:
            status_column = next(
                index + 1 for index, header in enumerate(headers)
                if self._normalize_header(header) == normalized_status
            )
        except StopIteration:
            return
        formats = []
        for row_number, raw_status in rows:
            style = COMPLAINT_STATUS_FORMATS.get(str(raw_status or '').strip().upper())
            if not style:
                continue
            cell = f'{self._column_letter(status_column)}{int(row_number)}'
            formats.append({'range': cell, 'format': style})
        if not formats:
            return
        try:
            if hasattr(self._sheet, 'batch_format'):
                self._sheet.batch_format(formats)
            elif hasattr(self._sheet, 'format'):
                for item in formats:
                    self._sheet.format(item['range'], item['format'])
        except Exception:
            # Values remain canonical even when a cosmetic format call fails.
            logger.warning(
                'Could not apply complaint status highlighting in sheet %s.',
                self._sheet_id, exc_info=True,
            )

    def _format_complaint_date_rows(
        self, row_numbers: list[int], *, only_headers: set[str] | None = None,
    ) -> None:
        """Match the Complaints register's unpadded day and abbreviated month."""
        if not self._is_strict_complaint_register or not row_numbers:
            return
        headers = self._header_values()
        date_headers = {
            self._normalize_header(column) for column in self.date_columns
        }
        if only_headers is not None:
            date_headers &= set(only_headers)
        date_columns = [
            index + 1 for index, header in enumerate(headers)
            if self._normalize_header(header) in date_headers
        ]
        formats = [
            {
                'range': f'{self._column_letter(column)}{int(row_number)}',
                'format': COMPLAINT_DATE_NUMBER_FORMAT,
            }
            for row_number in row_numbers
            for column in date_columns
        ]
        if not formats:
            return
        try:
            if hasattr(self._sheet, 'batch_format'):
                self._sheet.batch_format(formats)
            elif hasattr(self._sheet, 'format'):
                for item in formats:
                    self._sheet.format(item['range'], item['format'])
        except Exception:
            logger.warning(
                'Could not apply complaint date formatting in sheet %s.',
                self._sheet_id, exc_info=True,
            )

    def _batch_update_with_retry(self, payload: list[dict], value_input_option: str) -> None:
        """Write a batch through the shared bounded retry/circuit policy.

        The persisted operation key is derived from the target and exact
        payload so a transport retry cannot append or update the same ranges
        twice. Sheets remains a synchronized register; a failed operation is
        recorded for the owning workflow instead of being silently discarded.
        """
        from core.services.external_resilience import (
            execute_operation,
            payload_digest,
            reserve_operation,
        )

        self._assert_header_freshness()
        digest = payload_digest((self._sheet_id, self._sheet_name, value_input_option, payload))
        operation, _ = reserve_operation(
            integration='google_sheets',
            operation_type='batch_update',
            deduplication_key=f'google-sheets:batch-update:{digest}',
            source_model='GoogleSheetsService',
            source_id=f'{self._sheet_id}:{self._sheet_name}',
            operation_payload=(value_input_option, payload),
            metadata={'range_count': len(payload), 'value_input_option': value_input_option},
            max_attempts=int(getattr(settings, 'GOOGLE_SHEETS_MAX_RETRIES', 4) or 4),
        )

        def write_batch() -> None:
            self._assert_header_freshness()
            self._sheet.batch_update(
                payload,
                value_input_option=value_input_option,
            )

        execute_operation(operation, write_batch)

    def _next_case_row_from_values(self, headers: list, rows: list[list]) -> int:
        """Return next data row from already-read sheet values."""
        if not rows:
            return self.data_start_row

        formula_columns = {
            self._normalize_header(column)
            for column in self.formula_columns
        }
        data_indices = [
            idx for idx, header in enumerate(headers)
            if self._normalize_header(header) not in formula_columns
        ]

        last_data_row = self.header_row
        for row_number, row in enumerate(
            rows[self.header_row:],
            start=self.data_start_row,
        ):
            if any(
                idx < len(row) and str(row[idx] or '').strip()
                for idx in data_indices
            ):
                last_data_row = row_number

        return last_data_row + 1

    @staticmethod
    def _is_google_quota_error(exc: Exception) -> bool:
        text = str(exc).lower()
        return any(
            marker in text
            for marker in (
                'resource_exhausted',
                'rate_limit',
                'quota exceeded',
                '429',
                'read requests per minute',
                'write requests per minute',
            )
        )

    def _write_row_to_next_case_slot(self, row: list) -> int:
        """
        Write bot-controlled columns into the next real case row.

        Google Sheets append semantics can place new rows below formula-filled
        or sorted ranges. This chooses the next row by actual case data and
        leaves formula and human workflow columns untouched.
        """
        headers = self._header_values()
        self._operation_headers = tuple(headers)
        if not isinstance(headers, list) or not headers:
            raise ValueError("Sheet headers are not available")

        target_row = self._next_case_row(headers)
        values_by_header = {
            self._normalize_header(column): self._complaint_projection_value(
                self._normalize_header(column), row[idx],
            )
            for idx, column in enumerate(self.sheet_columns)
        }
        values_by_header[self._normalize_header(self.schema.header('row_number'))] = str(
            target_row - self.header_row
        )
        writable = {
            self._normalize_header(column)
            for column in self.bot_writable_columns
        }

        columns = []
        for zero_idx, header in enumerate(headers):
            normalized = self._normalize_header(header)
            if normalized in writable:
                input_option = self._sheet_input_option(normalized)
                columns.append((
                    zero_idx + 1,
                    values_by_header.get(normalized, ''),
                    input_option,
                ))

        for group in self._group_consecutive_columns(columns):
            start_col = group[0][0]
            end_col = group[-1][0]
            values = [[value for _, value, _ in group]]
            input_option = group[0][2]
            range_name = (
                f"{self._column_letter(start_col)}{target_row}:"
                f"{self._column_letter(end_col)}{target_row}"
            )
            self._update_range(
                range_name,
                values,
                value_input_option=input_option,
            )

        return target_row

    def _next_case_row(self, headers: list) -> int:
        """Return the next row after real case data, ignoring formula columns."""
        rows = self._sheet.get_all_values()
        if not rows:
            return self.data_start_row

        formula_columns = {
            self._normalize_header(column)
            for column in self.formula_columns
        }
        data_indices = [
            idx for idx, header in enumerate(headers)
            if self._normalize_header(header) not in formula_columns
        ]

        last_data_row = self.header_row
        for row_number, row in enumerate(
            rows[self.header_row:],
            start=self.data_start_row,
        ):
            if any(
                idx < len(row) and str(row[idx] or '').strip()
                for idx in data_indices
            ):
                last_data_row = row_number

        return last_data_row + 1

    def _assert_header_freshness(self) -> None:
        from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
        headers = getattr(self, '_operation_headers', None)
        if headers is None:
            raise ValueError('Resolve named worksheet columns before writing.')
        assert_columns_unchanged(self._sheet, NamedColumns(headers), header_row=self.header_row)

    def _update_range(
        self,
        range_name: str,
        values: list,
        value_input_option: str = 'RAW',
    ) -> None:
        self._assert_header_freshness()
        try:
            self._sheet.update(
                range_name,
                values,
                value_input_option=value_input_option,
            )
        except TypeError:
            self._sheet.update(
                values=values,
                range_name=range_name,
                value_input_option=value_input_option,
            )

    @staticmethod
    def _group_consecutive_columns(columns: list) -> list:
        if not columns:
            return []

        groups = [[columns[0]]]
        for column in columns[1:]:
            if (
                column[0] == groups[-1][-1][0] + 1
                and column[2] == groups[-1][-1][2]
            ):
                groups[-1].append(column)
            else:
                groups.append([column])
        return groups

    @staticmethod
    def _column_letter(column_index: int) -> str:
        letters = ''
        while column_index:
            column_index, remainder = divmod(column_index - 1, 26)
            letters = chr(65 + remainder) + letters
        return letters

    def get_sheet_url(self) -> str:
        if self._sheet_id:
            return (
                f"https://docs.google.com/spreadsheets/d/{self._sheet_id}"
            )
        return ''


# ---------------------------------------------------------------------------
# Module-level convenience functions
# ---------------------------------------------------------------------------

def get_sheets_service(
    sheet_id: str = None,
    sheet_name: str = None,
    sheet_schema: dict = None,
) -> GoogleSheetsService:
    """
    Return the GoogleSheetsService instance for *sheet_id* and *sheet_name*.

    Falls back to settings when values are None.
    """
    return GoogleSheetsService.get_instance(
        sheet_id=sheet_id,
        sheet_name=sheet_name,
        sheet_schema=sheet_schema,
    )


@guarded_publication
def append_parsed_message_to_sheet(
    parsed_message,
    sheet_id: str = None,
    sheet_name: str = None,
    sheet_schema: dict = None,
) -> bool:
    """
    Append a ParsedMessage to the correct Google Sheet.

    *sheet_id* and *sheet_name* should belong to the message's group.
    Falls back to settings.GOOGLE_SHEET_ID when None.
    """
    from core.services.complaint_routing import addressed_team
    if addressed_team(parsed_message) == 'JBL':
        return False
    service = get_sheets_service(
        sheet_id=sheet_id,
        sheet_name=sheet_name,
        sheet_schema=sheet_schema,
    )
    row = service.schema.row_for_message(parsed_message)
    if service.schema.row_key_field == 'complaint_id':
        try:
            record_key = parsed_message.complaint_control.reference_number
        except Exception:
            record_key = ''
    else:
        record_key = parsed_message.message_id
    success = False
    error_message = ''

    try:
        success = service.append_row(row, record_key)
        if not success:
            error_message = 'Google Sheets append failed'
    except Exception as exc:
        success = False
        error_message = str(exc)
        logger.error(
            f"Exception while appending row to sheet {sheet_id}: {error_message}",
            exc_info=True,
        )

    from django.utils import timezone as tz
    parsed_message.sync_attempts += 1
    parsed_message.last_sync_error = '' if success else (
        error_message or 'Google Sheets append failed'
    )

    if success:
        parsed_message.synced_to_sheets = True
        parsed_message.synced_at = tz.now()
        parsed_message.sheet_id = sheet_id or service._sheet_id or ''
        parsed_message.sheet_name = sheet_name or service._sheet_name or ''
        logger.info(
            f"Message {parsed_message.message_id} synced to sheet {sheet_id}"
        )
    else:
        logger.warning(
            f"Message {parsed_message.message_id} failed to sync to sheet {sheet_id}"
        )

    parsed_message.save(update_fields=[
        'synced_to_sheets', 'synced_at', 'sync_attempts', 'last_sync_error',
        'sheet_id', 'sheet_name',
    ])
    return success


@guarded_publication
def batch_append_messages(
    parsed_messages: list,
    sheet_id: str = None,
    sheet_name: str = None,
    sheet_schema: dict = None,
) -> dict:
    """
    Append multiple ParsedMessages to the correct Google Sheet.

    *sheet_id* and *sheet_name* should belong to the messages' group.
    """
    service = get_sheets_service(
        sheet_id=sheet_id,
        sheet_name=sheet_name,
        sheet_schema=sheet_schema,
    )
    rows = [service.schema.row_for_message(msg) for msg in parsed_messages]
    message_ids = []
    for msg in parsed_messages:
        if service.schema.row_key_field != 'complaint_id':
            record_key = msg.message_id
        else:
            try:
                record_key = msg.complaint_control.reference_number
            except Exception:
                record_key = ''
        message_ids.append(record_key)

    result = service.append_rows(rows, message_ids)

    from django.utils import timezone as tz
    from core.models import ParsedMessage

    synced_ids = result.get('synced_message_ids', [])
    failure_details = result.get('failure_details', {})

    if synced_ids:
        synced_pks = [
            msg.pk for msg, record_key in zip(parsed_messages, message_ids)
            if record_key in synced_ids
        ]
        ParsedMessage.objects.filter(pk__in=synced_pks).update(
            synced_to_sheets=True,
            synced_at=tz.now(),
            last_sync_error='',
            sheet_id=sheet_id or service._sheet_id or '',
            sheet_name=sheet_name or service._sheet_name or '',
        )

    for msg, record_key in zip(parsed_messages, message_ids):
        if record_key in failure_details:
            msg.sync_attempts += 1
            msg.last_sync_error = failure_details[record_key]
            msg.save(update_fields=['sync_attempts', 'last_sync_error'])

    return result

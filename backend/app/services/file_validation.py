import csv
import io
import math
import re
import pandas as pd
from email_validator import EmailNotValidError, validate_email
from fastapi import HTTPException
from ..config import settings
from .research import GENERIC_DOMAINS

KNOWN_EMAIL_HEADERS = {
    "email",
    "emails",
    "email address",
    "email_address",
    "e-mail",
    "mail",
    "email id",
    "work email",
    "business email",
}

MAX_ISSUES = 1000


def _decode_csv_bytes(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == "utf-8-sig" and "\x00" in text:
            # Likely UTF-16 without BOM or binary nulls; try utf-16 next.
            continue
        if "\x00" in text:
            text = text.replace("\x00", "")
        return text
    raise HTTPException(400, "Could not decode CSV file with supported character encodings.")


def _parse_csv_grid(content: bytes) -> list[list[str]]:
    text = _decode_csv_bytes(content)
    if not text.strip():
        return []
    sample_lines = [ln for ln in text.splitlines() if ln.strip()][:20]
    sample = "\n".join(sample_lines)[:8192]
    dialect: type[csv.Dialect] | csv.Dialect = csv.excel
    if sample:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect=dialect)
    return [[str(cell) if cell is not None else "" for cell in row] for row in reader]


def _parse_txt_grid(content: bytes) -> list[list[str]]:
    text = _decode_csv_bytes(content)
    if not text.strip():
        return []
    grid: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.count("@") > 1:
            parts = [p.strip() for p in re.split(r"[,;\t|]+", stripped) if p.strip()]
            for part in parts:
                grid.append([part])
        else:
            grid.append([stripped])
    return grid


def _parse_excel_grid(content: bytes, ext: str) -> list[list[str]]:
    engine = "xlrd" if ext == "xls" else "openpyxl"
    with pd.ExcelFile(io.BytesIO(content), engine=engine) as xl:
        for sheet_name in xl.sheet_names:
            df = pd.read_excel(xl, sheet_name=sheet_name, header=None, dtype=str)
            if df.empty:
                continue
            grid = [
                ["" if pd.isna(val) else str(val) for val in row]
                for row in df.itertuples(index=False, name=None)
            ]
            grid = _strip_trailing_empty_rows(grid)
            if grid:
                return grid
    return []


def _strip_trailing_empty_rows(grid: list[list[str]]) -> list[list[str]]:
    end = len(grid)
    while end > 0 and all(not (cell or "").strip() for cell in grid[end - 1]):
        end -= 1
    return grid[:end]


def _normalize_grid(grid: list[list[str]]) -> list[list[str]]:
    grid = _strip_trailing_empty_rows(grid)
    if not grid:
        return []
    max_cols = max((len(row) for row in grid), default=0)
    if max_cols == 0:
        return []
    padded = [row + [""] * (max_cols - len(row)) for row in grid]
    # Trim trailing columns that are blank in every row
    last_non_empty_col = 0
    for col_idx in range(max_cols):
        if any((row[col_idx] or "").strip() for row in padded):
            last_non_empty_col = col_idx + 1
    if last_non_empty_col == 0:
        return []
    return [row[:last_non_empty_col] for row in padded]


def _extract_email_candidate(raw_value: str) -> str:
    val = raw_value.strip(" \t\r\n;,")
    if val.lower().startswith("mailto:"):
        val = val[7:].strip(" \t\r\n;,")
    match = re.search(r"<([^<>]*)>", val)
    if match:
        val = match.group(1).strip(" \t\r\n;,")
    if val.lower().startswith("mailto:"):
        val = val[7:].strip(" \t\r\n;,")
    return val.strip(" \t\r\n;,\"'")


def _select_email_column(
    columns: list[str],
    has_header: bool,
    data_rows: list[list[str]],
    email_column: str | int | None,
) -> int:
    if email_column is not None and str(email_column).strip() != "":
        spec = str(email_column).strip()
        for idx, col_name in enumerate(columns):
            if col_name.strip().lower() == spec.lower():
                return idx
        if spec.isdigit():
            idx = int(spec) - 1
            if 0 <= idx < len(columns):
                return idx
        raise HTTPException(
            400,
            f"Selected email column '{spec}' was not found. Available columns: {', '.join(columns)}",
        )

    if has_header:
        for idx, col_name in enumerate(columns):
            if col_name.strip().lower() in KNOWN_EMAIL_HEADERS:
                return idx

    best_idx = -1
    best_count = 0
    for idx in range(len(columns)):
        at_count = sum(1 for row in data_rows if "@" in (row[idx] or ""))
        if at_count > best_count:
            best_count = at_count
            best_idx = idx
    if best_idx >= 0 and best_count > 0:
        return best_idx

    raise HTTPException(
        400,
        f"Could not detect an email column. Available columns: {', '.join(columns)}",
    )


def analyze_upload(filename: str | None, content: bytes, email_column: str | int | None = None) -> dict:
    clean_name = (filename or "").strip()
    ext = clean_name.lower().rsplit(".", 1)[-1] if "." in clean_name else ""
    if ext not in ("csv", "txt", "xlsx", "xlsm", "xls"):
        raise HTTPException(400, "Only CSV, TXT, XLSX, XLSM and XLS files are supported.")

    try:
        if ext == "csv":
            raw_grid = _parse_csv_grid(content)
        elif ext == "txt":
            raw_grid = _parse_txt_grid(content)
        else:
            raw_grid = _parse_excel_grid(content, ext)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Could not read spreadsheet: {exc}")

    grid = _normalize_grid(raw_grid)
    if not grid:
        raise HTTPException(400, "The uploaded sheet is empty.")

    first_row = grid[0]
    has_header = not any("@" in (cell or "") for cell in first_row)

    if has_header:
        columns = [cell.strip() or f"Column {idx + 1}" for idx, cell in enumerate(first_row)]
        data_rows = grid[1:]
        first_excel_row = 2
        if not data_rows:
            raise HTTPException(400, "The uploaded sheet contains only a header row and no data rows.")
    else:
        columns = [f"Column {idx + 1}" for idx in range(len(first_row))]
        data_rows = grid
        first_excel_row = 1

    total_rows = len(data_rows)
    if total_rows > settings.max_rows:
        raise HTTPException(
            400,
            f"Spreadsheet exceeds the maximum of {settings.max_rows} rows (found {total_rows} rows).",
        )

    col_idx = _select_email_column(columns, has_header, data_rows, email_column)
    selected_col_name = columns[col_idx]

    rows: list[dict[str, str]] = []
    seen_emails: set[str] = set()
    issues: list[dict] = []
    issues_truncated = False
    blank_count = 0
    invalid_count = 0
    duplicate_count = 0

    def record_issue(excel_row: int, issue_type: str, value: str, reason: str) -> None:
        nonlocal issues_truncated
        if len(issues) < MAX_ISSUES:
            issues.append(
                {
                    "row": excel_row,
                    "type": issue_type,
                    "value": value[:200],
                    "reason": reason,
                }
            )
        else:
            issues_truncated = True

    for offset, row in enumerate(data_rows):
        excel_row = first_excel_row + offset
        raw_val = (row[col_idx] if col_idx < len(row) else "") or ""
        stripped = raw_val.strip()
        if not stripped:
            blank_count += 1
            record_issue(excel_row, "blank", "", "Blank email cell")
            continue

        candidate = _extract_email_candidate(stripped)
        try:
            validated = validate_email(candidate, check_deliverability=False)
            normalized_email = validated.normalized.lower()
        except EmailNotValidError as exc:
            invalid_count += 1
            record_issue(excel_row, "invalid", stripped, str(exc))
            continue

        if normalized_email in seen_emails:
            duplicate_count += 1
            record_issue(excel_row, "duplicate", normalized_email, "Duplicate email address")
            continue

        seen_emails.add(normalized_email)
        domain = normalized_email.rsplit("@", 1)[1]
        rows.append({"email": normalized_email, "domain": domain})

    all_domains = {r["domain"] for r in rows}
    generic_count = sum(1 for r in rows if r["domain"] in GENERIC_DOMAINS)
    domains_to_research = len(all_domains - GENERIC_DOMAINS)
    batch_size = settings.batch_size
    estimated_batches = math.ceil(domains_to_research / batch_size) if domains_to_research > 0 else 0

    summary = {
        "filename": clean_name,
        "email_column": selected_col_name,
        "has_header": has_header,
        "columns": columns,
        "total_rows": total_rows,
        "valid_unique": len(rows),
        "blank_count": blank_count,
        "invalid_count": invalid_count,
        "duplicate_count": duplicate_count,
        "generic_count": generic_count,
        "unique_domains": len(all_domains),
        "domains_to_research": domains_to_research,
        "batch_size": batch_size,
        "estimated_batches": estimated_batches,
        "sample": [r["email"] for r in rows[:5]],
    }

    if not rows:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "No valid email addresses found in the uploaded sheet.",
                "summary": summary,
                "issues": issues[:20],
            },
        )

    return {
        "rows": rows,
        "summary": summary,
        "issues": issues,
        "issues_truncated": issues_truncated,
    }

"""Row validation and normalization logic for the CSV Cleanup Workflow."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
from typing import Any

REQUIRED_COLUMNS = ("customer_id", "name", "email", "age", "signup_date")
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y")
EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
AGE_REGEX = re.compile(r"^[+-]?\d+$")


@dataclass(frozen=True)
class ValidationSummary:
    """Result of validating and normalizing an input CSV file."""

    valid_rows: list[dict[str, Any]]
    rejected_rows: list[dict[str, str]]
    total_rows: int


def parse_signup_date(raw_value: str) -> str | None:
    """Parse supported date formats and return YYYY-MM-DD, or None if invalid."""
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def normalize_name(raw_value: str) -> str:
    """Trim whitespace, collapse internal spaces, and convert to Title Case."""
    return " ".join(raw_value.strip().split()).title()


def validate_row(
    raw_row: dict[str, Any],
    seen_customer_ids: set[str],
) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate and normalize a single CSV row.

    Returns (normalized_row, []) on success or (None, reasons) on failure.
    """
    reasons: list[str] = []

    raw_customer_id = str(raw_row.get("customer_id") or "").strip()
    raw_name = str(raw_row.get("name") or "")
    raw_email = str(raw_row.get("email") or "").strip()
    raw_age = str(raw_row.get("age") or "").strip()
    raw_signup_date = str(raw_row.get("signup_date") or "").strip()

    if not raw_customer_id:
        reasons.append("customer_id is required")
    elif raw_customer_id in seen_customer_ids:
        reasons.append("duplicate customer_id")
    else:
        seen_customer_ids.add(raw_customer_id)

    normalized_name = normalize_name(raw_name)
    if not normalized_name:
        reasons.append("name is required")

    normalized_email = raw_email.lower()
    if not normalized_email or not EMAIL_REGEX.match(normalized_email):
        reasons.append("invalid email format")

    age_int: int | None = None
    if not raw_age or not AGE_REGEX.match(raw_age):
        reasons.append("age must be an integer between 0 and 120")
    else:
        age_int = int(raw_age)
        if not (0 <= age_int <= 120):
            reasons.append("age must be between 0 and 120")

    normalized_date = parse_signup_date(raw_signup_date)
    if normalized_date is None:
        reasons.append("invalid signup_date")

    if reasons:
        return None, reasons

    return (
        {
            "customer_id": raw_customer_id,
            "name": normalized_name,
            "email": normalized_email,
            "age": age_int,
            "signup_date": normalized_date,
        },
        [],
    )


def validate_csv_file(input_path: Path) -> ValidationSummary:
    """Read, validate, and normalize all rows from a CSV file."""
    with input_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"Input CSV '{input_path}' is empty or missing headers.")

        normalized_headers = [col.strip() for col in reader.fieldnames]
        missing_columns = [col for col in REQUIRED_COLUMNS if col not in normalized_headers]
        if missing_columns:
            raise ValueError(
                f"Input CSV '{input_path}' is missing required columns: {', '.join(missing_columns)}"
            )

        # Map original header strings to stripped names in case headers have spaces.
        header_map = {orig: orig.strip() for orig in reader.fieldnames}

        valid_rows: list[dict[str, Any]] = []
        rejected_rows: list[dict[str, str]] = []
        seen_customer_ids: set[str] = set()
        total_rows = 0

        for raw_record in reader:
            total_rows += 1
            cleaned_record = {
                header_map[k]: (v if v is not None else "")
                for k, v in raw_record.items()
                if k is not None and k in header_map
            }

            normalized, reasons = validate_row(cleaned_record, seen_customer_ids)
            if normalized is not None:
                valid_rows.append(normalized)
            else:
                rejected_rows.append(
                    {
                        "customer_id": str(cleaned_record.get("customer_id") or "").strip(),
                        "name": str(cleaned_record.get("name") or "").strip(),
                        "email": str(cleaned_record.get("email") or "").strip(),
                        "age": str(cleaned_record.get("age") or "").strip(),
                        "signup_date": str(cleaned_record.get("signup_date") or "").strip(),
                        "reason": "; ".join(reasons),
                    }
                )

    return ValidationSummary(
        valid_rows=valid_rows,
        rejected_rows=rejected_rows,
        total_rows=total_rows,
    )


def write_outputs(
    summary: ValidationSummary,
    clean_path: Path,
    rejected_path: Path,
) -> None:
    """Write validated clean rows and rejected rows to CSV files."""
    clean_path.parent.mkdir(parents=True, exist_ok=True)
    rejected_path.parent.mkdir(parents=True, exist_ok=True)

    with clean_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(REQUIRED_COLUMNS))
        writer.writeheader()
        writer.writerows(summary.valid_rows)

    rejected_columns = [*REQUIRED_COLUMNS, "reason"]
    with rejected_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rejected_columns)
        writer.writeheader()
        writer.writerows(summary.rejected_rows)

"""Unit tests for validator.py using pytest-style asserts (stdlib only)."""

from __future__ import annotations

import csv
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from validator import parse_signup_date, validate_csv_file, validate_row, write_outputs


def test_valid_row_normalization() -> None:
    seen: set[str] = set()
    row = {
        "customer_id": "  C001 ",
        "name": "  alice   SMITH ",
        "email": " ALICE.Smith@Example.COM ",
        "age": " 29 ",
        "signup_date": "25/03/2024",
    }
    normalized, reasons = validate_row(row, seen)
    assert reasons == []
    assert normalized == {
        "customer_id": "C001",
        "name": "Alice Smith",
        "email": "alice.smith@example.com",
        "age": 29,
        "signup_date": "2024-03-25",
    }
    assert isinstance(normalized["age"], int)
    assert "C001" in seen


def test_supported_date_formats_and_impossible_dates() -> None:
    assert parse_signup_date("2024-01-15") == "2024-01-15"
    assert parse_signup_date("25/03/2024") == "2024-03-25"
    assert parse_signup_date("07/19/2024") == "2024-07-19"
    assert parse_signup_date("2024-02-30") is None
    assert parse_signup_date("31/02/2024") is None
    assert parse_signup_date("13/13/2024") is None
    assert parse_signup_date("") is None


def test_age_boundaries_and_invalid_values() -> None:
    for valid_age in ("0", "120", "42"):
        normalized, reasons = validate_row(
            {
                "customer_id": f"C_{valid_age}",
                "name": "Test User",
                "email": "test@example.com",
                "age": valid_age,
                "signup_date": "2024-01-01",
            },
            set(),
        )
        assert normalized is not None
        assert reasons == []
        assert normalized["age"] == int(valid_age)

    for bad_age in ("-1", "121", "abc", "25.5", "25_0", ""):
        normalized, reasons = validate_row(
            {
                "customer_id": "C_BAD",
                "name": "Test User",
                "email": "test@example.com",
                "age": bad_age,
                "signup_date": "2024-01-01",
            },
            set(),
        )
        assert normalized is None
        assert any("age" in r for r in reasons)


def test_duplicate_customer_id_rejected() -> None:
    seen: set[str] = set()
    first, reasons1 = validate_row(
        {
            "customer_id": "C100",
            "name": "First User",
            "email": "first@example.com",
            "age": "30",
            "signup_date": "2024-01-01",
        },
        seen,
    )
    second, reasons2 = validate_row(
        {
            "customer_id": " C100 ",
            "name": "Second User",
            "email": "second@example.com",
            "age": "31",
            "signup_date": "2024-01-02",
        },
        seen,
    )
    assert first is not None and reasons1 == []
    assert second is None
    assert "duplicate customer_id" in reasons2


def test_multiple_rule_failures_recorded_together() -> None:
    normalized, reasons = validate_row(
        {
            "customer_id": "",
            "name": "   ",
            "email": "bad@@email",
            "age": "999",
            "signup_date": "2024-02-30",
        },
        set(),
    )
    assert normalized is None
    assert len(reasons) == 5
    joined = "; ".join(reasons)
    assert "customer_id is required" in joined
    assert "name is required" in joined
    assert "invalid email format" in joined
    assert "age must be between 0 and 120" in joined
    assert "invalid signup_date" in joined


def test_validate_csv_file_and_write_outputs() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        input_csv = tmp_dir / "input.csv"
        input_csv.write_text(
            "customer_id,name,email,age,signup_date\n"
            "C1,  jane DOE ,JANE@EXAMPLE.COM,28,2024-04-01\n"
            "C2,,bad-email,abc,2024-02-31\n"
            "C1,dup user,dup@example.com,30,2024-04-02\n",
            encoding="utf-8",
        )

        summary = validate_csv_file(input_csv)
        assert summary.total_rows == 3
        assert len(summary.valid_rows) == 1
        assert len(summary.rejected_rows) == 2

        clean_path = tmp_dir / "output" / "clean.csv"
        rejected_path = tmp_dir / "output" / "rejected.csv"
        write_outputs(summary, clean_path=clean_path, rejected_path=rejected_path)

        with clean_path.open("r", encoding="utf-8", newline="") as handle:
            clean_rows = list(csv.DictReader(handle))
        assert len(clean_rows) == 1
        assert clean_rows[0]["name"] == "Jane Doe"
        assert clean_rows[0]["email"] == "jane@example.com"

        with rejected_path.open("r", encoding="utf-8", newline="") as handle:
            rejected_rows = list(csv.DictReader(handle))
        assert len(rejected_rows) == 2
        assert "name is required" in rejected_rows[0]["reason"]
        assert "invalid email format" in rejected_rows[0]["reason"]
        assert "duplicate customer_id" in rejected_rows[1]["reason"]


def test_missing_required_headers_raises_value_error() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        bad_csv = Path(tmp) / "bad_headers.csv"
        bad_csv.write_text("customer_id,name,email\nC1,Alice,a@b.com\n", encoding="utf-8")
        try:
            validate_csv_file(bad_csv)
            assert False, "Expected ValueError for missing columns"
        except ValueError as exc:
            assert "missing required columns" in str(exc)


if __name__ == "__main__":
    tests = [
        test_valid_row_normalization,
        test_supported_date_formats_and_impossible_dates,
        test_age_boundaries_and_invalid_values,
        test_duplicate_customer_id_rejected,
        test_multiple_rule_failures_recorded_together,
        test_validate_csv_file_and_write_outputs,
        test_missing_required_headers_raises_value_error,
    ]
    for fn in tests:
        fn()
    print(f"All {len(tests)} tests passed.")

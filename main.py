"""CLI entrypoint for the CSV Cleanup Workflow prototype."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import sys
from typing import Any

from connector_mock import send_to_crm_mock
from validator import validate_csv_file, write_outputs

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
LOGS_DIR = BASE_DIR / "logs"
DEAD_LETTER_DIR = BASE_DIR / "dead_letter"
PROCESSED_FILE = BASE_DIR / "processed.json"


def close_logger_handlers(logger: logging.Logger) -> None:
    """Flush, close, and detach all handlers from a logger."""
    for handler in list(logger.handlers):
        handler.flush()
        handler.close()
    logger.handlers.clear()


def setup_logger(log_path: Path) -> logging.Logger:
    """Configure file + console logging for the workflow."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("csv_cleanup_workflow")
    logger.setLevel(logging.INFO)
    close_logger_handlers(logger)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    return logger


def compute_file_hash(file_path: Path) -> str:
    """Compute SHA-256 hex digest of an input file's raw bytes."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_processed_hashes(processed_path: Path) -> dict[str, Any]:
    """Load processed event hashes from JSON state file."""
    if not processed_path.exists():
        return {}
    content = processed_path.read_text(encoding="utf-8").strip()
    if not content:
        return {}
    return json.loads(content)


def save_processed_hash(
    processed_path: Path,
    file_hash: str,
    metadata: dict[str, Any],
) -> None:
    """Persist a processed event hash and metadata to JSON state file."""
    records = load_processed_hashes(processed_path)
    records[file_hash] = metadata
    processed_path.write_text(json.dumps(records, indent=2), encoding="utf-8")


def run_workflow(
    input_path: Path,
    *,
    simulate_failure: bool = False,
    base_dir: Path = BASE_DIR,
    retry_delay_seconds: float = 0.5,
) -> int:
    """Execute the full CSV cleanup workflow for a given input file."""
    logs_dir = base_dir / "logs"
    output_dir = base_dir / "output"
    dead_letter_dir = base_dir / "dead_letter"
    processed_path = base_dir / "processed.json"

    logger = setup_logger(logs_dir / "workflow.log")
    try:
        return _execute_workflow(
            input_path=input_path,
            simulate_failure=simulate_failure,
            output_dir=output_dir,
            dead_letter_dir=dead_letter_dir,
            processed_path=processed_path,
            logger=logger,
            retry_delay_seconds=retry_delay_seconds,
        )
    finally:
        close_logger_handlers(logger)


def _execute_workflow(
    *,
    input_path: Path,
    simulate_failure: bool,
    output_dir: Path,
    dead_letter_dir: Path,
    processed_path: Path,
    logger: logging.Logger,
    retry_delay_seconds: float,
) -> int:
    """Run workflow steps with an initialized logger."""
    logger.info(
        "Trigger received: input='%s', simulate_failure=%s",
        input_path,
        simulate_failure,
    )

    if not input_path.exists():
        logger.error("Input file not found: %s", input_path)
        return 1

    file_hash = compute_file_hash(input_path)
    processed_records = load_processed_hashes(processed_path)
    existing_record = processed_records.get(file_hash)
    is_dead_letter_recovery = (
        isinstance(existing_record, dict)
        and existing_record.get("status") == "dead_lettered"
        and not simulate_failure
    )
    prior_dead_letter = (
        existing_record.get("dead_letter_file")
        if isinstance(existing_record, dict)
        else None
    )

    if existing_record is not None and not is_dead_letter_recovery:
        logger.warning(
            "duplicate event ignored (input='%s', sha256=%s)",
            input_path,
            file_hash,
        )
        print(f"Duplicate event ignored for '{input_path}' (hash: {file_hash[:12]}...).")
        return 0

    if is_dead_letter_recovery:
        logger.info(
            "Reprocessing dead-lettered event (input='%s', sha256=%s, prior_dead_letter='%s')",
            input_path,
            file_hash,
            prior_dead_letter,
        )

    try:
        summary = validate_csv_file(input_path)
    except ValueError as exc:
        logger.error("CSV validation aborted due to schema error: %s", exc)
        return 1

    clean_path = output_dir / "clean.csv"
    rejected_path = output_dir / "rejected.csv"
    write_outputs(summary, clean_path=clean_path, rejected_path=rejected_path)

    valid_count = len(summary.valid_rows)
    rejected_count = len(summary.rejected_rows)
    logger.info(
        "Validation results for '%s': total=%d, valid=%d, rejected=%d",
        input_path,
        summary.total_rows,
        valid_count,
        rejected_count,
    )

    print("\n--- Validation Summary ---")
    print(f"Input file     : {input_path}")
    print(f"Total rows     : {summary.total_rows}")
    print(f"Valid rows     : {valid_count} -> {clean_path}")
    print(f"Rejected rows  : {rejected_count} -> {rejected_path}")

    decision = input("Approve send? (y/n): ").strip().lower()
    if decision != "y":
        logger.warning(
            "Approval denied by operator (input='%s', response='%s'). Send aborted.",
            input_path,
            decision or "<empty>",
        )
        print("Send aborted by user.")
        return 0

    logger.info("Approval granted by operator. Starting mock CRM connector...")
    dead_letter_path = send_to_crm_mock(
        summary.valid_rows,
        source_file=str(input_path),
        dead_letter_dir=dead_letter_dir,
        logger=logger,
        simulate_failure=simulate_failure,
        max_retries=3,
        retry_delay_seconds=retry_delay_seconds,
    )

    status = "dead_lettered" if dead_letter_path is not None else "sent"
    record_metadata: dict[str, Any] = {
        "input_file": str(input_path),
        "status": status,
        "valid_count": valid_count,
        "rejected_count": rejected_count,
        "dead_letter_file": str(dead_letter_path) if dead_letter_path else None,
        "processed_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    if is_dead_letter_recovery and dead_letter_path is None:
        record_metadata["recovered_from_dead_letter"] = True
        record_metadata["prior_dead_letter_file"] = prior_dead_letter
        logger.info(
            "Dead-letter recovery succeeded for '%s' (prior_dead_letter='%s').",
            input_path,
            prior_dead_letter,
        )

    save_processed_hash(processed_path, file_hash, record_metadata)

    if dead_letter_path is not None:
        print(f"Delivery failed after 3 retries. Batch moved to: {dead_letter_path}")
        return 1

    print(f"Mock CRM delivery succeeded for {valid_count} valid row(s).")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="CSV Cleanup Workflow prototype (standard library only)."
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Path to the input CSV event file (e.g. events/event1_normal.csv).",
    )
    parser.add_argument(
        "--simulate-failure",
        action="store_true",
        help="Force the mock CRM connector to fail and trigger retries + dead-lettering.",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    return run_workflow(Path(args.input), simulate_failure=args.simulate_failure)


if __name__ == "__main__":
    raise SystemExit(main())

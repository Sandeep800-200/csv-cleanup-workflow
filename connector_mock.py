"""Mock CRM connector with retry handling and dead-letter queue support."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import time
from typing import Any


class MockConnectorError(RuntimeError):
    """Raised when the mock CRM delivery fails."""


def send_to_crm_mock(
    rows: list[dict[str, Any]],
    *,
    source_file: str,
    dead_letter_dir: Path,
    logger: logging.Logger,
    simulate_failure: bool = False,
    max_retries: int = 3,
    retry_delay_seconds: float = 0.5,
) -> Path | None:
    """Simulate sending normalized rows to a downstream CRM.

    Retries up to `max_retries` times on failure with a short delay. If all
    attempts fail, writes the batch to `dead_letter_dir` and returns its path.
    Returns None on successful delivery.
    """
    total_attempts = 1 + max_retries
    last_error = ""

    for attempt in range(1, total_attempts + 1):
        try:
            if simulate_failure:
                raise MockConnectorError(
                    "Simulated CRM API 503 Service Unavailable (no external call made)"
                )

            # Simulated local-only send
            logger.info(
                "Mock CRM connector delivered %d valid row(s) from '%s' on attempt %d/%d.",
                len(rows),
                source_file,
                attempt,
                total_attempts,
            )
            return None

        except MockConnectorError as exc:
            last_error = str(exc)
            if attempt <= max_retries:
                logger.warning(
                    "CRM delivery attempt %d/%d failed: %s. Retrying in %.2fs (retry %d/%d)...",
                    attempt,
                    total_attempts,
                    last_error,
                    retry_delay_seconds,
                    attempt,
                    max_retries,
                )
                time.sleep(retry_delay_seconds)
            else:
                logger.error(
                    "CRM delivery failed after %d retries for '%s': %s",
                    max_retries,
                    source_file,
                    last_error,
                )

    dead_letter_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = Path(source_file).stem
    dead_letter_path = dead_letter_dir / f"failed_{stem}_{timestamp}.json"

    payload = {
        "source_file": source_file,
        "failed_at_utc": datetime.now(timezone.utc).isoformat(),
        "error": last_error,
        "retries_attempted": max_retries,
        "record_count": len(rows),
        "rows": rows,
    }
    dead_letter_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.error("Moved failed batch (%d row(s)) to dead letter: %s", len(rows), dead_letter_path)
    return dead_letter_path

"""Workflow-level tests for idempotency and dead-letter recovery."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main


def test_dead_lettered_event_reprocesses_without_simulate_failure(monkeypatch) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base_dir = Path(tmp)
        event_file = base_dir / "event.csv"
        event_file.write_text(
            "customer_id,name,email,age,signup_date\n"
            "C301,Alice Test,alice@example.com,30,2024-09-01\n",
            encoding="utf-8",
        )

        monkeypatch.setattr("builtins.input", lambda _prompt="": "y")

        # 1. Initial failure run -> dead-lettered
        exit_fail = main.run_workflow(
            event_file,
            simulate_failure=True,
            base_dir=base_dir,
            retry_delay_seconds=0.0,
        )
        assert exit_fail == 1

        processed = json.loads((base_dir / "processed.json").read_text(encoding="utf-8"))
        file_hash = main.compute_file_hash(event_file)
        assert processed[file_hash]["status"] == "dead_lettered"
        assert processed[file_hash]["dead_letter_file"] is not None

        # 2. Re-running with --simulate-failure again is ignored as duplicate
        exit_dup_fail = main.run_workflow(
            event_file,
            simulate_failure=True,
            base_dir=base_dir,
            retry_delay_seconds=0.0,
        )
        assert exit_dup_fail == 0

        # 3. Reprocessing without --simulate-failure succeeds and marks sent
        exit_recover = main.run_workflow(
            event_file,
            simulate_failure=False,
            base_dir=base_dir,
            retry_delay_seconds=0.0,
        )
        assert exit_recover == 0

        processed_after = json.loads((base_dir / "processed.json").read_text(encoding="utf-8"))
        assert processed_after[file_hash]["status"] == "sent"
        assert processed_after[file_hash]["recovered_from_dead_letter"] is True

        # 4. Subsequent re-run after recovery is ignored as duplicate
        exit_dup_after = main.run_workflow(
            event_file,
            simulate_failure=False,
            base_dir=base_dir,
            retry_delay_seconds=0.0,
        )
        assert exit_dup_after == 0

        log_text = (base_dir / "logs" / "workflow.log").read_text(encoding="utf-8")
        assert "Reprocessing dead-lettered event" in log_text
        assert "Dead-letter recovery succeeded" in log_text
        assert "duplicate event ignored" in log_text

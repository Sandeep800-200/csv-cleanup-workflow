# CSV Cleanup Workflow

A standalone Python prototype (standard library only, no external dependencies, no real network calls) that validates, normalizes, and routes customer CSV event batches through a human-approval gate and a mock CRM connector with retries and a dead-letter queue.

## Project Structure

```text
csv-cleanup/
├── main.py                # CLI trigger, idempotency check, human approval gate, logging
├── validator.py           # Row validation, normalization, and CSV output writers
├── connector_mock.py      # Simulated CRM delivery with retries and dead-letter handling
├── events/                # Sample input CSV event files
│   ├── event1_normal.csv
│   ├── event2_invalid.csv
│   └── event3_failure.csv
├── output/                # Generated clean.csv and rejected.csv
├── logs/                  # Execution audit trail (workflow.log)
├── dead_letter/           # Failed delivery batches (JSON payloads)
├── tests/
│   └── test_validator.py  # Pytest-style unit tests for validation & normalization
├── processed.json         # Runtime SHA-256 hash store for idempotency (auto-created)
├── .gitignore
└── README.md
```

## Setup Steps

1. Ensure **Python 3.10+** is installed (`python --version`).
2. Clone or open the `csv-cleanup/` directory. No `pip install` step is needed—this prototype uses only the Python standard library (`argparse`, `csv`, `datetime`, `hashlib`, `json`, `logging`, `pathlib`, `re`, `time`).
3. *(Optional)* Run the unit test suite:
   ```bash
   python tests/test_validator.py
   ```
   *(If you have `pytest` installed, `pytest` will also discover and run `tests/test_validator.py` directly.)*

## Running the Test Events

When prompted `Approve send? (y/n):`, enter `y` to proceed to the mock CRM connector or `n` to abort.

### 1. Normal Messy Event (`event1_normal.csv`)
Contains 5 valid rows with extra whitespace, uppercase emails, and mixed date formats (`YYYY-MM-DD`, `DD/MM/YYYY`, `MM/DD/YYYY`).

```bash
python main.py --input events/event1_normal.csv
```

**Expected output:**
- Summary prints `Total rows: 5`, `Valid rows: 5`, `Rejected rows: 0`.
- `output/clean.csv` contains 5 normalized rows (trimmed Title Case names, lowercase emails, integer ages, `YYYY-MM-DD` dates).
- `output/rejected.csv` contains only the header row.
- After typing `y`, mock CRM delivery succeeds on attempt 1/4, and the event hash is recorded in `processed.json` with `"status": "sent"`.

### 2. Mixed Valid & Invalid Event (`event2_invalid.csv`)
Contains 8 rows mixing valid records and invalid records (missing name, malformed email, non-numeric age `"abc"`, impossible date `2024-02-30`, duplicate `customer_id`, and a row failing all 5 rules).

```bash
python main.py --input events/event2_invalid.csv
```

**Expected output:**
- Summary prints `Total rows: 8`, `Valid rows: 2`, `Rejected rows: 6`.
- `output/clean.csv` contains the 2 normalized valid rows (`C101`, `C106`).
- `output/rejected.csv` contains the 6 invalid rows, each with a `reason` column listing every failed rule separated by `; `.
- After typing `y`, mock CRM delivery succeeds for the 2 valid rows.

### 3. Simulated Connector Failure (`event3_failure.csv`)
Contains 3 valid rows and simulates a downstream CRM outage using `--simulate-failure`.

```bash
python main.py --input events/event3_failure.csv --simulate-failure
```

**Expected output:**
- Summary prints `Total rows: 3`, `Valid rows: 3`, `Rejected rows: 0`.
- After typing `y`, the mock connector fails on attempt 1, performs **3 retries** with a short delay (`0.5s`), logs each retry as `WARNING`, and logs an `ERROR` after exhausting retries.
- The normalized batch is written to `dead_letter/failed_event3_failure_<timestamp>.json` and the process exits with code `1`.
- `processed.json` records the event hash with `"status": "dead_lettered"`.

## Design Decisions

1. **Zero external dependencies:** Built exclusively with Python's standard library so it runs in restricted or offline environments without package installation.
2. **Row-level error accumulation:** `validate_row` checks every rule (`customer_id`, `name`, `email`, `age`, `signup_date`) instead of short-circuiting on the first failure, so `output/rejected.csv` reports *all* reasons a row was rejected.
3. **Strict integer age parsing:** Uses a regex (`^[+-]?\d+$`) before `int()` conversion to reject Python numeric-literal quirks such as `"25_0"` or floats like `"25.5"`, while enforcing `0 <= age <= 120`.
4. **Date format precedence:** Dates are parsed in order `YYYY-MM-DD`, then `DD/MM/YYYY`, then `MM/DD/YYYY`. Unambiguous slashes like `25/03/2024` or `07/19/2024` resolve automatically; ambiguous `DD/MM/YYYY` vs `MM/DD/YYYY` strings (e.g., `02/04/2024`) consistently prefer `DD/MM/YYYY`.
5. **Human-in-the-loop approval before delivery:** Validation writes `output/clean.csv` and `output/rejected.csv` first so an operator can inspect counts (or files) before confirming `Approve send? (y/n)`. Answering `n` logs the abort and exits cleanly without invoking the connector.
6. **Structured dead-letter payloads:** Failed CRM deliveries are saved as JSON files in `dead_letter/` containing the source filename, UTC failure timestamp, error message, retry count, and the normalized rows for replay/debugging.

## How Repeated Events Are Handled (Idempotency)

- At the start of every run, `main.py` computes a **SHA-256 hash** of the raw input file bytes and checks `processed.json`.
- If the hash already exists with `"status": "sent"` (or `"status": "dead_lettered"` while `--simulate-failure` is still active), the workflow skips processing, prints a notice, logs `"duplicate event ignored"` at `WARNING` level to `logs/workflow.log`, and exits with `0` without overwriting outputs or re-sending to the CRM.
- **Dead-letter recovery:** If a previously `"dead_lettered"` event is re-run **without** `--simulate-failure`, reprocessing is permitted, logged as `Reprocessing dead-lettered event` / `Dead-letter recovery succeeded`, and its status in `processed.json` is updated to `"sent"` (preventing duplicate sends on future runs).
- **Content-based rather than filename-based:** Renaming an identical CSV still triggers duplicate detection, while editing or fixing a CSV produces a new hash and allows reprocessing.
- **Aborted runs are not marked processed:** If the operator answers `n` at the `Approve send? (y/n)` prompt, the hash is *not* written to `processed.json`, allowing the same file to be re-run once the operator is ready to approve.

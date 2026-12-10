#!/usr/bin/env python3
"""
GRAINSAFE — scripts/train_model.py
==============================================================================
Train the optional Isolation Forest baseline from REAL recorded readings (the
default) or from a clearly-labelled simulated dataset.

  .venv/bin/python scripts/train_model.py                 # live rows from SQLite
  .venv/bin/python scripts/train_model.py --source simulated
  .venv/bin/python scripts/train_model.py --from-csv backend/data/demo_training_data.csv --source simulated

The model is unsupervised: it learns what "normal" looks like for this
container. It is NOT trained on spoilage labels, so no accuracy is reported.
Fewer than AI_MIN_TRAINING_ROWS usable rows leaves the state at "Collecting
baseline data" and writes no model file.
==============================================================================
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

import config  # noqa: E402
import database  # noqa: E402
from anomaly_model import AnomalyModel  # noqa: E402


def load_rows_from_csv(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for index, raw in enumerate(reader):
            row = {}
            for key, value in raw.items():
                if value in ("", None):
                    row[key] = None
                    continue
                if key in ("received_at", "device_id", "source"):
                    row[key] = value
                    continue
                try:
                    row[key] = float(value)
                except ValueError:
                    row[key] = None
            row.setdefault("received_ts", float(index * 15))
            rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train the GRAINSAFE anomaly baseline")
    parser.add_argument("--db", default=str(config.DB_PATH), help="SQLite database path")
    parser.add_argument(
        "--source",
        choices=("live", "simulated"),
        default="live",
        help="which data source the baseline belongs to (never mixed)",
    )
    parser.add_argument("--from-csv", default=None, help="train from a CSV instead of SQLite")
    parser.add_argument("--contamination", type=float, default=config.AI_CONTAMINATION)
    parser.add_argument("--min-rows", type=int, default=config.AI_MIN_TRAINING_ROWS)
    args = parser.parse_args(argv)

    if args.from_csv:
        path = Path(args.from_csv)
        if not path.exists():
            print(f"error: CSV not found: {path}", file=sys.stderr)
            print("Generate it first: .venv/bin/python scripts/generate_demo_data.py", file=sys.stderr)
            return 2
        rows = load_rows_from_csv(path)
        print(f"Loaded {len(rows)} rows from {path}")
    else:
        database.init_db(args.db)
        rows = database.history(args.db, source=args.source, limit=config.HISTORY_MAX_LIMIT)
        print(f"Loaded {len(rows)} stored '{args.source}' readings from {args.db}")

    if not rows:
        print(
            "No data available. Either run the ESP32 / simulator for a while, or:\n"
            "  .venv/bin/python scripts/generate_demo_data.py",
            file=sys.stderr,
        )
        return 1

    model = AnomalyModel(min_rows=args.min_rows)
    result = model.train(rows, source=args.source, contamination=args.contamination)

    if not result.get("trained"):
        print(result.get("reason", "Not trained."), file=sys.stderr)
        print(
            "No model file was written. The dashboard will show 'Collecting baseline data'.",
            file=sys.stderr,
        )
        return 1

    print("Model trained successfully.")
    print(f"  rows used      : {result['rows_used']}")
    print(f"  rows skipped   : {result['rows_skipped']} (incomplete feature vectors)")
    print(f"  baseline source: {result['source']}")
    print(f"  contamination  : {args.contamination}")
    print(f"  saved to       : {result['model_path']}")
    print(
        "\nReminder: this is an unsupervised novelty detector over environmental\n"
        "features. It does not detect spoilage and its score is not a probability."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

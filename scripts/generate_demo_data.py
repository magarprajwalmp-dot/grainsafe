#!/usr/bin/env python3
"""
GRAINSAFE — scripts/generate_demo_data.py
==============================================================================
Generate a SIMULATED baseline dataset for demonstrating the anomaly model.

  .venv/bin/python scripts/generate_demo_data.py
  .venv/bin/python scripts/generate_demo_data.py --rows 600 --interval 15
  .venv/bin/python scripts/generate_demo_data.py --ingest        # also POST to the backend

Output
------
backend/data/demo_training_data.csv — every row is tagged source=simulated.

Then train a simulated baseline with:
  .venv/bin/python scripts/train_model.py --from-csv backend/data/demo_training_data.csv --source simulated

WARNING: a simulated baseline will never be applied to live data by the backend.
That is deliberate — mixing sources would make the baseline meaningless.
==============================================================================
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import config  # noqa: E402
from simulator import SimulatedDevice, post_payload  # noqa: E402

COLUMNS = [
    "received_at",
    "received_ts",
    "device_id",
    "source",
    "temp_upper",
    "temp_middle",
    "temp_lower",
    "temp_bme680",
    "temp_dht_internal",
    "temp_dht_external",
    "rh_bme680_internal",
    "rh_dht_internal",
    "rh_dht_external",
    "pressure_hpa",
    "gas_resistance_ohms",
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate SIMULATED baseline data")
    parser.add_argument("--rows", type=int, default=400)
    parser.add_argument("--interval", type=float, default=15.0, help="simulated seconds per row")
    parser.add_argument(
        "--output", default=str(config.DEMO_DATASET_PATH), help="CSV output path"
    )
    parser.add_argument("--ingest", action="store_true", help="also POST rows to the backend")
    parser.add_argument(
        "--url", default="http://127.0.0.1:5000/api/readings", help="backend ingest URL"
    )
    parser.add_argument("--scenario", default="normal", help="simulator scenario")
    parser.add_argument("--seed", type=int, default=11)
    args = parser.parse_args(argv)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    device = SimulatedDevice(args.scenario, seed=args.seed)
    start = datetime.now(timezone.utc) - timedelta(seconds=args.interval * args.rows)

    written = 0
    ingested = 0
    failed = 0

    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()

        for index in range(args.rows):
            payload = device.sample()
            moment = start + timedelta(seconds=args.interval * index)
            temperature = payload["temperature"]
            humidity = payload["humidity"]

            writer.writerow(
                {
                    "received_at": moment.isoformat(timespec="seconds"),
                    "received_ts": round(moment.timestamp(), 3),
                    "device_id": payload["device_id"],
                    "source": "simulated",
                    "temp_upper": temperature["upper"],
                    "temp_middle": temperature["middle"],
                    "temp_lower": temperature["lower"],
                    "temp_bme680": temperature["bme680"],
                    "temp_dht_internal": temperature["dht11_internal"],
                    "temp_dht_external": temperature["dht11_external"],
                    "rh_bme680_internal": humidity["bme680_internal"],
                    "rh_dht_internal": humidity["dht11_internal"],
                    "rh_dht_external": humidity["dht11_external"],
                    "pressure_hpa": payload["pressure_hpa"],
                    "gas_resistance_ohms": payload["gas_resistance_ohms"],
                }
            )
            written += 1

            if args.ingest:
                payload["uptime_ms"] = int(args.interval * index * 1000)
                ok, message = post_payload(args.url, payload)
                if ok:
                    ingested += 1
                else:
                    failed += 1
                    if failed <= 3:
                        print(f"  ingest failed: {message}", file=sys.stderr)

    print(f"Wrote {written} simulated rows to {output}")
    if args.ingest:
        print(f"Ingested {ingested} rows into the backend ({failed} failed)")
        if failed == written:
            print(
                "All ingest attempts failed — start the backend or check --url.",
                file=sys.stderr,
            )

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rows": written,
        "scenario": args.scenario,
        "source": "simulated",
        "note": "SIMULATED demonstration data. Never mix with live records.",
    }
    output.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(
        "\nNext: train a simulated baseline with\n"
        f"  .venv/bin/python scripts/train_model.py --from-csv {output} --source simulated"
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

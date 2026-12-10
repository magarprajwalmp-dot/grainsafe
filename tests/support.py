"""Shared helpers for the GRAINSAFE test suite."""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import app as app_module  # noqa: E402
import config  # noqa: E402
import database  # noqa: E402
from anomaly_model import AnomalyModel  # noqa: E402


def health_nodes(
    *,
    upper_state="HEALTHY",
    middle_state="HEALTHY",
    lower_state="HEALTHY",
    bme_state="HEALTHY",
    dht_in_state="HEALTHY",
    dht_ext_state="HEALTHY",
    lower_reason="Reading fresh and within range.",
    bme_reason="Reading fresh and within range.",
    dht_in_reason="Co-located with the BME680; within tolerance.",
    lower_value=28.4,
    bme_value=27.2,
    dht_in_value=68.0,
):
    return {
        "ds18b20_upper": {"state": upper_state, "reason": "", "value": 27.0},
        "ds18b20_middle": {"state": middle_state, "reason": "", "value": 27.6},
        "ds18b20_lower": {"state": lower_state, "reason": lower_reason, "value": lower_value},
        "bme680_internal": {"state": bme_state, "reason": bme_reason, "value": bme_value},
        "dht11_internal": {"state": dht_in_state, "reason": dht_in_reason, "value": dht_in_value},
        "dht11_external": {"state": dht_ext_state, "reason": "", "value": 52.0},
    }


def payload(
    *,
    upper=27.0,
    middle=27.6,
    lower=28.4,
    bme_temp=27.2,
    dht_in_temp=27.4,
    dht_ext_temp=23.5,
    rh_bme=66.0,
    rh_dht_in=68.0,
    rh_ext=52.0,
    pressure=1008.4,
    gas=132000,
    fan_state="OFF",
    fan_reason="Ventilation not required.",
    source="live",
    health=None,
    device_id="GRAINSAFE_01",
    ultrasonic=None,
):
    if health is None:
        health = health_nodes()
    data = {
        "device_id": device_id,
        "firmware_version": "1.0.0-test",
        "source": source,
        "uptime_ms": 123456,
        "temperature": {
            "upper": upper,
            "middle": middle,
            "lower": lower,
            "bme680": bme_temp,
            "dht11_internal": dht_in_temp,
            "dht11_external": dht_ext_temp,
        },
        "humidity": {
            "bme680_internal": rh_bme,
            "dht11_internal": rh_dht_in,
            "dht11_external": rh_ext,
        },
        "pressure_hpa": pressure,
        "gas_resistance_ohms": gas,
        "sensor_health": health,
        "fan": {
            "commanded_state": fan_state,
            "mode": "AUTO",
            "reason": fan_reason,
            "runtime_s": 0,
            "cycles": 0,
            "locked_out": False,
        },
        "ultrasonic": ultrasonic
        or {"enabled": False, "distance_cm": None, "fill_percent": None},
    }
    return data


class AppUnderTest:
    """A Flask app bound to a throw-away database and model directory."""

    def __init__(self, allow_simulation: bool = True, min_rows: int = 5):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "test.db"
        model = AnomalyModel(
            model_path=self.root / "model.joblib",
            meta_path=self.root / "model.json",
            min_rows=min_rows,
        )
        self.app = app_module.create_app(
            db_path=self.db_path,
            allow_simulation=allow_simulation,
            model=model,
        )
        self.app.config.update(TESTING=True)
        self.client = self.app.test_client()

    def post(self, data):
        return self.client.post("/api/readings", json=data)

    def close(self):
        self._tmp.cleanup()


def rows_with_layer(
    count: int,
    *,
    upper=27.0,
    middle=27.6,
    lower=28.2,
    rh_bme=66.0,
    spacing_s=15,
    start_ts=1_700_000_000.0,
):
    rows = []
    for index in range(count):
        rows.append(
            {
                "received_ts": start_ts + index * spacing_s,
                "received_at": "2026-01-01T00:00:00+00:00",
                "device_id": "GRAINSAFE_01",
                "source": "live",
                "temp_upper": upper,
                "temp_middle": middle,
                "temp_lower": lower,
                "temp_bme680": upper,
                "rh_bme680_internal": rh_bme,
                "temp_dht_external": 23.0,
                "rh_dht_external": 52.0,
                "gas_resistance_ohms": 130000.0,
            }
        )
    return rows


def is_finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


__all__ = [
    "AppUnderTest",
    "BACKEND",
    "ROOT",
    "config",
    "database",
    "health_nodes",
    "is_finite",
    "payload",
    "rows_with_layer",
]

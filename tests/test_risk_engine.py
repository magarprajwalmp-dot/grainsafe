"""Rule-based storage risk assessment tests."""

from __future__ import annotations

import unittest

import support
from support import rows_with_layer

import risk_engine


def health(states=None):
    states = states or {}
    sensor_ids = {
        "ds18b20_upper": "DS18B20 upper layer",
        "ds18b20_middle": "DS18B20 middle layer",
        "ds18b20_lower": "DS18B20 lower layer",
        "bme680_internal": "BME680 (internal)",
        "dht11_internal": "DHT11 (internal)",
        "dht11_external": "DHT11 (external)",
    }
    return [
        {
            "sensor_id": sensor_id,
            "sensor_label": label,
            "state": states.get(sensor_id, "HEALTHY"),
            "reason": "",
        }
        for sensor_id, label in sensor_ids.items()
    ]


class RiskEngineTests(unittest.TestCase):
    def test_normal_conditions(self):
        rows = rows_with_layer(6, upper=26.0, middle=26.6, lower=27.2, rh_bme=64.0)
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertEqual(result.status, "NORMAL")
        self.assertEqual(result.severity, "ok")
        self.assertTrue(result.reason)
        combined = (result.reason + " " + result.action).lower()
        self.assertNotIn("spoiled", combined)
        self.assertNotIn("mould", combined)

    def test_single_hot_sample_does_not_alarm(self):
        rows = rows_with_layer(1, lower=39.0)
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertEqual(result.status, "NORMAL")

    def test_persistent_critical_layer_temperature(self):
        rows = rows_with_layer(6, lower=39.0)
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertEqual(result.status, "CRITICAL")
        self.assertEqual(result.affected, "Lower zone")
        self.assertIn("DEMO", result.reason)
        self.assertNotIn("spoiled", result.reason.lower())

    def test_persistent_watch_temperature(self):
        rows = rows_with_layer(6, lower=31.0)
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertEqual(result.status, "WATCH")

    def test_layer_spread_escalates(self):
        rows = rows_with_layer(6, upper=27.0, middle=30.5, lower=33.5)
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertIn(result.status, ("ELEVATED", "CRITICAL"))
        self.assertIn("spread", result.reason.lower())

    def test_high_internal_humidity(self):
        rows = rows_with_layer(6, rh_bme=82.0)
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertEqual(result.status, "CRITICAL")
        self.assertIn("humidity", result.reason.lower())
        self.assertIn("not grain moisture content", result.reason)

    def test_sensor_fault_dominates(self):
        rows = rows_with_layer(6)
        result = risk_engine.assess(
            rows, health_nodes=health({"ds18b20_lower": "FAILED"})
        )
        self.assertEqual(result.status, "SENSOR_FAULT")
        self.assertIn("DS18B20 lower layer", result.affected)

    def test_insufficient_layer_data(self):
        rows = []
        for index in range(4):
            rows.append(
                {
                    "received_ts": 1000 + index * 15,
                    "temp_upper": 27.0,
                    "temp_middle": None,
                    "temp_lower": None,
                    "temp_bme680": 27.0,
                    "rh_bme680_internal": 66.0,
                }
            )
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertEqual(result.status, "INSUFFICIENT_DATA")

    def test_missing_internal_humidity_is_insufficient(self):
        rows = rows_with_layer(4)
        for row in rows:
            row["rh_bme680_internal"] = None
            row["rh_dht_internal"] = None
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertEqual(result.status, "INSUFFICIENT_DATA")

    def test_no_rows(self):
        result = risk_engine.assess([], health_nodes=[])
        self.assertEqual(result.status, "INSUFFICIENT_DATA")
        self.assertEqual(result.code, "NO_DATA")

    def test_suspicious_sensor_adds_caution_note(self):
        rows = rows_with_layer(6)
        result = risk_engine.assess(
            rows, health_nodes=health({"dht11_internal": "SUSPICIOUS"})
        )
        self.assertIn("need verification", result.reason)

    def test_rising_trend_is_flagged(self):
        rows = []
        for index in range(8):
            rows.append(
                {
                    "received_ts": index * 60,
                    "temp_upper": 26.0 + index * 0.35,
                    "temp_middle": 26.2,
                    "temp_lower": 26.4,
                    "temp_bme680": 26.2,
                    "rh_bme680_internal": 66.0,
                    "temp_dht_external": 23.0,
                    "rh_dht_external": 52.0,
                }
            )
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertIn(result.status, ("WATCH", "ELEVATED"))
        self.assertTrue(
            "rising" in result.reason.lower() or "trend" in result.reason.lower()
        )

    def test_small_slope_without_real_change_does_not_raise_warning(self):
        """A noisy slope must not alarm when the layer barely moved."""
        rows = []
        for index in range(10):
            rows.append(
                {
                    "received_ts": index * 10,
                    "temp_upper": 26.0 + index * 0.04,
                    "temp_middle": 26.2 + (0.07 if index % 2 else -0.07),
                    "temp_lower": 26.4 + (0.05 if index % 3 else -0.05),
                    "temp_bme680": 26.2,
                    "rh_bme680_internal": 65.0,
                    "temp_dht_external": 23.0,
                    "rh_dht_external": 52.0,
                }
            )
        result = risk_engine.assess(rows, health_nodes=health())
        self.assertEqual(result.status, "NORMAL", msg=result.reason)

    def test_status_increase_helper(self):
        self.assertTrue(risk_engine.status_increased("NORMAL", "WATCH"))
        self.assertTrue(risk_engine.status_increased(None, "CRITICAL"))
        self.assertFalse(risk_engine.status_increased("CRITICAL", "WATCH"))
        self.assertTrue(risk_engine.status_decreased("CRITICAL", "NORMAL"))


if __name__ == "__main__":
    unittest.main()

"""Payload validation and health normalisation tests."""

from __future__ import annotations

import unittest

import support
from support import config

import sensor_validation
from sensor_validation import PayloadError, normalise_health, parse_payload


class PayloadValidationTests(unittest.TestCase):
    def test_valid_payload_is_accepted(self):
        result = parse_payload(support.payload())
        self.assertEqual(result.source, "live")
        self.assertEqual(result.device_id, "GRAINSAFE_01")
        self.assertAlmostEqual(result.values["temp_upper"], 27.0)
        self.assertAlmostEqual(result.values["rh_bme680_internal"], 66.0)
        self.assertTrue(result.has_measurement())
        self.assertEqual(result.issues, [])

    def test_zero_is_kept_as_a_real_measurement(self):
        """0 °C is inside the DS18B20 range, so it must survive as 0.0."""
        result = parse_payload(support.payload(upper=0.0))
        self.assertEqual(result.values["temp_upper"], 0.0)
        self.assertIsNotNone(result.values["temp_upper"])

    def test_out_of_range_value_becomes_null_with_reason(self):
        result = parse_payload(support.payload(upper=120.0))
        self.assertIsNone(result.values["temp_upper"])
        self.assertTrue(any("temp_upper" in issue for issue in result.issues))
        self.assertIn("stored as null", " ".join(result.issues))

    def test_negative_127_is_rejected_not_clamped(self):
        result = parse_payload(support.payload(lower=-127.0))
        self.assertIsNone(result.values["temp_lower"])
        self.assertTrue(any("temp_lower" in issue for issue in result.issues))

    def test_nan_and_infinity_rejected(self):
        result = parse_payload(support.payload(rh_bme=float("nan"), gas=float("inf")))
        self.assertIsNone(result.values["rh_bme680_internal"])
        self.assertIsNone(result.values["gas_resistance_ohms"])
        self.assertGreaterEqual(len(result.issues), 2)

    def test_string_measurement_rejected(self):
        result = parse_payload(support.payload(middle="28.5"))
        self.assertIsNone(result.values["temp_middle"])
        self.assertTrue(any("expected a JSON number" in issue for issue in result.issues))

    def test_boolean_measurement_rejected(self):
        result = parse_payload(support.payload(middle=True))
        self.assertIsNone(result.values["temp_middle"])
        self.assertTrue(any("boolean" in issue for issue in result.issues))

    def test_relative_humidity_above_100_rejected(self):
        result = parse_payload(support.payload(rh_bme=140.0))
        self.assertIsNone(result.values["rh_bme680_internal"])

    def test_payload_without_any_measurement_raises(self):
        data = support.payload()
        data["temperature"] = {"upper": None, "middle": None, "lower": None}
        data["humidity"] = {"bme680_internal": None}
        data["pressure_hpa"] = None
        data["gas_resistance_ohms"] = None
        with self.assertRaises(PayloadError) as context:
            parse_payload(data)
        self.assertIn("no usable sensor measurement", str(context.exception))

    def test_non_object_payload_raises(self):
        with self.assertRaises(PayloadError):
            parse_payload([1, 2, 3])

    def test_invalid_source_raises(self):
        with self.assertRaises(PayloadError):
            parse_payload(support.payload(source="production"))

    def test_simulated_source_can_be_blocked(self):
        with self.assertRaises(PayloadError):
            parse_payload(support.payload(source="simulated"), allow_simulated=False)

    def test_simulated_source_allowed_when_enabled(self):
        result = parse_payload(support.payload(source="simulated"), allow_simulated=True)
        self.assertEqual(result.source, "simulated")

    def test_invalid_device_id_uses_default(self):
        data = support.payload(device_id="")
        result = parse_payload(data)
        self.assertEqual(result.device_id, config.DEVICE_ID_DEFAULT)
        self.assertTrue(any("device_id" in issue for issue in result.issues))

    def test_ultrasonic_disabled_forces_null_values(self):
        data = support.payload(
            ultrasonic={"enabled": False, "distance_cm": 12.0, "fill_percent": 40.0}
        )
        result = parse_payload(data)
        self.assertIsNone(result.values["distance_cm"])
        self.assertIsNone(result.values["fill_percent"])

    def test_ultrasonic_enabled_keeps_values(self):
        data = support.payload(
            ultrasonic={"enabled": True, "distance_cm": 12.0, "fill_percent": 40.0}
        )
        result = parse_payload(data)
        self.assertEqual(result.values["distance_cm"], 12.0)
        self.assertEqual(result.values["fill_percent"], 40.0)


class HealthNormalisationTests(unittest.TestCase):
    def test_healthy_claim_with_missing_value_becomes_suspicious(self):
        data = support.payload(lower=None)
        data["sensor_health"]["ds18b20_lower"] = {
            "state": "HEALTHY",
            "reason": "",
            "value": 28.5,
        }
        result = parse_payload(data)
        node = next(n for n in result.health if n["sensor_id"] == "ds18b20_lower")
        self.assertEqual(node["state"], "SUSPICIOUS")
        self.assertIn("no usable value", node["reason"])

    def test_unknown_state_is_downgraded(self):
        data = support.payload()
        data["sensor_health"]["bme680_internal"]["state"] = "PROBABLY_FINE"
        result = parse_payload(data)
        node = next(n for n in result.health if n["sensor_id"] == "bme680_internal")
        self.assertEqual(node["state"], "SUSPICIOUS")
        self.assertTrue(any("known state" in issue for issue in result.issues))

    def test_missing_health_block_derives_states(self):
        nodes = normalise_health({}, {"temp_upper": 27.0, "temp_middle": None}, [])
        upper = next(n for n in nodes if n["sensor_id"] == "ds18b20_upper")
        middle = next(n for n in nodes if n["sensor_id"] == "ds18b20_middle")
        self.assertEqual(upper["state"], "HEALTHY")
        self.assertEqual(middle["state"], "SUSPICIOUS")

    def test_summary_counts(self):
        data = support.payload()
        data["sensor_health"]["dht11_external"]["state"] = "FAILED"
        result = parse_payload(data)
        summary = sensor_validation.summarise_health(result.health)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["total"], len(result.health))


class HistoricalHealthCheckTests(unittest.TestCase):
    def _values(self, rows):
        return rows[-1]

    def test_persistent_disagreement_flags_both_sensors(self):
        rows = []
        for index in range(config.DISAGREE_PERSISTENCE):
            rows.append(
                {
                    "received_ts": 1000 + index * 15,
                    "temp_bme680": 27.0,
                    "temp_dht_internal": 33.0,   # 6 °C apart > 3.0 tolerance
                    "rh_bme680_internal": 66.0,
                    "rh_dht_internal": 66.5,
                    "temp_upper": 27.0,
                    "temp_middle": 27.2,
                    "temp_lower": 27.4,
                }
            )
        data = support.payload()
        result = parse_payload(data)
        nodes = sensor_validation.apply_historical_checks(result.health, rows)
        bme = next(n for n in nodes if n["sensor_id"] == "bme680_internal")
        dht = next(n for n in nodes if n["sensor_id"] == "dht11_internal")
        self.assertEqual(bme["state"], "SUSPICIOUS")
        self.assertEqual(dht["state"], "SUSPICIOUS")
        self.assertIn("independent verification required", bme["reason"])
        self.assertIn("neither sensor is assumed correct", dht["reason"])

    def test_single_disagreement_does_not_flag(self):
        rows = [
            {
                "received_ts": 1000,
                "temp_bme680": 27.0,
                "temp_dht_internal": 35.0,
                "rh_bme680_internal": 66.0,
                "rh_dht_internal": 66.0,
            }
        ]
        result = parse_payload(support.payload())
        nodes = sensor_validation.apply_historical_checks(result.health, rows)
        bme = next(n for n in nodes if n["sensor_id"] == "bme680_internal")
        self.assertEqual(bme["state"], "HEALTHY")

    def test_stuck_probe_flagged_when_other_probes_move(self):
        rows = []
        for index in range(config.STUCK_LOOKBACK):
            rows.append(
                {
                    "received_ts": 1000 + index * 15,
                    "temp_upper": 27.0,                 # frozen
                    "temp_middle": 27.0 + index * 0.3,  # moving
                    "temp_lower": 28.0 + index * 0.2,   # moving
                    "temp_bme680": 27.0,
                    "temp_dht_internal": 27.0,
                    "rh_bme680_internal": 66.0,
                    "rh_dht_internal": 66.0,
                }
            )
        result = parse_payload(support.payload())
        nodes = sensor_validation.apply_historical_checks(result.health, rows)
        upper = next(n for n in nodes if n["sensor_id"] == "ds18b20_upper")
        self.assertEqual(upper["state"], "SUSPICIOUS")
        self.assertIn("Possible stuck value", upper["reason"])

    def test_stable_probe_is_not_flagged_when_all_probes_stable(self):
        rows = []
        for index in range(config.STUCK_LOOKBACK):
            rows.append(
                {
                    "received_ts": 1000 + index * 15,
                    "temp_upper": 27.0,
                    "temp_middle": 27.0,
                    "temp_lower": 27.0,
                    "temp_bme680": 27.0,
                    "temp_dht_internal": 27.0,
                    "rh_bme680_internal": 66.0,
                    "rh_dht_internal": 66.0,
                }
            )
        result = parse_payload(support.payload())
        nodes = sensor_validation.apply_historical_checks(result.health, rows)
        upper = next(n for n in nodes if n["sensor_id"] == "ds18b20_upper")
        self.assertEqual(upper["state"], "HEALTHY")

    def test_failed_state_is_never_downgraded(self):
        rows = [
            {
                "received_ts": 1000 + index * 15,
                "temp_bme680": 27.0,
                "temp_dht_internal": 33.0,
                "rh_bme680_internal": 66.0,
                "rh_dht_internal": 66.0,
                "temp_upper": 27.0,
                "temp_middle": 27.2,
                "temp_lower": 27.4,
            }
            for index in range(config.DISAGREE_PERSISTENCE)
        ]
        result = parse_payload(support.payload())
        for node in result.health:
            if node["sensor_id"] in ("bme680_internal", "dht11_internal"):
                node["state"] = "FAILED"
        nodes = sensor_validation.apply_historical_checks(result.health, rows)
        for node in nodes:
            if node["sensor_id"] in ("bme680_internal", "dht11_internal"):
                self.assertEqual(node["state"], "FAILED")


if __name__ == "__main__":
    unittest.main()

"""Feature engineering and environmental maths tests."""

from __future__ import annotations

import math
import unittest

import support

import feature_engineering as fe
from fan_safety import absolute_humidity_g_m3, dew_point_c, saturation_vapour_pressure_pa


class EnvironmentalMathsTests(unittest.TestCase):
    def test_saturation_pressure_at_25c(self):
        # Magnus (Alduchov & Eskridge) gives 3161.7 Pa at 25 °C; the
        # tabulated reference is 3169 Pa, so allow 8 Pa.
        self.assertAlmostEqual(saturation_vapour_pressure_pa(25.0), 3169.0, delta=8.0)

    def test_absolute_humidity_known_value(self):
        # 25 °C, 50 %RH -> 11.5 g/m³ (Handbook of Chemistry and Physics).
        value = absolute_humidity_g_m3(25.0, 50.0)
        self.assertAlmostEqual(value, 11.5, delta=0.15)

    def test_absolute_humidity_second_reference(self):
        # 30 °C, 70 %RH -> ~21.2 g/m³.
        value = absolute_humidity_g_m3(30.0, 70.0)
        self.assertAlmostEqual(value, 21.2, delta=0.4)

    def test_absolute_humidity_doubles_with_rh(self):
        low = absolute_humidity_g_m3(25.0, 40.0)
        high = absolute_humidity_g_m3(25.0, 80.0)
        self.assertAlmostEqual(high / low, 2.0, delta=0.01)

    def test_dew_point_known_value(self):
        # 25 °C, 50 %RH -> dew point 13.9 °C.
        self.assertAlmostEqual(dew_point_c(25.0, 50.0), 13.86, delta=0.1)

    def test_dew_point_equals_temperature_at_saturation(self):
        self.assertAlmostEqual(dew_point_c(20.0, 100.0), 20.0, delta=0.05)

    def test_invalid_humidity_returns_nan(self):
        self.assertTrue(math.isnan(absolute_humidity_g_m3(25.0, 120.0)))
        self.assertTrue(math.isnan(absolute_humidity_g_m3(25.0, -5.0)))
        self.assertTrue(math.isnan(dew_point_c(25.0, 0.0)))
        self.assertTrue(math.isnan(absolute_humidity_g_m3(None, 50.0)))

    def test_temperature_outside_magnus_range_returns_nan(self):
        self.assertTrue(math.isnan(absolute_humidity_g_m3(80.0, 50.0)))


class SpreadAndTrendTests(unittest.TestCase):
    def test_temperature_spread(self):
        row = {"temp_upper": 27.0, "temp_middle": 28.5, "temp_lower": 30.0}
        self.assertAlmostEqual(fe.temperature_spread(row), 3.0)

    def test_spread_needs_at_least_two_layers(self):
        self.assertIsNone(fe.temperature_spread({"temp_upper": 27.0}))

    def test_slope_is_per_minute(self):
        times = [0, 60, 120, 180]
        values = [20.0, 21.0, 22.0, 23.0]
        self.assertAlmostEqual(fe.slope_per_minute(times, values), 1.0)

    def test_slope_ignores_missing_values(self):
        # Least squares over the three valid points (0,20), (120,22), (180,24)
        # gives 1.2857 °C/min — the gap is skipped, not interpolated as zero.
        times = [0, 60, 120, 180]
        values = [20.0, None, 22.0, 24.0]
        self.assertAlmostEqual(fe.slope_per_minute(times, values), 1.2857, places=3)

    def test_slope_with_one_point_is_nan(self):
        self.assertTrue(math.isnan(fe.slope_per_minute([0], [20.0])))

    def test_missing_values_stay_missing(self):
        rows = [
            {"received_ts": 0, "temp_upper": None, "temp_middle": 28.0, "temp_lower": 29.0},
            {"received_ts": 60, "temp_upper": 27.0, "temp_middle": 28.0, "temp_lower": 29.0},
        ]
        frame = fe.to_frame(rows)
        self.assertTrue(math.isnan(frame["temp_upper"].iloc[0]))
        self.assertEqual(frame["temp_upper"].iloc[1], 27.0)

    def test_features_on_empty_history(self):
        features = fe.compute_features([])
        self.assertEqual(features["samples"], 0)
        self.assertIsNone(features["delta_temperature"])
        self.assertIsNone(features["internal_rh"])

    def test_compute_features_internal_rh_falls_back_to_dht(self):
        rows = [
            {
                "received_ts": 0,
                "temp_bme680": 27.0,
                "rh_bme680_internal": None,
                "temp_dht_internal": 27.5,
                "rh_dht_internal": 64.0,
                "temp_upper": 27.0,
                "temp_middle": 27.5,
                "temp_lower": 28.0,
            }
        ]
        features = fe.compute_features(rows)
        self.assertEqual(features["internal_rh"], 64.0)
        self.assertEqual(features["internal_temp"], 27.5)

    def test_persistence_counting(self):
        values = [20.0, 31.0, 32.0, 33.0]
        count = fe.consecutive_run(values, lambda v: v >= 30.0)
        self.assertEqual(count, 3)

    def test_persistence_breaks_on_missing(self):
        values = [31.0, 32.0, None, 33.0]
        count = fe.consecutive_run(values, lambda v: v >= 30.0)
        self.assertEqual(count, 1)

    def test_layer_rates_are_per_minute(self):
        rows = [
            {"received_ts": index * 60, "temp_upper": 20.0 + index, "temp_middle": 20.0, "temp_lower": 20.0}
            for index in range(6)
        ]
        rates = fe.layer_rates(fe.to_frame(rows))
        self.assertAlmostEqual(rates["upper"], 1.0, places=3)

    def test_gas_trend_uses_log_scale(self):
        rows = [
            {"received_ts": index * 60, "gas_resistance_ohms": 100000.0 / (index + 1), "rh_bme680_internal": 60.0}
            for index in range(4)
        ]
        features = fe.compute_features(rows)
        self.assertIsNotNone(features["gas_trend"])
        self.assertLess(features["gas_trend"], 0)

    def test_build_model_features_reports_missing(self):
        vector = fe.build_model_features([])
        self.assertEqual(set(vector.keys()), set(support.config.AI_FEATURES))
        self.assertTrue(all(value is None for value in vector.values()))
        missing = fe.missing_model_features(vector)
        self.assertEqual(len(missing), len(support.config.AI_FEATURES))


if __name__ == "__main__":
    unittest.main()

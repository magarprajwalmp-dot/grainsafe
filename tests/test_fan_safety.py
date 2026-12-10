"""Ventilation interlock tests: maths, interlocks, hysteresis and lockouts."""

from __future__ import annotations

import inspect
import math
import unittest

import support
from support import config

from fan_safety import (
    absolute_humidity_g_m3,
    coldest_grain_temperature,
    dew_point_c,
    evaluate_ventilation,
)

GRAIN = [27.0, 27.6, 28.4]


def evaluate(**overrides):
    kwargs = dict(
        internal_temp=28.0,
        internal_rh=76.0,
        external_temp=20.0,
        external_rh=45.0,
        grain_temps=GRAIN,
        currently_on=False,
    )
    kwargs.update(overrides)
    return evaluate_ventilation(**kwargs)


class VentilationMathsTests(unittest.TestCase):
    def test_absolute_humidity_reference(self):
        self.assertAlmostEqual(absolute_humidity_g_m3(25.0, 50.0), 11.5, delta=0.15)

    def test_dew_point_reference(self):
        self.assertAlmostEqual(dew_point_c(25.0, 50.0), 13.86, delta=0.1)

    def test_coldest_grain_temperature(self):
        self.assertEqual(coldest_grain_temperature([28.0, None, 26.5]), 26.5)
        self.assertIsNone(coldest_grain_temperature([None, None]))


class InterlockTests(unittest.TestCase):
    def test_safe_conditions_allow_ventilation(self):
        result = evaluate()
        self.assertTrue(result.data_ok)
        self.assertTrue(result.need_ventilation)
        self.assertTrue(result.external_air_suitable)
        self.assertTrue(result.allow_on)
        self.assertEqual(result.block_reason, "")

    def test_humidity_below_trigger_does_not_need_ventilation(self):
        result = evaluate(internal_rh=60.0)
        self.assertFalse(result.need_ventilation)
        self.assertFalse(result.allow_on)
        self.assertTrue(result.external_air_suitable)

    def test_external_air_too_humid_blocks(self):
        result = evaluate(internal_rh=74.0, external_temp=27.0, external_rh=88.0)
        self.assertTrue(result.need_ventilation)
        self.assertFalse(result.external_air_suitable)
        self.assertFalse(result.allow_on)
        self.assertIn("humidity", result.block_reason.lower())

    def test_dew_point_blocks_even_when_absolute_humidity_is_lower(self):
        # Internal is very humid and warm (so external air is drier in g/m³),
        # but the outside dew point is above the coldest grain temperature.
        result = evaluate(
            internal_temp=35.0,
            internal_rh=78.0,
            external_temp=25.0,
            external_rh=90.0,
            grain_temps=[22.0, 22.5, 23.0],
        )
        self.assertTrue(result.data_ok)
        self.assertTrue(result.external_air_suitable is False)
        self.assertIn("dew point", result.block_reason.lower())

    def test_missing_internal_humidity_locks_out(self):
        result = evaluate(internal_rh=None)
        self.assertFalse(result.data_ok)
        self.assertFalse(result.allow_on)
        self.assertIn("internal humidity", result.block_reason)

    def test_missing_grain_probe_locks_out(self):
        result = evaluate(grain_temps=[None, None, None])
        self.assertFalse(result.data_ok)
        self.assertFalse(result.allow_on)
        self.assertIn("grain probe", result.block_reason)

    def test_nan_temperature_locks_out(self):
        result = evaluate(external_temp=float("nan"))
        self.assertFalse(result.data_ok)
        self.assertFalse(result.allow_on)

    def test_invalid_humidity_range_locks_out(self):
        result = evaluate(external_rh=120.0)
        self.assertFalse(result.data_ok)
        self.assertFalse(result.allow_on)

    def test_hysteresis_keeps_running_below_trigger(self):
        on = evaluate(internal_rh=68.0, currently_on=True)
        off = evaluate(internal_rh=68.0, currently_on=False)
        self.assertTrue(on.need_ventilation)
        self.assertFalse(off.need_ventilation)

    def test_hysteresis_still_stops_below_band(self):
        result = evaluate(internal_rh=63.0, currently_on=True)
        self.assertFalse(result.need_ventilation)

    def test_interlock_api_accepts_no_anomaly_score(self):
        """The decision API has no parameter for an ML score, so the model can
        never authorise ventilation."""
        params = set(inspect.signature(evaluate_ventilation).parameters)
        self.assertEqual(
            params,
            {
                "internal_temp",
                "internal_rh",
                "external_temp",
                "external_rh",
                "grain_temps",
                "currently_on",
                "cfg",
            },
        )

    def test_evaluation_dict_is_json_safe(self):
        result = evaluate().to_dict()
        for key, value in result.items():
            if isinstance(value, float):
                self.assertTrue(math.isfinite(value), f"{key} is not finite")
        self.assertIsInstance(result["ah_internal_g_m3"], float)


if __name__ == "__main__":
    unittest.main()

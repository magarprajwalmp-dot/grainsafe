"""
GRAINSAFE — backend/fan_safety.py
==============================================================================
Environmental maths and the ventilation interlock, implemented identically to
firmware/fan_controller.cpp so tests can verify the safety chain on the
development machine.

The ESP32 remains the authority: this module exists to (a) unit-test the rules,
(b) tell the dashboard what the controller is currently deciding and why, and
(c) replay historic data. It never sends fan commands.

Equations (Magnus form, Alduchov & Eskridge 1996 coefficients):
    es(T)    = 610.94 * exp(17.625 * T / (T + 243.04))      [Pa]
    AH(T,RH) = 216.7 * (RH/100) * es(T)/100 / (T + 273.15)  [g/m3]
               (216.7 is valid with es in hPa; at 25 °C / 50 %RH this gives
                11.5 g/m3, the Handbook of Chemistry value)
    alpha    = ln(RH/100) + 17.625*T/(243.04+T)
    Td       = 243.04 * alpha / (17.625 - alpha)            [°C]

Validity: RH must be 0..100 %, temperature within -40..60 °C, otherwise NaN is
returned. A plausible-looking number must never be invented from bad input.
==============================================================================
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import config

TEMP_LIMITS_C = (-40.0, 60.0)


# ---------------------------------------------------------------------------
# Physical calculations
# ---------------------------------------------------------------------------
def saturation_vapour_pressure_pa(temp_c: float | None) -> float:
    """Saturation vapour pressure over water in pascals."""
    if temp_c is None or not math.isfinite(temp_c):
        return math.nan
    if temp_c < TEMP_LIMITS_C[0] or temp_c > TEMP_LIMITS_C[1]:
        return math.nan
    return 610.94 * math.exp(17.625 * temp_c / (temp_c + 243.04))


def absolute_humidity_g_m3(temp_c: float | None, rh_percent: float | None) -> float:
    """Absolute humidity in g/m³ from temperature and relative humidity."""
    if temp_c is None or rh_percent is None:
        return math.nan
    if not math.isfinite(temp_c) or not math.isfinite(rh_percent):
        return math.nan
    if rh_percent < 0.0 or rh_percent > 100.0:
        return math.nan
    es_hpa = saturation_vapour_pressure_pa(temp_c) / 100.0
    if not math.isfinite(es_hpa):
        return math.nan
    # 216.7 is the g/m³ coefficient when vapour pressure is in hPa.
    return 216.7 * (rh_percent / 100.0) * es_hpa / (temp_c + 273.15)


def dew_point_c(temp_c: float | None, rh_percent: float | None) -> float:
    """Dew point in °C. Returns NaN for invalid inputs or RH == 0."""
    if temp_c is None or rh_percent is None:
        return math.nan
    if not math.isfinite(temp_c) or not math.isfinite(rh_percent):
        return math.nan
    if rh_percent <= 0.0 or rh_percent > 100.0:
        return math.nan
    if temp_c < TEMP_LIMITS_C[0] or temp_c > TEMP_LIMITS_C[1]:
        return math.nan
    alpha = math.log(rh_percent / 100.0) + 17.625 * temp_c / (243.04 + temp_c)
    denominator = 17.625 - alpha
    if abs(denominator) < 1e-9:
        return math.nan
    return 243.04 * alpha / denominator


# ---------------------------------------------------------------------------
# Decision model
# ---------------------------------------------------------------------------
@dataclass
class FanEvaluation:
    data_ok: bool
    need_ventilation: bool
    external_air_suitable: bool
    allow_on: bool
    block_reason: str
    internal_temp: float | None
    internal_rh: float | None
    external_temp: float | None
    external_rh: float | None
    ah_internal: float
    ah_external: float
    dew_point_external: float
    coldest_grain_c: float | None
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        def clean(value):
            if isinstance(value, float) and not math.isfinite(value):
                return None
            return value

        return {
            "data_ok": self.data_ok,
            "need_ventilation": self.need_ventilation,
            "external_air_suitable": self.external_air_suitable,
            "allow_on": self.allow_on,
            "block_reason": self.block_reason,
            "internal_temp": clean(self.internal_temp),
            "internal_rh": clean(self.internal_rh),
            "external_temp": clean(self.external_temp),
            "external_rh": clean(self.external_rh),
            "ah_internal_g_m3": clean(round(self.ah_internal, 2))
            if math.isfinite(self.ah_internal)
            else None,
            "ah_external_g_m3": clean(round(self.ah_external, 2))
            if math.isfinite(self.ah_external)
            else None,
            "dew_point_external_c": clean(round(self.dew_point_external, 2))
            if math.isfinite(self.dew_point_external)
            else None,
            "coldest_grain_c": clean(self.coldest_grain_c),
            "details": self.details,
        }


def _finite_or_none(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def coldest_grain_temperature(grain_temps: Iterable[float | None]) -> float | None:
    valid = [_finite_or_none(t) for t in grain_temps]
    valid = [t for t in valid if t is not None]
    return min(valid) if valid else None


def evaluate_ventilation(
    *,
    internal_temp: float | None,
    internal_rh: float | None,
    external_temp: float | None,
    external_rh: float | None,
    grain_temps: Sequence[float | None],
    currently_on: bool = False,
    cfg: dict | None = None,
) -> FanEvaluation:
    """Evaluate the full interlock chain.

    `allow_on` is True only when data is valid, ventilation is needed and
    external air passes both the absolute-humidity and dew-point tests.
    Hysteresis is applied when `currently_on` is True.
    """
    settings = cfg or config.FAN

    internal_temp = _finite_or_none(internal_temp)
    internal_rh = _finite_or_none(internal_rh)
    external_temp = _finite_or_none(external_temp)
    external_rh = _finite_or_none(external_rh)
    coldest = coldest_grain_temperature(grain_temps)

    details: dict[str, str] = {}

    # ---- 1. Required data -------------------------------------------------
    missing = []
    if internal_temp is None:
        missing.append("internal temperature")
    if internal_rh is None:
        missing.append("internal humidity")
    if external_temp is None:
        missing.append("external temperature")
    if external_rh is None:
        missing.append("external humidity")
    if coldest is None:
        missing.append("a valid grain probe for the dew-point check")

    ah_in = absolute_humidity_g_m3(internal_temp, internal_rh)
    ah_ex = absolute_humidity_g_m3(external_temp, external_rh)
    td_ex = dew_point_c(external_temp, external_rh)

    if missing:
        return FanEvaluation(
            data_ok=False,
            need_ventilation=False,
            external_air_suitable=False,
            allow_on=False,
            block_reason="Required data invalid or missing: " + ", ".join(missing),
            internal_temp=internal_temp,
            internal_rh=internal_rh,
            external_temp=external_temp,
            external_rh=external_rh,
            ah_internal=ah_in,
            ah_external=ah_ex,
            dew_point_external=td_ex,
            coldest_grain_c=coldest,
            details=details,
        )

    if not (math.isfinite(ah_in) and math.isfinite(ah_ex) and math.isfinite(td_ex)):
        return FanEvaluation(
            data_ok=False,
            need_ventilation=False,
            external_air_suitable=False,
            allow_on=False,
            block_reason="Required data invalid: environmental calculation rejected the values",
            internal_temp=internal_temp,
            internal_rh=internal_rh,
            external_temp=external_temp,
            external_rh=external_rh,
            ah_internal=ah_in,
            ah_external=ah_ex,
            dew_point_external=td_ex,
            coldest_grain_c=coldest,
            details=details,
        )

    # ---- 2. Is ventilation needed? ---------------------------------------
    trigger = float(settings["rh_trigger_pct"])
    hysteresis = float(settings["rh_hysteresis_pct"])
    if currently_on:
        need = internal_rh > (trigger - hysteresis)
    else:
        need = internal_rh >= trigger

    # ---- 3. Is external air suitable? ------------------------------------
    ah_delta = float(settings["min_ah_delta_g_m3"])
    margin = float(settings["dewpoint_margin_c"])
    ah_ok = ah_ex < ah_in - ah_delta
    dew_ok = td_ex < (coldest - margin)

    block_reason = ""
    if not ah_ok and not dew_ok:
        block_reason = (
            "External air is too humid and its dew point is too close to the grain temperature"
        )
    elif not ah_ok:
        block_reason = (
            "External absolute humidity is not sufficiently lower than internal"
        )
    elif not dew_ok:
        block_reason = (
            "External dew point is too close to the coldest grain temperature"
        )

    details["ah_delta_g_m3"] = f"{ah_in - ah_ex:.2f}"
    details["dew_point_margin_c"] = f"{coldest - td_ex:.2f}"

    suitable = ah_ok and dew_ok
    allow_on = suitable and need

    return FanEvaluation(
        data_ok=True,
        need_ventilation=need,
        external_air_suitable=suitable,
        allow_on=allow_on,
        block_reason=block_reason,
        internal_temp=internal_temp,
        internal_rh=internal_rh,
        external_temp=external_temp,
        external_rh=external_rh,
        ah_internal=ah_in,
        ah_external=ah_ex,
        dew_point_external=td_ex,
        coldest_grain_c=coldest,
        details=details,
    )


def describe_decision(evaluation: FanEvaluation) -> str:
    """Short, judge-readable sentence explaining the computed decision."""
    if not evaluation.data_ok:
        return evaluation.block_reason
    if not evaluation.need_ventilation:
        return (
            f"Ventilation not required: internal humidity {evaluation.internal_rh:.1f} %RH "
            f"is below the {config.FAN['rh_trigger_pct']:.0f} %RH trigger."
        )
    if not evaluation.external_air_suitable:
        return "Held OFF: " + evaluation.block_reason + "."
    return (
        "External air passes both checks: "
        f"{evaluation.ah_internal - evaluation.ah_external:.1f} g/m³ drier and dew point "
        f"{evaluation.coldest_grain_c - evaluation.dew_point_external:.1f} °C below the "
        "coldest grain temperature."
    )

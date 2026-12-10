"""
GRAINSAFE — backend/feature_engineering.py
==============================================================================
Historical features computed from stored readings:

  * three-layer temperature spread (max - min)
  * per-layer rolling means and rate of change (°C per minute)
  * internal / external absolute humidity and external dew point
  * temperature, humidity and gas-resistance trends
  * how long the current abnormal deviation has persisted
  * the feature vector used by the Isolation Forest

Missing values stay NaN. They are never filled with zero, because 0 °C or
0 %RH would look like a real — and alarming — measurement.
==============================================================================
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd

import config
from fan_safety import absolute_humidity_g_m3, dew_point_c

LAYER_COLUMNS = {
    "upper": "temp_upper",
    "middle": "temp_middle",
    "lower": "temp_lower",
}

NUMERIC_COLUMNS = (
    list(LAYER_COLUMNS.values())
    + [
        "temp_bme680",
        "temp_dht_internal",
        "temp_dht_external",
        "rh_bme680_internal",
        "rh_dht_internal",
        "rh_dht_external",
        "pressure_hpa",
        "gas_resistance_ohms",
        "delta_temperature",
        "distance_cm",
        "fill_percent",
    ]
)


# ---------------------------------------------------------------------------
# Frame helpers
# ---------------------------------------------------------------------------
def to_frame(rows: Iterable[dict[str, Any]]) -> pd.DataFrame:
    """Build a time-ordered DataFrame with numeric columns coerced."""
    frame = pd.DataFrame(list(rows))
    if frame.empty:
        return frame
    for column in NUMERIC_COLUMNS:
        if column in frame:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if "received_ts" in frame:
        frame["received_ts"] = pd.to_numeric(frame["received_ts"], errors="coerce")
        frame = frame.sort_values("received_ts").reset_index(drop=True)
    return frame


def finite(value: Any) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def slope_per_minute(
    times: Sequence[float], values: Sequence[float | None]
) -> float:
    """Least-squares slope in units per minute, or NaN with <2 valid points."""
    pairs = [
        (float(t), float(v))
        for t, v in zip(times, values)
        if finite(t) and finite(v)
    ]
    if len(pairs) < 2:
        return math.nan
    t0 = pairs[0][0]
    x = np.array([(t - t0) / 60.0 for t, _ in pairs], dtype=float)
    y = np.array([v for _, v in pairs], dtype=float)
    if x[-1] - x[0] < 1e-9:
        return math.nan
    try:
        return float(np.polyfit(x, y, 1)[0])
    except (np.linalg.LinAlgError, ValueError):
        return math.nan


# ---------------------------------------------------------------------------
# Layer analysis
# ---------------------------------------------------------------------------
def layer_temperatures(row: dict[str, Any]) -> dict[str, float | None]:
    result: dict[str, float | None] = {}
    for name, column in LAYER_COLUMNS.items():
        value = row.get(column)
        result[name] = float(value) if finite(value) else None
    return result


def temperature_spread(row: dict[str, Any]) -> float | None:
    values = [v for v in layer_temperatures(row).values() if v is not None]
    if len(values) < 2:
        return None
    return round(max(values) - min(values), 4)


def layer_rolling_means(frame: pd.DataFrame, window: int = 6) -> dict[str, float | None]:
    """Rolling mean of each layer over the last `window` valid samples."""
    means: dict[str, float | None] = {}
    if frame.empty:
        return {name: None for name in LAYER_COLUMNS}
    for name, column in LAYER_COLUMNS.items():
        if column not in frame:
            means[name] = None
            continue
        series = frame[column].dropna().tail(window)
        means[name] = float(series.mean()) if len(series) else None
    return means


def layer_changes(
    frame: pd.DataFrame, window: int = 12
) -> dict[str, float | None]:
    """Net change (°C) across the trend window, used to gate noisy slopes."""
    changes: dict[str, float | None] = {}
    if frame.empty:
        return {name: None for name in LAYER_COLUMNS}
    tail = frame.tail(window)
    for name, column in LAYER_COLUMNS.items():
        if column not in tail:
            changes[name] = None
            continue
        series = tail[column].dropna()
        changes[name] = (
            round(float(series.iloc[-1] - series.iloc[0]), 4) if len(series) >= 2 else None
        )
    return changes


def layer_rates(
    frame: pd.DataFrame, window: int = 12
) -> dict[str, float | None]:
    rates: dict[str, float | None] = {}
    if frame.empty or "received_ts" not in frame:
        return {name: None for name in LAYER_COLUMNS}
    tail = frame.tail(window)
    for name, column in LAYER_COLUMNS.items():
        if column not in tail:
            rates[name] = None
            continue
        rate = slope_per_minute(tail["received_ts"].tolist(), tail[column].tolist())
        rates[name] = None if not math.isfinite(rate) else round(rate, 4)
    return rates


def consecutive_run(
    values: Sequence[float | None], predicate, max_lookback: int | None = None
) -> int:
    """Count consecutive trailing values satisfying `predicate` (NaN breaks it)."""
    run = 0
    series = list(values)
    if max_lookback:
        series = series[-max_lookback:]
    for value in reversed(series):
        if not finite(value):
            break
        if not predicate(float(value)):
            break
        run += 1
    return run


def duration_of_run_seconds(frame: pd.DataFrame, predicate) -> float | None:
    """Seconds covered by the trailing consecutive run of `predicate`."""
    if frame.empty or "received_ts" not in frame:
        return None
    times = frame["received_ts"].tolist()
    values = frame["delta_temperature"].tolist() if "delta_temperature" in frame else []
    if not values:
        return None
    start_idx = None
    for index in range(len(values) - 1, -1, -1):
        value = values[index]
        if not finite(value) or not predicate(float(value)):
            break
        start_idx = index
    if start_idx is None:
        return None
    return max(0.0, float(times[-1]) - float(times[start_idx]))


def persisted_condition(
    frame: pd.DataFrame, column: str, predicate, lookback: int
) -> tuple[int, float | None]:
    """Consecutive count and duration in seconds for one condition."""
    if frame.empty or column not in frame:
        return 0, None
    series = frame[column].tolist()
    count = consecutive_run(series, predicate, lookback)
    if count == 0:
        return 0, None
    times = frame["received_ts"].tolist()[-count:]
    if len(times) < 2:
        return count, 0.0
    return count, max(0.0, float(times[-1]) - float(times[0]))


# ---------------------------------------------------------------------------
# Aggregate features
# ---------------------------------------------------------------------------
def compute_features(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Compute the feature bundle for a chronologically ordered window."""
    frame = to_frame(rows)
    if frame.empty:
        return {
            "samples": 0,
            "delta_temperature": None,
            "layer_means": {name: None for name in LAYER_COLUMNS},
            "layer_rates_c_per_min": {name: None for name in LAYER_COLUMNS},
            "layer_changes_c": {name: None for name in LAYER_COLUMNS},
            "temp_trend": None,
            "rh_trend": None,
            "gas_trend": None,
            "internal_rh": None,
            "internal_temp": None,
            "external_rh": None,
            "external_temp": None,
            "ah_internal": None,
            "ah_external": None,
            "dew_point_external": None,
            "delta_duration_s": None,
            "first_ts": None,
            "last_ts": None,
        }

    latest = frame.iloc[-1].to_dict()
    spread = temperature_spread(latest)
    layer_means = layer_rolling_means(frame)
    rates = layer_rates(frame)
    changes = layer_changes(frame)

    times = frame["received_ts"].tolist()

    def column_slope(column: str, window: int = config.RISK["trend_window_samples"]):
        if column not in frame:
            return None
        tail = frame.tail(window)
        rate = slope_per_minute(tail["received_ts"].tolist(), tail[column].tolist())
        return None if not math.isfinite(rate) else round(rate, 4)

    layer_rate_values = [v for v in rates.values() if v is not None]
    temp_trend = (
        round(float(np.mean(layer_rate_values)), 4) if layer_rate_values else None
    )

    internal_temp = latest.get("temp_bme680")
    internal_rh = latest.get("rh_bme680_internal")
    if not finite(internal_rh):
        internal_rh = latest.get("rh_dht_internal")
        internal_temp = latest.get("temp_dht_internal")
    external_temp = latest.get("temp_dht_external")
    external_rh = latest.get("rh_dht_external")

    gas_trend = None
    if "gas_resistance_ohms" in frame:
        positives = frame["gas_resistance_ohms"].where(
            frame["gas_resistance_ohms"] > 0
        )
        if positives.notna().sum() >= 2:
            log_gas = np.log10(positives.astype(float))
            rate = slope_per_minute(times, log_gas.tolist())
            gas_trend = None if not math.isfinite(rate) else round(rate, 6)

    delta_duration = duration_of_run_seconds(
        frame, lambda v: v >= config.RISK["delta_watch_c"]
    )

    return {
        "samples": int(len(frame)),
        "delta_temperature": spread,
        "layer_means": layer_means,
        "layer_rates_c_per_min": rates,
        "layer_changes_c": changes,
        "temp_trend": temp_trend,
        "rh_trend": column_slope("rh_bme680_internal"),
        "gas_trend": gas_trend,
        "internal_rh": float(internal_rh) if finite(internal_rh) else None,
        "internal_temp": float(internal_temp) if finite(internal_temp) else None,
        "external_rh": float(external_rh) if finite(external_rh) else None,
        "external_temp": float(external_temp) if finite(external_temp) else None,
        "ah_internal": _round_or_none(
            absolute_humidity_g_m3(internal_temp, internal_rh)
        ),
        "ah_external": _round_or_none(
            absolute_humidity_g_m3(external_temp, external_rh)
        ),
        "dew_point_external": _round_or_none(dew_point_c(external_temp, external_rh)),
        "delta_duration_s": delta_duration,
        "first_ts": float(times[0]),
        "last_ts": float(times[-1]),
    }


def _round_or_none(value: float, digits: int = 2) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


# ---------------------------------------------------------------------------
# Isolation Forest feature vector
# ---------------------------------------------------------------------------
def build_model_features(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Build the feature dict required by the anomaly model.

    Values that cannot be computed are left as None so the caller can decide
    to skip inference rather than feeding NaN into the model.
    """
    frame = to_frame(rows)
    if frame.empty:
        return {name: None for name in config.AI_FEATURES}

    features = compute_features(rows)
    latest = frame.iloc[-1].to_dict()

    vector = {
        "temp_upper": _latest_value(latest, "temp_upper"),
        "temp_middle": _latest_value(latest, "temp_middle"),
        "temp_lower": _latest_value(latest, "temp_lower"),
        "delta_temperature": features["delta_temperature"],
        "temp_bme680": _latest_value(latest, "temp_bme680")
        or (features["internal_temp"] if features["internal_temp"] else None),
        "rh_bme680_internal": features["internal_rh"],
        "temp_dht_external": features["external_temp"],
        "rh_dht_external": features["external_rh"],
        "temp_trend": features["temp_trend"],
        "rh_trend": features["rh_trend"],
        "gas_trend": features["gas_trend"],
    }
    return vector


def _latest_value(row: dict[str, Any], column: str) -> float | None:
    value = row.get(column)
    if not finite(value):
        return None
    return round(float(value), 4)


def missing_model_features(vector: dict[str, Any]) -> list[str]:
    return [name for name in config.AI_FEATURES if vector.get(name) is None]


# ---------------------------------------------------------------------------
# Trend summary used by the dashboard
# ---------------------------------------------------------------------------
def trend_points(rows: Sequence[dict[str, Any]], column: str, window: int = 12):
    """Return (ts, value) pairs for charting, skipping missing values."""
    points = []
    for row in list(rows)[-window:]:
        value = row.get(column)
        if finite(value):
            points.append({"ts": row.get("received_ts"), "value": float(value)})
    return points

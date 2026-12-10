"""
GRAINSAFE — backend/sensor_validation.py
==============================================================================
Validation and normalisation of the JSON payload sent by the ESP32 (or the
simulator).

Principles
----------
* A corrupted value is rejected and recorded as an issue — it is NEVER stored
  as 0 and never silently clamped.
* Out-of-range measurements become NULL plus a readable issue entry.
* A payload with no usable measurement at all is rejected with HTTP 400.
* Health states reported by the device are re-checked: a sensor that claims
  HEALTHY while sending no value is downgraded to SUSPICIOUS.
==============================================================================
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import config

HEALTH_STATES = ("HEALTHY", "SUSPICIOUS", "FAILED")

TEMP_FIELDS = {
    "upper": "temp_upper",
    "middle": "temp_middle",
    "lower": "temp_lower",
    "bme680": "temp_bme680",
    "dht11_internal": "temp_dht_internal",
    "dht11_external": "temp_dht_external",
}

HUMIDITY_FIELDS = {
    "bme680_internal": "rh_bme680_internal",
    "dht11_internal": "rh_dht_internal",
    "dht11_external": "rh_dht_external",
}

TOP_LEVEL_FIELDS = {
    "pressure_hpa": "pressure_hpa",
    "gas_resistance_ohms": "gas_resistance_ohms",
}

# Required sensor identifiers used by the reliability panel.
EXPECTED_SENSORS = (
    "ds18b20_upper",
    "ds18b20_middle",
    "ds18b20_lower",
    "bme680_internal",
    "dht11_internal",
    "dht11_external",
)

SENSOR_LABELS = {
    "ds18b20_upper": "DS18B20 upper layer",
    "ds18b20_middle": "DS18B20 middle layer",
    "ds18b20_lower": "DS18B20 lower layer",
    "bme680_internal": "BME680 (internal)",
    "dht11_internal": "DHT11 (internal)",
    "dht11_external": "DHT11 (external)",
    "ultrasonic": "HC-SR04 (grain level)",
}

SENSOR_VALUE_COLUMN = {
    "ds18b20_upper": "temp_upper",
    "ds18b20_middle": "temp_middle",
    "ds18b20_lower": "temp_lower",
    "bme680_internal": "temp_bme680",
    "dht11_internal": "rh_dht_internal",
    "dht11_external": "rh_dht_external",
    "ultrasonic": "distance_cm",
}


class PayloadError(ValueError):
    """Raised when a payload cannot be accepted at all (HTTP 400)."""

    def __init__(self, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or []

    def to_response(self) -> dict:
        return {"error": self.message, "details": self.details}


@dataclass
class ValidatedPayload:
    device_id: str
    source: str
    values: dict[str, Any]
    health: list[dict[str, Any]] = field(default_factory=list)
    fan: dict[str, Any] = field(default_factory=dict)
    ultrasonic: dict[str, Any] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    reported_risk: dict[str, Any] = field(default_factory=dict)

    def has_measurement(self) -> bool:
        measurement_columns = (
            list(TEMP_FIELDS.values())
            + list(HUMIDITY_FIELDS.values())
            + list(TOP_LEVEL_FIELDS.values())
        )
        return any(self.values.get(c) is not None for c in measurement_columns)

    def measurement_count(self) -> int:
        return sum(
            1
            for c in (list(TEMP_FIELDS.values()) + list(HUMIDITY_FIELDS.values()))
            if self.values.get(c) is not None
        )


# ---------------------------------------------------------------------------
# Number coercion
# ---------------------------------------------------------------------------
def coerce_number(raw: Any, column: str, issues: list[str]) -> float | None:
    """Return a finite, in-range float, or None while recording why not."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        issues.append(f"{column}: boolean is not a measurement; discarded")
        return None
    if isinstance(raw, str):
        issues.append(f"{column}: expected a JSON number, got a string; discarded")
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        issues.append(f"{column}: not a number ({raw!r}); discarded")
        return None

    if not math.isfinite(value):
        issues.append(f"{column}: NaN/infinite value; discarded")
        return None

    bounds = config.SENSOR_RANGES.get(column)
    if bounds is not None:
        low, high = bounds
        if value < low or value > high:
            issues.append(
                f"{column}={value:g} outside plausible range {low:g}..{high:g}; "
                "stored as null (not clamped)"
            )
            return None
    return value


def _as_dict(raw: Any, name: str, issues: list[str]) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        issues.append(f"{name}: expected an object; ignored")
        return {}
    return raw


def _clean_text(raw: Any, limit: int = 500) -> str:
    if raw is None:
        return ""
    text = str(raw).strip()
    return text[:limit]


# ---------------------------------------------------------------------------
# Payload parsing
# ---------------------------------------------------------------------------
def parse_payload(payload: Any, *, allow_simulated: bool | None = None) -> ValidatedPayload:
    """Validate an incoming reading. Raises PayloadError when unusable."""
    if not isinstance(payload, dict):
        raise PayloadError("Request body must be a JSON object")

    issues: list[str] = []

    device_id = payload.get("device_id", config.DEVICE_ID_DEFAULT)
    if not isinstance(device_id, str) or not device_id.strip():
        issues.append("device_id missing or invalid; using default")
        device_id = config.DEVICE_ID_DEFAULT
    device_id = device_id.strip()[:64]

    source = payload.get("source", "live")
    if source not in config.VALID_SOURCES:
        raise PayloadError(
            "source must be one of " + ", ".join(config.VALID_SOURCES),
            [f"received source={source!r}"],
        )
    allow_sim = config.ALLOW_SIMULATED_INGEST if allow_simulated is None else allow_simulated
    if source == "simulated" and not allow_sim:
        raise PayloadError(
            "Simulated ingest is disabled on this backend",
            ["Set GRAINSAFE_ALLOW_SIM=1 to enable demonstration data"],
        )

    values: dict[str, Any] = {"device_id": device_id, "source": source}

    uptime = payload.get("uptime_ms")
    if uptime is None:
        values["device_uptime_ms"] = None
    else:
        try:
            uptime_int = int(uptime)
        except (TypeError, ValueError):
            issues.append("uptime_ms: not an integer; stored as null")
            uptime_int = None
        values["device_uptime_ms"] = uptime_int if (uptime_int or 0) >= 0 else None

    firmware = payload.get("firmware_version")
    values["firmware_version"] = _clean_text(firmware, 32) or None

    temperature = _as_dict(payload.get("temperature"), "temperature", issues)
    for key, column in TEMP_FIELDS.items():
        values[column] = coerce_number(temperature.get(key), column, issues)

    humidity = _as_dict(payload.get("humidity"), "humidity", issues)
    for key, column in HUMIDITY_FIELDS.items():
        values[column] = coerce_number(humidity.get(key), column, issues)

    for key, column in TOP_LEVEL_FIELDS.items():
        values[column] = coerce_number(payload.get(key), column, issues)

    # ---- Optional ultrasonic block -------------------------------------
    ultrasonic_raw = _as_dict(payload.get("ultrasonic"), "ultrasonic", issues)
    enabled = bool(ultrasonic_raw.get("enabled", False))
    distance = coerce_number(ultrasonic_raw.get("distance_cm"), "distance_cm", issues)
    fill = coerce_number(ultrasonic_raw.get("fill_percent"), "fill_percent", issues)
    if not enabled:
        distance = None
        fill = None
    values["distance_cm"] = distance
    values["fill_percent"] = fill

    # ---- Fan block (reported by the controller) -------------------------
    fan_raw = _as_dict(payload.get("fan"), "fan", issues)
    fan_state = fan_raw.get("commanded_state")
    if fan_state is not None:
        fan_state = str(fan_state).upper()
        if fan_state not in ("ON", "OFF"):
            issues.append("fan.commanded_state must be ON or OFF; ignored")
            fan_state = None
    fan = {
        "commanded_state": fan_state,
        "mode": _clean_text(fan_raw.get("mode"), 16) or config.FAN["mode"],
        "reason": _clean_text(fan_raw.get("reason"), 500),
        "runtime_s": _safe_int(fan_raw.get("runtime_s")),
        "total_runtime_s": _safe_int(fan_raw.get("total_runtime_s")),
        "cycles": _safe_int(fan_raw.get("cycles")),
        "locked_out": bool(fan_raw.get("locked_out", False)),
        "last_shutdown_reason": _clean_text(fan_raw.get("last_shutdown_reason"), 500),
        "conditions": _as_dict(fan_raw.get("conditions"), "fan.conditions", issues),
    }

    # ---- Health block ---------------------------------------------------
    health_raw = _as_dict(payload.get("sensor_health"), "sensor_health", issues)
    health = normalise_health(health_raw, values, issues, ultrasonic_enabled=enabled)

    reported_risk = _as_dict(payload.get("risk"), "risk", issues)

    result = ValidatedPayload(
        device_id=device_id,
        source=source,
        values=values,
        health=health,
        fan=fan,
        ultrasonic={"enabled": enabled, "distance_cm": distance, "fill_percent": fill},
        issues=issues,
        reported_risk=reported_risk,
    )

    if not result.has_measurement():
        raise PayloadError(
            "Payload contains no usable sensor measurement",
            issues + ["All numeric fields were missing, non-numeric or out of range"],
        )

    return result


def _safe_int(raw: Any) -> int | None:
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


# ---------------------------------------------------------------------------
# Health normalisation
# ---------------------------------------------------------------------------
def normalise_health(
    reported: dict[str, Any],
    values: dict[str, Any],
    issues: list[str],
    *,
    ultrasonic_enabled: bool = False,
) -> list[dict[str, Any]]:
    """Return a normalised health node per sensor.

    Device-reported states are trusted only after a consistency check, because
    a sensor must never be presented as healthy when its value is missing.
    """
    nodes: list[dict[str, Any]] = []
    sensor_ids = list(EXPECTED_SENSORS)
    if ultrasonic_enabled or "ultrasonic" in reported:
        sensor_ids.append("ultrasonic")

    for sensor_id in sensor_ids:
        raw = reported.get(sensor_id)
        state = None
        reason = ""
        if isinstance(raw, dict):
            reported_state = str(raw.get("state", "")).upper()
            if reported_state in HEALTH_STATES:
                state = reported_state
            elif reported_state:
                issues.append(
                    f"sensor_health.{sensor_id}.state={reported_state!r} is not a "
                    "known state; treated as SUSPICIOUS"
                )
                state = "SUSPICIOUS"
            reason = _clean_text(raw.get("reason"))
            reported_value = raw.get("value")
        else:
            reported_value = None

        value_column = SENSOR_VALUE_COLUMN.get(sensor_id)
        value = values.get(value_column) if value_column else None

        if state is None:
            # No usable reported state: derive a conservative one.
            if value is None:
                state = "SUSPICIOUS"
                reason = reason or (
                    "No reading and no health report in this payload; "
                    "independent verification required."
                )
            else:
                state = "HEALTHY"
                reason = reason or "Reported value within plausible range."
        elif state == "HEALTHY" and value is None:
            state = "SUSPICIOUS"
            reason = (
                "Reported HEALTHY but no usable value was included in this payload; "
                "independent verification required."
            )
        elif not reason:
            reason = "Reported by device."

        nodes.append(
            {
                "sensor_id": sensor_id,
                "sensor_label": SENSOR_LABELS.get(sensor_id, sensor_id),
                "state": state,
                "reason": reason,
                "value": value,
                "value_column": value_column,
            }
        )

    return nodes


def apply_historical_checks(
    nodes: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    current: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Add historical evidence the device cannot see.

    Two checks run here, both of which need history:
      1. Persistent disagreement between the CO-LOCATED BME680 and internal
         DHT11. Neither sensor is declared correct.
      2. Possible stuck DS18B20: its reading is flat while the other probes
         moved. A stable probe alone is never flagged.

    Existing FAILED states are never overwritten.
    """
    result = [dict(node) for node in nodes]
    by_id = {node["sensor_id"]: node for node in result}
    if not rows:
        return result

    def upgrade(sensor_id: str, reason: str) -> None:
        node = by_id.get(sensor_id)
        if node is None:
            return
        if node.get("state") == "FAILED":
            return
        node["state"] = "SUSPICIOUS"
        node["reason"] = reason

    # ---- 1. Co-located disagreement persistence -------------------------
    persistence = int(config.DISAGREE_PERSISTENCE)
    if len(rows) >= persistence:
        window = rows[-persistence:]
        temp_diffs: list[float] = []
        rh_diffs: list[float] = []
        complete = True
        for row in window:
            bme_t = row.get("temp_bme680")
            dht_t = row.get("temp_dht_internal")
            bme_rh = row.get("rh_bme680_internal")
            dht_rh = row.get("rh_dht_internal")
            if None in (bme_t, dht_t, bme_rh, dht_rh):
                complete = False
                break
            temp_diffs.append(abs(float(bme_t) - float(dht_t)))
            rh_diffs.append(abs(float(bme_rh) - float(dht_rh)))

        if complete and temp_diffs and all(
            diff > config.TEMP_DISAGREE_C for diff in temp_diffs
        ):
            latest = window[-1]
            reason = (
                "Sensor disagreement - independent verification required: BME680 "
                f"{float(latest['temp_bme680']):.1f} \u00b0C vs DHT11 "
                f"{float(latest['temp_dht_internal']):.1f} \u00b0C "
                f"({temp_diffs[-1]:.1f} \u00b0C apart, tolerance "
                f"{config.TEMP_DISAGREE_C:.1f} \u00b0C) on {persistence} consecutive "
                "readings. Compare both against a reference thermometer; neither "
                "sensor is assumed correct."
            )
            upgrade("bme680_internal", reason)
            upgrade("dht11_internal", reason)

        if complete and rh_diffs and all(
            diff > config.RH_DISAGREE_PCT for diff in rh_diffs
        ):
            latest = window[-1]
            reason = (
                "Sensor disagreement - independent verification required: BME680 "
                f"{float(latest['rh_bme680_internal']):.1f} %RH vs DHT11 "
                f"{float(latest['rh_dht_internal']):.1f} %RH "
                f"({rh_diffs[-1]:.1f} %RH apart, tolerance "
                f"{config.RH_DISAGREE_PCT:.1f} %RH) on {persistence} consecutive "
                "readings. Verify with a reference hygrometer; neither sensor is "
                "assumed correct."
            )
            upgrade("bme680_internal", reason)
            upgrade("dht11_internal", reason)

    # ---- 2. Possible stuck probe with corroborating evidence -------------
    lookback = int(config.STUCK_LOOKBACK)
    if len(rows) >= lookback:
        window = rows[-lookback:]
        for zone in ("upper", "middle", "lower"):
            column = f"temp_{zone}"
            values = [row.get(column) for row in window]
            if any(value is None for value in values):
                continue
            numeric = [float(value) for value in values]
            if max(numeric) - min(numeric) > config.STUCK_SELF_BAND_C:
                continue
            other_moves = []
            for other in ("upper", "middle", "lower"):
                if other == zone:
                    continue
                other_values = [row.get(f"temp_{other}") for row in window]
                if any(value is None for value in other_values):
                    continue
                numeric_other = [float(value) for value in other_values]
                other_moves.append(max(numeric_other) - min(numeric_other))
            if other_moves and max(other_moves) >= config.STUCK_REF_DELTA_C:
                upgrade(
                    f"ds18b20_{zone}",
                    f"Possible stuck value: reading pinned at {numeric[-1]:.2f} \u00b0C for "
                    f"{lookback} samples while another probe moved "
                    f"{max(other_moves):.2f} \u00b0C. Verify with a reference thermometer "
                    "before trusting this zone.",
                )

    return result


def summarise_health(nodes: list[dict[str, Any]]) -> dict[str, int]:
    summary = {"healthy": 0, "suspicious": 0, "failed": 0, "total": len(nodes)}
    for node in nodes:
        state = node.get("state")
        if state == "HEALTHY":
            summary["healthy"] += 1
        elif state == "FAILED":
            summary["failed"] += 1
        else:
            summary["suspicious"] += 1
    return summary


def now_utc() -> datetime:
    return datetime.now(timezone.utc)

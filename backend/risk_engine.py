"""
GRAINSAFE — backend/risk_engine.py
==============================================================================
Explainable, rule-based storage-risk assessment, computed on the backend in
parallel with (and independently of) the ESP32's own rules.

The output is deliberately split into three separate signals surfaced by the
dashboard:
    A. rule-based storage status   <- this module
    B. sensor reliability status   <- sensor_validation / stored health events
    C. AI anomaly status           <- anomaly_model.py

They are never merged into a single unexplained score.

Every message is an environmental observation plus an inspection action. The
engine never states that grain is spoiled, mouldy or unsafe to eat.
==============================================================================
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

import config
import feature_engineering as fe

STATUS_ORDER = {
    "NORMAL": 0,
    "INSUFFICIENT_DATA": 1,
    "WATCH": 2,
    "ELEVATED": 3,
    "CRITICAL": 4,
    "SENSOR_FAULT": 5,
}

ZONE_LABEL = {"upper": "Upper", "middle": "Middle", "lower": "Lower"}


@dataclass
class RiskAssessment:
    status: str
    code: str
    reason: str
    action: str
    affected: str
    severity: str
    delta_c: float | None = None
    internal_rh: float | None = None
    internal_temp: float | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "code": self.code,
            "reason": self.reason,
            "action": self.action,
            "affected": self.affected,
            "severity": self.severity,
            "delta_c": self.delta_c,
            "internal_rh": self.internal_rh,
            "internal_temp": self.internal_temp,
            "details": self.details,
        }


def severity_for(status: str) -> str:
    return {
        "NORMAL": "ok",
        "INSUFFICIENT_DATA": "info",
        "WATCH": "notice",
        "ELEVATED": "warning",
        "CRITICAL": "critical",
        "SENSOR_FAULT": "critical",
    }.get(status, "info")


def _value(row: dict[str, Any], column: str) -> float | None:
    value = row.get(column)
    return float(value) if fe.finite(value) else None


def _thresholds(overrides: dict[str, float] | None = None) -> dict[str, float]:
    merged = dict(config.RISK)
    if overrides:
        merged.update({k: v for k, v in overrides.items() if k in merged})
    return merged


def assess(
    rows: Sequence[dict[str, Any]],
    *,
    health_nodes: Sequence[dict[str, Any]] = (),
    thresholds: dict[str, float] | None = None,
) -> RiskAssessment:
    """Assess storage risk from a chronologically ordered window of readings.

    `rows` should end with the reading currently being judged. Fewer than two
    valid layer probes produces INSUFFICIENT_DATA rather than a guess.
    """
    limits = _thresholds(thresholds)

    if not rows:
        return RiskAssessment(
            status="INSUFFICIENT_DATA",
            code="NO_DATA",
            reason="No readings received yet. Nothing can be assessed.",
            action="Start the ESP32 or the simulator so readings arrive.",
            affected="None",
            severity="info",
        )

    frame = fe.to_frame(rows)

    # The spread column is written at ingest, but callers may hand us raw rows
    # (tests, CSV imports, replays). Recompute it so the layer-spread rule is
    # never silently skipped.
    layer_columns = [fe.LAYER_COLUMNS[z] for z in ("upper", "middle", "lower")]
    if all(column in frame for column in layer_columns):
        computed = frame[layer_columns].max(axis=1) - frame[layer_columns].min(axis=1)
        if "delta_temperature" not in frame:
            frame["delta_temperature"] = computed
        else:
            frame["delta_temperature"] = frame["delta_temperature"].where(
                frame["delta_temperature"].notna(), computed
            )

    latest = rows[-1]
    features = fe.compute_features(rows)
    layers = fe.layer_temperatures(latest)

    valid_layers = {k: v for k, v in layers.items() if v is not None}
    internal_rh = features["internal_rh"]
    internal_temp = features["internal_temp"]
    delta = features["delta_temperature"]

    # ---- A. Sensor fault dominates ---------------------------------------
    failed = [n for n in health_nodes if str(n.get("state")).upper() == "FAILED"]
    if failed:
        names = ", ".join(n.get("sensor_label", n.get("sensor_id", "sensor")) for n in failed)
        return RiskAssessment(
            status="SENSOR_FAULT",
            code="SENSOR_FAULT",
            reason=(
                f"Sensor fault: {names} returned no usable measurement. "
                "Storage risk cannot be assessed while a required sensor is failed."
            ),
            action=(
                "Check that sensor's wiring, power and pull-up resistor, then restart the "
                "device. Ventilation stays locked out until data is valid."
            ),
            affected=names,
            severity="critical",
            delta_c=delta,
            internal_rh=internal_rh,
            internal_temp=internal_temp,
            details={"failed_sensors": [n.get("sensor_id") for n in failed]},
        )

    # ---- B. Not enough data ---------------------------------------------
    if len(valid_layers) < 2 or internal_rh is None:
        return RiskAssessment(
            status="INSUFFICIENT_DATA",
            code="INSUFFICIENT_DATA",
            reason=(
                f"Only {len(valid_layers)} of 3 grain probes and internal humidity "
                f"({'available' if internal_rh is not None else 'unavailable'}) are usable. "
                "Collecting baseline data."
            ),
            action="Wait for several valid cycles and check any sensor marked suspicious.",
            affected="None",
            severity="info",
            delta_c=delta,
            internal_rh=internal_rh,
            internal_temp=internal_temp,
        )

    lookback = int(limits["persistence_samples"])
    window = int(limits["trend_window_samples"])

    def persisted(column: str, predicate) -> tuple[int, float | None]:
        return fe.persisted_condition(frame, column, predicate, max(lookback, window))

    candidates: list[tuple[int, RiskAssessment]] = []

    def add(level: str, **kwargs):
        candidates.append(
            (
                STATUS_ORDER[level],
                RiskAssessment(status=level, severity=severity_for(level), **kwargs),
            )
        )

    # ---- Per-layer absolute temperature and trend ------------------------
    for zone, column in fe.LAYER_COLUMNS.items():
        value = layers.get(zone)
        if value is None:
            continue
        label = ZONE_LABEL[zone]

        count, duration = persisted(column, lambda v, lim=limits["temp_watch_c"]: v >= lim)
        if count >= lookback:
            level = (
                "CRITICAL"
                if value >= limits["temp_critical_c"]
                else "ELEVATED"
                if value >= limits["temp_elevated_c"]
                else "WATCH"
            )
            threshold = {
                "CRITICAL": limits["temp_critical_c"],
                "ELEVATED": limits["temp_elevated_c"],
                "WATCH": limits["temp_watch_c"],
            }[level]
            add(
                level,
                code=f"{level}_TEMPERATURE",
                reason=(
                    f"{label}-zone temperature is {value:.1f} °C, above the "
                    f"DEMO {level.lower()} limit of {threshold:.1f} °C for "
                    f"{count} consecutive readings"
                    + (f" ({duration:.0f} s)." if duration is not None else ".")
                ),
                action=(
                    f"Inspect the {label.lower()} grain layer, verify the probe against a "
                    "reference thermometer, and ventilate only if external air is suitable."
                ),
                affected=f"{label} zone",
                delta_c=delta,
                internal_rh=internal_rh,
                internal_temp=internal_temp,
            )

        rate = features["layer_rates_c_per_min"].get(zone)
        change = features["layer_changes_c"].get(zone)
        # Both a slope AND a real net change are required, otherwise ordinary
        # sensor noise on a stable layer would look like a warming trend.
        if (
            rate is not None
            and change is not None
            and rate >= limits["trend_watch_c_per_min"]
            and change >= limits["trend_min_rise_c"]
        ):
            trend_level = (
                "ELEVATED"
                if rate >= limits["trend_elevated_c_per_min"]
                else "WATCH"
            )
            add(
                trend_level,
                code=f"{trend_level}_TREND",
                reason=(
                    f"{label}-zone temperature is rising at {rate:+.2f} °C/min "
                    f"({change:+.1f} °C across the last {window} readings; DEMO trend "
                    f"threshold {limits['trend_watch_c_per_min']:.2f} °C/min)."
                ),
                action=(
                    "Inspect the grain and check probe placement and local heat sources. "
                    "A sustained one-layer rise is the pattern worth investigating."
                ),
                affected=f"{label} zone",
                delta_c=delta,
                internal_rh=internal_rh,
                internal_temp=internal_temp,
            )

    # ---- Inter-layer spread ---------------------------------------------
    if delta is not None:
        count, duration = persisted(
            "delta_temperature", lambda v, lim=limits["delta_watch_c"]: v >= lim
        )
        if count >= lookback:
            level = (
                "CRITICAL"
                if delta >= limits["delta_critical_c"]
                else "ELEVATED"
                if delta >= limits["delta_elevated_c"]
                else "WATCH"
            )
            add(
                level,
                code=f"{level}_LAYER_SPREAD",
                reason=(
                    f"Layer spread is {delta:.1f} °C (DEMO {level.lower()} limit "
                    f"{limits['delta_' + level.lower() + '_c']:.1f} °C) for {count} readings"
                    + (f" ({duration:.0f} s)." if duration is not None else ".")
                ),
                action=(
                    "Confirm each probe is at its intended depth, then inspect the warmest "
                    "zone. Stratification alone can explain some spread."
                ),
                affected="All layers",
                delta_c=delta,
                internal_rh=internal_rh,
                internal_temp=internal_temp,
            )

    # ---- Internal relative humidity --------------------------------------
    if internal_rh is not None:
        count, duration = persisted(
            "rh_bme680_internal", lambda v, lim=limits["rh_watch_pct"]: v >= lim
        )
        if count >= lookback:
            level = (
                "CRITICAL"
                if internal_rh >= limits["rh_critical_pct"]
                else "ELEVATED"
                if internal_rh >= limits["rh_elevated_pct"]
                else "WATCH"
            )
            add(
                level,
                code=f"{level}_HUMIDITY",
                reason=(
                    f"Internal relative humidity is {internal_rh:.1f} %RH (DEMO "
                    f"{level.lower()} limit {limits['rh_' + level.lower() + '_pct']:.1f} %RH) "
                    f"for {count} readings. Relative humidity is not grain moisture content."
                ),
                action=(
                    "Check the container seal and confirm with a reference hygrometer. "
                    "Ventilate only when external absolute humidity is lower."
                ),
                affected="Internal air",
                delta_c=delta,
                internal_rh=internal_rh,
                internal_temp=internal_temp,
            )

    # ---- Verdict ---------------------------------------------------------
    suspicious = [n for n in health_nodes if str(n.get("state")).upper() == "SUSPICIOUS"]
    caution = (
        f" Note: {len(suspicious)} sensor(s) need verification; interpret this status with caution."
        if suspicious
        else ""
    )

    if not candidates:
        reason = (
            f"All readings are within the DEMO limits. Layer spread {delta:.1f} °C, "
            f"internal {internal_temp if internal_temp is not None else float('nan'):.1f} °C / "
            f"{internal_rh:.1f} %RH."
            if delta is not None and internal_temp is not None
            else f"All readings are within the DEMO limits. Internal {internal_rh:.1f} %RH."
        )
        return RiskAssessment(
            status="NORMAL",
            code="NORMAL",
            reason=reason + caution,
            action="No action required. Continue monitoring.",
            affected="None",
            severity="ok",
            delta_c=delta,
            internal_rh=internal_rh,
            internal_temp=internal_temp,
        )

    best = max(candidates, key=lambda item: item[0])[1]
    best.reason = best.reason + caution
    return best


# ---------------------------------------------------------------------------
# Alerts helpers
# ---------------------------------------------------------------------------
ALERT_STATUSES = {"WATCH", "ELEVATED", "CRITICAL", "SENSOR_FAULT"}


def status_increased(previous: str | None, current: str) -> bool:
    if previous is None:
        return current in ALERT_STATUSES
    return STATUS_ORDER.get(current, 0) > STATUS_ORDER.get(previous, 0)


def status_decreased(previous: str | None, current: str) -> bool:
    if previous is None:
        return False
    return STATUS_ORDER.get(current, 0) < STATUS_ORDER.get(previous, 0)

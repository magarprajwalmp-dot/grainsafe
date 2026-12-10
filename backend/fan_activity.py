"""
GRAINSAFE — backend/fan_activity.py
==============================================================================
Fan activity bookkeeping: transition logging, runtime accounting and the
timeline the dashboard draws.

The backend records what the ESP32 COMMANDED. There is no tachometer or
airflow sensor, so no value here proves the fan is physically turning. Every
label says "commanded".
==============================================================================
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import config
import database


def _parse_raw(row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {}
    raw = row.get("raw_json")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def client_fan_block(row: dict[str, Any] | None) -> dict[str, Any]:
    raw = _parse_raw(row)
    fan = raw.get("fan")
    return fan if isinstance(fan, dict) else {}


def record_transition(
    db_path: str | Path,
    *,
    previous: dict[str, Any] | None,
    current: dict[str, Any],
    source: str,
    device_id: str,
    reading_id: int,
    moment: datetime,
) -> dict[str, Any] | None:
    """Insert a fan event when the commanded state changes.

    The first ever reading is not treated as a transition, so a device that
    starts (correctly) with the fan OFF does not create a fake ON/OFF pair.
    """
    current_state = current.get("fan_commanded_state")
    if current_state not in ("ON", "OFF"):
        return None

    previous_state = (previous or {}).get("fan_commanded_state")
    if previous_state == current_state:
        return None
    if previous_state is None and current_state == "OFF":
        return None

    event = {
        "received_at": database.iso(moment),
        "received_ts": moment.timestamp(),
        "device_id": device_id,
        "source": source,
        "event": current_state,
        "mode": current.get("fan_mode") or config.FAN["mode"],
        "reason": current.get("fan_reason") or "",
        "runtime_s": int(previous.get("fan_runtime_s") or 0) if previous else 0,
        "total_runtime_s": None,
        "cycles": None,
        "locked_out": 1 if "LOCK" in (current.get("fan_reason") or "").upper() else 0,
        "reading_id": reading_id,
    }
    database.insert_fan_event(db_path, event)
    return event


def summarise(
    db_path: str | Path, source: str, latest_row: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Dashboard fan summary. Runtime is command time, not measured airflow."""
    row = latest_row or database.latest_reading(db_path, source)
    fan_block = client_fan_block(row)
    events = database.fan_events(db_path, source, limit=200)
    events_chrono = list(reversed(events))

    last_on = next((e for e in events if e["event"] == "ON"), None)
    last_off = next((e for e in events if e["event"] == "OFF"), None)

    commanded = (row or {}).get("fan_commanded_state") or fan_block.get(
        "commanded_state"
    )
    current_runtime = None
    if last_on is not None:
        if commanded == "ON":
            current_runtime = int(max(0.0, database.utc_now().timestamp() - last_on["received_ts"]))
        else:
            # Duration of the most recent completed cycle.
            completed = [
                e
                for e in events
                if e["event"] == "OFF" and e["received_ts"] >= last_on["received_ts"]
            ]
            if completed:
                current_runtime = int(
                    max(0.0, completed[0]["received_ts"] - last_on["received_ts"])
                )
            else:
                current_runtime = 0

    conditions = fan_block.get("conditions") or {}
    lock_reason = ""
    reason = (row or {}).get("fan_reason") or fan_block.get("reason") or ""

    if commanded == "ON":
        block_type = "running"
    elif "LOCK" in reason.upper() or conditions.get("data_ok") is False:
        block_type = "sensor_lockout"
    elif conditions.get("external_air_suitable") is False:
        block_type = "blocked"
        lock_reason = conditions.get("block_reason") or reason
    elif conditions.get("need_ventilation") is False:
        block_type = "not_required"
    else:
        block_type = "idle"

    return {
        "commanded_state": commanded or "UNKNOWN",
        "mode": (row or {}).get("fan_mode") or fan_block.get("mode") or config.FAN["mode"],
        "reason": reason,
        "last_shutdown_reason": fan_block.get("last_shutdown_reason") or "",
        "current_runtime_s": int(fan_block.get("runtime_s") or current_runtime or 0),
        "total_runtime_s": int(fan_block.get("total_runtime_s") or 0),
        "total_runtime_today_s": database.fan_runtime_today(db_path, source),
        "cycles": len([e for e in events if e["event"] == "ON"]),
        "last_activation": last_on["received_at"] if last_on else None,
        "last_shutdown": last_off["received_at"] if last_off else None,
        "block_type": block_type,
        "lock_reason": lock_reason,
        "conditions": conditions,
        "timeline": build_timeline(events_chrono),
        "disclaimer": (
            "Commanded state only — this prototype has no tachometer or airflow sensor, "
            "so physical rotation is not verified."
        ),
    }


def build_timeline(events_chrono: list[dict[str, Any]], limit: int = 60) -> list[dict]:
    """Turn ON/OFF events into segments with durations for the timeline."""
    segments: list[dict[str, Any]] = []
    for index, event in enumerate(events_chrono):
        next_event = (
            events_chrono[index + 1] if index + 1 < len(events_chrono) else None
        )
        duration = None
        if next_event is not None:
            duration = int(max(0.0, next_event["received_ts"] - event["received_ts"]))
        elif event["event"] == "ON":
            duration = int(max(0.0, database.utc_now().timestamp() - event["received_ts"]))
        segments.append(
            {
                "id": event["id"],
                "timestamp": event["received_at"],
                "ts": event["received_ts"],
                "event": event["event"],
                "state": "running" if event["event"] == "ON" else "stopped",
                "reason": event["reason"],
                "mode": event["mode"],
                "duration_s": duration,
                "locked_out": bool(event["locked_out"]),
            }
        )
    return segments[-limit:]

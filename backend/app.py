"""
GRAINSAFE — backend/app.py
==============================================================================
Flask application: ingest, analysis, storage, API and dashboard hosting.

Data flow for POST /api/readings
    validate -> build a provisional row -> rule-based risk -> optional
    Isolation Forest score -> store -> health events -> alerts -> fan events ->
    device status.

Two data sources exist and are never mixed:
    live       real ESP32 data
    simulated  demonstration data from scripts/simulator.py (clearly marked)
The dashboard reads only one source at a time.
==============================================================================
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import hmac
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, redirect, url_for

import anomaly_model
import config
import database
import fan_activity
import feature_engineering as fe
import risk_engine
import sensor_validation
from fan_safety import describe_decision, evaluate_ventilation

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = PROJECT_ROOT / "dashboard" / "templates"
STATIC_DIR = PROJECT_ROOT / "dashboard" / "static"

CSV_COLUMNS = [
    "received_at",
    "device_id",
    "source",
    "temp_upper",
    "temp_middle",
    "temp_lower",
    "temp_bme680",
    "temp_dht_internal",
    "temp_dht_external",
    "rh_bme680_internal",
    "rh_dht_internal",
    "rh_dht_external",
    "pressure_hpa",
    "gas_resistance_ohms",
    "delta_temperature",
    "risk_status",
    "risk_reason",
    "fan_commanded_state",
    "fan_reason",
    "ai_score",
    "ai_status",
    "distance_cm",
    "fill_percent",
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def clean_number(value: Any, digits: int = 2) -> float | None:
    """JSON-safe float (None for NULL / NaN), rounded for the dashboard."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, digits)


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------
def create_app(
    db_path: str | Path | None = None,
    *,
    allow_simulation: bool | None = None,
    model: anomaly_model.AnomalyModel | None = None,
) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(TEMPLATE_DIR),
        static_folder=str(STATIC_DIR),
        static_url_path="/static",
    )
    app.config["DB_PATH"] = str(db_path or config.DB_PATH)
    app.config["ALLOW_SIMULATED_INGEST"] = (
        config.ALLOW_SIMULATED_INGEST if allow_simulation is None else bool(allow_simulation)
    )
    app.config["JSON_SORT_KEYS"] = False

    database.init_db(app.config["DB_PATH"])
    app.config["ANOMALY_MODEL"] = model or anomaly_model.AnomalyModel()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def db() -> str:
        return app.config["DB_PATH"]

    def dashboard_origin_ok() -> bool:
        origin = request.headers.get("Origin") or request.headers.get("Referer", "").split("/", 3)[:3]
        if isinstance(origin, list):
            origin = "/".join(origin)
        return bool(origin) and origin.rstrip("/") == request.host_url.rstrip("/")

    def device_authorized() -> bool:
        token = config.FAN_DEVICE_TOKEN
        return bool(token) and hmac.compare_digest(request.headers.get("X-GrainSafe-Token", ""), token)

    def audit_control_rejection(device_id: str, mode: str, state: str, reason: str) -> None:
        moment = utc_now()
        with database.get_connection(db()) as conn:
            conn.execute("""INSERT INTO fan_control_events
                (device_id,event,mode,requested_state,reason,created_at,created_ts)
                VALUES (?,'REJECTED_REQUEST',?,?,?,?,?)""",
                (device_id, mode, state, reason, moment.isoformat(timespec="seconds"), moment.timestamp()))

    def anomaly() -> anomaly_model.AnomalyModel:
        return app.config["ANOMALY_MODEL"]

    def requested_source() -> str:
        """Source selection for read endpoints (defaults to the current mode)."""
        raw = request.args.get("source")
        if raw in config.VALID_SOURCES:
            return raw
        return current_mode()["source"]

    def current_mode() -> dict[str, Any]:
        """Detect live / simulated / offline from the newest stored reading."""
        latest = database.latest_reading(db())
        if latest is None:
            return {"mode": "offline", "source": "live", "age_s": None, "last_update": None}
        age = max(0.0, utc_now().timestamp() - float(latest["received_ts"]))
        source = latest["source"] if latest["source"] in config.VALID_SOURCES else "live"
        online = age <= config.DEVICE_OFFLINE_AFTER_S
        return {
            "mode": (source if online else "offline"),
            "source": source,
            "age_s": round(age, 1),
            "last_update": latest["received_at"],
            "online": online,
        }

    def health_snapshot(source: str) -> dict[str, Any]:
        """Latest health per sensor for one source, newest wins."""
        stored = database.latest_health_states(db(), source)
        latest = database.latest_reading(db(), source)
        nodes: list[dict[str, Any]] = []

        if stored:
            for sensor_id, row in stored.items():
                nodes.append(
                    {
                        "sensor_id": sensor_id,
                        "sensor_label": row.get("sensor_label") or sensor_id,
                        "state": row.get("state") or "SUSPICIOUS",
                        "reason": row.get("reason") or "",
                        "value": clean_number(row.get("value")),
                        "last_update": row.get("received_at"),
                    }
                )
        elif latest:
            # No health events yet: derive conservatively from stored values.
            for node in sensor_validation.normalise_health({}, latest, []):
                column = node.get("value_column")
                nodes.append(
                    {
                        "sensor_id": node["sensor_id"],
                        "sensor_label": node["sensor_label"],
                        "state": "HEALTHY" if latest.get(column) is not None else "SUSPICIOUS",
                        "reason": (
                            "Value present and within range."
                            if latest.get(column) is not None
                            else "No value recorded in the latest reading."
                        ),
                        "value": clean_number(latest.get(column)),
                        "last_update": latest["received_at"],
                    }
                )

        for node in nodes:
            column = sensor_validation.SENSOR_VALUE_COLUMN.get(node["sensor_id"])
            node["expected_range"] = config.SENSOR_EXPECTED_LABEL.get(column or "", "—")

        order = {s: i for i, s in enumerate(sensor_validation.EXPECTED_SENSORS)}
        nodes.sort(key=lambda n: order.get(n["sensor_id"], 99))

        summary = {"healthy": 0, "suspicious": 0, "failed": 0, "total": len(nodes)}
        for node in nodes:
            if node["state"] == "HEALTHY":
                summary["healthy"] += 1
            elif node["state"] == "FAILED":
                summary["failed"] += 1
            else:
                summary["suspicious"] += 1

        comparison = _internal_comparison(latest)
        return {"summary": summary, "sensors": nodes, "comparison": comparison}

    def _internal_comparison(latest: dict[str, Any] | None) -> dict[str, Any]:
        """BME680 vs DHT11 internal comparison — never blames one sensor."""
        if not latest:
            return {"available": False, "message": "No readings yet."}
        bme_t = clean_number(latest.get("temp_bme680"))
        dht_t = clean_number(latest.get("temp_dht_internal"))
        bme_rh = clean_number(latest.get("rh_bme680_internal"))
        dht_rh = clean_number(latest.get("rh_dht_internal"))

        if None in (bme_t, dht_t, bme_rh, dht_rh):
            return {
                "available": False,
                "message": "Both co-located sensors must report before a comparison is possible.",
            }

        temp_diff = round(abs(bme_t - dht_t), 2)
        rh_diff = round(abs(bme_rh - dht_rh), 2)
        temp_disagree = temp_diff > config.TEMP_DISAGREE_C
        rh_disagree = rh_diff > config.RH_DISAGREE_PCT

        if temp_disagree or rh_disagree:
            message = (
                sensor_validation.SENSOR_LABELS["bme680_internal"]
                + f" reports {bme_t:.1f} °C / {bme_rh:.1f} %RH while DHT11 reports "
                f"{dht_t:.1f} °C / {dht_rh:.1f} %RH. Difference: {temp_diff:.1f} °C and "
                f"{rh_diff:.1f} %RH (tolerance {config.TEMP_DISAGREE_C:.1f} °C / "
                f"{config.RH_DISAGREE_PCT:.1f} %RH). Sensor disagreement — independent "
                "verification required; neither sensor is assumed correct."
            )
        else:
            message = (
                f"Agreement within tolerance: {temp_diff:.1f} °C and {rh_diff:.1f} %RH "
                "difference between the co-located sensors."
            )

        return {
            "available": True,
            "bme680": {"temperature": bme_t, "humidity": bme_rh},
            "dht11": {"temperature": dht_t, "humidity": dht_rh},
            "temperature_difference_c": temp_diff,
            "humidity_difference_pct": rh_diff,
            "temperature_tolerance_c": config.TEMP_DISAGREE_C,
            "humidity_tolerance_pct": config.RH_DISAGREE_PCT,
            "disagreeing": bool(temp_disagree or rh_disagree),
            "message": message,
        }

    def activity_feed(source: str, limit: int = 40) -> list[dict[str, Any]]:
        """One chronological list: sensor faults and recoveries, alerts, fan
        commands, anomaly flags and upload gaps."""
        items: list[dict[str, Any]] = []

        for event in database.health_events(db(), source, limit=120):
            items.append(
                {
                    "ts": event["received_ts"],
                    "at": event["received_at"],
                    "kind": "sensor",
                    "severity": (
                        "critical"
                        if event["state"] == "FAILED"
                        else "warning"
                        if event["state"] == "SUSPICIOUS"
                        else "ok"
                    ),
                    "label": f"{event.get('sensor_label') or event['sensor_id']}: {event['state']}",
                    "detail": event.get("reason") or "",
                }
            )

        for alert in database.alerts(db(), source, limit=40):
            items.append(
                {
                    "ts": alert["created_ts"],
                    "at": alert["created_at"],
                    "kind": "alert",
                    "severity": alert["severity"],
                    "label": f"{alert['status']} — {alert.get('affected') or 'system'}",
                    "detail": alert.get("reason") or "",
                }
            )
            if alert.get("resolved_ts"):
                items.append(
                    {
                        "ts": alert["resolved_ts"],
                        "at": alert["resolved_at"],
                        "kind": "alert",
                        "severity": "ok",
                        "label": f"{alert['status']} resolved",
                        "detail": alert.get("action") or "",
                    }
                )

        for event in database.fan_events(db(), source, limit=80):
            items.append(
                {
                    "ts": event["received_ts"],
                    "at": event["received_at"],
                    "kind": "fan",
                    "severity": "ok" if event["event"] == "ON" else "info",
                    "label": f"Fan commanded {event['event']}",
                    "detail": event.get("reason") or "",
                }
            )

        for row in database.ai_anomaly_rows(db(), source, limit=20):
            items.append(
                {
                    "ts": row["received_ts"],
                    "at": row["received_at"],
                    "kind": "ai",
                    "severity": "notice",
                    "label": "Unusual environmental pattern"
                    + (f" (score {row['ai_score']:.2f})" if row.get("ai_score") is not None else ""),
                    "detail": "Anomaly flag only — not a spoilage probability.",
                }
            )

        # Upload gaps are the honest proxy for a network interruption.
        rows = database.history(db(), source=source, limit=200)
        for previous, current in zip(rows, rows[1:]):
            gap = float(current["received_ts"]) - float(previous["received_ts"])
            if gap > config.DEVICE_OFFLINE_AFTER_S:
                items.append(
                    {
                        "ts": current["received_ts"],
                        "at": current["received_at"],
                        "kind": "link",
                        "severity": "warning",
                        "label": f"Data gap of {int(gap)} s",
                        "detail": "No upload received, then the link recovered.",
                    }
                )

        items.sort(key=lambda item: float(item.get("ts") or 0), reverse=True)
        return items[:limit]

    def build_features(source: str, extra_row: dict[str, Any] | None = None):
        rows = database.history(db(), source=source, limit=40)
        if extra_row is not None:
            rows = rows + [extra_row]
        return rows, fe.compute_features(rows)

    # ------------------------------------------------------------------
    # Ingest
    # ------------------------------------------------------------------
    @app.post("/api/readings")
    def ingest_reading():
        payload = request.get_json(silent=True)
        if payload is None:
            return (
                jsonify(
                    {
                        "error": "Request body must be valid JSON",
                        "details": ["Content-Type must be application/json"],
                    }
                ),
                400,
            )

        # Simulated data is a local development path controlled by the existing
        # configuration. Live device uploads use the shared device token when
        # one has been configured, just like device command polling.
        is_enabled_simulation = (
            app.config["ALLOW_SIMULATED_INGEST"]
            and isinstance(payload, dict)
            and payload.get("source") == "simulated"
        )
        if config.FAN_DEVICE_TOKEN and not is_enabled_simulation and not device_authorized():
            return jsonify({"error": "Device authentication failed."}), 401

        try:
            validated = sensor_validation.parse_payload(
                payload, allow_simulated=app.config["ALLOW_SIMULATED_INGEST"]
            )
        except sensor_validation.PayloadError as exc:
            return jsonify(exc.to_response()), 400

        moment = utc_now()
        received_at = database.iso(moment)
        received_ts = moment.timestamp()
        previous = database.latest_reading(db(), validated.source)

        provisional = dict(validated.values)
        provisional["received_at"] = received_at
        provisional["received_ts"] = received_ts
        provisional["delta_temperature"] = fe.temperature_spread(validated.values)

        rows, features = build_features(validated.source, provisional)
        feats = fe.compute_features(rows)
        provisional["delta_temperature"] = feats.get("delta_temperature")

        # Health: device report + server-side historical checks.
        health_nodes = sensor_validation.apply_historical_checks(
            validated.health, rows, provisional
        )
        summary = sensor_validation.summarise_health(health_nodes)

        # A. Rule-based storage risk (independent of the AI).
        assessment = risk_engine.assess(rows, health_nodes=health_nodes)

        # C. Optional AI anomaly score (never used for fan control).
        vector = fe.build_model_features(rows)
        ai = anomaly().score(vector, source=validated.source)

        record = dict(validated.values)
        record.update(
            {
                "received_at": received_at,
                "received_ts": received_ts,
                "delta_temperature": feats.get("delta_temperature"),
                "risk_status": assessment.status,
                "risk_reason": assessment.reason,
                "risk_affected": assessment.affected,
                "risk_action": assessment.action,
                "ai_status": ai.get("state"),
                "ai_score": ai.get("score"),
                "ai_explanation": json.dumps(ai.get("explanation", [])),
                "fan_commanded_state": validated.fan.get("commanded_state"),
                "fan_mode": validated.fan.get("mode"),
                "fan_reason": validated.fan.get("reason"),
                "payload_issues": database.issues_to_text(validated.issues),
                "raw_json": json.dumps(payload, separators=(",", ":")),
            }
        )
        reading_id = database.insert_reading(db(), record)

        # ---- Health events: only when a state or reason actually changes ----
        new_events = []
        for node in health_nodes:
            previous_event = database.latest_health_states(db(), validated.source).get(
                node["sensor_id"]
            )
            if (
                previous_event
                and previous_event.get("state") == node["state"]
                and (previous_event.get("reason") or "") == (node.get("reason") or "")
            ):
                continue
            new_events.append(
                {
                    "received_at": received_at,
                    "received_ts": received_ts,
                    "device_id": validated.device_id,
                    "source": validated.source,
                    "sensor_id": node["sensor_id"],
                    "sensor_label": node["sensor_label"],
                    "state": node["state"],
                    "reason": node.get("reason") or "",
                    "value": node.get("value"),
                    "reading_id": reading_id,
                }
            )
        database.insert_health_events(db(), new_events)

        # ---- Risk alert open/resolve --------------------------------------
        previous_status = (previous or {}).get("risk_status")
        alert = database.sync_risk_alerts(
            db(),
            source=validated.source,
            device_id=validated.device_id,
            status=assessment.status,
            previous_status=previous_status,
            reason=assessment.reason,
            action=assessment.action,
            affected=assessment.affected,
            reading_id=reading_id,
            moment=moment,
        )

        # ---- Fan transition ------------------------------------------------
        fan_event = fan_activity.record_transition(
            db(),
            previous=previous,
            current=record,
            source=validated.source,
            device_id=validated.device_id,
            reading_id=reading_id,
            moment=moment,
        )

        database.upsert_device_status(
            db(),
            {
                "device_id": validated.device_id,
                "last_seen_at": received_at,
                "last_seen_ts": received_ts,
                "source": validated.source,
                "uptime_ms": validated.values.get("device_uptime_ms"),
                "firmware_version": validated.values.get("firmware_version"),
                "remote_addr": request.remote_addr,
            },
        )

        return (
            jsonify(
                {
                    "status": "accepted",
                    "reading_id": reading_id,
                    "source": validated.source,
                    "received_at": received_at,
                    "server_risk": assessment.to_dict(),
                    "health_summary": summary,
                    "issues": validated.issues,
                    "fan_event": fan_event["event"] if fan_event else None,
                    "alert_opened": alert,
                    "ai": {
                        "state": ai.get("state"),
                        "score": ai.get("score"),
                        "is_anomaly": ai.get("is_anomaly"),
                    },
                }
            ),
            201,
        )

    # ------------------------------------------------------------------
    # Read endpoints
    # ------------------------------------------------------------------
    @app.get("/api/latest")
    def api_latest():
        source = requested_source()
        latest = database.latest_reading(db(), source)
        if latest is None:
            return jsonify({"available": False, "source": source, "message": "No readings yet."}), 200
        return jsonify(
            {
                "available": True,
                "source": source,
                "reading": _public_reading(latest),
                "health": health_snapshot(source),
                "fan": database_fan_snapshot(source, latest),
            }
        )

    def database_fan_snapshot(source: str, latest: dict | None) -> dict:
        return fan_activity.summarise(db(), source, latest)

    @app.get("/api/history")
    def api_history():
        source = requested_source()
        hours_raw = request.args.get("hours", "6")
        limit = request.args.get("limit", config.HISTORY_DEFAULT_LIMIT)
        try:
            limit_int = int(limit)
        except (TypeError, ValueError):
            return jsonify({"error": "limit must be an integer"}), 400

        hours = None
        if hours_raw not in ("all", "", None):
            try:
                hours = float(hours_raw)
            except (TypeError, ValueError):
                return jsonify({"error": "hours must be a number or 'all'"}), 400
            if hours <= 0:
                return jsonify({"error": "hours must be positive"}), 400

        rows = database.history(db(), source=source, hours=hours, limit=limit_int)
        points = [_public_reading(row) for row in rows]
        if rows:
            health_events = database.health_events_for_interval(
                db(), source, rows[0]["received_ts"], rows[-1]["received_ts"]
            )
            health_state: dict[str, dict[str, Any]] = {}
            event_index = 0
            for point, row in zip(points, rows):
                while (
                    event_index < len(health_events)
                    and health_events[event_index]["received_ts"] <= row["received_ts"]
                ):
                    event = health_events[event_index]
                    health_state[event["sensor_id"]] = {
                        "state": event["state"],
                        "reason": event.get("reason") or "",
                        "updated_at": event["received_at"],
                    }
                    event_index += 1
                point["sensor_health"] = {
                    layer: health_state.get(
                        f"ds18b20_{layer}",
                        {
                            "state": "UNAVAILABLE",
                            "reason": "No health state is recorded for this timestamp.",
                            "updated_at": None,
                        },
                    )
                    for layer in ("upper", "middle", "lower")
                }
        return jsonify(
            {
                "source": source,
                "hours": hours,
                "count": len(points),
                "points": points,
                "gaps_preserved": True,
            }
        )

    @app.get("/api/sensors/health")
    def api_sensor_health():
        source = requested_source()
        snapshot = health_snapshot(source)
        events = database.health_events(db(), source, limit=40)
        snapshot["recent_events"] = [
            {
                "sensor_id": e["sensor_id"],
                "sensor_label": e.get("sensor_label"),
                "state": e["state"],
                "reason": e.get("reason"),
                "timestamp": e["received_at"],
            }
            for e in events
        ]
        snapshot["disagreement_notice"] = (
            "A disagreement means independent verification is required — it does not "
            "identify which sensor is wrong."
        )
        return jsonify(snapshot)

    @app.get("/api/alerts")
    def api_alerts():
        source = requested_source()
        try:
            limit = int(request.args.get("limit", 50))
        except (TypeError, ValueError):
            return jsonify({"error": "limit must be an integer"}), 400
        active_only = request.args.get("active") in ("1", "true", "yes")
        rows = database.alerts(db(), source, limit=limit, active_only=active_only)
        return jsonify(
            {
                "source": source,
                "count": len(rows),
                "alerts": [
                    {
                        "id": row["id"],
                        "status": row["status"],
                        "severity": row["severity"],
                        "affected": row["affected"],
                        "reason": row["reason"],
                        "action": row["action"],
                        "created_at": row["created_at"],
                        "resolved_at": row["resolved_at"],
                        "is_active": bool(row["is_active"]),
                        "duration_s": (
                            (row["resolved_ts"] - row["created_ts"])
                            if row["resolved_ts"]
                            else round(utc_now().timestamp() - row["created_ts"], 1)
                        ),
                    }
                    for row in rows
                ],
            }
        )

    @app.get("/api/fan/control")
    def api_fan_control_status():
        device_id = config.DEVICE_ID_DEFAULT
        with database.get_connection(db()) as conn:
            state_row = conn.execute("SELECT * FROM fan_control_state WHERE device_id=?", (device_id,)).fetchone()
            commands = conn.execute("""SELECT command_id,mode,requested_state,status,created_at,
                expires_at,ack_at,ack_state,reason FROM fan_control_commands
                WHERE device_id=? ORDER BY created_ts DESC LIMIT 1""", (device_id,)).fetchone()
            events = conn.execute("""SELECT command_id,event,mode,requested_state,
                acknowledged_state,actual_state,reason,created_at FROM fan_control_events
                WHERE device_id=? ORDER BY created_ts DESC LIMIT 100""", (device_id,)).fetchall()
        return jsonify({"requested": dict(state_row) if state_row else {"requested_mode":"AUTO","requested_state":"OFF"},
                        "latest_command": dict(commands) if commands else None,
                        "timeline": [dict(row) for row in reversed(events)],
                        "device_control_ready": bool(config.FAN_DEVICE_TOKEN),
                        "hardware_feedback": False})

    @app.post("/api/fan/control")
    def api_fan_control_request():
        body = request.get_json(silent=True) or {}
        mode, state_value = body.get("mode"), body.get("state", "OFF")
        device_id = config.DEVICE_ID_DEFAULT
        if not dashboard_origin_ok():
            reason = "Control requests must come from this dashboard origin."
            audit_control_rejection(device_id, str(mode or "INVALID"), str(state_value), reason)
            return jsonify({"error": reason}), 403
        if mode not in ("AUTO", "MANUAL", "OFF") or state_value not in ("ON", "OFF"):
            reason = "Mode must be AUTO, MANUAL, or OFF and state must be ON or OFF."
            audit_control_rejection(device_id, str(mode or "INVALID"), str(state_value), reason)
            return jsonify({"error": reason}), 400
        if mode == "OFF":
            state_value = "OFF"
        elif mode == "AUTO":
            state_value = "OFF"
        elif mode == "MANUAL" and state_value not in ("ON", "OFF"):
            reason = "Manual mode requires an explicit ON or OFF state."
            audit_control_rejection(device_id, mode, str(state_value), reason)
            return jsonify({"error": reason}), 400
        now = utc_now()
        expires = now.timestamp() + config.FAN_COMMAND_TTL_S
        command = {"command_id": str(uuid.uuid4()), "device_id": device_id, "mode": mode,
                   "requested_state": state_value, "created_at": now.isoformat(timespec="seconds"),
                   "created_ts": now.timestamp(), "expires_at": datetime.fromtimestamp(expires, timezone.utc).isoformat(timespec="seconds"),
                   "expires_ts": expires, "reason": "Dashboard request", "origin": "dashboard"}
        database.create_fan_command(db(), command)
        return jsonify({"status":"queued", "command_id":command["command_id"],
                        "mode":mode, "requested_state":state_value,
                        "created_at":command["created_at"],"expires_at":command["expires_at"],
                        "device_control_ready":bool(config.FAN_DEVICE_TOKEN)}), 202

    @app.post("/api/device/fan/commands/poll")
    def api_device_fan_command_poll():
        if not device_authorized():
            return jsonify({"error":"Device authentication failed."}), 401
        body = request.get_json(silent=True) or {}
        device_id = body.get("device_id")
        if device_id != config.DEVICE_ID_DEFAULT:
            return jsonify({"error":"Unknown device_id."}), 400
        ack = body.get("ack")
        ack_result = None
        if ack is not None:
            if not isinstance(ack, dict) or ack.get("status") not in ("ACKED","REJECTED") or ack.get("mode") not in ("AUTO","MANUAL","OFF") or ack.get("commanded_state") not in ("ON","OFF"):
                return jsonify({"error":"Invalid acknowledgement payload."}), 400
            ack_result = database.acknowledge_fan_command(db(), str(ack.get("command_id","")), device_id,
                ack["status"], ack["mode"], ack["commanded_state"], str(ack.get("reason", ""))[:500],
                utc_now().isoformat(timespec="seconds"), utc_now().timestamp())
        command = database.claim_fan_command(db(), device_id, utc_now().timestamp())
        if command and command["expires_ts"] <= utc_now().timestamp():
            command = None
        if command:
            command["expires_in_s"] = max(0, int(command["expires_ts"] - utc_now().timestamp()))
        return jsonify({"command": command, "ack_recorded": ack_result})

    @app.get("/api/fan/activity")
    def api_fan_activity():
        source = requested_source()
        latest = database.latest_reading(db(), source)
        summary = fan_activity.summarise(db(), source, latest)
        if latest:
            summary["advisory"] = advisory_ventilation(latest)
        return jsonify(summary)

    def advisory_ventilation(latest: dict[str, Any]) -> dict[str, Any]:
        """Backend re-evaluation of the ESP32 decision (read-only advisory)."""
        evaluation = evaluate_ventilation(
            internal_temp=latest.get("temp_bme680"),
            internal_rh=latest.get("rh_bme680_internal")
            if latest.get("rh_bme680_internal") is not None
            else latest.get("rh_dht_internal"),
            external_temp=latest.get("temp_dht_external"),
            external_rh=latest.get("rh_dht_external"),
            grain_temps=[
                latest.get("temp_upper"),
                latest.get("temp_middle"),
                latest.get("temp_lower"),
            ],
            currently_on=latest.get("fan_commanded_state") == "ON",
        )
        payload = evaluation.to_dict()
        payload["description"] = describe_decision(evaluation)
        payload["note"] = (
            "Advisory only — the ESP32 makes the actual fan decision locally."
        )
        return payload

    @app.get("/api/overview")
    def api_overview():
        mode = current_mode()
        source = mode["source"]
        latest = database.latest_reading(db(), source)
        health = health_snapshot(source)
        rows, features = build_features(source)

        alerts_rows = database.alerts(db(), source, limit=8)
        fan_summary = fan_activity.summarise(db(), source, latest)

        overall = _overall_status(mode, latest, health)

        return jsonify(
            {
                "mode": mode,
                "source": source,
                "generated_at": database.iso(utc_now()),
                "device": database.device_status(db()),
                "latest": _public_reading(latest) if latest else None,
                "overall": overall,
                "risk": _risk_from_row(latest),
                "health": health,
                "fan": fan_summary,
                "alerts": [
                    {
                        "id": r["id"],
                        "status": r["status"],
                        "severity": r["severity"],
                        "affected": r["affected"],
                        "reason": r["reason"],
                        "action": r["action"],
                        "created_at": r["created_at"],
                        "resolved_at": r["resolved_at"],
                        "is_active": bool(r["is_active"]),
                    }
                    for r in alerts_rows
                ],
                "ai": _ai_from_row(latest) | {"model": anomaly().state()},
                "activity": activity_feed(source),
                "features": features,
                "counts": {
                    "total": database.count_readings(db()),
                    "source": database.count_readings(db(), source),
                },
                "thresholds": {
                    "risk": config.RISK,
                    "fan": config.FAN,
                    "notice": config.DEMO_ONLY_NOTICE,
                },
                "capabilities": {
                    "ultrasonic": bool(
                        latest and latest.get("distance_cm") is not None
                    ),
                    "allow_simulated_ingest": app.config["ALLOW_SIMULATED_INGEST"],
                },
            }
        )

    def _overall_status(mode, latest, health) -> dict[str, Any]:
        if latest is None:
            return {
                "status": "NO_DATA",
                "severity": "info",
                "headline": "No readings yet",
                "detail": "Start the ESP32 or the simulator to begin monitoring.",
            }
        if mode["mode"] == "offline":
            return {
                "status": "OFFLINE",
                "severity": "warning",
                "headline": "Device offline",
                "detail": (
                    f"Last reading {mode['age_s']} s ago. Local fan safety continues on the "
                    "device; the dashboard is showing stored history."
                ),
            }
        risk = latest.get("risk_status") or "INSUFFICIENT_DATA"
        labels = {
            "NORMAL": ("Storage conditions normal", "ok"),
            "WATCH": ("Watch conditions", "notice"),
            "ELEVATED": ("Elevated storage warning", "warning"),
            "CRITICAL": ("Critical environmental warning", "critical"),
            "SENSOR_FAULT": ("Sensor fault", "critical"),
            "INSUFFICIENT_DATA": ("Collecting baseline data", "info"),
        }
        headline, severity = labels.get(risk, (risk.title(), "info"))
        return {
            "status": risk,
            "severity": severity,
            "headline": headline,
            "detail": latest.get("risk_reason") or "",
        }

    @app.get("/api/activity")
    def api_activity():
        source = requested_source()
        try:
            limit = int(request.args.get("limit", 40))
        except (TypeError, ValueError):
            return jsonify({"error": "limit must be an integer"}), 400
        return jsonify({"source": source, "items": activity_feed(source, limit)})

    @app.get("/api/device/status")
    def api_device_status():
        mode = current_mode()
        device = database.device_status(db())
        return jsonify(
            {
                "mode": mode,
                "device": device,
                "backend": {
                    "status": "ok",
                    "database": str(db()),
                    "readings": database.count_readings(db()),
                    "server_time": database.iso(utc_now()),
                },
                "firmware": {
                    "version": (device or {}).get("firmware_version"),
                    "expected": "1.0.0",
                },
                "data_interval_s": 15,
                "simulation_enabled": app.config["ALLOW_SIMULATED_INGEST"],
            }
        )

    @app.get("/api/health")
    def api_health():
        try:
            database.count_readings(db())
            db_ok = True
            error = None
        except Exception as exc:  # pragma: no cover - defensive
            db_ok = False
            error = str(exc)
        return (
            jsonify(
                {
                    "status": "ok" if db_ok else "degraded",
                    "service": "grainsafe-backend",
                    "database_ok": db_ok,
                    "database_error": error,
                    "server_time": database.iso(utc_now()),
                    "model_state": anomaly().state()["state"],
                }
            ),
            200 if db_ok else 503,
        )

    @app.get("/api/export/csv")
    def api_export_csv():
        source = requested_source()
        try:
            limit = int(request.args.get("limit", config.HISTORY_MAX_LIMIT))
        except (TypeError, ValueError):
            return jsonify({"error": "limit must be an integer"}), 400

        rows = database.export_rows(db(), source, limit)
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key) for key in CSV_COLUMNS})

        stamp = utc_now().strftime("%Y%m%d-%H%M%S")
        filename = f"grainsafe_{source}_{stamp}.csv"
        return Response(
            buffer.getvalue(),
            mimetype="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename={filename}",
                "X-GrainSafe-Rows": str(len(rows)),
            },
        )

    @app.post("/api/simulation/reset")
    def api_reset_simulation():
        if not app.config["ALLOW_SIMULATED_INGEST"]:
            return jsonify({"error": "Simulation disabled"}), 403
        deleted = database.purge_source(db(), "simulated")
        return jsonify({"status": "cleared", "rows_deleted": deleted})

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    @app.get("/index.html")
    def redirect_index():
        return redirect(url_for("dashboard"), code=308)

    @app.get("/")
    def dashboard():
        return render_template(
            "index.html",
            demo_notice=config.DEMO_ONLY_NOTICE,
            ai_min_rows=config.AI_MIN_TRAINING_ROWS,
        )

    @app.errorhandler(404)
    def not_found(_):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Unknown endpoint", "path": request.path}), 404
        return render_template("index.html", demo_notice=config.DEMO_ONLY_NOTICE, ai_min_rows=config.AI_MIN_TRAINING_ROWS)

    @app.errorhandler(500)
    def server_error(exc):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Internal server error", "details": str(exc)}), 500
        return "Internal server error", 500

    return app


# ---------------------------------------------------------------------------
# Row presentation helpers
# ---------------------------------------------------------------------------
def _public_reading(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": row.get("id"),
        "received_at": row.get("received_at"),
        "received_ts": row.get("received_ts"),
        "device_id": row.get("device_id"),
        "source": row.get("source"),
        "firmware_version": row.get("firmware_version"),
        "uptime_ms": row.get("device_uptime_ms"),
        "temperature": {
            "upper": clean_number(row.get("temp_upper")),
            "middle": clean_number(row.get("temp_middle")),
            "lower": clean_number(row.get("temp_lower")),
            "bme680": clean_number(row.get("temp_bme680")),
            "dht11_internal": clean_number(row.get("temp_dht_internal")),
            "dht11_external": clean_number(row.get("temp_dht_external")),
        },
        "humidity": {
            "bme680_internal": clean_number(row.get("rh_bme680_internal")),
            "dht11_internal": clean_number(row.get("rh_dht_internal")),
            "dht11_external": clean_number(row.get("rh_dht_external")),
        },
        "pressure_hpa": clean_number(row.get("pressure_hpa")),
        "gas_resistance_ohms": clean_number(row.get("gas_resistance_ohms"), 0),
        "delta_temperature": clean_number(row.get("delta_temperature")),
        "risk_status": row.get("risk_status"),
        "ai_score": clean_number(row.get("ai_score"), 4),
        "ai_status": row.get("ai_status"),
        "fan": {
            "commanded_state": row.get("fan_commanded_state"),
            "mode": row.get("fan_mode"),
            "reason": row.get("fan_reason"),
        },
        "ultrasonic": {
            "enabled": row.get("distance_cm") is not None,
            "distance_cm": clean_number(row.get("distance_cm"), 1),
            "fill_percent": clean_number(row.get("fill_percent"), 1),
        },
    }


def _risk_from_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "status": row.get("risk_status"),
        "reason": row.get("risk_reason"),
        "action": row.get("risk_action"),
        "affected": row.get("risk_affected"),
        "severity": risk_engine.severity_for(row.get("risk_status") or "NORMAL"),
    }


def _ai_from_row(row: dict[str, Any] | None) -> dict[str, Any]:
    if row is None:
        return {"state": "collecting_baseline", "score": None, "is_anomaly": None, "explanation": []}
    explanation: list[str] = []
    raw = row.get("ai_explanation")
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                explanation = [str(item) for item in parsed]
        except (TypeError, ValueError):
            explanation = []
    score = clean_number(row.get("ai_score"), 4)
    ready = row.get("ai_status") == "ready"
    return {
        "state": row.get("ai_status") or "collecting_baseline",
        "score": score,
        "is_anomaly": (score is not None and score > 0) if ready else None,
        "explanation": explanation,
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("GRAINSAFE_PORT", config.PORT))
    print("=" * 70)
    print("GRAINSAFE backend")
    print(f"  database : {app.config['DB_PATH']}")
    print(f"  dashboard: http://localhost:{port}")
    print(f"  ingest   : POST http://<laptop-ip>:{port}/api/readings")
    print(f"  simulation ingest enabled: {app.config['ALLOW_SIMULATED_INGEST']}")
    print("=" * 70)
    app.run(host=config.HOST, port=port, debug=False, threaded=True)

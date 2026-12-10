"""Flask API, storage, alert, fan and simulation-isolation tests."""

from __future__ import annotations

import csv
import io
import json
import time
import unittest
from unittest.mock import patch

import support
from support import database


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.ctx = support.AppUnderTest(min_rows=3)
        self.client = self.ctx.client
        self.db_path = self.ctx.db_path

    def tearDown(self):
        self.ctx.close()

    def assertAccepted(self, response):
        self.assertEqual(
            response.status_code,
            201,
            msg=f"expected 201, got {response.status_code}: {response.data[:300]}",
        )


class IngestTests(ApiTestCase):
    def test_health_endpoint(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["database_ok"])

    def test_valid_payload_is_stored(self):
        response = self.ctx.post(support.payload())
        self.assertAccepted(response)
        body = response.get_json()
        self.assertEqual(body["source"], "live")
        self.assertIsInstance(body["reading_id"], int)

        latest = self.client.get("/api/latest?source=live").get_json()
        self.assertTrue(latest["available"])
        self.assertEqual(latest["reading"]["temperature"]["upper"], 27.0)
        self.assertEqual(latest["reading"]["humidity"]["bme680_internal"], 66.0)

    def test_missing_values_stay_null(self):
        data = support.payload(lower=None)
        data["sensor_health"]["ds18b20_lower"] = {
            "state": "FAILED",
            "reason": "Probe missing",
            "value": None,
        }
        response = self.ctx.post(data)
        self.assertAccepted(response)

        latest = self.client.get("/api/latest?source=live").get_json()
        self.assertIsNone(latest["reading"]["temperature"]["lower"])
        self.assertIsNotNone(latest["reading"]["temperature"]["upper"])
        # Health must reflect the failure, never be reported healthy.
        nodes = {n["sensor_id"]: n for n in latest["health"]["sensors"]}
        self.assertEqual(nodes["ds18b20_lower"]["state"], "FAILED")

    def test_invalid_json_returns_400(self):
        response = self.client.post(
            "/api/readings", data="not json", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.get_json())

    def test_payload_with_only_invalid_values_returns_400(self):
        data = support.payload(upper=200.0, middle=200.0, lower=200.0)
        data["temperature"] = {
            "upper": 200.0,
            "middle": 200.0,
            "lower": 200.0,
            "bme680": 200.0,
            "dht11_internal": 200.0,
            "dht11_external": 200.0,
        }
        data["pressure_hpa"] = 9000.0
        data["gas_resistance_ohms"] = 1.0
        del data["humidity"]
        response = self.ctx.post(data)
        self.assertEqual(response.status_code, 400)
        body = response.get_json()
        self.assertIn("details", body)
        self.assertTrue(len(body["details"]) > 0)

    def test_simulated_ingest_can_be_disabled(self):
        ctx = support.AppUnderTest(allow_simulation=False)
        try:
            response = ctx.post(support.payload(source="simulated"))
            self.assertEqual(response.status_code, 400)
            self.assertIn("Simulated", response.get_json()["error"])
        finally:
            ctx.close()

    def test_issues_are_reported(self):
        data = support.payload(upper=500.0)
        del data["temperature"]["middle"]
        response = self.ctx.post(data)
        self.assertAccepted(response)
        self.assertTrue(any("temp_upper" in issue for issue in response.get_json()["issues"]))


class ReadEndpointTests(ApiTestCase):
    def test_overview_structure(self):
        self.ctx.post(support.payload())
        body = self.client.get("/api/overview").get_json()
        for key in (
            "mode",
            "source",
            "latest",
            "risk",
            "health",
            "fan",
            "alerts",
            "ai",
            "thresholds",
            "counts",
        ):
            self.assertIn(key, body)
        self.assertEqual(body["mode"]["mode"], "live")
        self.assertEqual(body["thresholds"]["notice"][:9], "DEMO ONLY")
        self.assertEqual(body["ai"]["state"], "collecting_baseline")
        self.assertIsNone(body["ai"]["score"])

    def test_history_returns_points(self):
        for _ in range(3):
            self.ctx.post(support.payload())
        body = self.client.get("/api/history?hours=1&source=live").get_json()
        self.assertEqual(body["count"], 3)
        self.assertEqual(len(body["points"]), 3)
        self.assertIn("upper", body["points"][0]["temperature"])
        self.assertEqual(body["points"][0]["sensor_health"]["upper"]["state"], "HEALTHY")

    def test_history_preserves_sensor_health_transitions(self):
        self.ctx.post(support.payload())
        suspicious_health = support.health_nodes(
            lower_state="SUSPICIOUS",
            lower_reason="Reading requires independent verification.",
            lower_value=29.2,
        )
        self.ctx.post(support.payload(lower=29.2, health=suspicious_health))
        failed_health = support.health_nodes(
            lower_state="FAILED", lower_reason="Probe unavailable.", lower_value=None
        )
        self.ctx.post(support.payload(lower=None, health=failed_health))

        points = self.client.get("/api/history?hours=1&source=live").get_json()["points"]
        self.assertEqual(len(points), 3)
        self.assertEqual(points[0]["sensor_health"]["lower"]["state"], "HEALTHY")
        self.assertEqual(points[1]["sensor_health"]["lower"]["state"], "SUSPICIOUS")
        self.assertIn("verification", points[1]["sensor_health"]["lower"]["reason"])
        self.assertEqual(points[2]["sensor_health"]["lower"]["state"], "FAILED")
        self.assertIsNone(points[2]["temperature"]["lower"])

    def test_history_filters_one_six_and_twenty_four_hour_ranges(self):
        for _ in range(3):
            self.ctx.post(support.payload())
        now = time.time()
        with database.get_connection(self.db_path) as conn:
            ids = [row["id"] for row in conn.execute("SELECT id FROM sensor_readings ORDER BY id")]
            for reading_id, age_hours in zip(ids, (25, 5, 0.5)):
                conn.execute(
                    "UPDATE sensor_readings SET received_ts = ? WHERE id = ?",
                    (now - age_hours * 3600, reading_id),
                )

        counts = {
            hours: self.client.get(f"/api/history?hours={hours}&source=live").get_json()["count"]
            for hours in (1, 6, 24)
        }
        self.assertEqual(counts, {1: 1, 6: 2, 24: 2})

    def test_history_rejects_bad_hours(self):
        response = self.client.get("/api/history?hours=abc")
        self.assertEqual(response.status_code, 400)

    def test_sensor_health_endpoint(self):
        self.ctx.post(support.payload())
        body = self.client.get("/api/sensors/health?source=live").get_json()
        self.assertIn("summary", body)
        self.assertIn("sensors", body)
        self.assertIn("comparison", body)
        self.assertEqual(body["summary"]["total"], 6)
        comparison = body["comparison"]
        self.assertTrue(comparison["available"])
        self.assertFalse(comparison["disagreeing"])

    def test_latest_without_data(self):
        body = self.client.get("/api/latest").get_json()
        self.assertFalse(body["available"])

    def test_device_status_endpoint(self):
        self.ctx.post(support.payload())
        body = self.client.get("/api/device/status").get_json()
        self.assertIn("mode", body)
        self.assertIn("backend", body)
        self.assertEqual(body["backend"]["status"], "ok")

    def test_offline_mode_detection(self):
        self.ctx.post(support.payload())
        old = time.time() - 600
        with database.get_connection(self.db_path) as conn:
            conn.execute(
                "UPDATE sensor_readings SET received_ts = ?, received_at = ?",
                (old, "2026-01-01T00:00:00+00:00"),
            )
        body = self.client.get("/api/overview").get_json()
        self.assertEqual(body["mode"]["mode"], "offline")
        self.assertEqual(body["overall"]["status"], "OFFLINE")
        self.assertGreater(body["mode"]["age_s"], 100)

    def test_csv_export(self):
        self.ctx.post(support.payload())
        data = support.payload(lower=None)
        data["sensor_health"]["ds18b20_lower"]["state"] = "FAILED"
        data["sensor_health"]["ds18b20_lower"]["value"] = None
        self.ctx.post(data)

        response = self.client.get("/api/export/csv?source=live")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.headers["Content-Type"])
        self.assertIn("attachment", response.headers["Content-Disposition"])
        rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8"))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["temp_upper"], "27.0")
        # Missing value must be an empty cell, not 0.
        self.assertEqual(rows[1]["temp_lower"], "")


class AlertAndFanTests(ApiTestCase):
    def test_critical_condition_creates_alert(self):
        data = support.payload(lower=39.0, rh_bme=82.0)
        for _ in range(5):
            self.ctx.post(data)

        body = self.client.get("/api/alerts?source=live").get_json()
        self.assertGreaterEqual(body["count"], 1)
        active = [a for a in body["alerts"] if a["is_active"]]
        self.assertTrue(active)
        self.assertIn(active[0]["status"], ("CRITICAL", "ELEVATED", "WATCH", "SENSOR_FAULT"))
        self.assertIn("DEMO", active[0]["reason"])
        self.assertTrue(active[0]["action"])

        overview = self.client.get("/api/overview").get_json()
        self.assertEqual(overview["risk"]["status"], "CRITICAL")

    def test_fan_transitions_are_recorded(self):
        self.ctx.post(support.payload(fan_state="OFF"))
        self.ctx.post(
            support.payload(fan_state="ON", fan_reason="Ventilating: external air drier.")
        )
        self.ctx.post(
            support.payload(fan_state="OFF", fan_reason="Internal humidity below trigger.")
        )

        body = self.client.get("/api/fan/activity?source=live").get_json()
        self.assertEqual(body["cycles"], 1)
        self.assertEqual(len(body["timeline"]), 2)
        self.assertEqual(body["timeline"][0]["event"], "ON")
        self.assertEqual(body["timeline"][1]["event"], "OFF")
        self.assertIn("Commanded state only", body["disclaimer"])
        self.assertIsNotNone(body["advisory"])
        self.assertTrue(body["advisory"]["note"].startswith("Advisory only"))

    def test_fan_repeated_state_does_not_duplicate_events(self):
        for _ in range(3):
            self.ctx.post(support.payload(fan_state="OFF"))
        body = self.client.get("/api/fan/activity?source=live").get_json()
        self.assertEqual(body["cycles"], 0)
        self.assertEqual(len(body["timeline"]), 0)


class FanControlCommandTests(ApiTestCase):
    def post_control(self, mode, state="OFF"):
        return self.client.post("/api/fan/control", json={"mode": mode, "state": state},
                                headers={"Origin": "http://localhost"})

    def poll_device(self, body=None, token="test-device-secret"):
        return self.client.post("/api/device/fan/commands/poll",
            json=body or {"device_id": "GRAINSAFE_01"},
            headers={"X-GrainSafe-Token": token})

    def test_auto_manual_and_off_are_queued_and_audited(self):
        with patch("config.FAN_DEVICE_TOKEN", "test-device-secret"):
            for mode, state in (("AUTO", "OFF"), ("MANUAL", "ON"), ("OFF", "OFF")):
                response = self.post_control(mode, state)
                self.assertEqual(response.status_code, 202)
                self.assertTrue(response.get_json()["command_id"])
        status = self.client.get("/api/fan/control").get_json()
        self.assertEqual(status["requested"]["requested_mode"], "OFF")
        self.assertEqual([item["event"] for item in status["timeline"]],
                         ["REQUESTED", "REQUESTED", "REQUESTED"])
        self.assertFalse(status["hardware_feedback"])

    def test_rejects_invalid_and_cross_origin_requests_and_audits(self):
        invalid = self.post_control("UNKNOWN")
        self.assertEqual(invalid.status_code, 400)
        cross = self.client.post("/api/fan/control", json={"mode":"OFF"},
                                 headers={"Origin":"https://evil.example"})
        self.assertEqual(cross.status_code, 403)
        events = self.client.get("/api/fan/control").get_json()["timeline"]
        self.assertEqual(len(events), 2)
        self.assertTrue(all(event["event"] == "REJECTED_REQUEST" for event in events))

    def test_device_auth_duplicate_delivery_and_acknowledgement(self):
        with patch("config.FAN_DEVICE_TOKEN", "test-device-secret"):
            self.post_control("MANUAL", "OFF")
            first = self.poll_device().get_json()["command"]
            self.assertEqual(first["status"], "DELIVERED")
            repeated = self.poll_device().get_json()["command"]
            self.assertEqual(repeated["command_id"], first["command_id"])
            ack = {"device_id":"GRAINSAFE_01", "ack":{
                "command_id":first["command_id"], "status":"ACKED", "mode":"MANUAL",
                "commanded_state":"OFF", "reason":"Manual OFF accepted."}}
            acknowledged = self.poll_device(ack).get_json()
            self.assertTrue(acknowledged["ack_recorded"])
            self.assertIsNone(acknowledged["command"])
            unauthorized = self.poll_device(token="wrong-token")
            self.assertEqual(unauthorized.status_code, 401)

    def test_device_payload_validation_and_invalid_ack(self):
        with patch("config.FAN_DEVICE_TOKEN", "test-device-secret"):
            self.assertEqual(self.poll_device({"device_id":"wrong"}).status_code, 400)
            invalid_ack = {"device_id":"GRAINSAFE_01", "ack":{"command_id":"x",
                "status":"MAYBE", "mode":"AUTO", "commanded_state":"OFF"}}
            self.assertEqual(self.poll_device(invalid_ack).status_code, 400)

    def test_expired_commands_are_not_delivered(self):
        with patch("config.FAN_DEVICE_TOKEN", "test-device-secret"):
            self.post_control("OFF")
        import sqlite3
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE fan_control_commands SET expires_ts=0 WHERE status='PENDING'")
        with patch("config.FAN_DEVICE_TOKEN", "test-device-secret"):
            self.assertIsNone(self.poll_device().get_json()["command"])


class SimulationIsolationTests(ApiTestCase):
    def test_simulated_data_never_mixes_with_live(self):
        self.ctx.post(support.payload(rh_bme=66.0))
        self.ctx.post(support.payload(rh_bme=81.0, source="simulated"))

        live = self.client.get("/api/latest?source=live").get_json()
        simulated = self.client.get("/api/latest?source=simulated").get_json()
        self.assertEqual(live["reading"]["humidity"]["bme680_internal"], 66.0)
        self.assertEqual(simulated["reading"]["humidity"]["bme680_internal"], 81.0)

        live_history = self.client.get("/api/history?hours=all&source=live").get_json()
        sim_history = self.client.get("/api/history?hours=all&source=simulated").get_json()
        self.assertEqual(live_history["count"], 1)
        self.assertEqual(sim_history["count"], 1)

    def test_mode_reports_simulated(self):
        self.ctx.post(support.payload(source="simulated"))
        body = self.client.get("/api/overview").get_json()
        self.assertEqual(body["mode"]["mode"], "simulated")
        self.assertEqual(body["source"], "simulated")

    def test_reset_simulation_deletes_only_simulated_rows(self):
        self.ctx.post(support.payload())
        for _ in range(2):
            self.ctx.post(support.payload(source="simulated"))

        response = self.client.post("/api/simulation/reset")
        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(response.get_json()["rows_deleted"], 2)

        live = self.client.get("/api/history?hours=all&source=live").get_json()
        sim = self.client.get("/api/history?hours=all&source=simulated").get_json()
        self.assertEqual(live["count"], 1)
        self.assertEqual(sim["count"], 0)

    def test_unknown_endpoint_returns_json_404(self):
        response = self.client.get("/api/does-not-exist")
        self.assertEqual(response.status_code, 404)
        self.assertIn("error", response.get_json())

    def test_dashboard_page_renders(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.data.decode("utf-8")
        self.assertIn("GRAINSAFE", html)
        self.assertIn("GRAINSAFE — LIVE THERMAL MAP", html)
        self.assertIn("LAYER ANOMALY MAP", html)
        self.assertIn("Fan activity timeline", html)

        chart = self.client.get("/static/vendor/chart.umd.min.js")
        matrix = self.client.get("/static/vendor/chartjs-chart-matrix.min.js")
        self.assertEqual(chart.status_code, 200)
        self.assertEqual(matrix.status_code, 200)
        self.assertIn(b"4.5.1", chart.data)
        self.assertIn(b"2.0.1", matrix.data)
        chart.close()
        matrix.close()


if __name__ == "__main__":
    unittest.main()

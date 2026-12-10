/*
 * GRAINSAFE — communication.cpp
 * ---------------------------------------------------------------------------
 * JSON contract (POST /api/readings). The backend creates its own receive
 * timestamp; the ESP32 only reports uptime because it has no RTC.
 *
 * {
 *   "device_id": "GRAINSAFE_01", "firmware_version": "1.0.0",
 *   "source": "live", "uptime_ms": 123456,
 *   "temperature": {"upper":28.5,"middle":29.0,"lower":30.1,
 *                   "bme680":28.8,"dht11_internal":29.0,"dht11_external":27.5},
 *   "humidity": {"bme680_internal":72.0,"dht11_internal":74.0,
 *                "dht11_external":60.0},
 *   "pressure_hpa": 1008.4, "gas_resistance_ohms": 120000,
 *   "sensor_health": {"ds18b20_upper": {"state":"HEALTHY","reason":"","value":28.5}},
 *   "sensor_health_summary": {"healthy":5,"suspicious":0,"failed":0},
 *   "risk": {"status":"NORMAL","code":"NORMAL","reason":"...","action":"...",
 *            "affected":"None","delta_c":1.6},
 *   "fan": {"commanded_state":"OFF","mode":"AUTO","reason":"...",
 *           "runtime_s":0,"total_runtime_s":0,"cycles":0,"locked_out":false,
 *           "conditions":{...}},
 *   "ultrasonic": {"enabled":false,"available":false,"distance_cm":null,
 *                  "fill_percent":null}
 * }
 *
 * Missing/invalid readings are serialised as null - never as 0.
 * ---------------------------------------------------------------------------
 */
#include "communication.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <math.h>

namespace {

/* Round to a fixed number of decimals while keeping a JSON number type.
 * Invalid readings become JSON null - never 0. */
void put_number(JsonObject& obj, const char* key, const Reading& r,
                uint8_t decimals) {
  if (!r.valid) {
    obj[key] = nullptr;
    return;
  }
  double factor = 1.0;
  for (uint8_t i = 0; i < decimals; i++) factor *= 10.0;
  obj[key] = round((double)r.value * factor) / factor;
}

void put_float(JsonObject& obj, const char* key, float value, uint8_t decimals) {
  if (!isfinite(value)) {
    obj[key] = nullptr;
    return;
  }
  double factor = 1.0;
  for (uint8_t i = 0; i < decimals; i++) factor *= 10.0;
  obj[key] = round((double)value * factor) / factor;
}

}  // namespace

void CommunicationManager::begin() {
  command_prefs_.begin("gs_commands", false);
  last_command_id_ = command_prefs_.getString("last_id", "");
  pending_ack_status_ = command_prefs_.getString("last_status", "ACKED");
  pending_ack_reason_ = command_prefs_.getString("last_reason", "Duplicate command ID already processed; no repeated execution.");
  pending_ack_id_ = command_prefs_.getString("ack_id", "");
  pending_ack_status_ = command_prefs_.getString("ack_status", "");
  pending_ack_reason_ = command_prefs_.getString("ack_reason", "");
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.persistent(false);
  connect_wifi(millis());
}

void CommunicationManager::connect_wifi(uint32_t now_ms) {
  last_wifi_attempt_ms_ = now_ms;
  if (strlen(WIFI_SSID) == 0) {
    last_error_ = "Wi-Fi credentials missing (firmware/secrets.h)";
    Serial.println(F("[wifi] no credentials configured - running offline"));
    return;
  }
  Serial.printf("[wifi] connecting to %s\n", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

void CommunicationManager::update(const SensorSnapshot& snap,
                                  const ReliabilityReport& reliability,
                                  const RiskReport& risk, FanController& fan_controller,
                                  uint32_t now_ms) {
  /* ---- Keep the link alive without ever blocking acquisition ---- */
  if (WiFi.status() != WL_CONNECTED) {
    if (now_ms - last_wifi_attempt_ms_ >= WIFI_RETRY_INTERVAL_MS) {
      Serial.println(F("[wifi] link down - retrying"));
      connect_wifi(now_ms);
    }
    last_post_ok_ = false;
    return;
  }

  poll_fan_command(fan_controller, now_ms);

  if (last_upload_ms_ != 0 && now_ms - last_upload_ms_ < UPLOAD_INTERVAL_MS) {
    return;
  }
  last_upload_ms_ = now_ms;
  const FanStatus& fan = fan_controller.status();

  if (post_payload(snap, reliability, risk, fan, now_ms)) {
    uploads_ok_++;
    last_post_ok_ = true;
    posted_once_ = true;
    last_error_ = "";
  } else {
    uploads_failed_++;
    last_post_ok_ = false;
    /* Keep the previous error text, it explains the failure. */
  }
}

void CommunicationManager::poll_fan_command(FanController& fan, uint32_t now_ms) {
  if (last_command_poll_ms_ != 0 && now_ms - last_command_poll_ms_ < FAN_COMMAND_POLL_INTERVAL_MS) return;
  last_command_poll_ms_ = now_ms;
  if (strlen(GRAINSAFE_DEVICE_TOKEN) < 16 || String(GRAINSAFE_DEVICE_TOKEN).indexOf("CHANGE_ME") >= 0) return;
  String url = String("http://") + BACKEND_HOST + ":" + String(BACKEND_PORT) + FAN_COMMAND_PATH;
  JsonDocument req;
  req["device_id"] = GRAINSAFE_DEVICE_ID;
  if (pending_ack_id_.length()) {
    JsonObject ack = req["ack"].to<JsonObject>();
    ack["command_id"] = pending_ack_id_;
    ack["status"] = pending_ack_status_;
    ack["mode"] = fan.status().mode;
    ack["commanded_state"] = fan.status().commanded_on ? "ON" : "OFF";
    ack["reason"] = pending_ack_reason_;
  }
  String payload;
  serializeJson(req, payload);
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(1200);
  http.setConnectTimeout(1200);
  if (!http.begin(client, url)) return;
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-GrainSafe-Token", GRAINSAFE_DEVICE_TOKEN);
  int code = http.POST(payload);
  if (code > 0 && code < 300) {
    JsonDocument response;
    DeserializationError error = deserializeJson(response, http.getString());
    if (!error) {
      if (response["ack_recorded"].is<bool>() && response["ack_recorded"].as<bool>()) {
        pending_ack_id_ = "";
        pending_ack_status_ = "";
        pending_ack_reason_ = "";
        command_prefs_.remove("ack_id");
        command_prefs_.remove("ack_status");
        command_prefs_.remove("ack_reason");
      }
      JsonVariant cmd = response["command"];
      if (!cmd.isNull()) {
        String id = cmd["command_id"] | "";
        String mode = cmd["mode"] | "";
        String state = cmd["requested_state"] | "";
        int ttl = cmd["expires_in_s"] | 0;
        if (id.length() && id != last_command_id_) {
          String reason;
          bool accepted = ttl > 0 && fan.apply_remote_command(mode, state, now_ms, reason);
          if (ttl <= 0) reason = "Command expired before execution.";
          pending_ack_id_ = id;
          pending_ack_status_ = accepted ? "ACKED" : "REJECTED";
          pending_ack_reason_ = reason;
          last_command_id_ = id;
          command_prefs_.putString("last_id", id);
          command_prefs_.putString("last_status", pending_ack_status_);
          command_prefs_.putString("last_reason", pending_ack_reason_);
          command_prefs_.putString("ack_id", id);
          command_prefs_.putString("ack_status", pending_ack_status_);
          command_prefs_.putString("ack_reason", pending_ack_reason_);
          Serial.printf("[fan-control] command %s %s: %s\n", id.c_str(),
                        accepted ? "accepted" : "rejected", reason.c_str());
        } else if (id.length() && id == last_command_id_ && !pending_ack_id_.length()) {
          pending_ack_id_ = id;
          pending_ack_status_ = command_prefs_.getString("last_status", "ACKED");
          pending_ack_reason_ = command_prefs_.getString("last_reason", "Duplicate command ID already processed; no repeated execution.");
          command_prefs_.putString("ack_id", id);
          command_prefs_.putString("ack_status", pending_ack_status_);
          command_prefs_.putString("ack_reason", pending_ack_reason_);
        }
      }
    }
  }
  http.end();
}

String CommunicationManager::build_payload(const SensorSnapshot& snap,
                                           const ReliabilityReport& reliability,
                                           const RiskReport& risk,
                                           const FanStatus& fan, uint32_t now_ms) {
  JsonDocument doc;
  JsonObject root = doc.to<JsonObject>();

  root["device_id"] = GRAINSAFE_DEVICE_ID;
  root["firmware_version"] = GRAINSAFE_FIRMWARE_VERSION;
  root["source"] = "live";
  root["uptime_ms"] = now_ms;

  JsonObject temperature = root["temperature"].to<JsonObject>();
  put_number(temperature, "upper", snap.zones[ZONE_UPPER].reading, 2);
  put_number(temperature, "middle", snap.zones[ZONE_MIDDLE].reading, 2);
  put_number(temperature, "lower", snap.zones[ZONE_LOWER].reading, 2);
  put_number(temperature, "bme680", snap.bme_temp, 2);
  put_number(temperature, "dht11_internal", snap.dht_internal_temp, 1);
  put_number(temperature, "dht11_external", snap.dht_external_temp, 1);

  JsonObject humidity = root["humidity"].to<JsonObject>();
  put_number(humidity, "bme680_internal", snap.bme_humidity, 2);
  put_number(humidity, "dht11_internal", snap.dht_internal_humidity, 1);
  put_number(humidity, "dht11_external", snap.dht_external_humidity, 1);

  put_number(root, "pressure_hpa", snap.bme_pressure, 1);
  put_number(root, "gas_resistance_ohms", snap.bme_gas, 0);

  JsonObject health = root["sensor_health"].to<JsonObject>();
  for (uint8_t i = 0; i < reliability.count; i++) {
    const SensorHealth& n = reliability.nodes[i];
    JsonObject node = health[n.sensor_id].to<JsonObject>();
    node["state"] = health_label(n.state);
    node["label"] = n.label;
    node["position"] = n.position;
    node["reason"] = n.reason;
    if (n.has_value) {
      node["value"] = round((double)n.latest_value * 100.0) / 100.0;
    } else {
      node["value"] = nullptr;
    }
  }

  JsonObject summary = root["sensor_health_summary"].to<JsonObject>();
  summary["healthy"] = reliability.healthy;
  summary["suspicious"] = reliability.suspicious;
  summary["failed"] = reliability.failed;

  JsonObject risk_obj = root["risk"].to<JsonObject>();
  risk_obj["status"] = risk_label(risk.state);
  risk_obj["code"] = risk.code;
  risk_obj["reason"] = risk.reason;
  risk_obj["action"] = risk.action;
  risk_obj["affected"] = risk.affected;
  put_float(risk_obj, "delta_c", risk.delta_c, 2);
  put_float(risk_obj, "internal_rh", risk.internal_rh, 1);

  JsonObject fan_obj = root["fan"].to<JsonObject>();
  fan_obj["commanded_state"] = fan.commanded_on ? "ON" : "OFF";
  fan_obj["mode"] = fan.mode;
  fan_obj["reason"] = fan.reason;
  fan_obj["runtime_s"] = fan.current_runtime_s;
  fan_obj["total_runtime_s"] = fan.total_runtime_s;
  fan_obj["cycles"] = fan.cycles;
  fan_obj["locked_out"] = fan.locked_out;
  fan_obj["last_shutdown_reason"] =
      fan.last_shutdown_valid ? fan.last_shutdown_reason : "";

  JsonObject cond = fan_obj["conditions"].to<JsonObject>();
  cond["data_ok"] = fan.conditions.data_ok;
  cond["need_ventilation"] = fan.conditions.need_ventilation;
  cond["external_air_suitable"] = fan.conditions.external_air_suitable;
  cond["block_reason"] = fan.conditions.block_reason;
  put_float(cond, "internal_temp", fan.conditions.internal_temp, 2);
  put_float(cond, "internal_rh", fan.conditions.internal_rh, 1);
  put_float(cond, "external_temp", fan.conditions.external_temp, 1);
  put_float(cond, "external_rh", fan.conditions.external_rh, 1);
  put_float(cond, "ah_internal_g_m3", fan.conditions.absolute_humidity_internal, 2);
  put_float(cond, "ah_external_g_m3", fan.conditions.absolute_humidity_external, 2);
  put_float(cond, "dew_point_external_c", fan.conditions.dew_point_external, 2);
  put_float(cond, "coldest_grain_c", fan.conditions.coldest_grain_c, 2);

  JsonObject ultrasonic = root["ultrasonic"].to<JsonObject>();
  ultrasonic["enabled"] = snap.ultrasonic_enabled;
  ultrasonic["available"] = snap.distance_cm.valid;
  if (snap.ultrasonic_enabled && snap.distance_cm.valid) {
    ultrasonic["distance_cm"] = round((double)snap.distance_cm.value * 10.0) / 10.0;
  } else {
    ultrasonic["distance_cm"] = nullptr;
  }
  if (snap.ultrasonic_enabled && snap.fill_percent.valid) {
    ultrasonic["fill_percent"] = round((double)snap.fill_percent.value * 10.0) / 10.0;
  } else {
    ultrasonic["fill_percent"] = nullptr;
  }

  String out;
  serializeJson(doc, out);
  return out;
}

bool CommunicationManager::post_payload(const SensorSnapshot& snap,
                                        const ReliabilityReport& reliability,
                                        const RiskReport& risk,
                                        const FanStatus& fan, uint32_t now_ms) {
  String payload = build_payload(snap, reliability, risk, fan, now_ms);

  String url = "http://";
  url += BACKEND_HOST;
  url += ":";
  url += String(BACKEND_PORT);
  url += BACKEND_PATH;

  WiFiClient client;
  HTTPClient http;
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setConnectTimeout(HTTP_TIMEOUT_MS);

  if (!http.begin(client, url)) {
    last_error_ = "HTTP begin failed for " + url;
    Serial.println("[http] " + last_error_);
    return false;
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-GrainSafe-Device", GRAINSAFE_DEVICE_ID);
  http.addHeader("X-GrainSafe-Token", GRAINSAFE_DEVICE_TOKEN);

  int code = http.POST(payload);
  last_status_code_ = code;
  bool ok = (code >= 200 && code < 300);

  if (ok) {
    Serial.printf("[http] POST %s -> %d (%u bytes)\n", url.c_str(), code,
                  (unsigned)payload.length());
  } else if (code > 0) {
    last_error_ = "Backend returned HTTP " + String(code) + ": " + http.getString();
    Serial.println("[http] " + last_error_);
  } else {
    last_error_ = "Connection failed (" + HTTPClient::errorToString(code) +
                  "). Check BACKEND_HOST and that Flask is listening on 0.0.0.0.";
    Serial.println("[http] " + last_error_);
  }

  http.end();
  return ok;
}

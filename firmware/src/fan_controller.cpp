/*
 * GRAINSAFE — fan_controller.cpp
 * ---------------------------------------------------------------------------
 * Environmental maths and the ventilation interlock state machine.
 *
 * Magnus formula (Alduchov & Eskridge 1996 coefficients, valid -40..50 C):
 *   es(T)   = 610.94 * exp(17.625 * T / (T + 243.04))        [Pa]
 *   AH(T,RH)= 216.7 * (RH / 100) * (es(T)/100) / (T + 273.15) [g/m3]
 *             The 216.7 coefficient is only valid with es in hPa, so the
 *             Pa result is divided by 100. Sanity check: 25 C / 50 %RH
 *             gives 11.5 g/m3.
 *   alpha   = ln(RH/100) + 17.625*T/(243.04+T)
 *   Td      = 243.04 * alpha / (17.625 - alpha)               [C]
 * Inputs are validated: RH outside 0..100 % or non-finite values return NAN
 * instead of a plausible-looking number.
 * ---------------------------------------------------------------------------
 */
#include "fan_controller.h"
#include <math.h>

/* --------------------------- Physical helpers ---------------------------- */

float FanController::saturation_vapour_pressure_pa(float temp_c) {
  if (!isfinite(temp_c) || temp_c < -40.0f || temp_c > 60.0f) return NAN;
  return 610.94f * expf(17.625f * temp_c / (temp_c + 243.04f));
}

float FanController::absolute_humidity_g_m3(float temp_c, float rh) {
  if (!isfinite(temp_c) || !isfinite(rh)) return NAN;
  if (rh < 0.0f || rh > 100.0f) return NAN;
  float es_hpa = saturation_vapour_pressure_pa(temp_c) / 100.0f;
  if (!isfinite(es_hpa)) return NAN;
  return 216.7f * (rh / 100.0f) * es_hpa / (temp_c + 273.15f);
}

float FanController::dew_point_c(float temp_c, float rh) {
  if (!isfinite(temp_c) || !isfinite(rh)) return NAN;
  if (rh <= 0.0f || rh > 100.0f) return NAN;
  float alpha = logf(rh / 100.0f) + 17.625f * temp_c / (243.04f + temp_c);
  float denom = 17.625f - alpha;
  if (fabsf(denom) < 1e-6f) return NAN;
  return 243.04f * alpha / denom;
}

/* ------------------------------- Output ---------------------------------- */

void FanController::set_output(bool on) {
  int duty = 0;
  if (on) {
    duty = (255 * FAN_PWM_PERCENT) / 100;
    if (duty <= 0) duty = 1;
  }
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(PIN_FAN_CONTROL, duty);
#else
  ledcWrite(0, duty);
#endif
}

void FanController::begin(uint32_t now_ms) {
  pinMode(PIN_FAN_CONTROL, OUTPUT);
  digitalWrite(PIN_FAN_CONTROL, LOW);

  /* PWM channel 0, 25 kHz (above audible), 8-bit resolution. */
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcAttach(PIN_FAN_CONTROL, 25000, 8);
#else
  ledcSetup(0, 25000, 8);
  ledcAttachPin(PIN_FAN_CONTROL, 0);
#endif

  status_ = FanStatus();
  preferences_.begin("grainsafe", false);
  String saved_mode = preferences_.getString("fan_mode", FAN_TOPIC_AUTOMATIC);
  status_.mode = (saved_mode == "OFF" || saved_mode == "MANUAL") ? saved_mode : FAN_TOPIC_AUTOMATIC;
  status_.commanded_on = false;
  status_.reason = "Startup: fan off by default";
  status_.event_count = 0;
  set_output(false);

  initialised_ = true;
  last_update_ms_ = now_ms;
  status_.last_off_ms = now_ms;
  status_.last_off_valid = true;
  on_since_ms_ = 0;
  persistence_counter_ = 0;
  need_latched_ = false;
  manual_requested_on_ = false;

  record_event(now_ms, false, "OFF", "Controller boot: fan commanded OFF by default.");
}

void FanController::record_event(uint32_t now_ms, bool commanded_on,
                                 const char* trigger, const String& reason) {
  /* Keep the newest FAN_EVENT_LOG_SIZE events, oldest first. */
  if (status_.event_count >= FAN_EVENT_LOG_SIZE) {
    for (uint8_t i = 1; i < FAN_EVENT_LOG_SIZE; i++) {
      status_.events[i - 1] = status_.events[i];
    }
    status_.event_count = FAN_EVENT_LOG_SIZE - 1;
  }
  FanEvent& e = status_.events[status_.event_count++];
  e.timestamp_ms = now_ms;
  e.commanded_on = commanded_on;
  e.trigger = trigger;
  e.reason = reason;
}

void FanController::apply(bool on, const char* trigger, const String& reason,
                          uint32_t now_ms) {
  bool was_on = status_.commanded_on;

  status_.commanded_on = on;
  status_.reason = reason;

  if (on && !was_on) {
    on_since_ms_ = now_ms;
    status_.current_runtime_s = 0;
    status_.cycles++;
    status_.last_on_ms = now_ms;
    status_.last_on_valid = true;
    set_output(true);
    record_event(now_ms, true, "ON", reason);
    Serial.printf("[fan] ON: %s\n", reason.c_str());
  } else if (!on && was_on) {
    status_.last_off_ms = now_ms;
    status_.last_off_valid = true;
    status_.last_shutdown_reason = reason;
    status_.last_shutdown_valid = true;
    status_.current_runtime_s = 0;
    set_output(false);
    record_event(now_ms, false, "OFF", reason);
    Serial.printf("[fan] OFF: %s\n", reason.c_str());
  }
}

/* ------------------------------- update ---------------------------------- */

void FanController::update(const SensorSnapshot& snap,
                           const ReliabilityReport& reliability,
                           uint32_t now_ms) {
  if (!initialised_) {
    begin(now_ms);
  }

  /* Accumulate commanded runtime (commanded, not measured airflow). */
  if (last_update_ms_ != 0 && now_ms > last_update_ms_) {
    uint32_t delta_s = (now_ms - last_update_ms_) / 1000UL;
    if (status_.commanded_on) {
      status_.current_runtime_s += delta_s;
      status_.total_runtime_s += delta_s;
    }
  }
  last_update_ms_ = now_ms;

  VentilationConditions& c = status_.conditions;

  /* -------------------- Gather inputs, validate them ------------------- */
  const bool bme_ok = snap.bme_humidity.valid &&
                      (now_ms - snap.bme_humidity.updated_ms <= FAN_DATA_STALE_MS);
  const bool dht_in_ok = snap.dht_internal_humidity.valid &&
                         (now_ms - snap.dht_internal_humidity.updated_ms <= FAN_DATA_STALE_MS);

  c.internal_rh = NAN;
  c.internal_temp = NAN;
  c.internal_rh_source_temp = NAN;
  if (bme_ok) {
    c.internal_rh = snap.bme_humidity.value;
    c.internal_rh_source_temp = snap.bme_temp.valid ? snap.bme_temp.value : NAN;
    c.internal_temp = c.internal_rh_source_temp;
  } else if (dht_in_ok) {
    c.internal_rh = snap.dht_internal_humidity.value;
    c.internal_rh_source_temp = snap.dht_internal_temp.valid ? snap.dht_internal_temp.value : NAN;
    c.internal_temp = c.internal_rh_source_temp;
  }

  const bool ext_ok = snap.dht_external_humidity.valid && snap.dht_external_temp.valid &&
                      (now_ms - snap.dht_external_humidity.updated_ms <= FAN_DATA_STALE_MS) &&
                      (now_ms - snap.dht_external_temp.updated_ms <= FAN_DATA_STALE_MS);
  c.external_rh = ext_ok ? snap.dht_external_humidity.value : NAN;
  c.external_temp = ext_ok ? snap.dht_external_temp.value : NAN;

  /* Coldest grain temperature - the condensing surface in the worst case. */
  float coldest = NAN;
  for (uint8_t z = 0; z < GRAIN_ZONE_COUNT; z++) {
    const Reading& r = snap.zones[z].reading;
    if (r.valid && (now_ms - r.updated_ms <= FAN_DATA_STALE_MS)) {
      if (isnan(coldest) || r.value < coldest) coldest = r.value;
    }
  }
  c.coldest_grain_c = coldest;

  /* -------------------------- Data validity ---------------------------- */
  String data_problem = "";
  if (isnan(c.internal_rh) || isnan(c.internal_temp)) {
    data_problem += "internal humidity/temperature unavailable; ";
  }
  if (isnan(c.external_rh) || isnan(c.external_temp)) {
    data_problem += "external air sensor unavailable; ";
  }
  if (isnan(coldest)) {
    data_problem += "no valid grain probe for the dew-point check; ";
  }

  c.data_ok = data_problem.length() == 0;
  c.absolute_humidity_internal = NAN;
  c.absolute_humidity_external = NAN;
  c.dew_point_external = NAN;

  if (c.data_ok) {
    c.absolute_humidity_internal = absolute_humidity_g_m3(c.internal_temp, c.internal_rh);
    c.absolute_humidity_external = absolute_humidity_g_m3(c.external_temp, c.external_rh);
    c.dew_point_external = dew_point_c(c.external_temp, c.external_rh);
    if (isnan(c.absolute_humidity_internal) || isnan(c.absolute_humidity_external) ||
        isnan(c.dew_point_external)) {
      c.data_ok = false;
      data_problem += "environmental calculation rejected the values; ";
    }
  }

  /* --------------------------- Lockout branch -------------------------- */
  if (!c.data_ok) {
    c.need_ventilation = false;
    c.external_air_suitable = false;
    c.block_reason = "Sensor data invalid or stale";
    status_.locked_out = true;
    persistence_counter_ = 0;
    need_latched_ = false;
    if (status_.commanded_on) {
      String reason = "LOCKOUT: fan stopped because required data is invalid (" +
                      String(data_problem) + ").";
      apply(false, "LOCKOUT", reason, now_ms);
    } else {
      status_.reason = "Held OFF: required sensor data invalid (" + String(data_problem) + ")";
    }
    return;
  }
  status_.locked_out = false;

  /* ------------------- Need ventilation with hysteresis ---------------- */
  bool request = c.internal_rh >= FAN_RH_TRIGGER_PCT;
  if (status_.commanded_on) {
    /* Stay on until the internal RH falls clearly below the trigger. */
    request = c.internal_rh > (FAN_RH_TRIGGER_PCT - FAN_RH_HYSTERESIS_PCT);
  }
  c.need_ventilation = request;

  /* ------------------- External air suitability checks ----------------- */
  bool ah_delta_ok = (c.absolute_humidity_external <
                      c.absolute_humidity_internal - FAN_MIN_AH_DELTA_G_M3);
  bool dew_ok = (c.dew_point_external < (c.coldest_grain_c - FAN_DEWPOINT_MARGIN_C));

  c.external_air_suitable = ah_delta_ok && dew_ok;
  if (c.external_air_suitable) {
    c.block_reason = "";
  } else if (!ah_delta_ok && !dew_ok) {
    c.block_reason = "External air is too humid and its dew point is too close "
                     "to the grain temperature";
  } else if (!ah_delta_ok) {
    c.block_reason = "External absolute humidity is not sufficiently lower than internal";
  } else {
    c.block_reason = "External dew point is too close to the coldest grain temperature";
  }

  /* Remote commands select policy only; environmental and timing interlocks
   * remain local and mandatory. OFF and manual OFF take effect immediately. */
  if (status_.mode == "OFF") {
    persistence_counter_ = 0;
    if (status_.commanded_on) apply(false, "OFF", "OFF mode: fan forcibly disabled.", now_ms);
    else status_.reason = "OFF mode: automatic activation disabled.";
    return;
  }
  if (status_.mode == "MANUAL") {
    persistence_counter_ = 0;
    if (!manual_requested_on_) {
      if (status_.commanded_on) apply(false, "OFF", "Manual OFF request.", now_ms);
      else status_.reason = "Manual mode: fan commanded OFF.";
      return;
    }
    if (!c.need_ventilation) {
      /* Manual ON is an operator request; humidity demand is not its safety
       * interlock. Suitability, valid sensors, lockout and runtime limits are. */
    }
    if (!c.external_air_suitable) {
      if (status_.commanded_on) apply(false, "BLOCKED", "Manual ON stopped: " + c.block_reason, now_ms);
      else status_.reason = "Manual ON blocked: " + c.block_reason;
      return;
    }
    if (status_.last_off_valid && (now_ms - status_.last_off_ms) < FAN_MIN_OFF_MS) {
      status_.reason = "Manual ON blocked: minimum OFF time has not elapsed.";
      return;
    }
    if (!status_.commanded_on) apply(true, "ON", "Manual ON accepted: ESP32 safety interlocks passed.", now_ms);
    if (status_.current_runtime_s >= FAN_MAX_ON_MS / 1000UL) {
      manual_requested_on_ = false;
      apply(false, "OFF", "Maximum continuous runtime reached.", now_ms);
    }
    return;
  }

  /* ----------------------------- State machine ------------------------- */
  if (status_.commanded_on) {
    /* 1. Maximum continuous runtime guard. */
    if (status_.current_runtime_s >= (FAN_MAX_ON_MS / 1000UL)) {
      apply(false, "OFF",
            "Maximum continuous runtime reached (" +
                String(FAN_MAX_ON_MS / 60000UL) +
                " min). Cooling-off period started to avoid over-drying.",
            now_ms);
      persistence_counter_ = 0;
      return;
    }
    /* 2. Conditions no longer require ventilation. */
    if (!request) {
      apply(false, "OFF",
            "Internal relative humidity fell to " + String(c.internal_rh, 1) +
                " %RH (hysteresis band reached).",
            now_ms);
      persistence_counter_ = 0;
      return;
    }
    /* 3. External air became unsuitable while running. */
    if (!c.external_air_suitable) {
      apply(false, "BLOCKED", "Stopped: " + c.block_reason + ".", now_ms);
      persistence_counter_ = 0;
      return;
    }
    status_.reason = "Ventilating: internal " + String(c.internal_rh, 1) +
                     " %RH, external " + String(c.absolute_humidity_external, 1) +
                     " g/m3 vs internal " +
                     String(c.absolute_humidity_internal, 1) + " g/m3.";
    return;
  }

  /* Fan is OFF */
  if (!request) {
    persistence_counter_ = 0;
    status_.reason = "Ventilation not required: internal " +
                     String(c.internal_rh, 1) + " %RH is below the " +
                     String(FAN_RH_TRIGGER_PCT, 0) + " %RH trigger.";
    return;
  }

  if (!c.external_air_suitable) {
    persistence_counter_ = 0;
    status_.reason = "Held OFF: " + c.block_reason + ".";
    return;
  }

  /* Minimum OFF time between cycles (cycle protection). */
  if (status_.last_off_valid &&
      (now_ms - status_.last_off_ms) < FAN_MIN_OFF_MS) {
    uint32_t remaining_s = (FAN_MIN_OFF_MS - (now_ms - status_.last_off_ms)) / 1000UL;
    status_.reason = "Held OFF: minimum off-time not elapsed (" +
                     String(remaining_s) + " s remaining).";
    return;
  }

  /* Persistence: require the conditions to hold for several samples. */
  if (persistence_counter_ < FAN_PERSISTENCE_SAMPLES) {
    persistence_counter_++;
  }
  if (persistence_counter_ < FAN_PERSISTENCE_SAMPLES) {
    status_.reason = "Confirming conditions (" + String(persistence_counter_) +
                     "/" + String(FAN_PERSISTENCE_SAMPLES) +
                     " samples) before starting.";
    return;
  }

  String reason = "Ventilating: internal " + String(c.internal_rh, 1) +
                  " %RH above trigger, external air drier (" +
                  String(c.absolute_humidity_external, 1) + " vs " +
                  String(c.absolute_humidity_internal, 1) + " g/m3) and dew point " +
                  String(c.dew_point_external, 1) + " C below coldest grain " +
                  String(c.coldest_grain_c, 1) + " C.";
  apply(true, "ON", reason, now_ms);
  persistence_counter_ = 0;
}

bool FanController::apply_remote_command(const String& mode, const String& requested_state,
                                         uint32_t now_ms, String& result_reason) {
  if ((mode != "AUTO" && mode != "MANUAL" && mode != "OFF") ||
      (requested_state != "ON" && requested_state != "OFF")) {
    result_reason = "Invalid mode or requested state.";
    return false;
  }
  status_.mode = mode;
  if (mode == "OFF") {
    manual_requested_on_ = false;
    persistence_counter_ = 0;
    if (status_.commanded_on) apply(false, "OFF", "OFF mode: fan forcibly disabled.", now_ms);
    status_.reason = "OFF mode requested; output forced OFF.";
  } else if (mode == "AUTO") {
    manual_requested_on_ = false;
    persistence_counter_ = 0;
    result_reason = "AUTO mode accepted; local safety controller has authority.";
    status_.reason = result_reason;
  } else {
    manual_requested_on_ = false;
    if (requested_state == "ON") {
      if (!status_.conditions.data_ok) {
        result_reason = "Manual ON rejected: required sensor readings are missing or stale.";
        status_.reason = result_reason;
        return false;
      }
      if (!status_.conditions.external_air_suitable) {
        result_reason = "Manual ON rejected: " + status_.conditions.block_reason;
        status_.reason = result_reason;
        return false;
      }
      if (status_.last_off_valid && (now_ms - status_.last_off_ms) < FAN_MIN_OFF_MS) {
        result_reason = "Manual ON rejected: minimum OFF time has not elapsed.";
        status_.reason = result_reason;
        return false;
      }
    }
    manual_requested_on_ = requested_state == "ON";
    if (!manual_requested_on_) {
      persistence_counter_ = 0;
      if (status_.commanded_on) apply(false, "OFF", "Manual OFF request.", now_ms);
      status_.reason = "Manual OFF accepted.";
    } else {
      result_reason = "Manual ON request received; pending local safety checks.";
      status_.reason = result_reason;
    }
  }
  preferences_.putString("fan_mode", mode);
  return true;
}

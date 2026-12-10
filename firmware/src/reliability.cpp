/*
 * GRAINSAFE — reliability.cpp
 * ---------------------------------------------------------------------------
 * Full reliability assessment: bus presence, invalid values, staleness,
 * address verification, supported stuck-value detection, and co-located
 * cross-sensor comparison with the BME680.
 *
 * Wording is deliberately careful: a disagreement does not mean "the BME680
 * is right and the DHT11 is wrong". It means "independent verification is
 * required".
 * ---------------------------------------------------------------------------
 */
#include "reliability.h"
#include <math.h>

const char* health_label(HealthState state) {
  switch (state) {
    case HEALTH_HEALTHY:    return "HEALTHY";
    case HEALTH_SUSPICIOUS: return "SUSPICIOUS";
    case HEALTH_FAILED:     return "FAILED";
    default:                return "UNKNOWN";
  }
}

namespace {

const char* kZoneId[GRAIN_ZONE_COUNT] = {"ds18b20_upper", "ds18b20_middle",
                                         "ds18b20_lower"};

String format_age(uint32_t ms) {
  char buf[32];
  if (ms < 1000UL) {
    snprintf(buf, sizeof(buf), "%lu ms", (unsigned long)ms);
  } else {
    snprintf(buf, sizeof(buf), "%lu s", (unsigned long)(ms / 1000UL));
  }
  return String(buf);
}

}  // namespace

void ReliabilityEngine::begin(uint32_t now_ms) {
  (void)now_ms;
  for (uint8_t z = 0; z < GRAIN_ZONE_COUNT; z++) {
    zone_hist_[z].count = 0;
    zone_hist_[z].last_ms = 0;
  }
  temp_disagreement_streak_ = 0;
  rh_disagreement_streak_ = 0;
}

/* ------------------------------------------------------------------------- */
/* Stuck-value evidence                                                      */
/* ------------------------------------------------------------------------- */
/*
 * A probe is only "possibly stuck" when BOTH are true:
 *   1. its own readings have not moved beyond +-0.05 C for N samples, and
 *   2. the mean of the OTHER responding probes moved by more than 0.8 C
 *      over the same window.
 * That way a genuinely stable layer is not flagged, but a frozen conversion
 * inside a changing crate is.
 */
bool ReliabilityEngine::detect_stuck(uint8_t zone, float* reference_delta,
                                     float* current_value) {
  ZoneHistory& h = zone_hist_[zone];
  if (h.count < RELIABILITY_STUCK_WINDOW) return false;

  float lo = h.values[0], hi = h.values[0];
  for (uint8_t i = 1; i < h.count; i++) {
    if (h.values[i] < lo) lo = h.values[i];
    if (h.values[i] > hi) hi = h.values[i];
  }
  if (hi - lo > RELIABILITY_STUCK_SELF_BAND_C) return false;

  /* Reference = other valid zones at the same moment. */
  float ref_first = 0.0f, ref_last = 0.0f;
  uint8_t ref_n = 0;
  for (uint8_t other = 0; other < GRAIN_ZONE_COUNT; other++) {
    if (other == zone) continue;
    ZoneHistory& oh = zone_hist_[other];
    if (oh.count < RELIABILITY_STUCK_WINDOW) continue;
    ref_first += oh.values[0];
    ref_last += oh.values[oh.count - 1];
    ref_n++;
  }
  if (ref_n == 0) return false;

  float delta = fabsf((ref_last / ref_n) - (ref_first / ref_n));
  *reference_delta = delta;
  *current_value = h.values[h.count - 1];
  return delta >= RELIABILITY_STUCK_REF_DELTA_C;
}

void ReliabilityEngine::push_history(uint8_t zone, float value, uint32_t now_ms) {
  ZoneHistory& h = zone_hist_[zone];
  if (!isfinite(value)) return;
  if (h.count < RELIABILITY_STUCK_WINDOW) {
    h.values[h.count++] = value;
  } else {
    for (uint8_t i = 1; i < RELIABILITY_STUCK_WINDOW; i++) {
      h.values[i - 1] = h.values[i];
    }
    h.values[RELIABILITY_STUCK_WINDOW - 1] = value;
  }
  h.last_ms = now_ms;
}

/* ------------------------------------------------------------------------- */
/* evaluate()                                                                */
/* ------------------------------------------------------------------------- */

ReliabilityReport ReliabilityEngine::evaluate(const SensorSnapshot& snap,
                                              uint32_t now) {
  ReliabilityReport report;
  report.evaluated_ms = now;

  auto add = [&report](const char* id, const char* label, const char* position,
                       HealthState state, const String& reason, float value,
                       bool has_value, uint32_t last_ok) {
    if (report.count >= RELIABILITY_MAX_NODES) return;
    SensorHealth& node = report.nodes[report.count++];
    node.sensor_id = id;
    node.label = label;
    node.position = position;
    node.state = state;
    node.reason = reason;
    node.latest_value = value;
    node.has_value = has_value;
    node.last_ok_ms = last_ok;
  };

  /* ---------------------- DS18B20 (three zones) ------------------------- */
  for (uint8_t z = 0; z < GRAIN_ZONE_COUNT; z++) {
    const ZoneSensor& zone = snap.zones[z];
    const Reading& r = zone.reading;

    if (r.valid && r.updated_ms != zone_hist_[z].last_ms) {
      push_history(z, r.value, r.updated_ms);
    }

    HealthState state = HEALTH_HEALTHY;
    String reason;

    if (!zone.address_string.length() || (!zone.present && !r.ever_valid)) {
      state = HEALTH_FAILED;
      reason = String("No DS18B20 responding. Check VCC/GND/DATA and the 4.7k "
                      "pull-up to 3.3 V on GPIO4.");
    } else if (!zone.present) {
      state = HEALTH_FAILED;
      reason = String("Probe ") + zone.address_string +
               " disappeared from the OneWire bus.";
    } else if (r.consecutive_failures >= RELIABILITY_FAIL_THRESHOLD) {
      state = HEALTH_FAILED;
      reason = String("Communication failure: ") +
               String(r.consecutive_failures) +
               " consecutive invalid conversions. Last valid reading: " +
               (r.ever_valid ? String(r.value, 2) + " C" : String("none")) + ".";
    } else if (!r.valid && !r.ever_valid) {
      state = HEALTH_SUSPICIOUS;
      reason = String("Waiting for the first valid conversion (wiring or power "
                      "cycle issue if this persists).");
    } else if (!r.valid) {
      state = HEALTH_SUSPICIOUS;
      reason = String("Most recent conversion was invalid (raw -127 C or 85 C "
                      "power-on default). Using last known value from ") +
               format_age(now - r.updated_ms) + " ago.";
    } else if (now - r.updated_ms > RELIABILITY_STALE_MS) {
      state = HEALTH_SUSPICIOUS;
      reason = String("Stale reading: no update for ") +
               format_age(now - r.updated_ms) + ".";
    }

    if (state != HEALTH_FAILED && !zone.address_verified) {
      state = HEALTH_SUSPICIOUS;
      reason = String("Address not configured: position assumed by discovery "
                      "order. Run the identification procedure and set the "
                      "address in config.h.");
    }

    if (state != HEALTH_FAILED) {
      float ref_delta = 0.0f, current = 0.0f;
      if (detect_stuck(z, &ref_delta, &current)) {
        state = HEALTH_SUSPICIOUS;
        char buf[220];
        snprintf(buf, sizeof(buf),
                 "Possible stuck value: reading pinned at %.2f C for %u samples "
                 "while the other probes moved %.2f C. Verify with a reference "
                 "thermometer before trusting this zone.",
                 current, RELIABILITY_STUCK_WINDOW, ref_delta);
        reason = String(buf);
      }
    }

    add(kZoneId[z], zone_label(z), zone_label(z), state, reason, r.value,
        r.ever_valid, r.updated_ms);

    switch (state) {
      case HEALTH_HEALTHY: report.healthy++; break;
      case HEALTH_SUSPICIOUS: report.suspicious++; break;
      case HEALTH_FAILED: report.failed++; break;
    }
  }

  /* ---------------------------- BME680 ---------------------------------- */
  {
    const Reading& t = snap.bme_temp;
    HealthState state = HEALTH_HEALTHY;
    String reason;

    bool gas_invalid = !snap.bme_gas.valid;
    bool humidity_invalid = !snap.bme_humidity.valid;

    if (!snap.bme_present) {
      state = HEALTH_FAILED;
      reason = String("BME680 not initialising on I2C (0x76/0x77). Check SDA "
                      "GPIO21, SCL GPIO22, 3.3 V and GND.");
    } else if (t.consecutive_failures >= RELIABILITY_FAIL_THRESHOLD) {
      state = HEALTH_FAILED;
      reason = String("BME680 communication lost: repeated failed reads.");
    } else if (!t.valid && t.ever_valid) {
      state = HEALTH_SUSPICIOUS;
      reason = String("BME680 temperature invalid on the last read (NaN or out "
                      "of range).");
    } else if (!t.ever_valid) {
      state = HEALTH_SUSPICIOUS;
      reason = String("No valid BME680 reading yet - warm-up or wiring issue.");
    } else if (now - t.updated_ms > RELIABILITY_STALE_MS) {
      state = HEALTH_SUSPICIOUS;
      reason = String("Stale BME680 data: no update for ") +
               format_age(now - t.updated_ms) + ".";
    }

    if (state != HEALTH_FAILED && humidity_invalid) {
      state = HEALTH_SUSPICIOUS;
      reason = String("BME680 humidity outside 0-100 %RH or missing.");
    }
    if (state != HEALTH_FAILED && gas_invalid) {
      state = HEALTH_SUSPICIOUS;
      reason = String("BME680 gas resistance invalid (heater warming up or "
                      "sensor out of range). Gas data is an experimental "
                      "environmental signal only.");
    }

    add("bme680_internal", "BME680 (internal)", "internal", state, reason,
        t.value, t.ever_valid, t.updated_ms);
    switch (state) {
      case HEALTH_HEALTHY: report.healthy++; break;
      case HEALTH_SUSPICIOUS: report.suspicious++; break;
      case HEALTH_FAILED: report.failed++; break;
    }
  }

  /* ------------------- DHT11 internal + external ------------------------ */
  {
    struct DhtSpec {
      bool present;
      const char* id;
      const char* label;
      const char* position;
      const Reading* temp;
      const Reading* rh;
    } specs[2] = {
        {snap.dht_internal_present, "dht11_internal", "DHT11 (internal)",
         "internal", &snap.dht_internal_temp, &snap.dht_internal_humidity},
        {snap.dht_external_present, "dht11_external", "DHT11 (external)",
         "external", &snap.dht_external_temp, &snap.dht_external_humidity},
    };

    for (uint8_t i = 0; i < 2; i++) {
      const DhtSpec& s = specs[i];
      HealthState state = HEALTH_HEALTHY;
      String reason;

      bool both_failed = s.temp->consecutive_failures >= RELIABILITY_FAIL_THRESHOLD &&
                         s.rh->consecutive_failures >= RELIABILITY_FAIL_THRESHOLD;

      if (!s.present || both_failed) {
        state = HEALTH_FAILED;
        reason = String("No valid DHT11 response (NaN readings). Check DATA "
                        "pull-up, 3.3 V supply and the 1-read-per-second limit.");
      } else if (!s.temp->valid || !s.rh->valid) {
        state = HEALTH_SUSPICIOUS;
        reason = String("Intermittent DHT11 read: one or both values invalid on "
                        "the last attempt (checksum or timing error).");
      } else if (now - s.rh->updated_ms > RELIABILITY_STALE_MS) {
        state = HEALTH_SUSPICIOUS;
        reason = String("Stale DHT11 data: no update for ") +
                 format_age(now - s.rh->updated_ms) + ".";
      }

      add(s.id, s.label, s.position, state, reason, s.rh->value, s.rh->ever_valid,
          s.rh->updated_ms);
      switch (state) {
        case HEALTH_HEALTHY: report.healthy++; break;
        case HEALTH_SUSPICIOUS: report.suspicious++; break;
        case HEALTH_FAILED: report.failed++; break;
      }
    }
  }

  /* ---------------- Co-located cross-sensor comparison ------------------ */
  /*
   * Only the INTERNAL DHT11 is compared with the BME680: they sit in the same
   * air. The external DHT11 measures outside air and must never be used to
   * validate the internal BME680.
   */
  const Reading& bme_t = snap.bme_temp;
  const Reading& bme_rh = snap.bme_humidity;
  const Reading& dht_t = snap.dht_internal_temp;
  const Reading& dht_rh = snap.dht_internal_humidity;

  bool comparable = bme_t.valid && bme_rh.valid && dht_t.valid && dht_rh.valid &&
                    (now - bme_t.updated_ms < RELIABILITY_STALE_MS) &&
                    (now - dht_t.updated_ms < RELIABILITY_STALE_MS);

  if (comparable) {
    float t_diff = fabsf(bme_t.value - dht_t.value);
    float rh_diff = fabsf(bme_rh.value - dht_rh.value);
    last_temp_diff_ = t_diff;
    last_rh_diff_ = rh_diff;

    if (t_diff > RELIABILITY_TEMP_DISAGREE_C) {
      if (temp_disagreement_streak_ < 255) temp_disagreement_streak_++;
    } else {
      temp_disagreement_streak_ = 0;
    }
    if (rh_diff > RELIABILITY_RH_DISAGREE_PCT) {
      if (rh_disagreement_streak_ < 255) rh_disagreement_streak_++;
    } else {
      rh_disagreement_streak_ = 0;
    }

    /* Upgrade both nodes to SUSPICIOUS - neither sensor is declared wrong. */
    if (temp_disagreement_streak_ >= RELIABILITY_DISAGREE_SAMPLES) {
      char buf[260];
      snprintf(buf, sizeof(buf),
               "%s: BME680 %.1f C vs DHT11 %.1f C (%.1f C apart, tolerance "
               "%.1f C) on %u consecutive readings. Compare both against a "
               "reference thermometer.",
               SENSOR_DISAGREEMENT_TEXT, bme_t.value, dht_t.value, t_diff,
               RELIABILITY_TEMP_DISAGREE_C, temp_disagreement_streak_);
      for (uint8_t i = 0; i < report.count; i++) {
        if (report.nodes[i].sensor_id == "bme680_internal" ||
            report.nodes[i].sensor_id == "dht11_internal") {
          if (report.nodes[i].state == HEALTH_HEALTHY) {
            report.nodes[i].state = HEALTH_SUSPICIOUS;
            report.nodes[i].reason = String(buf);
          }
        }
      }
    }

    if (rh_disagreement_streak_ >= RELIABILITY_DISAGREE_SAMPLES) {
      char buf[280];
      snprintf(buf, sizeof(buf),
               "%s: BME680 %.1f %%RH vs DHT11 %.1f %%RH (%.1f %% apart, "
               "tolerance %.1f %%) on %u consecutive readings. Verify with a "
               "reference hygrometer; do not assume either sensor is correct.",
               SENSOR_DISAGREEMENT_TEXT, bme_rh.value, dht_rh.value, rh_diff,
               RELIABILITY_RH_DISAGREE_PCT, rh_disagreement_streak_);
      for (uint8_t i = 0; i < report.count; i++) {
        if (report.nodes[i].sensor_id == "bme680_internal" ||
            report.nodes[i].sensor_id == "dht11_internal") {
          if (report.nodes[i].state != HEALTH_FAILED) {
            report.nodes[i].state = HEALTH_SUSPICIOUS;
            report.nodes[i].reason = String(buf);
          }
        }
      }
    }
  } else {
    /* Cannot compare: no streak should survive missing data. */
    temp_disagreement_streak_ = 0;
    rh_disagreement_streak_ = 0;
  }

  /* -------------------- Optional ultrasonic sensor ---------------------- */
  if (snap.ultrasonic_enabled) {
    HealthState state = HEALTH_HEALTHY;
    String reason;
    const Reading& d = snap.distance_cm;
    if (!d.ever_valid) {
      state = HEALTH_FAILED;
      reason = String("HC-SR04 gave no echo. Check 5 V supply, TRIG GPIO26 and "
                      "the 1k/2k divider on ECHO to GPIO27.");
    } else if (!d.valid) {
      state = HEALTH_SUSPICIOUS;
      reason = String("Ultrasonic reading invalid (out of range or timeout). "
                      "Irregular grain surfaces can scatter the echo.");
    } else if (now - d.updated_ms > RELIABILITY_STALE_MS) {
      state = HEALTH_SUSPICIOUS;
      reason = String("Stale ultrasonic reading: no update for ") +
               format_age(now - d.updated_ms) + ".";
    }
    add("ultrasonic", "HC-SR04 (grain level)", "top", state, reason, d.value,
        d.ever_valid, d.updated_ms);
    switch (state) {
      case HEALTH_HEALTHY: report.healthy++; break;
      case HEALTH_SUSPICIOUS: report.suspicious++; break;
      case HEALTH_FAILED: report.failed++; break;
    }
  }

  /* ---- Recompute counters after cross-sensor upgrades and summarise ---- */
  report.healthy = 0;
  report.suspicious = 0;
  report.failed = 0;
  for (uint8_t i = 0; i < report.count; i++) {
    switch (report.nodes[i].state) {
      case HEALTH_HEALTHY: report.healthy++; break;
      case HEALTH_SUSPICIOUS: report.suspicious++; break;
      case HEALTH_FAILED: report.failed++; break;
    }
  }
  report.any_failed = report.failed > 0;
  report.any_suspicious = report.suspicious > 0;

  return report;
}

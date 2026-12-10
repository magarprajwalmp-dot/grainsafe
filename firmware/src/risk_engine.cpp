/*
 * GRAINSAFE — risk_engine.cpp
 * ---------------------------------------------------------------------------
 * Rule-based, explainable risk assessment with configurable persistence.
 *
 * Every threshold used here is defined in config.h and labelled DEMO ONLY.
 * They are prototype settings for a demonstration container - NOT published
 * grain-storage limits and NOT a spoilage classifier.
 * ---------------------------------------------------------------------------
 */
#include "risk_engine.h"
#include <stdarg.h>
#include <stdio.h>
#include <math.h>

namespace {
const uint32_t kRiskEvalIntervalMs = 5000UL;

const char* kZoneName[GRAIN_ZONE_COUNT] = {"Upper", "Middle", "Lower"};

String fmt(const char* format, ...) {
  char buf[256];
  va_list args;
  va_start(args, format);
  vsnprintf(buf, sizeof(buf), format, args);
  va_end(args);
  return String(buf);
}

enum Level : uint8_t { LEVEL_NONE = 0, LEVEL_WATCH = 1, LEVEL_ELEVATED = 2, LEVEL_CRITICAL = 3 };
}  // namespace

const char* risk_label(RiskState state) {
  switch (state) {
    case RISK_NORMAL:            return "NORMAL";
    case RISK_WATCH:             return "WATCH";
    case RISK_ELEVATED:          return "ELEVATED";
    case RISK_CRITICAL:          return "CRITICAL";
    case RISK_SENSOR_FAULT:      return "SENSOR_FAULT";
    case RISK_INSUFFICIENT_DATA: return "INSUFFICIENT_DATA";
    default:                     return "UNKNOWN";
  }
}

void RiskEngine::begin(uint32_t now_ms) {
  for (uint8_t z = 0; z < GRAIN_ZONE_COUNT; z++) {
    hist_[z].count = 0;
    hist_[z].last_push_ms = 0;
    hist_[z].streak_watch = 0;
    hist_[z].streak_elevated = 0;
    hist_[z].streak_critical = 0;
    hist_[z].trend_streak = 0;
  }
  for (uint8_t i = 0; i < 3; i++) {
    delta_streak_[i] = 0;
    rh_streak_[i] = 0;
  }
  cached_ = RiskReport();
  cached_.state = RISK_INSUFFICIENT_DATA;
  cached_.code = "BOOT";
  cached_.reason = "Collecting baseline data.";
  cached_.action = "Allow the system to run for several minutes.";
  cached_.evaluated_ms = now_ms;
  last_eval_ms_ = now_ms;
  evaluated_once_ = false;
}

/* ------------------------------------------------------------------------- */
/* Rolling layer statistics                                                  */
/* ------------------------------------------------------------------------- */

void RiskEngine::push_sample(uint8_t zone, float value, uint32_t now_ms) {
  LayerHistory& h = hist_[zone];
  if (!isfinite(value)) return;
  if (h.count == 0 || h.last_push_ms != now_ms) {
    if (h.count < RISK_BASELINE_SAMPLES) {
      h.values[h.count] = value;
      h.times[h.count] = now_ms;
      h.count++;
    } else {
      for (uint8_t i = 1; i < RISK_BASELINE_SAMPLES; i++) {
        h.values[i - 1] = h.values[i];
        h.times[i - 1] = h.times[i];
      }
      h.values[RISK_BASELINE_SAMPLES - 1] = value;
      h.times[RISK_BASELINE_SAMPLES - 1] = now_ms;
    }
    h.last_push_ms = now_ms;
  }
}

LayerStats RiskEngine::compute_stats(uint8_t zone, uint32_t now_ms) {
  LayerStats s;
  LayerHistory& h = hist_[zone];
  if (h.count == 0) return s;

  float sum = 0.0f;
  for (uint8_t i = 0; i < h.count; i++) sum += h.values[i];
  s.mean = sum / h.count;
  s.latest = h.values[h.count - 1];
  s.samples = h.count;
  s.valid = true;

  /* Baseline = mean of the oldest part of the window (older behaviour). */
  uint8_t base_n = (h.count >= 4) ? 3 : 1;
  float base_sum = 0.0f;
  for (uint8_t i = 0; i < base_n; i++) base_sum += h.values[i];
  s.baseline = base_sum / base_n;

  /* Slope = change of the newest third versus the oldest third per minute. */
  if (h.count >= 4) {
    uint8_t third = h.count / 3;
    if (third < 1) third = 1;
    float old_sum = 0.0f, new_sum = 0.0f;
    uint32_t old_t = 0, new_t = 0;
    for (uint8_t i = 0; i < third; i++) {
      old_sum += h.values[i];
      old_t = h.times[i];
    }
    for (uint8_t i = h.count - third; i < h.count; i++) {
      new_sum += h.values[i];
      new_t = h.times[i];
    }
    s.rise_c = (new_sum / third) - (old_sum / third);
    float dt_min = (new_t > old_t) ? ((new_t - old_t) / 60000.0f) : 0.0f;
    if (dt_min > 0.0f) {
      s.slope_c_per_min = s.rise_c / dt_min;
    }
  }
  (void)now_ms;
  return s;
}

uint8_t RiskEngine::required_persistence(uint8_t level) const {
  /* A single noisy sample must never trigger an alarm, but a serious level
   * should not wait as long as a mild one. */
  if (level >= LEVEL_ELEVATED) {
    return (RISK_PERSISTENCE_SAMPLES > 2) ? (RISK_PERSISTENCE_SAMPLES - 1) : 2;
  }
  return RISK_PERSISTENCE_SAMPLES;
}

/* ------------------------------------------------------------------------- */
/* evaluate()                                                                */
/* ------------------------------------------------------------------------- */

RiskReport RiskEngine::evaluate(const SensorSnapshot& snap,
                                const ReliabilityReport& reliability,
                                uint32_t now_ms) {
  /* Rate-limit: risk is recomputed at most every kRiskEvalIntervalMs. */
  if (evaluated_once_ && (now_ms - last_eval_ms_ < kRiskEvalIntervalMs)) {
    return cached_;
  }
  last_eval_ms_ = now_ms;
  evaluated_once_ = true;
  cached_ = build_report(snap, reliability, now_ms);
  return cached_;
}

RiskReport RiskEngine::build_report(const SensorSnapshot& snap,
                                    const ReliabilityReport& reliability,
                                    uint32_t now_ms) {
  RiskReport r;
  r.evaluated_ms = now_ms;

  /* ---- Collect layer samples ---- */
  uint8_t valid_zones = 0;
  float t_min = NAN, t_max = NAN;
  for (uint8_t z = 0; z < GRAIN_ZONE_COUNT; z++) {
    const Reading& rd = snap.zones[z].reading;
    if (rd.valid) {
      push_sample(z, rd.value, rd.updated_ms);
    }
    r.layers[z] = compute_stats(z, now_ms);
    if (r.layers[z].valid) {
      valid_zones++;
      if (isnan(t_min) || r.layers[z].latest < t_min) t_min = r.layers[z].latest;
      if (isnan(t_max) || r.layers[z].latest > t_max) t_max = r.layers[z].latest;
    }
  }
  if (valid_zones >= 2) r.delta_c = t_max - t_min;

  /* ---- Internal humidity source: BME680 preferred, DHT11 fallback ---- */
  if (snap.bme_humidity.valid) {
    r.internal_rh = snap.bme_humidity.value;
    r.internal_temp = snap.bme_temp.valid ? snap.bme_temp.value : NAN;
  } else if (snap.dht_internal_humidity.valid) {
    r.internal_rh = snap.dht_internal_humidity.value;
    r.internal_temp = snap.dht_internal_temp.valid ? snap.dht_internal_temp.value : NAN;
  }

  /* ---- 1. Sensor fault dominates: we cannot judge what we cannot measure -- */
  if (reliability.any_failed) {
    r.state = RISK_SENSOR_FAULT;
    r.code = "SENSOR_FAULT";
    String failed_list;
    for (uint8_t i = 0; i < reliability.count; i++) {
      if (reliability.nodes[i].state == HEALTH_FAILED) {
        if (failed_list.length()) failed_list += ", ";
        failed_list += reliability.nodes[i].label;
      }
    }
    r.affected = failed_list;
    r.reason = "Sensor fault: " + failed_list +
               " did not return a usable measurement. Storage risk cannot be "
               "assessed until the reading is restored.";
    r.action = "Check that sensor's wiring, supply and pull-up resistor, then "
               "restart the ESP32. Ventilation is locked out meanwhile.";
    return r;
  }

  /* ---- 2. Not enough data ---- */
  if (valid_zones < 2 || isnan(r.internal_rh)) {
    r.state = RISK_INSUFFICIENT_DATA;
    r.code = "INSUFFICIENT_DATA";
    r.reason = "Collecting baseline data: " + String(valid_zones) +
               " of 3 grain probes and internal humidity " +
               (isnan(r.internal_rh) ? "unavailable" : "available") + ".";
    r.action = "Wait for several valid sample cycles; check any sensor marked "
               "suspicious.";
    return r;
  }

  /* ---- 3. Update persistence counters ---- */
  bool delta_watch = !isnan(r.delta_c) && r.delta_c >= RISK_DELTA_WATCH_C;
  bool delta_elevated = !isnan(r.delta_c) && r.delta_c >= RISK_DELTA_ELEVATED_C;
  bool delta_critical = !isnan(r.delta_c) && r.delta_c >= RISK_DELTA_CRITICAL_C;
  delta_streak_[0] = delta_watch ? (delta_streak_[0] < 255 ? delta_streak_[0] + 1 : 255) : 0;
  delta_streak_[1] = delta_elevated ? (delta_streak_[1] < 255 ? delta_streak_[1] + 1 : 255) : 0;
  delta_streak_[2] = delta_critical ? (delta_streak_[2] < 255 ? delta_streak_[2] + 1 : 255) : 0;

  bool rh_watch = r.internal_rh >= RISK_RH_WATCH_PCT;
  bool rh_elevated = r.internal_rh >= RISK_RH_ELEVATED_PCT;
  bool rh_critical = r.internal_rh >= RISK_RH_CRITICAL_PCT;
  rh_streak_[0] = rh_watch ? (rh_streak_[0] < 255 ? rh_streak_[0] + 1 : 255) : 0;
  rh_streak_[1] = rh_elevated ? (rh_streak_[1] < 255 ? rh_streak_[1] + 1 : 255) : 0;
  rh_streak_[2] = rh_critical ? (rh_streak_[2] < 255 ? rh_streak_[2] + 1 : 255) : 0;

  uint8_t max_level = LEVEL_NONE;
  String reason;
  String action;
  String affected;
  String code;

  auto raise = [&](uint8_t level, const String& why, const String& what,
                   const String& where, const char* why_code) {
    if (level > max_level) {
      max_level = level;
      reason = why;
      action = what;
      affected = where;
      code = why_code;
    }
  };

  /* ---- 4. Per-layer absolute temperature and trend ---- */
  for (uint8_t z = 0; z < GRAIN_ZONE_COUNT; z++) {
    LayerHistory& h = hist_[z];
    LayerStats& s = r.layers[z];
    if (!s.valid) {
      h.streak_watch = h.streak_elevated = h.streak_critical = 0;
      h.trend_streak = 0;
      continue;
    }

    bool over_watch = s.latest >= RISK_TEMP_WATCH_C;
    bool over_elevated = s.latest >= RISK_TEMP_ELEVATED_C;
    bool over_critical = s.latest >= RISK_TEMP_CRITICAL_C;
    h.streak_watch = over_watch ? (h.streak_watch < 255 ? h.streak_watch + 1 : 255) : 0;
    h.streak_elevated = over_elevated ? (h.streak_elevated < 255 ? h.streak_elevated + 1 : 255) : 0;
    h.streak_critical = over_critical ? (h.streak_critical < 255 ? h.streak_critical + 1 : 255) : 0;

    /* Require both a slope and a real net change: noise alone must not alarm. */
    bool rising = s.slope_c_per_min >= RISK_TREND_WATCH_C_MIN &&
                  s.rise_c >= RISK_TREND_MIN_RISE_C;
    h.trend_streak = rising ? (h.trend_streak < 255 ? h.trend_streak + 1 : 255) : 0;

    if (over_critical && h.streak_critical >= required_persistence(LEVEL_CRITICAL)) {
      raise(LEVEL_CRITICAL,
            fmt("%s zone is %.1f C, above the DEMO critical limit of %.1f C for "
                "%u consecutive samples. This is an environmental warning, not "
                "proof of spoilage.",
                kZoneName[z], s.latest, RISK_TEMP_CRITICAL_C, h.streak_critical),
            "Inspect the grain, check the probes against a reference thermometer "
            "and ventilate only if external air is suitable.",
            String(kZoneName[z]) + " zone", "CRITICAL_TEMPERATURE");
    } else if (over_elevated && h.streak_elevated >= required_persistence(LEVEL_ELEVATED)) {
      raise(LEVEL_ELEVATED,
            fmt("%s-zone temperature is %.1f C, above the DEMO elevated limit of "
                "%.1f C. Inspect the %s zone.",
                kZoneName[z], s.latest, RISK_TEMP_ELEVATED_C, kZoneName[z]),
            "Inspect the grain, check the probes against a reference thermometer "
            "and ventilate only if external air is suitable.",
            String(kZoneName[z]) + " zone", "ELEVATED_TEMPERATURE");
    } else if (over_watch && h.streak_watch >= required_persistence(LEVEL_WATCH)) {
      raise(LEVEL_WATCH,
            fmt("%s-zone temperature is %.1f C, above the DEMO watch limit of "
                "%.1f C for %u samples.",
                kZoneName[z], s.latest, RISK_TEMP_WATCH_C, h.streak_watch),
            "Keep monitoring; verify the reading with a reference thermometer "
            "before acting.",
            String(kZoneName[z]) + " zone", "WATCH_TEMPERATURE");
    }

    if (rising && h.trend_streak >= required_persistence(LEVEL_ELEVATED)) {
      raise(LEVEL_ELEVATED,
            fmt("%s-zone temperature is rising at %.2f C/min (+%.1f C across the "
                "window; DEMO trend limit %.2f C/min). A sustained upward trend "
                "in one layer is the pattern to investigate.",
                kZoneName[z], s.slope_c_per_min, s.rise_c,
                RISK_TREND_WATCH_C_MIN),
            "Inspect the grain and check the probe placement and local heat "
            "sources.",
            String(kZoneName[z]) + " zone", "ELEVATED_TREND");
    }
  }

  /* ---- 5. Inter-layer spread ---- */
  if (delta_streak_[2] >= required_persistence(LEVEL_CRITICAL)) {
    raise(LEVEL_CRITICAL,
          fmt("Layer spread is %.1f C (DEMO critical limit %.1f C). The three "
              "zones are behaving very differently - inspect the warmest zone.",
              r.delta_c, RISK_DELTA_CRITICAL_C),
          "Inspect the grain layers and confirm each probe is in the intended "
          "position.",
          "All layers", "CRITICAL_LAYER_SPREAD");
  } else if (delta_streak_[1] >= required_persistence(LEVEL_ELEVATED)) {
    raise(LEVEL_ELEVATED,
          fmt("Layer spread is %.1f C (DEMO elevated limit %.1f C). One layer is "
              "deviating from the others.",
              r.delta_c, RISK_DELTA_ELEVATED_C),
          "Verify the probes are at the intended depths, then inspect the "
          "warmest zone.",
          "All layers", "ELEVATED_LAYER_SPREAD");
  } else if (delta_streak_[0] >= required_persistence(LEVEL_WATCH)) {
    raise(LEVEL_WATCH,
          fmt("Layer spread is %.1f C (DEMO watch limit %.1f C). Watch whether "
              "it keeps growing.",
              r.delta_c, RISK_DELTA_WATCH_C),
          "Keep monitoring and confirm probe positions if the spread persists.",
          "All layers", "WATCH_LAYER_SPREAD");
  }

  /* ---- 6. Internal humidity ---- */
  if (rh_streak_[2] >= required_persistence(LEVEL_CRITICAL)) {
    raise(LEVEL_CRITICAL,
          fmt("Internal relative humidity is %.1f %%RH (DEMO critical limit "
              "%.1f %%RH). Relative humidity is not grain moisture content.",
              r.internal_rh, RISK_RH_CRITICAL_PCT),
          "Check for an air leak or damp ingress and confirm with a reference "
          "hygrometer before drawing conclusions.",
          "Internal air", "CRITICAL_HUMIDITY");
  } else if (rh_streak_[1] >= required_persistence(LEVEL_ELEVATED)) {
    raise(LEVEL_ELEVATED,
          fmt("Internal relative humidity is %.1f %%RH (DEMO elevated limit "
              "%.1f %%RH).",
              r.internal_rh, RISK_RH_ELEVATED_PCT),
          "Ventilate only if external air is drier, and verify the humidity "
          "sensor against a reference.",
          "Internal air", "ELEVATED_HUMIDITY");
  } else if (rh_streak_[0] >= required_persistence(LEVEL_WATCH)) {
    raise(LEVEL_WATCH,
          fmt("Internal relative humidity is %.1f %%RH (DEMO watch limit "
              "%.1f %%RH).",
              r.internal_rh, RISK_RH_WATCH_PCT),
          "Monitor the trend and check that the container is sealed.",
          "Internal air", "WATCH_HUMIDITY");
  }

  /* ---- 7. Final state ---- */
  switch (max_level) {
    case LEVEL_CRITICAL: r.state = RISK_CRITICAL; break;
    case LEVEL_ELEVATED: r.state = RISK_ELEVATED; break;
    case LEVEL_WATCH:    r.state = RISK_WATCH; break;
    default:             r.state = RISK_NORMAL; break;
  }

  if (max_level == LEVEL_NONE) {
    r.code = "NORMAL";
    r.affected = "None";
    if (isnan(r.delta_c)) {
      r.reason = fmt("All available readings within DEMO limits. Internal "
                     "%.1f C / %.1f %%RH; layer spread unavailable.",
                     r.internal_temp, r.internal_rh);
    } else {
      r.reason = fmt("All readings within DEMO limits. Layer spread %.1f C, "
                     "internal %.1f C / %.1f %%RH. Layer spread alone is normal "
                     "in a stratified grain mass.",
                     r.delta_c, r.internal_temp, r.internal_rh);
    }
    r.action = "No action required. Continue monitoring.";
  } else {
    r.code = code;
  }

  /* Suspicious sensors lower confidence in the verdict - say so explicitly. */
  if (reliability.any_suspicious) {
    r.reason += " Note: " + String(reliability.suspicious) +
                " sensor(s) need verification; interpret this status with caution.";
  }

  return r;
}

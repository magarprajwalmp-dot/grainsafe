/*
 * GRAINSAFE — risk_engine.h
 * ---------------------------------------------------------------------------
 * Local, explainable, rule-based storage-risk assessment. This runs entirely
 * on the ESP32 so that warnings and fan safety survive a Wi-Fi or laptop
 * outage.
 *
 * It produces ONE of: NORMAL / WATCH / ELEVATED / CRITICAL / SENSOR_FAULT /
 * INSUFFICIENT_DATA, always with a human-readable reason and a recommended
 * inspection action. It never claims grain damage; it reports environmental
 * deviation and asks for inspection.
 * ---------------------------------------------------------------------------
 */
#ifndef GRAINSAFE_RISK_ENGINE_H
#define GRAINSAFE_RISK_ENGINE_H

#include <Arduino.h>
#include "config.h"
#include "reliability.h"
#include "sensor_manager.h"

enum RiskState : uint8_t {
  RISK_INSUFFICIENT_DATA = 0,
  RISK_NORMAL = 1,
  RISK_WATCH = 2,
  RISK_ELEVATED = 3,
  RISK_CRITICAL = 4,
  RISK_SENSOR_FAULT = 5
};

const char* risk_label(RiskState state);

struct LayerStats {
  bool valid = false;
  float latest = NAN;
  float mean = NAN;
  float baseline = NAN;
  float slope_c_per_min = 0.0f;
  float rise_c = 0.0f;   /* net change across the rolling window */
  uint8_t samples = 0;
};

struct RiskReport {
  RiskState state = RISK_INSUFFICIENT_DATA;
  String code;
  String reason;
  String action;
  String affected;
  float delta_c = NAN;
  float internal_rh = NAN;
  float internal_temp = NAN;
  LayerStats layers[GRAIN_ZONE_COUNT];
  uint32_t evaluated_ms = 0;
};

class RiskEngine {
 public:
  void begin(uint32_t now_ms);

  /* Call every loop; internally rate-limited to RISK_EVAL_INTERVAL_MS. */
  RiskReport evaluate(const SensorSnapshot& snap,
                      const ReliabilityReport& reliability, uint32_t now_ms);

 private:
  struct LayerHistory {
    float values[RISK_BASELINE_SAMPLES];
    uint32_t times[RISK_BASELINE_SAMPLES];
    uint8_t count = 0;
    uint32_t last_push_ms = 0;
    uint8_t streak_watch = 0;
    uint8_t streak_elevated = 0;
    uint8_t streak_critical = 0;
    uint8_t trend_streak = 0;
  };

  LayerHistory hist_[GRAIN_ZONE_COUNT];
  uint8_t delta_streak_[3] = {0, 0, 0};  /* watch / elevated / critical    */
  uint8_t rh_streak_[3] = {0, 0, 0};
  RiskReport cached_;
  uint32_t last_eval_ms_ = 0;
  bool evaluated_once_ = false;

  void push_sample(uint8_t zone, float value, uint32_t now_ms);
  LayerStats compute_stats(uint8_t zone, uint32_t now_ms);
  uint8_t required_persistence(uint8_t level) const;
  RiskReport build_report(const SensorSnapshot& snap,
                          const ReliabilityReport& reliability, uint32_t now_ms);
};

#endif /* GRAINSAFE_RISK_ENGINE_H */

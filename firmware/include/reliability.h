/*
 * GRAINSAFE — reliability.h
 * ---------------------------------------------------------------------------
 * Sensor reliability assessment. Three states only:
 *   HEALTHY     - plausible, fresh, self-consistent
 *   SUSPICIOUS  - plausible but unverified / disagreeing / possibly stuck
 *   FAILED      - no usable measurement (communication failure, invalid range)
 *
 * Design rule: a stable temperature is NOT a fault. Stuck-value detection
 * needs corroborating evidence (other probes moving while this one does not),
 * because a probe in a thermally quiet layer legitimately reads a constant.
 * ---------------------------------------------------------------------------
 */
#ifndef GRAINSAFE_RELIABILITY_H
#define GRAINSAFE_RELIABILITY_H

#include <Arduino.h>
#include "sensor_manager.h"

enum HealthState : uint8_t {
  HEALTH_HEALTHY = 0,
  HEALTH_SUSPICIOUS = 1,
  HEALTH_FAILED = 2
};

const char* health_label(HealthState state);

struct SensorHealth {
  String sensor_id;      /* stable id used in JSON + dashboard              */
  String label;          /* human readable                                  */
  String position;       /* upper / middle / lower / internal / external    */
  HealthState state = HEALTH_HEALTHY;
  String reason;
  float latest_value = NAN;
  bool has_value = false;
  uint32_t last_ok_ms = 0;
};

#define RELIABILITY_MAX_NODES 8

struct ReliabilityReport {
  SensorHealth nodes[RELIABILITY_MAX_NODES];
  uint8_t count = 0;
  uint8_t healthy = 0;
  uint8_t suspicious = 0;
  uint8_t failed = 0;
  bool any_failed = false;
  bool any_suspicious = false;
  uint32_t evaluated_ms = 0;
};

class ReliabilityEngine {
 public:
  void begin(uint32_t now_ms);
  ReliabilityReport evaluate(const SensorSnapshot& snap, uint32_t now_ms);

 private:
  struct ZoneHistory {
    float values[RELIABILITY_STUCK_WINDOW];
    uint8_t count = 0;
    uint32_t last_ms = 0;
  };
  ZoneHistory zone_hist_[GRAIN_ZONE_COUNT];
  uint8_t temp_disagreement_streak_ = 0;
  uint8_t rh_disagreement_streak_ = 0;
  float last_temp_diff_ = 0.0f;
  float last_rh_diff_ = 0.0f;

  void push_history(uint8_t zone, float value, uint32_t now_ms);
  bool detect_stuck(uint8_t zone, float* reference_delta, float* current_value);
};

#endif /* GRAINSAFE_RELIABILITY_H */

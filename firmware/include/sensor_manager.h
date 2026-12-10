/*
 * GRAINSAFE — sensor_manager.h
 * ---------------------------------------------------------------------------
 * Acquisition layer. Reads every physical sensor, rate-limits each one, and
 * exposes the results as a SensorSnapshot of Reading structs.
 *
 * A Reading is NEVER clamped or defaulted to zero. If a conversion failed,
 * `valid` stays false and `value` stays NAN so that reliability, risk and
 * display code can tell "missing" apart from "0.0".
 * ---------------------------------------------------------------------------
 */
#ifndef GRAINSAFE_SENSOR_MANAGER_H
#define GRAINSAFE_SENSOR_MANAGER_H

#include <Arduino.h>
#include "config.h"

/* One measurement from one sensor. */
struct Reading {
  float value = NAN;
  bool valid = false;
  uint32_t updated_ms = 0;      /* millis() of the last successful read     */
  uint8_t consecutive_failures = 0;
  bool ever_valid = false;

  void set_ok(float v, uint32_t now) {
    value = v;
    valid = true;
    ever_valid = true;
    updated_ms = now;
    consecutive_failures = 0;
  }
  void set_fail(uint32_t now) {
    value = NAN;
    valid = false;
    if (consecutive_failures < 255) consecutive_failures++;
    (void)now;
  }
  bool stale(uint32_t now, uint32_t max_age_ms) const {
    return (!valid) || (now - updated_ms > max_age_ms);
  }
};

enum GrainZone { ZONE_UPPER = 0, ZONE_MIDDLE = 1, ZONE_LOWER = 2 };
#define GRAIN_ZONE_COUNT 3

static inline const char* zone_label(uint8_t zone) {
  switch (zone) {
    case ZONE_UPPER:  return "UPPER";
    case ZONE_MIDDLE: return "MIDDLE";
    case ZONE_LOWER:  return "LOWER";
    default:          return "?";
  }
}

/* One DS18B20 probe, bound to a physical 64-bit address. */
struct ZoneSensor {
  Reading reading;
  bool present = false;          /* address answered on the bus             */
  bool address_verified = false; /* address came from config, not discovery */
  uint8_t address[8] = {0, 0, 0, 0, 0, 0, 0, 0};
  String address_string = "";
  bool power_on_default_seen = false;
};

struct SensorSnapshot {
  ZoneSensor zones[GRAIN_ZONE_COUNT];

  Reading bme_temp;
  Reading bme_humidity;
  Reading bme_pressure;
  Reading bme_gas;
  bool bme_present = false;

  Reading dht_internal_temp;
  Reading dht_internal_humidity;
  bool dht_internal_present = false;

  Reading dht_external_temp;
  Reading dht_external_humidity;
  bool dht_external_present = false;

  /* Optional ultrasonic grain-level */
  bool ultrasonic_enabled = ENABLE_ULTRASONIC;
  bool ultrasonic_present = false;
  Reading distance_cm;
  Reading fill_percent;

  uint32_t snapshot_ms = 0;
};

class SensorManager {
 public:
  /* Configure buses and probe every device once. Call from setup(). */
  void begin();

  /* Non-blocking; call from loop(). Performs at most one conversion per call. */
  void poll(uint32_t now_ms);

  const SensorSnapshot& snapshot() const { return snap_; }

  /* Serial dump of every DS18B20 ROM address — use for the identification
   * procedure in README section H.9. */
  void print_onewire_addresses();

  uint8_t ds18b20_device_count() const { return device_count_; }

 private:
  SensorSnapshot snap_;
  uint8_t device_count_ = 0;

  /* DS18B20 bus state machine: request conversion, read it 400 ms later, so
   * the 750 ms conversion never blocks the control loop. */
  bool conversion_pending_ = false;
  uint32_t conversion_request_ms_ = 0;
  uint32_t last_ds_request_ms_ = 0;
  uint32_t last_dht_ms_ = 0;
  uint32_t last_bme_ms_ = 0;
  uint32_t last_bme_reinit_ms_ = 0;
  uint32_t last_ultrasonic_ms_ = 0;

  bool parse_address(const char* hex, uint8_t out[8]);
  void begin_onewire();
  void read_ds18b20(uint32_t now);
  void read_bme680(uint32_t now);
  void read_dht11(uint32_t now);
  void read_ultrasonic(uint32_t now);
  float read_distance_once_cm();
};

/* Shared helper used by the calibration/test sketches. */
void grainsafe_scan_onewire_bus();

extern SensorManager sensors;

#endif /* GRAINSAFE_SENSOR_MANAGER_H */

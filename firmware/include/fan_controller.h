/*
 * GRAINSAFE — fan_controller.h
 * ---------------------------------------------------------------------------
 * LOCAL ventilation decision + MOSFET output. The backend is never in this
 * control path: if Wi-Fi or the laptop dies, ventilation safety keeps working.
 *
 * Safety chain (all must pass before the fan is commanded ON):
 *   1. Internal air needs ventilation (internal RH above trigger).
 *   2. Internal and external humidity readings are valid and recent.
 *   3. External absolute humidity is meaningfully lower than internal.
 *   4. External dew point is safely below the coldest measured grain temp.
 *   5. Conditions persisted for FAN_PERSISTENCE_SAMPLES samples.
 *   6. Minimum OFF time has elapsed.
 * Any failure => fan OFF, with the blocking reason recorded.
 *
 * The commanded state is NOT proof that the fan is physically turning. There
 * is no tachometer or airflow sensor in this prototype.
 * ---------------------------------------------------------------------------
 */
#ifndef GRAINSAFE_FAN_CONTROLLER_H
#define GRAINSAFE_FAN_CONTROLLER_H

#include <Arduino.h>
#include <Preferences.h>
#include "config.h"
#include "reliability.h"
#include "sensor_manager.h"

#define FAN_EVENT_LOG_SIZE 16

struct FanEvent {
  uint32_t timestamp_ms = 0;
  bool commanded_on = false;
  String trigger;  /* ON / OFF / BLOCKED / LOCKOUT                       */
  String reason;
};

struct VentilationConditions {
  bool data_ok = false;
  float internal_temp = NAN;
  float internal_rh = NAN;
  float internal_rh_source_temp = NAN;
  float external_temp = NAN;
  float external_rh = NAN;
  float absolute_humidity_internal = NAN;
  float absolute_humidity_external = NAN;
  float dew_point_external = NAN;
  float coldest_grain_c = NAN;
  bool need_ventilation = false;
  bool external_air_suitable = false;
  String block_reason;
};

struct FanStatus {
  bool commanded_on = false;
  String mode = "AUTO";
  String reason = "Startup: fan off by default";
  String last_shutdown_reason = "";
  bool last_shutdown_valid = false;
  uint32_t current_runtime_s = 0;
  uint32_t total_runtime_s = 0;
  uint32_t cycles = 0;
  uint32_t last_on_ms = 0;
  uint32_t last_off_ms = 0;
  bool last_on_valid = false;
  bool last_off_valid = false;
  bool locked_out = false;
  VentilationConditions conditions;

  FanEvent events[FAN_EVENT_LOG_SIZE];
  uint8_t event_count = 0;  /* oldest first */
};

class FanController {
 public:
  void begin(uint32_t now_ms);
  void update(const SensorSnapshot& snap, const ReliabilityReport& reliability,
              uint32_t now_ms);
  bool apply_remote_command(const String& mode, const String& requested_state,
                            uint32_t now_ms, String& result_reason);
  const FanStatus& status() const { return status_; }

  /* Shared environmental maths — duplicated identically in the Python backend
   * (backend/fan_safety.py) and covered by tests/test_fan_safety.py.          */
  static float saturation_vapour_pressure_pa(float temp_c);
  static float absolute_humidity_g_m3(float temp_c, float rh);
  static float dew_point_c(float temp_c, float rh);

 private:
  FanStatus status_;
  Preferences preferences_;
  bool initialised_ = false;
  uint32_t last_update_ms_ = 0;
  uint32_t on_since_ms_ = 0;
  uint8_t persistence_counter_ = 0;
  bool need_latched_ = false;
  bool manual_requested_on_ = false;

  void set_output(bool on);
  void record_event(uint32_t now_ms, bool commanded_on, const char* trigger,
                    const String& reason);
  void apply(bool on, const char* trigger, const String& reason, uint32_t now_ms);
};

#endif /* GRAINSAFE_FAN_CONTROLLER_H */

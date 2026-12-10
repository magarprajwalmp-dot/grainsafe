/*
 * GRAINSAFE — display_manager.h
 * ---------------------------------------------------------------------------
 * 128x64 SSD1306 display. Four rotating screens instead of one unreadable
 * screen:
 *   0  ZONE TEMPERATURES   upper / middle / lower + spread + risk
 *   1  AIR                 BME680 + both DHT11 + pressure + gas
 *   2  FAN                 commanded state, reason, runtime, cycles
 *   3  SENSOR HEALTH       healthy / suspicious / failed summary
 * A visible "SENSOR ERROR" banner is shown when a required reading is invalid.
 * ---------------------------------------------------------------------------
 */
#ifndef GRAINSAFE_DISPLAY_MANAGER_H
#define GRAINSAFE_DISPLAY_MANAGER_H

#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

#include "config.h"
#include "fan_controller.h"
#include "reliability.h"
#include "risk_engine.h"
#include "sensor_manager.h"

class DisplayManager {
 public:
  bool begin();
  void update(const SensorSnapshot& snap, const ReliabilityReport& reliability,
              const RiskReport& risk, const FanStatus& fan, uint32_t now_ms);

 private:
  Adafruit_SSD1306 oled_{OLED_WIDTH, OLED_HEIGHT, &Wire, -1};
  bool ready_ = false;
  uint8_t screen_ = 0;
  uint32_t last_switch_ms_ = 0;

  void draw_header(const String& title, bool alarm);
  void draw_screen_temperatures(const SensorSnapshot& snap, const RiskReport& risk,
                                uint32_t now_ms);
  void draw_screen_air(const SensorSnapshot& snap);
  void draw_screen_fan(const FanStatus& fan, uint32_t now_ms);
  void draw_screen_health(const ReliabilityReport& reliability,
                          const SensorSnapshot& snap, uint32_t now_ms);

  static String fmt_temp(const Reading& r);
  static String fmt_rh(const Reading& r);
  void draw_wrapped(const String& text, int16_t x, int16_t y, int16_t max_chars,
                    int16_t max_lines);
  static String format_uptime(uint32_t ms);
};

#endif /* GRAINSAFE_DISPLAY_MANAGER_H */

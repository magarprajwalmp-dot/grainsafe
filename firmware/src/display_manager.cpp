/*
 * GRAINSAFE — display_manager.cpp
 * ---------------------------------------------------------------------------
 * Screen layout is designed for 21 characters per line at text size 1
 * (6x8 default font), 128x64 pixels. Missing values are drawn as "--", never
 * as 0.0, so the display can never imply a measurement that was not made.
 * ---------------------------------------------------------------------------
 */
#include "display_manager.h"

namespace {
const int16_t kLineHeight = 10;

/* Truncate to the display width (21 chars at size 1) */
String clip(const String& s, uint8_t max_chars = 21) {
  if (s.length() <= max_chars) return s;
  return s.substring(0, max_chars);
}
}  // namespace

bool DisplayManager::begin() {
#if !ENABLE_OLED
  ready_ = false;
  return false;
#else
  if (!oled_.begin(SSD1306_SWITCHCAPVCC, OLED_I2C_ADDR)) {
    Serial.println(F("[display] SSD1306 not found at 0x3C - check SDA21/SCL22"));
    ready_ = false;
    return false;
  }
  oled_.clearDisplay();
  oled_.setTextColor(SSD1306_WHITE);
  oled_.setTextSize(1);
  oled_.setCursor(0, 0);
  oled_.println(F("GRAINSAFE"));
  oled_.println(F("Multi-zone grain"));
  oled_.println(F("storage monitor"));
  oled_.println();
  oled_.println(F("Starting sensors..."));
  oled_.display();
  ready_ = true;
  return true;
#endif
}

String DisplayManager::fmt_temp(const Reading& r) {
  if (!r.valid) return String("--");
  return String(r.value, 1);
}

String DisplayManager::fmt_rh(const Reading& r) {
  if (!r.valid) return String("--");
  return String(r.value, 0);
}

String DisplayManager::format_uptime(uint32_t ms) {
  uint32_t total_s = ms / 1000UL;
  uint32_t h = total_s / 3600UL;
  uint32_t m = (total_s % 3600UL) / 60UL;
  char buf[12];
  snprintf(buf, sizeof(buf), "%02lu:%02lu", (unsigned long)h, (unsigned long)m);
  return String(buf);
}

void DisplayManager::draw_header(const String& title, bool alarm) {
  oled_.fillRect(0, 0, OLED_WIDTH, 11, alarm ? SSD1306_WHITE : SSD1306_BLACK);
  oled_.setTextColor(alarm ? SSD1306_BLACK : SSD1306_WHITE);
  oled_.setTextSize(1);
  oled_.setCursor(2, 2);
  oled_.print(clip(title, 20));
  oled_.setTextColor(SSD1306_WHITE);
}

void DisplayManager::draw_wrapped(const String& text, int16_t x, int16_t y,
                                  int16_t max_chars, int16_t max_lines) {
  int16_t line = 0;
  int16_t start = 0;
  while (start < (int16_t)text.length() && line < max_lines) {
    int16_t end = start + max_chars;
    if (end > (int16_t)text.length()) end = text.length();
    /* Prefer breaking on a space near the end of the slice */
    if (end < (int16_t)text.length()) {
      int16_t space = text.lastIndexOf(' ', end);
      if (space > start + 4) end = space;
    }
    oled_.setCursor(x, y + line * kLineHeight);
    oled_.print(text.substring(start, end));
    start = end;
    while (start < (int16_t)text.length() && text[start] == ' ') start++;
    line++;
  }
}

void DisplayManager::update(const SensorSnapshot& snap,
                            const ReliabilityReport& reliability,
                            const RiskReport& risk, const FanStatus& fan,
                            uint32_t now_ms) {
  if (!ready_) return;

  if (last_switch_ms_ == 0 || now_ms - last_switch_ms_ >= DISPLAY_INTERVAL_MS) {
    last_switch_ms_ = now_ms;
    screen_ = (screen_ + 1) % 4;
  }

  oled_.clearDisplay();
  oled_.setTextSize(1);

  bool critical = reliability.any_failed || risk.state == RISK_CRITICAL ||
                  risk.state == RISK_SENSOR_FAULT;

  switch (screen_) {
    case 0: draw_screen_temperatures(snap, risk, now_ms); break;
    case 1: draw_screen_air(snap); break;
    case 2: draw_screen_fan(fan, now_ms); break;
    default: draw_screen_health(reliability, snap, now_ms); break;
  }

  /* Persistent error banner: a required reading is invalid. */
  if (critical) {
    oled_.fillRect(0, 52, OLED_WIDTH, 12, SSD1306_WHITE);
    oled_.setTextColor(SSD1306_BLACK);
    oled_.setCursor(2, 54);
    oled_.print(F("SENSOR ERROR - CHECK"));
    oled_.setTextColor(SSD1306_WHITE);
  } else {
    oled_.setCursor(92, 55);
    oled_.print(format_uptime(now_ms));
  }

  oled_.display();
}

void DisplayManager::draw_screen_temperatures(const SensorSnapshot& snap,
                                              const RiskReport& risk,
                                              uint32_t now_ms) {
  draw_header(String("GRAINSAFE  ") + risk_label(risk.state), false);

  oled_.setCursor(2, 14);
  oled_.print(F("UPPER "));
  oled_.print(fmt_temp(snap.zones[ZONE_UPPER].reading));
  oled_.print(F(" C"));

  oled_.setCursor(2, 24);
  oled_.print(F("MIDDLE "));
  oled_.print(fmt_temp(snap.zones[ZONE_MIDDLE].reading));
  oled_.print(F(" C"));

  oled_.setCursor(2, 34);
  oled_.print(F("LOWER "));
  oled_.print(fmt_temp(snap.zones[ZONE_LOWER].reading));
  oled_.print(F(" C"));

  oled_.setCursor(2, 44);
  oled_.print(F("dT "));
  if (risk.delta_c == risk.delta_c) {  /* NaN-safe */
    oled_.print(String(risk.delta_c, 1));
    oled_.print(F(" C"));
  } else {
    oled_.print(F("--"));
  }

  (void)now_ms;
}

void DisplayManager::draw_screen_air(const SensorSnapshot& snap) {
  draw_header("AIR / HUMIDITY", false);

  oled_.setCursor(2, 14);
  oled_.print(F("BME "));
  oled_.print(fmt_temp(snap.bme_temp));
  oled_.print(F("C "));
  oled_.print(fmt_rh(snap.bme_humidity));
  oled_.print(F("%"));

  oled_.setCursor(2, 24);
  oled_.print(F("DHTin "));
  oled_.print(fmt_temp(snap.dht_internal_temp));
  oled_.print(F("C "));
  oled_.print(fmt_rh(snap.dht_internal_humidity));
  oled_.print(F("%"));

  oled_.setCursor(2, 34);
  oled_.print(F("DHTout "));
  oled_.print(fmt_temp(snap.dht_external_temp));
  oled_.print(F("C "));
  oled_.print(fmt_rh(snap.dht_external_humidity));
  oled_.print(F("%"));

  oled_.setCursor(2, 44);
  oled_.print(F("P "));
  if (snap.bme_pressure.valid) {
    oled_.print(String(snap.bme_pressure.value, 0));
    oled_.print(F("hPa"));
  } else {
    oled_.print(F("--"));
  }
}

void DisplayManager::draw_screen_fan(const FanStatus& fan, uint32_t now_ms) {
  draw_header(String("FAN ") + (fan.commanded_on ? "ON" : "OFF") + "  " + fan.mode,
              fan.locked_out);

  oled_.setCursor(2, 14);
  oled_.print(F("Runtime "));
  uint32_t s = fan.current_runtime_s;
  char buf[16];
  snprintf(buf, sizeof(buf), "%02lu:%02lu", (unsigned long)(s / 60), (unsigned long)(s % 60));
  oled_.print(buf);

  oled_.setCursor(90, 14);
  oled_.print(F("N"));
  oled_.print(String(fan.cycles));

  oled_.setTextSize(1);
  draw_wrapped(fan.reason, 2, 25, 21, 3);

  oled_.setCursor(2, 54);
  oled_.print(fan.locked_out ? "LOCKED OUT" : "AUTO MODE");
  (void)now_ms;
}

void DisplayManager::draw_screen_health(const ReliabilityReport& reliability,
                                        const SensorSnapshot& snap,
                                        uint32_t now_ms) {
  draw_header("SENSOR HEALTH", reliability.any_failed);

  oled_.setCursor(2, 14);
  oled_.print(F("OK "));
  oled_.print(reliability.healthy);
  oled_.print(F("  SUS "));
  oled_.print(reliability.suspicious);
  oled_.print(F("  FAIL "));
  oled_.print(reliability.failed);

  /* Show the first sensor that is not healthy, with a short reason. */
  int16_t y = 25;
  uint8_t shown = 0;
  for (uint8_t i = 0; i < reliability.count && shown < 2; i++) {
    const SensorHealth& n = reliability.nodes[i];
    if (n.state == HEALTH_HEALTHY) continue;
    oled_.setCursor(2, y);
    oled_.print(n.state == HEALTH_FAILED ? F("! ") : F("? "));
    oled_.print(clip(n.label, 18));
    draw_wrapped(n.reason, 2, y + 9, 21, 2);
    y += 20;
    shown++;
  }
  if (shown == 0) {
    oled_.setCursor(2, 28);
    oled_.print(F("All sensors healthy"));
    oled_.setCursor(2, 38);
    oled_.print(F("Last upd "));
    oled_.print(format_uptime(now_ms));
  }
  (void)snap;
}

/*
 * GRAINSAFE — main.cpp
 * ===========================================================================
 * MULTI-ZONE GRAIN STORAGE MONITORING AND EARLY WARNING SYSTEM
 * ESP32-WROOM-32 DevKit firmware (Arduino framework)
 * ===========================================================================
 *
 * What this firmware does, every loop:
 *   1. Reads 3 x DS18B20 (upper / middle / lower grain layers), 1 x BME680,
 *      2 x DHT11 (internal + external) and an optional HC-SR04.
 *   2. Rejects invalid values (never zero-fills, never clamps silently).
 *   3. Assesses each sensor's reliability: HEALTHY / SUSPICIOUS / FAILED.
 *   4. Computes layer statistics, spread and trend, then a rule-based risk
 *      state with a written reason and a recommended action.
 *   5. Decides, locally, whether ventilation is safe; drives the fan MOSFET.
 *   6. Updates the OLED, LEDs and buzzer.
 *   7. Uploads a JSON snapshot to the Python backend when Wi-Fi is available.
 *
 * SAFETY: the fan defaults to OFF at boot, is locked out whenever required
 * sensor data is invalid or stale, and never depends on the backend, the
 * laptop or the Wi-Fi link. There is no tachometer, so every reported value is
 * a COMMANDED state, not proof that the fan is physically turning.
 *
 * BUILD SYSTEM: PlatformIO
 *   platformio.ini lives at the repository root; PlatformIO compiles every
 *   file in `firmware/src` together with the headers in `firmware/include`.
 *     pio run              - compile
 *     pio run -t upload    - compile and flash
 *     pio device monitor   - serial monitor at 115200 baud
 *   See README sections G (libraries) and H (build and upload).
 * ===========================================================================
 */

#include <Arduino.h>

#include "config.h"
#include "sensor_manager.h"
#include "reliability.h"
#include "risk_engine.h"
#include "fan_controller.h"
#include "display_manager.h"
#include "communication.h"

/* ------------------------------------------------------------------------- */
/* Module instances                                                          */
/* ------------------------------------------------------------------------- */
/* `sensors` is the global defined in sensor_manager.cpp. */
ReliabilityEngine reliability;
RiskEngine risk_engine;
FanController fan;
DisplayManager display;
CommunicationManager comm;

/* ------------------------------------------------------------------------- */
/* Local indicators (LEDs + active buzzer)                                   */
/* ------------------------------------------------------------------------- */
namespace {

uint32_t last_display_ms = 0;
uint32_t last_serial_ms = 0;
enum BuzzerAlert : uint8_t { BUZZER_NORMAL, BUZZER_WARNING, BUZZER_HIGH_RISK,
                             BUZZER_SENSOR_FAILURE };
BuzzerAlert buzzer_alert = BUZZER_NORMAL;
uint32_t buzzer_pattern_started_ms = 0;

void write_buzzer(bool on) {
#if BUZZER_ACTIVE_HIGH
  digitalWrite(BUZZER_PIN, on ? HIGH : LOW);
#else
  digitalWrite(BUZZER_PIN, on ? LOW : HIGH);
#endif
}

void configure_indicators() {
  pinMode(PIN_LED_GREEN, OUTPUT);
  pinMode(PIN_LED_YELLOW, OUTPUT);
  pinMode(PIN_LED_RED, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(PIN_LED_GREEN, LOW);
  digitalWrite(PIN_LED_YELLOW, LOW);
  digitalWrite(PIN_LED_RED, LOW);
  write_buzzer(false);
}

/*
 * LED meaning (documented in README so colour is never the only channel):
 *   GREEN  - normal storage status, all required sensors healthy
 *   YELLOW - watch / elevated status, or a sensor needs verification
 *   RED    - critical status, sensor fault, or fan lockout
 * Buzzer patterns use elapsed millis time and are reset only when the alert
 * class changes, not on every loop or sensor-reading cycle.
 */
void update_indicators(const ReliabilityReport& rel, const RiskReport& risk,
                       uint32_t now_ms) {
  bool sensor_fault = rel.any_failed || risk.state == RISK_SENSOR_FAULT;
  bool critical = sensor_fault || risk.state == RISK_CRITICAL;
  bool warning = risk.state == RISK_WATCH || risk.state == RISK_ELEVATED ||
                 rel.any_suspicious;
  bool normal = !critical && !warning && risk.state == RISK_NORMAL;

  digitalWrite(PIN_LED_RED, critical ? HIGH : LOW);
  digitalWrite(PIN_LED_YELLOW, warning ? HIGH : LOW);
  digitalWrite(PIN_LED_GREEN, normal ? HIGH : LOW);

  BuzzerAlert next_alert = BUZZER_NORMAL;
  if (sensor_fault) next_alert = BUZZER_SENSOR_FAILURE;
  else if (risk.state == RISK_CRITICAL) next_alert = BUZZER_HIGH_RISK;
  else if (warning) next_alert = BUZZER_WARNING;

#if ENABLE_BUZZER
  if (next_alert != buzzer_alert) {
    buzzer_alert = next_alert;
    buzzer_pattern_started_ms = now_ms;
  }
  const uint32_t elapsed = now_ms - buzzer_pattern_started_ms;
  bool beep = false;
  switch (buzzer_alert) {
    case BUZZER_WARNING:
      beep = (elapsed % (BUZZER_WARNING_ON_MS + BUZZER_WARNING_OFF_MS)) <
             BUZZER_WARNING_ON_MS;
      break;
    case BUZZER_HIGH_RISK: {
      const uint32_t cycle = 3UL * BUZZER_HIGH_ON_MS +
                             2UL * BUZZER_HIGH_OFF_MS + BUZZER_HIGH_PAUSE_MS;
      const uint32_t phase = elapsed % cycle;
      beep = phase < BUZZER_HIGH_ON_MS ||
             (phase >= BUZZER_HIGH_ON_MS + BUZZER_HIGH_OFF_MS &&
              phase < 2UL * BUZZER_HIGH_ON_MS + BUZZER_HIGH_OFF_MS) ||
             (phase >= 2UL * (BUZZER_HIGH_ON_MS + BUZZER_HIGH_OFF_MS) &&
              phase < 3UL * BUZZER_HIGH_ON_MS + 2UL * BUZZER_HIGH_OFF_MS);
      break;
    }
    case BUZZER_SENSOR_FAILURE: {
      const uint32_t cycle = 3UL * BUZZER_FAILURE_ON_MS +
                             2UL * BUZZER_FAILURE_GAP_MS + BUZZER_FAILURE_PAUSE_MS;
      const uint32_t phase = elapsed % cycle;
      beep = phase < BUZZER_FAILURE_ON_MS ||
             (phase >= BUZZER_FAILURE_ON_MS + BUZZER_FAILURE_GAP_MS &&
              phase < 2UL * BUZZER_FAILURE_ON_MS + BUZZER_FAILURE_GAP_MS) ||
             (phase >= 2UL * (BUZZER_FAILURE_ON_MS + BUZZER_FAILURE_GAP_MS) &&
              phase < 3UL * BUZZER_FAILURE_ON_MS + 2UL * BUZZER_FAILURE_GAP_MS);
      break;
    }
    case BUZZER_NORMAL:
    default: break;
  }
  write_buzzer(beep);
#else
  write_buzzer(false);
#endif
}

void print_wiring_summary() {
  Serial.println();
  Serial.println(F("========== GRAINSAFE ESP32 =========="));
  Serial.printf("Firmware %s  Device %s\n", GRAINSAFE_FIRMWARE_VERSION,
                GRAINSAFE_DEVICE_ID);
  Serial.println(F("--- Pin map (must match README section C) ---"));
  Serial.println(F("DS18B20 DATA   GPIO 4   (4.7k pull-up to 3.3V)"));
  Serial.println(F("I2C SDA / SCL  GPIO 21 / 22 (BME680 + OLED)"));
  Serial.println(F("DHT11 internal GPIO 16"));
  Serial.println(F("DHT11 external GPIO 17"));
  Serial.println(F("Fan MOSFET     GPIO 25  (12V fan on separate supply)"));
  Serial.println(F("HC-SR04 TRIG   GPIO 26"));
  Serial.println(F("HC-SR04 ECHO   GPIO 27  (via 1k/2k divider!)"));
  Serial.println(F("Green LED      GPIO 18"));
  Serial.println(F("Yellow LED     GPIO 19"));
  Serial.println(F("Red LED        GPIO 23"));
  Serial.println(F("Buzzer driver  GPIO 32"));
  Serial.println(F("---------------------------------------------"));
}

void print_serial_status(const SensorSnapshot& snap, const ReliabilityReport& rel,
                         const RiskReport& risk, const FanStatus& fan_status,
                         uint32_t now_ms) {
  auto t = [](const Reading& r) -> String {
    return r.valid ? String(r.value, 2) : String("--");
  };
  auto rh = [](const Reading& r) -> String {
    return r.valid ? String(r.value, 1) : String("--");
  };

  String line = "[" + String(now_ms / 1000.0, 1) + "s] U " +
                t(snap.zones[ZONE_UPPER].reading) + " M " +
                t(snap.zones[ZONE_MIDDLE].reading) + " L " +
                t(snap.zones[ZONE_LOWER].reading) + " | BME " + t(snap.bme_temp) +
                " C " + rh(snap.bme_humidity) + " % | DHTi " +
                rh(snap.dht_internal_humidity) + " % | DHTo " +
                t(snap.dht_external_temp) + " C " +
                rh(snap.dht_external_humidity) + " % | health " +
                String(rel.healthy) + "/" + String(rel.suspicious) + "/" +
                String(rel.failed) + " | risk " + risk_label(risk.state) +
                " | fan " + (fan_status.commanded_on ? "ON" : "OFF");
  Serial.println(line);
}

}  // namespace

/* ------------------------------------------------------------------------- */
/* setup()                                                                   */
/* ------------------------------------------------------------------------- */
void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(400);  /* give the USB-serial bridge time to attach */

  print_wiring_summary();

  configure_indicators();

  /* Fan first: guarantee a defined OFF output before anything else runs. */
  fan.begin(millis());

  /* Sensors initialise the I2C bus, which the OLED then uses. */
  sensors.begin();
  sensors.print_onewire_addresses();

  reliability.begin(millis());
  risk_engine.begin(millis());

  display.begin();
  comm.begin();

  Serial.printf("[boot] free heap %lu bytes\n", (unsigned long)ESP.getFreeHeap());
  Serial.println(F("[boot] fan commanded OFF; ventilation starts only on safe conditions"));
}

/* ------------------------------------------------------------------------- */
/* loop()                                                                    */
/* ------------------------------------------------------------------------- */
void loop() {
  uint32_t now = millis();

  /* 1. Acquire (non-blocking, internally rate-limited) */
  sensors.poll(now);
  const SensorSnapshot& snap = sensors.snapshot();

  /* 2. Assess reliability of every measurement */
  ReliabilityReport rel = reliability.evaluate(snap, now);

  /* 3. Rule-based risk state with reason + action */
  RiskReport risk = risk_engine.evaluate(snap, rel, now);

  /* 4. Local, safety-gated fan decision */
  fan.update(snap, rel, now);
  const FanStatus& fan_status = fan.status();

  /* 5. Local human interface */
  if (now - last_display_ms >= 500UL) {
    last_display_ms = now;
    display.update(snap, rel, risk, fan_status, now);
  }
  update_indicators(rel, risk, now);

  /* 6. Optional uplink (never blocks safety logic) */
  comm.update(snap, rel, risk, fan, now);

  /* 7. Serial diagnostics once per interval */
  if (last_serial_ms == 0 || now - last_serial_ms >= 15000UL) {
    last_serial_ms = now;
    print_serial_status(snap, rel, risk, fan_status, now);
  }

  delay(10);
}

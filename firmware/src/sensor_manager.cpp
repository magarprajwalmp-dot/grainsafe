/*
 * GRAINSAFE — sensor_manager.cpp
 * ---------------------------------------------------------------------------
 * Robust, non-blocking acquisition of:
 *   - 3 x DS18B20 on one shared OneWire bus, bound to physical ROM addresses
 *   - 1 x BME680 (I2C 0x76, falling back to 0x77)
 *   - 2 x DHT11 (internal co-located with BME680, external ambient)
 *   - 1 x HC-SR04 ultrasonic (optional, median filtered)
 *
 * Failure handling: a failed read sets valid=false and keeps the previous
 * value timestamp untouched. Values are never clamped, never zeroed.
 * ---------------------------------------------------------------------------
 */
#include "sensor_manager.h"

#include <math.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Adafruit_BME680.h>
#include <DHT.h>

SensorManager sensors;

namespace {

OneWire one_wire(PIN_ONEWIRE_BUS);
DallasTemperature ds18b20(&one_wire);

Adafruit_BME680 bme;

DHT dht_internal(PIN_DHT_INTERNAL, DHT11);
DHT dht_external(PIN_DHT_EXTERNAL, DHT11);

const char* const kZoneAddress[GRAIN_ZONE_COUNT] = {
    DS18B20_ADDR_UPPER, DS18B20_ADDR_MIDDLE, DS18B20_ADDR_LOWER};

const char* const kZoneName[GRAIN_ZONE_COUNT] = {"upper", "middle", "lower"};

bool in_range(float v, float lo, float hi) {
  return isfinite(v) && v >= lo && v <= hi;
}

/* Five HC-SR04 pings, median of the valid ones (single pings are noisy). */
float median_distance_cm() {
  const uint8_t kSamples = 5;
  float samples[kSamples];
  uint8_t valid = 0;

  for (uint8_t i = 0; i < kSamples; i++) {
    digitalWrite(PIN_ULTRASONIC_TRIG, LOW);
    delayMicroseconds(4);
    digitalWrite(PIN_ULTRASONIC_TRIG, HIGH);
    delayMicroseconds(10);
    digitalWrite(PIN_ULTRASONIC_TRIG, LOW);

    unsigned long us = pulseIn(PIN_ULTRASONIC_ECHO, HIGH, 30000UL);
    if (us == 0) continue;  /* timeout / no echo */

    float cm = (float)us * 0.0343f / 2.0f;  /* speed of sound 343 m/s */
    if (cm >= ULTRASONIC_MIN_VALID_CM && cm <= ULTRASONIC_MAX_VALID_CM) {
      samples[valid++] = cm;
    }
    delay(60);  /* avoid echo overlap between pings */
  }
  if (valid == 0) return NAN;

  /* Insertion sort (tiny array) */
  for (uint8_t i = 1; i < valid; i++) {
    float key = samples[i];
    int8_t j = (int8_t)i - 1;
    while (j >= 0 && samples[j] > key) {
      samples[j + 1] = samples[j];
      j--;
    }
    samples[j + 1] = key;
  }
  return samples[valid / 2];
}

float distance_to_fill_percent(float cm) {
  /* Linear interpolation between the calibrated empty and full distances.
   * Empty distance = sensor face to container bottom (no grain).
   * Full distance  = sensor face to desired grain surface.                   */
  const float span = ULTRASONIC_EMPTY_DISTANCE_CM - ULTRASONIC_FULL_DISTANCE_CM;
  if (span <= 0.0f || !isfinite(cm)) return NAN;
  float pct = (ULTRASONIC_EMPTY_DISTANCE_CM - cm) / span * 100.0f;
  if (pct < 0.0f) pct = 0.0f;
  if (pct > 100.0f) pct = 100.0f;
  return pct;
}

}  // namespace

/* ------------------------------------------------------------------------- */
/* Address helpers                                                           */
/* ------------------------------------------------------------------------- */

bool SensorManager::parse_address(const char* hex, uint8_t out[8]) {
  if (hex == nullptr) return false;
  size_t len = strlen(hex);
  if (len < 16) return false;  /* needs 16 hex characters */

  auto nibble = [](char c) -> int {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
  };

  for (uint8_t i = 0; i < 8; i++) {
    int hi = nibble(hex[i * 2]);
    int lo = nibble(hex[i * 2 + 1]);
    if (hi < 0 || lo < 0) return false;
    out[i] = (uint8_t)((hi << 4) | lo);
  }
  return true;
}

static String address_to_string(const uint8_t addr[8]) {
  char buf[17];
  snprintf(buf, sizeof(buf), "%02X%02X%02X%02X%02X%02X%02X%02X", addr[0], addr[1],
           addr[2], addr[3], addr[4], addr[5], addr[6], addr[7]);
  return String(buf);
}

/* ------------------------------------------------------------------------- */
/* begin()                                                                   */
/* ------------------------------------------------------------------------- */

void SensorManager::begin() {
  Serial.println(F("[sensors] initialising GRAINSAFE sensors"));

  /* ---- I2C bus (BME680 + OLED share it) ---- */
  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL, I2C_CLOCK_HZ);

  /* ---- BME680 ---- */
  snap_.bme_present = bme.begin(BME680_I2C_ADDR_PRIMARY);
  if (!snap_.bme_present) {
    snap_.bme_present = bme.begin(BME680_I2C_ADDR_ALT);
  }
  if (snap_.bme_present) {
    bme.setTemperatureOversampling(BME680_OS_8X);
    bme.setHumidityOversampling(BME680_OS_2X);
    bme.setPressureOversampling(BME680_OS_4X);
    bme.setIIRFilterSize(BME680_FILTER_SIZE_3);
    bme.setGasHeater(320, 150);  /* 320 C for 150 ms, Bosch default profile */
    Serial.println(F("[sensors] BME680 detected"));
  } else {
    Serial.println(F("[sensors] BME680 NOT detected on 0x76 or 0x77 - run an I2C scan"));
  }

  /* ---- OneWire bus ---- */
  begin_onewire();

  /* ---- DHT11 ---- */
  dht_internal.begin();
  dht_external.begin();
  snap_.dht_internal_present = true;  /* optimistic until first read fails */
  snap_.dht_external_present = true;

  /* ---- Ultrasonic (optional) ---- */
  if (ENABLE_ULTRASONIC) {
    pinMode(PIN_ULTRASONIC_TRIG, OUTPUT);
    pinMode(PIN_ULTRASONIC_ECHO, INPUT);
    digitalWrite(PIN_ULTRASONIC_TRIG, LOW);
    snap_.ultrasonic_present = true;
    Serial.println(F("[sensors] HC-SR04 enabled (ECHO must be level-shifted)"));
  } else {
    snap_.ultrasonic_present = false;
    Serial.println(F("[sensors] HC-SR04 disabled by ENABLE_ULTRASONIC"));
  }
}

void SensorManager::begin_onewire() {
  ds18b20.begin();
  ds18b20.setWaitForConversion(false);
  ds18b20.setCheckForConversion(true);

  device_count_ = ds18b20.getDeviceCount();
  Serial.printf("[sensors] DS18B20 devices found on bus: %u\n", device_count_);

  bool used[8] = {false};
  uint8_t discovered[8][8];
  uint8_t discovered_count = 0;

  for (uint8_t i = 0; i < device_count_ && i < 8; i++) {
    if (ds18b20.getAddress(discovered[discovered_count], i)) {
      discovered_count++;
    }
  }

  for (uint8_t z = 0; z < GRAIN_ZONE_COUNT; z++) {
    ZoneSensor& zone = snap_.zones[z];
    memset(zone.address, 0, 8);

    if (parse_address(kZoneAddress[z], zone.address)) {
      zone.address_string = address_to_string(zone.address);
      zone.address_verified = true;
      zone.present = ds18b20.isConnected(zone.address);
      if (!zone.present) {
        Serial.printf("[sensors] %s probe %s configured but NOT responding\n",
                      zone_label(z), zone.address_string.c_str());
      }
    } else {
      /* No configured address: fall back to discovery order. This keeps the
       * prototype usable on day one, but the mapping is NOT trustworthy and
       * reliability will report "Address not verified".                     */
      zone.address_verified = false;
      if (z < discovered_count) {
        memcpy(zone.address, discovered[z], 8);
        used[z] = true;
        zone.address_string = address_to_string(zone.address);
        zone.present = true;
        Serial.printf("[sensors] %s probe using discovery index %u (%s) - VERIFY\n",
                      zone_label(z), z, zone.address_string.c_str());
      } else {
        zone.present = false;
        Serial.printf("[sensors] %s probe has no address and no device was found\n",
                      zone_label(z));
      }
    }

    if (zone.present) {
      ds18b20.setResolution(zone.address, DS18B20_RESOLUTION_BITS);
    }
  }
  (void)used;
}

/* ------------------------------------------------------------------------- */
/* Identification helper                                                     */
/* ------------------------------------------------------------------------- */

void SensorManager::print_onewire_addresses() {
  Serial.println(F("--- DS18B20 identification -------------------------------"));
  Serial.println(F("Warm ONE probe at a time (pinch it for a few seconds) and"));
  Serial.println(F("watch which address changes. Record it in config.h."));
  uint8_t count = ds18b20.getDeviceCount();
  for (uint8_t i = 0; i < count; i++) {
    uint8_t addr[8];
    if (!ds18b20.getAddress(addr, i)) continue;
    Serial.printf("  index %u  address %s  temp %.2f C\n", i,
                  address_to_string(addr).c_str(), ds18b20.getTempC(addr));
  }
  Serial.println(F("---------------------------------------------------------"));
}

void grainsafe_scan_onewire_bus() {
  OneWire ow(PIN_ONEWIRE_BUS);
  uint8_t addr[8];
  Serial.println(F("Scanning OneWire bus on GPIO 4 ..."));
  uint8_t found = 0;
  ow.reset_search();
  while (ow.search(addr)) {
    char buf[17];
    snprintf(buf, sizeof(buf), "%02X%02X%02X%02X%02X%02X%02X%02X", addr[0], addr[1],
             addr[2], addr[3], addr[4], addr[5], addr[6], addr[7]);
    Serial.printf("  device %u: %s\n", found, buf);
    found++;
  }
  Serial.printf("Total devices: %u (expected 3)\n", found);
}

/* ------------------------------------------------------------------------- */
/* poll()                                                                    */
/* ------------------------------------------------------------------------- */

void SensorManager::poll(uint32_t now_ms) {
  snap_.snapshot_ms = now_ms;
  read_ds18b20(now_ms);
  read_bme680(now_ms);
  read_dht11(now_ms);
  read_ultrasonic(now_ms);
}

void SensorManager::read_ds18b20(uint32_t now) {
  /* Phase 1: ask the bus for a new conversion (non-blocking). */
  if (!conversion_pending_ && (last_ds_request_ms_ == 0 ||
                               now - last_ds_request_ms_ >= DS18B20_INTERVAL_MS)) {
    ds18b20.requestTemperatures();
    conversion_pending_ = true;
    conversion_request_ms_ = now;
    last_ds_request_ms_ = now;
    return;
  }

  /* Phase 2: collect it once the conversion time has elapsed. */
  if (!conversion_pending_ || now - conversion_request_ms_ < DS18B20_CONVERSION_MS) {
    return;
  }
  conversion_pending_ = false;

  for (uint8_t z = 0; z < GRAIN_ZONE_COUNT; z++) {
    ZoneSensor& zone = snap_.zones[z];

    if (!zone.address_string.length()) {
      zone.present = false;
      zone.reading.set_fail(now);
      continue;
    }

    zone.present = ds18b20.isConnected(zone.address);
    if (!zone.present) {
      zone.reading.set_fail(now);
      continue;
    }

    float c = ds18b20.getTempC(zone.address);

    if (c == DS18B20_DISCONNECTED_C || !isfinite(c)) {
      zone.reading.set_fail(now);
      continue;
    }
    if (fabsf(c - DS18B20_POWERON_DEFAULT_C) < 0.001f) {
      /* 85.0 C is the DS18B20 power-on default and almost always means a
       * conversion was not completed. Never treat it as a real temperature. */
      zone.power_on_default_seen = true;
      zone.reading.set_fail(now);
      continue;
    }
    if (!in_range(c, DS18B20_MIN_VALID_C, DS18B20_MAX_VALID_C)) {
      zone.reading.set_fail(now);
      continue;
    }
    zone.reading.set_ok(c, now);
  }
}

void SensorManager::read_bme680(uint32_t now) {
  if (!snap_.bme_present) {
    /* Try to re-initialise periodically in case the breakout browned out. */
    if (now - last_bme_reinit_ms_ >= 30000UL) {
      last_bme_reinit_ms_ = now;
      snap_.bme_present = bme.begin(BME680_I2C_ADDR_PRIMARY) ||
                          bme.begin(BME680_I2C_ADDR_ALT);
      if (snap_.bme_present) {
        bme.setTemperatureOversampling(BME680_OS_8X);
        bme.setHumidityOversampling(BME680_OS_2X);
        bme.setPressureOversampling(BME680_OS_4X);
        bme.setIIRFilterSize(BME680_FILTER_SIZE_3);
        bme.setGasHeater(320, 150);
        Serial.println(F("[sensors] BME680 re-initialised"));
      }
    }
    return;
  }

  if (last_bme_ms_ != 0 && now - last_bme_ms_ < BME_INTERVAL_MS) return;
  last_bme_ms_ = now;

  if (!bme.performReading()) {
    snap_.bme_temp.set_fail(now);
    snap_.bme_humidity.set_fail(now);
    snap_.bme_pressure.set_fail(now);
    snap_.bme_gas.set_fail(now);
    if (snap_.bme_temp.consecutive_failures >= RELIABILITY_FAIL_THRESHOLD) {
      snap_.bme_present = false;  /* triggers re-init above */
      Serial.println(F("[sensors] BME680 stopped responding"));
    }
    return;
  }

  float t = bme.temperature;
  float rh = bme.humidity;
  float p = bme.pressure / 100.0f;  /* Pa -> hPa */
  float gas = bme.gas_resistance;

  if (in_range(t, BME_MIN_VALID_C, BME_MAX_VALID_C)) {
    snap_.bme_temp.set_ok(t, now);
  } else {
    snap_.bme_temp.set_fail(now);
  }

  if (in_range(rh, 0.0f, 100.0f)) {
    snap_.bme_humidity.set_ok(rh, now);
  } else {
    snap_.bme_humidity.set_fail(now);
  }

  if (in_range(p, BME_MIN_PRESSURE_HPA, BME_MAX_PRESSURE_HPA)) {
    snap_.bme_pressure.set_ok(p, now);
  } else {
    snap_.bme_pressure.set_fail(now);
  }

  /* Gas resistance is only meaningful after the heater has stabilised; the
   * BME680 reports 0 or a wildly out-of-range value while warming up.       */
  if (in_range(gas, BME_MIN_GAS_OHMS, BME_MAX_GAS_OHMS)) {
    snap_.bme_gas.set_ok(gas, now);
  } else {
    snap_.bme_gas.set_fail(now);
  }
}

void SensorManager::read_dht11(uint32_t now) {
  if (last_dht_ms_ != 0 && now - last_dht_ms_ < DHT_INTERVAL_MS) return;
  last_dht_ms_ = now;

  /* DHT11 returns NAN when the checksum fails or the sensor is missing. */
  float in_t = dht_internal.readTemperature();
  float in_rh = dht_internal.readHumidity();
  if (isfinite(in_t) && in_range(in_t, DHT_MIN_VALID_C, DHT_MAX_VALID_C)) {
    snap_.dht_internal_temp.set_ok(in_t, now);
  } else {
    snap_.dht_internal_temp.set_fail(now);
  }
  if (isfinite(in_rh) && in_range(in_rh, DHT_MIN_VALID_RH, DHT_MAX_VALID_RH)) {
    snap_.dht_internal_humidity.set_ok(in_rh, now);
  } else {
    snap_.dht_internal_humidity.set_fail(now);
  }
  snap_.dht_internal_present =
      snap_.dht_internal_temp.consecutive_failures < RELIABILITY_FAIL_THRESHOLD ||
      snap_.dht_internal_humidity.consecutive_failures < RELIABILITY_FAIL_THRESHOLD;

  float ex_t = dht_external.readTemperature();
  float ex_rh = dht_external.readHumidity();
  if (isfinite(ex_t) && in_range(ex_t, DHT_MIN_VALID_C, DHT_MAX_VALID_C)) {
    snap_.dht_external_temp.set_ok(ex_t, now);
  } else {
    snap_.dht_external_temp.set_fail(now);
  }
  if (isfinite(ex_rh) && in_range(ex_rh, DHT_MIN_VALID_RH, DHT_MAX_VALID_RH)) {
    snap_.dht_external_humidity.set_ok(ex_rh, now);
  } else {
    snap_.dht_external_humidity.set_fail(now);
  }
  snap_.dht_external_present =
      snap_.dht_external_temp.consecutive_failures < RELIABILITY_FAIL_THRESHOLD ||
      snap_.dht_external_humidity.consecutive_failures < RELIABILITY_FAIL_THRESHOLD;
}

void SensorManager::read_ultrasonic(uint32_t now) {
  if (!ENABLE_ULTRASONIC) {
    snap_.ultrasonic_present = false;
    return;
  }
  if (last_ultrasonic_ms_ != 0 && now - last_ultrasonic_ms_ < ULTRASONIC_INTERVAL_MS) {
    return;
  }
  last_ultrasonic_ms_ = now;

  float cm = median_distance_cm();
  if (isfinite(cm)) {
    snap_.ultrasonic_present = true;
    snap_.distance_cm.set_ok(cm, now);
    float pct = distance_to_fill_percent(cm);
    if (isfinite(pct)) {
      snap_.fill_percent.set_ok(pct, now);
    } else {
      snap_.fill_percent.set_fail(now);
    }
  } else {
    snap_.distance_cm.set_fail(now);
    snap_.fill_percent.set_fail(now);
    if (snap_.distance_cm.consecutive_failures >= RELIABILITY_FAIL_THRESHOLD) {
      snap_.ultrasonic_present = false;
    }
  }
}

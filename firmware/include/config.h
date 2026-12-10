/*
 * GRAINSAFE — config.h
 * ---------------------------------------------------------------------------
 * CENTRAL configuration for the ESP32 firmware.
 *
 * Rule: no GPIO number, threshold or timing constant may be hard-coded
 * anywhere else in the firmware. Everything lives here so the pin map in this
 * file is the single source of truth and always matches README.md.
 *
 * Board assumption: ESP32-WROOM-32 DevKit (30-pin / 38-pin variants use the
 * same GPIO numbering). GPIO 6..11 are wired to the on-board SPI flash on
 * every ESP32 module and must never be used. GPIO 34..39 are input-only.
 * The map below avoids both.
 *
 * IMPORTANT: thresholds marked "DEMO ONLY" are provisional prototype values
 * for a cardboard/plastic demonstration container. They are NOT validated
 * grain-storage limits for rice, and they are NOT universal agronomic advice.
 * Change them in this file (and in backend/config.py) once you have real
 * guidance for your grain type and storage setup.
 * ---------------------------------------------------------------------------
 */
#ifndef GRAINSAFE_CONFIG_H
#define GRAINSAFE_CONFIG_H

/* ----------------------------- Identity --------------------------------- */
#define GRAINSAFE_FIRMWARE_VERSION "1.0.0"
#define GRAINSAFE_DEVICE_ID        "GRAINSAFE_01"

/* Arduino-ESP32 core version guard for the LEDC (PWM) API, which changed in
 * core 3.x. Defined by the core; the fallback keeps older cores compiling. */
#ifndef ESP_ARDUINO_VERSION_MAJOR
#define ESP_ARDUINO_VERSION_MAJOR 2
#endif

/* --------------------------- Feature flags ------------------------------ */
/* Ultrasonic grain-level sensing is optional. Set to true only after the
 * HC-SR04 Echo line is level-shifted to 3.3 V (see README section D).        */
#define ENABLE_ULTRASONIC  false
#define ENABLE_OLED        true
#define ENABLE_BUZZER      true

/* ---------------------------- GPIO map ---------------------------------- */
/* Component                     Function              ESP32 GPIO           */
#define PIN_ONEWIRE_BUS         4     /* DS18B20 x3 shared DATA (4.7k pull-up) */
#define PIN_I2C_SDA             21    /* BME680 + SSD1306 OLED SDA             */
#define PIN_I2C_SCL             22    /* BME680 + SSD1306 OLED SCL             */
#define PIN_DHT_INTERNAL        16    /* Internal DHT11 DATA                   */
#define PIN_DHT_EXTERNAL        17    /* External DHT11 DATA                   */
#define PIN_FAN_CONTROL         25    /* MOSFET driver control / PWM           */
#define PIN_ULTRASONIC_TRIG     26    /* HC-SR04 TRIG (3.3 V drive is OK)      */
#define PIN_ULTRASONIC_ECHO     27    /* HC-SR04 ECHO via 1k/2k divider        */
#define PIN_LED_GREEN           18    /* 220 ohm -> LED anode                  */
#define PIN_LED_YELLOW          19    /* 220 ohm -> LED anode                  */
#define PIN_LED_RED             23    /* 220 ohm -> LED anode                  */
#define BUZZER_PIN              32    /* MH-FMD signal; GPIO 26 remains TRIG   */
#define PIN_BUZZER              BUZZER_PIN

/* ------------------------- I2C / display -------------------------------- */
#define I2C_CLOCK_HZ            100000UL
#define BME680_I2C_ADDR_PRIMARY 0x76  /* Most breakouts; 0x77 if SDO is high   */
#define BME680_I2C_ADDR_ALT     0x77
#define OLED_I2C_ADDR           0x3C
#define OLED_WIDTH              128
#define OLED_HEIGHT             64

/* --------------------- DS18B20 physical addresses ----------------------- */
/*
 * 64-bit ROM addresses of the three probes, as printed by the firmware's
 * "scan" mode in setup() (see README section H.9). Copy them here after the
 * identification procedure. Index order is NOT trusted: the firmware maps by
 * address, so probe 1 can be any physical device.
 *
 * Leave a string empty ("") only for a first run; the firmware will then fall
 * back to discovery order and report address_verified = false, and the
 * reliability engine will flag "Address not verified".
 */
#define DS18B20_ADDR_UPPER  "28FF641E811603C5"   /* EXAMPLE — replace        */
#define DS18B20_ADDR_MIDDLE "28FF641E811603A6"   /* EXAMPLE — replace        */
#define DS18B20_ADDR_LOWER  "28FF641E8116037F"   /* EXAMPLE — replace        */

#define DS18B20_RESOLUTION_BITS 11    /* 11-bit = 0.125 C, 375 ms conversion   */
#define DS18B20_CONVERSION_MS   400   /* > 375 ms conversion time              */

/* --------------------------- Timing ------------------------------------- */
#define DS18B20_INTERVAL_MS     5000UL
#define DHT_INTERVAL_MS         5000UL   /* DHT11 max sample rate is 1 Hz      */
#define BME_INTERVAL_MS         5000UL
#define ULTRASONIC_INTERVAL_MS  10000UL
#define UPLOAD_INTERVAL_MS      15000UL
#define FAN_COMMAND_POLL_INTERVAL_MS 2000UL
#define DISPLAY_INTERVAL_MS     3500UL
#define SERIAL_BAUD             115200

/* ------------------------ Sensor plausibility --------------------------- */
/* Physical measurement range of each sensor is wider than this: these are
 * "plausible for a grain storage prototype" limits. Values outside them are
 * reported as INVALID (never clamped, never replaced by zero).               */
#define DS18B20_MIN_VALID_C     (-20.0f)
#define DS18B20_MAX_VALID_C     (75.0f)
#define DHT_MIN_VALID_C         (0.0f)
#define DHT_MAX_VALID_C         (55.0f)
#define DHT_MIN_VALID_RH        (1.0f)
#define DHT_MAX_VALID_RH        (100.0f)
#define BME_MIN_VALID_C         (-40.0f)
#define BME_MAX_VALID_C         (85.0f)
#define BME_MIN_PRESSURE_HPA    (300.0f)
#define BME_MAX_PRESSURE_HPA    (1100.0f)
#define BME_MIN_GAS_OHMS        (1000.0f)
#define BME_MAX_GAS_OHMS        (10000000.0f)

/* HC-SR04 calibration (optional feature). Measure with a ruler:
 *   EMPTY = sensor face to container bottom with the container empty
 *   FULL  = sensor face to the grain surface when the container is full     */
#define ULTRASONIC_EMPTY_DISTANCE_CM 38.0f
#define ULTRASONIC_FULL_DISTANCE_CM   6.0f
#define ULTRASONIC_MIN_VALID_CM       2.0f
#define ULTRASONIC_MAX_VALID_CM     400.0f

/* DS18B20 special raw values (DallasTemperature / datasheet) */
#define DS18B20_DISCONNECTED_C  (-127.0f)
#define DS18B20_POWERON_DEFAULT_C (85.0f)

/* ---------------------- Reliability engine ------------------------------ */
#define RELIABILITY_STALE_MS          90000UL  /* reading older than this     */
#define RELIABILITY_FAIL_THRESHOLD    3        /* consecutive bad polls       */
#define RELIABILITY_STUCK_WINDOW      6        /* samples compared            */
#define RELIABILITY_STUCK_REF_DELTA_C 0.8f     /* reference moved, sensor not */
#define RELIABILITY_STUCK_SELF_BAND_C 0.05f    /* "unchanged" band            */

/* Cross-sensor comparison tolerances between CO-LOCATED sensors only.
 * BME680 accuracy ~ +/-0.5 C / +/-3 %RH; DHT11 ~ +/-2 C / +/-5 %RH.
 * Tolerances are the sum of the two accuracies plus margin. These are
 * starting values — replace them with your own calibration results.         */
#define RELIABILITY_TEMP_DISAGREE_C   3.0f
#define RELIABILITY_RH_DISAGREE_PCT   8.0f
#define RELIABILITY_DISAGREE_SAMPLES  5   /* consecutive samples to confirm   */

/* -------------------- Risk thresholds (DEMO ONLY) ----------------------- */
#define RISK_TEMP_WATCH_C        30.0f  /* DEMO ONLY: absolute temperature  */
#define RISK_TEMP_ELEVATED_C     34.0f  /* DEMO ONLY                        */
#define RISK_TEMP_CRITICAL_C     38.0f  /* DEMO ONLY                        */
#define RISK_DELTA_WATCH_C        3.0f  /* DEMO ONLY: upper-mid-low spread  */
#define RISK_DELTA_ELEVATED_C     5.0f  /* DEMO ONLY                        */
#define RISK_DELTA_CRITICAL_C     7.0f  /* DEMO ONLY                        */
#define RISK_RH_WATCH_PCT        70.0f  /* DEMO ONLY: internal RH           */
#define RISK_RH_ELEVATED_PCT     75.0f  /* DEMO ONLY                        */
#define RISK_RH_CRITICAL_PCT     80.0f  /* DEMO ONLY                        */
#define RISK_TREND_WATCH_C_MIN    0.05f /* DEMO ONLY: C per minute          */
#define RISK_TREND_ELEVATED_C_MIN 0.10f /* DEMO ONLY                        */
/* A slope on its own is noisy. Require at least this much net change across
 * the window before a trend rule may fire, so ordinary sensor noise on a
 * stable layer cannot raise a warning. */
#define RISK_TREND_MIN_RISE_C      0.6f
#define RISK_PERSISTENCE_SAMPLES  3     /* samples before escalation        */
#define RISK_BASELINE_SAMPLES     12    /* rolling history for baseline     */

/* ------------------ Ventilation control (DEMO ONLY) --------------------- */
#define FAN_RH_TRIGGER_PCT        70.0f  /* internal RH that requests air    */
#define FAN_RH_HYSTERESIS_PCT      5.0f  /* must fall below 65 % to stop     */
#define FAN_MIN_AH_DELTA_G_M3      1.5f  /* outside must be this much drier  */
#define FAN_DEWPOINT_MARGIN_C      1.5f  /* Td_out must stay below coldest   */
#define FAN_MIN_OFF_MS            300000UL /* 5 min between cycles           */
#define FAN_MAX_ON_MS             900000UL /* 15 min continuous limit        */
#define FAN_PERSISTENCE_SAMPLES    3     /* samples before switching ON      */
#define FAN_DATA_STALE_MS         90000UL
#define FAN_PWM_PERCENT            70     /* 0..100, MOSFET must be logic-level */
#define FAN_TOPIC_AUTOMATIC        "AUTO"

/* --------------------------- Wi-Fi / backend ---------------------------- */
/* secrets.h is generated from secrets.example.h and is git-ignored.          */
#if __has_include("secrets.h")
  #include "secrets.h"
#else
  #warning "secrets.h not found - copying secrets.example.h and filling it in is required for Wi-Fi upload."
  #define WIFI_SSID     ""
  #define WIFI_PASSWORD ""
  #define BACKEND_HOST  "192.168.1.100"
  #define BACKEND_PORT  5000
  #define GRAINSAFE_DEVICE_TOKEN ""
#endif

#define BACKEND_PATH          "/api/readings"
#define FAN_COMMAND_PATH      "/api/device/fan/commands/poll"
#define WIFI_RETRY_INTERVAL_MS 15000UL
#define HTTP_TIMEOUT_MS        8000

/* --------------------------- Buzzer / LEDs ------------------------------ */
#define SENSOR_DISAGREEMENT_TEXT "Sensor disagreement - independent verification required"

/* Set to 1 when the module sounds with a HIGH signal, 0 for active-LOW. */
#define BUZZER_ACTIVE_HIGH      1
#define BUZZER_WARNING_ON_MS    120UL
#define BUZZER_WARNING_OFF_MS   4880UL
#define BUZZER_HIGH_ON_MS       180UL
#define BUZZER_HIGH_OFF_MS      220UL
#define BUZZER_HIGH_PAUSE_MS    900UL
#define BUZZER_FAILURE_ON_MS    80UL
#define BUZZER_FAILURE_GAP_MS   100UL
#define BUZZER_FAILURE_PAUSE_MS 1200UL

#endif /* GRAINSAFE_CONFIG_H */

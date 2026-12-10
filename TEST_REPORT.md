# GRAINSAFE — TEST REPORT

**Date:** 4 December 2026
**Environment:** macOS (darwin), Python 3.9.6, Node v24.18.0
**Python packages:** Flask 3.1.3, pandas 2.3.3, numpy 2.0.2, scikit-learn 1.6.1, joblib
**Firmware toolchain:** PlatformIO Core 6.2.0, `platform = espressif32` 9.0.0
(Arduino-ESP32 core 4.0.0), xtensa-esp-elf 15.2.0

This report distinguishes clearly between **software verified here** and
**hardware verification that has not happened**. No sensor was physically
connected during this work, and no binary was flashed to a board.

---

## 1. Summary

| Area | Result |
|---|---|
| Python test suite (unittest) | **105 passed, 0 failed** |
| Python test suite (pytest) | **105 passed, 0 failed** |
| Python module compilation (`compileall`) | **passed** (backend, scripts, tests) |
| JavaScript syntax (`node --check`, 6 dashboard files + frontend check) | **passed** |
| Chart.js / matrix registration and thermal data checks | **passed** (Chart.js 4.5.1, matrix 2.0.1) |
| Backend startup + every API endpoint | **passed** (all `200`; ingest `201`) |
| End-to-end simulator → backend → SQLite → API | **passed** (10 scenarios exercised) |
| Isolation Forest training + inference | **passed** (simulated baseline, 396 rows) |
| Source isolation (live vs simulated) | **passed** |
| Firmware compile (PlatformIO, `pio run`) | **passed** (`[SUCCESS]`, RAM 16.8 %, flash 34.8 %) |
| Firmware upload / on-device run | **NOT RUN** (no board attached) |
| Physical hardware tests | **NOT RUN** (no hardware) |
| Browser / visual dashboard review | **NOT RUN** (no browser available) |

---

## 2. Automated test results

Command:

```bash
python -m unittest discover -s tests -v
python -m pytest -q tests
```

Result: `Ran 105 tests … OK` and `105 passed`.

Five fan-control API tests cover request validation, device authentication, command
expiry, duplicate delivery, and acknowledgement. Thermal heatmap client checks pass
with `node tests/test_thermal_matrix.js`.

| File | Tests | Covers |
|---|---|---|
| `test_sensor_validation.py` | 25 | Payload shape, numeric coercion, zero kept, out-of-range → null (not clamped), NaN/inf/string/bool rejection, humidity bounds, "no usable measurement" → 400, invalid source, simulated ingest switch, ultrasonic gating, device-id fallback, health normalisation, unknown state, HEALTHY-with-no-value downgrade, persistent disagreement, stuck-probe evidence, FAILED never downgraded |
| `test_features.py` | 21 | Magnus saturation pressure, absolute humidity at two reference points (11.5 g/m³ @ 25 °C/50 %RH), dew point (13.86 °C), invalid input → NaN, temperature spread, slope per minute, missing-value handling, layer rates, log-scale gas trend, persistence counting, model-feature completeness |
| `test_risk_engine.py` | 14 | NORMAL, single hot sample does not alarm, CRITICAL/WATCH temperature, layer spread, high humidity, sensor fault dominance, insufficient data, missing humidity, empty input, suspicious-sensor caution, rising trend, noisy-slope rejection, status helpers |
| `test_fan_safety.py` | 15 | Safe ventilation allowed, below-trigger refusal, wet external air blocked, dew-point block, missing data lockout, NaN lockout, invalid RH lockout, hysteresis on/off, JSON-safe output |
| `test_api.py` | 25 | `/api/health`, ingest, stored nulls, 400 paths, simulated ingest switch, validation issues, overview shape, history and range filters, historical health transitions, sensor health, device status, offline detection, CSV export, alerts, fan transitions, simulation isolation, reset, 404, dashboard and vendor asset routes |

### Test failures found and corrected during development

These were real defects, not cosmetic test edits:

1. **Absolute-humidity unit error (real physics bug).** The Magnus constant 216.7
   is only valid when vapour pressure is in **hPa**; the code passed **Pa**,
   making every humidity value 100× too large. Fixed in
   `backend/fan_safety.py` and `firmware/fan_controller.cpp`, and pinned by
   reference-value tests (11.5 g/m³ at 25 °C / 50 %RH).
2. **Variable shadowing** in `feature_engineering.compute_features`
   (`layer_rates = layer_rates(frame)`) raised `UnboundLocalError` for every
   risk assessment. Renamed and covered by all risk tests.
3. **Layer-spread rule silently skipped** when a caller supplied raw rows
   without the precomputed `delta_temperature` column. The risk engine now
   recomputes the spread from the three layer columns.
4. **Unknown health state** was normalised to HEALTHY when a value was present.
   It is now SUSPICIOUS, as intended.
5. **Simulated disagreement** was flagged before the difference exceeded the
   configured tolerance, contradicting the backend. The simulator now applies
   the same tolerance.
6. **False trend alarms from sensor noise** (found in end-to-end testing, not
   unit tests). A regression fit over a short noisy window could read
   0.6 °C/min while the layer had moved 0.15 °C. Firmware and backend now
   require both a slope **and** a minimum net rise (0.6 °C, DEMO) before a
   trend rule fires. Regression test added; the normal scenario now reports
   NORMAL with changed 0.15 °C.

Two initial test expectations were also wrong and were corrected to match the
physics/maths (least-squares slope with a gap, and the Magnus value versus the
tabulated 3169 Pa reference).

---

## 3. Backend startup and endpoint verification

Started with:

```bash
GRAINSAFE_PORT=5002 GRAINSAFE_DB=/tmp/grainsafe_final.db .venv/bin/python backend/app.py
```

| Endpoint | Status |
|---|---|
| `GET /api/health` | 200 |
| `GET /api/latest` | 200 |
| `GET /api/history?hours=1` | 200 |
| `GET /api/sensors/health` | 200 |
| `GET /api/alerts` | 200 |
| `GET /api/fan/activity` | 200 |
| `GET /api/activity` | 200 |
| `GET /api/device/status` | 200 |
| `GET /api/overview` | 200 |
| `GET /api/export/csv` | 200, `text/csv`, attachment header |
| `GET /` | 200, dashboard HTML with all six views |
| `POST /api/readings` | 201 for valid data, 400 for unusable data, 403/400 for disabled simulation |

Static assets served: `style.css` (28.8 kB), `app.js`, `charts.js`, `heatmap.js`,
`sensors.js`, `fan.js` — all `200`.

---

## 4. End-to-end simulation evidence

The simulator posts the real payload contract with `"source": "simulated"`:

| Scenario | Observed result |
|---|---|
| `normal` | Risk NORMAL, all six sensors HEALTHY, fan OFF (not required) |
| `lower-rise` | Risk ELEVATED; per-layer trend reason with °C/min and net change |
| `sensor-disconnect` | `ds18b20_lower` FAILED with -127 °C reason; risk SENSOR_FAULT; alert opened |
| `sensor-disagreement` | BME680 and DHT11 both SUSPICIOUS with "independent verification required"; comparison panel shows the difference and tolerances |
| `external-suitable` | Fan commanded **ON** after the persistence window, reason recorded, cycle counted |
| `external-unsuitable` | Fan held OFF with the external-air reason; no cycle |
| `humidity-rise` | Internal humidity alert (WATCH/ELEVATED) with "relative humidity is not grain moisture content" wording |
| `fan-cycle` | Repeated ON/OFF transitions with reasons in the timeline |

Additional verified behaviour:

* Alerts open on escalation and resolve on return to normal.
* Fan events are recorded only on commanded-state changes (no duplicates).
* CSV export writes an **empty** cell for a missing value, never `0`.
* Offline detection flips the overview to `OFFLINE` when the newest record is
  older than the configured threshold.
* `/api/simulation/reset` deletes simulated rows only; live rows remain.

## 5. Firmware build (PlatformIO)

Command, from the repository root (cold PlatformIO cache):

```bash
pio run
```

Result: **`[SUCCESS]`, exit code 0**, `Took 21.74 seconds` on the incremental rebuild and
`[SUCCESS]` again after `pio run -t clean`.

| Item | Value |
|---|---|
| PlatformIO Core | 6.2.0 |
| `platform = espressif32` | 9.0.0 |
| Arduino-ESP32 core | 4.0.0 |
| xtensa-esp-elf toolchain | 15.2.0 |
| RAM | 55 084 B / 327 680 B (16.8 %) |
| Flash | 1 091 967 B / 3 145 728 B (34.7 %, `huge_app.csv`) |
| Binary | `.pio/build/esp32dev/firmware.bin`, 1 107 264 B |

The seven translation units (`main`, `sensor_manager`, `reliability`, `risk_engine`,
`fan_controller`, `display_manager`, `communication`) compile and link together against the
seven libraries declared in `lib_deps`. The build was repeated with
`firmware/include/secrets.h` present (copied from the example) to confirm the documented
credential path, and with the file removed to confirm the offline fallback.

### Defect found by the compiler

**`risk_engine.cpp`: `invalid use of 'void'`.** The elevated-temperature message called
`String(kZoneName[z]).toLowerCase().c_str()`. Arduino's `String::toLowerCase()` mutates the
string and returns `void`, so `.c_str()` was called on `void` and the build stopped. A manual
read of the source did not catch it; the compiler did. Fixed by passing `kZoneName[z]`
directly — the sentence now reads "… above the DEMO elevated limit of 34.0 C. Inspect the
LOWER zone."

A `%u` versus `uint32_t` format mismatch in `main.cpp` (`ESP.getFreeHeap()`) was corrected to
`%lu` with an explicit cast.

### Expected, non-fatal warning

`config.h` emits `#warning "secrets.h not found …"` (once per translation unit) while
`firmware/include/secrets.h` is absent. The firmware builds and runs offline with empty
credentials, so this is a reminder, not a failure.

### What the build does not prove

No board was attached: `pio run -t upload`, flashing, boot output and every on-device
behaviour (OLED, fan MOSFET, sensor reads, Wi-Fi upload) remain **unverified**.

---

## 6. Anomaly model

* Generated 400 **simulated** rows (`generate_demo_data.py --rows 400 --interval 3`).
* Trained an Isolation Forest baseline: 396 usable rows, 0 skipped,
  contamination 0.03.
* `/api/health` reported `model_state: ready`; the dashboard reports
  training rows, training time and baseline source.
* Scoring a simulated reading returned a score plus the top deviating features.
* Posting a **live** reading while only a simulated baseline exists returned
  `state: source_mismatch` with **no score** — simulated and live data are never
  mixed.
* With no model present, the API returns `collecting_baseline` and `score: null`
  (no fabricated value).

The trained artefact (`backend/models/isolation_forest.joblib`) is a
**simulated-baseline demonstration model**, is git-ignored, and must not be
interpreted as a spoilage classifier.

---

## 7. Tests NOT run, and why

| Not run | Reason | What is required |
|---|---|---|
| Firmware upload and on-device run | No ESP32 board attached to this machine | `pio run -t upload` with the board connected, then `pio device monitor` |
| DS18B20 measurement | No hardware connected | Probe identification, depth mapping, -127/85 °C fault injection |
| BME680 / DHT11 measurement | No hardware connected | Init, range, co-location comparison, disconnection |
| OLED rendering | No hardware connected | Screen rotation and legibility |
| Fan switching / MOSFET | No 12 V fan or driver | Interlock tests with the driver and a bench supply |
| HC-SR04 | Optional feature disabled by default | Divider verification, median filtering on real surfaces |
| Visual dashboard review | No Chrome/Chromium installed in this environment | Open `http://localhost:5000` and review layout at desktop and mobile widths |
| Long-duration stability | Only short runs were practical | Hours of data: memory, SQLite growth, Wi-Fi reconnects |

The firmware now **does** compile (section 5). Compilation proves the sources are
consistent with the declared library versions; it says nothing about sensor accuracy,
fan switching, OLED legibility or Wi-Fi behaviour on real hardware.

---

## 8. Hardware verification still required

1. Confirm your ESP32 board is a WROOM-32 DevKit; otherwise re-check the pin map.
2. Measure 3.3 V / 5 V rails before connecting sensors.
3. Verify the DS18B20 ROM addresses and fill them into `firmware/config.h`.
4. Validate the fan driver's terminal labels and logic-level gate operation with
   a multimeter before connecting the fan.
5. Confirm the HC-SR04 ECHO divider output is ≤ 3.3 V before enabling
   `ENABLE_ULTRASONIC`.
6. Run the fan interlock tests in README section K with the fan disconnected
   first.
7. Compare both internal humidity sensors against a reference hygrometer and
   record offsets.
8. Check that the OLED is readable in the intended lighting.
9. Run the system for at least 24 hours and watch SQLite size and Wi-Fi
   reconnection behaviour.

---

## 9. Reproduce these results

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python -m unittest discover -s tests -v
python -m pytest -q tests
for f in dashboard/static/js/*.js; do node --check "$f"; done
node tests/test_thermal_matrix.js

pip install platformio        # firmware build
pio run

python backend/app.py                 # then open http://localhost:5000
python scripts/simulator.py --scenario lower-rise --interval 3
```

The thermal matrix check covers Chart.js and matrix registration, three physical rows, timestamp
sorting, missing/failed values, suspicious readings, baseline readiness and deviation calculation.
A full browser visual review has not been performed.

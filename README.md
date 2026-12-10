# GRAINSAFE — Multi-Zone Grain Storage Monitoring and Early Warning System

> A low-cost ESP32 + Python prototype that monitors grain storage climate at three depths,
> assesses whether its own sensors can be trusted, explains its warnings, and demonstrates
> condition-aware ventilation.

**Read this first:** GRAINSAFE reports **environmental conditions, sensor reliability and a
storage-risk indication**. It does **not** detect spoilage. It cannot see mould, insects or
mycotoxins, and it never tells you that grain is safe or unsafe to eat.

---

## Table of contents

1. [What this project is](#a-project-description)
2. [What it is not](#what-this-project-is-not)
3. [Component list](#b-complete-component-list)
4. [GPIO connection table](#c-exact-gpio-connection-table)
5. [Component-to-ESP32 wiring](#d-component-to-esp32-wiring)
6. [Wiring diagrams](#e-wiring-diagrams)
7. [Installation positions](#f-sensor-installation-positions)
8. [Libraries and dependencies](#g-libraries-and-dependencies)
9. [Firmware build and upload](#h-esp32-firmware-build-and-upload-instructions)
10. [Backend setup](#i-python-backend-setup)
11. [Dashboard access](#j-dashboard-access)
12. [LIVE THERMAL HEATMAP](#live-thermal-heatmap)
13. [Using the dashboard](#using-the-dashboard)
14. [API reference](#api-reference)
15. [Simulation mode](#simulation-mode)
16. [Testing](#k-testing)
17. [Troubleshooting](#l-troubleshooting)
18. [Calibration and limitations](#m-calibration-and-limitations)
19. [Safety](#n-safety)
20. [Project structure](#project-structure)

---

## A. Project description

GRAINSAFE monitors a grain container with:

* **3 × DS18B20** waterproof probes at **upper / middle / lower** depths in the grain mass.
* **1 × BME680** for internal temperature, relative humidity, pressure and an experimental
  gas-resistance signal.
* **2 × DHT11**: one **inside** (co-located with the BME680), one **outside** (ambient air).
* **1 × SSD1306 OLED** for a local readout that keeps working with no laptop.
* **1 × 12 V blower fan** switched by a MOSFET module, driven by the ESP32.
* **3 LEDs + 1 active buzzer** for local status.
* **Optional HC-SR04** for an approximate grain-surface distance.

The ESP32 does three jobs on its own:

1. **Acquire and validate** every measurement — invalid values are discarded, never zeroed.
2. **Assess sensor reliability** (HEALTHY / SUSPICIOUS / FAILED) with a written reason.
3. **Decide locally** whether ventilation is safe, and drive the fan. This works with the
   Wi-Fi off and the laptop closed.

The Python backend adds the parts a microcontroller should not do: durable SQLite history,
long-window features, alerts, an optional Isolation Forest anomaly baseline, and the
dashboard with a three-point thermal profile, reliability table, trends and fan timeline.

### What this project is not

* It is **not** a spoilage detector, a mould detector or a mycotoxin sensor.
* BME680 **gas resistance is not CO₂**, not mould, and not proof of spoilage. It is a broad,
  unspecific VOC-related signal.
* **Relative humidity of the air is not grain moisture content.** They are different
  quantities; a hygrometer cannot replace a grain moisture meter.
* The three probes describe **three points**, not a continuous thermal image of the grain.
* The Isolation Forest is an **unsupervised novelty detector** over environmental features.
  It has no labelled grain-quality data, so it has no accuracy figure and its score is **not**
  a probability of spoilage.
* Fan state is a **commanded** state. There is no tachometer or airflow sensor, so the
  system cannot prove the fan is physically turning.
* Ultrasonic distance is **not** a grain-mass measurement; a sloping or cratered grain
  surface can mislead it badly.

---

## B. Complete component list

| # | Component | Qty | Purpose |
|---|---|---|---|
| 1 | ESP32 DevKit (ESP32-WROOM-32 assumed) | 1 | Controller, Wi-Fi, local rules and fan output |
| 2 | DS18B20 waterproof probe | 3 | Grain temperature at three depths |
| 3 | 4.7 kΩ resistor (¼ W) | 1 | OneWire DATA pull-up to 3.3 V |
| 4 | BME680 breakout (I²C) | 1 | Internal temperature, RH, pressure, gas resistance |
| 5 | DHT11 module or bare sensor | 2 | Internal (co-located) and external relative humidity + temperature |
| 6 | SSD1306 0.96" OLED, I²C, 128×64 | 1 | Local display |
| 7 | 12 V 5015 centrifugal blower | 1 | Demonstration ventilation |
| 8 | MOSFET fan-driver module (logic-level, 3.3 V compatible) | 1 | Switches the 12 V fan from a GPIO |
| 9 | 12 V DC power supply, rated above the fan's current | 1 | Separate fan supply |
| 10 | HC-SR04 ultrasonic sensor (**optional**) | 1 | Approximate grain-surface distance |
| 11 | 1 kΩ and 2 kΩ resistors | 1 each | ECHO voltage divider (5 V → ~3.3 V) |
| 12 | Green, yellow, red LEDs | 1 each | Local status |
| 13 | 220 Ω resistors | 3 | LED current limiting |
| 14 | MH-FMD buzzer module | 1 | Verify its supply rating and signal polarity before wiring |
| 15 | 1 kΩ resistor | 1 | Buzzer transistor base resistor (if used) |
| 16 | Food-safe inner container / liner | 1 | Keeps grain away from cardboard and electronics |
| 17 | Cardboard or plastic outer demonstration box | 1 | Structure only — never wet |
| 18 | Jumper wires, breadboard/terminals, fusing for the 12 V rail | — | Assembly |

> **Uncertainty you must resolve yourself:** 12 V blower fans vary widely. Check the label on
> **your** fan for voltage and current (a 5015 blower is often 0.15–0.4 A, but not always).
> Also check whether your MOSFET module is a **low-side switch** (usual) or has a separate
> logic supply, and confirm the MOSFET is **logic-level** so 3.3 V fully turns it on.

---

## C. Exact GPIO connection table

These assignments are fixed in `firmware/include/config.h` and match the code. Do not renumber pins
in one place without updating `config.h`, this table and the diagrams.

| Component | Signal | ESP32 GPIO | Notes |
|---|---|---|---|
| DS18B20 × 3 | DATA (shared) | **GPIO 4** | One 4.7 kΩ pull-up from DATA to 3.3 V |
| DS18B20 × 3 | VCC | 3.3 V | Not 5 V |
| DS18B20 × 3 | GND | GND | Common ground |
| BME680 | SDA | **GPIO 21** | Shared I²C bus |
| BME680 | SCL | **GPIO 22** | Shared I²C bus |
| BME680 | VIN/VCC | 3.3 V | Check the breakout's regulator input range |
| OLED SSD1306 | SDA | **GPIO 21** | Same bus as BME680 |
| OLED SSD1306 | SCL | **GPIO 22** | Same bus |
| OLED SSD1306 | VDD | 3.3 V | Most 0.96" modules are 3.3 V |
| DHT11 internal | DATA | **GPIO 16** | Module may already include a pull-up |
| DHT11 external | DATA | **GPIO 17** | Module may already include a pull-up |
| DHT11 × 2 | VCC | 3.3 V | If the module requires 5 V, level-shift the DATA line |
| DHT11 × 2 | GND | GND | Common ground |
| Fan MOSFET driver | PWM / control | **GPIO 25** | 25 kHz PWM, never a direct fan connection |
| Fan MOSFET driver | Supply | 12 V + GND | Separate 12 V supply |
| HC-SR04 (optional) | TRIG | **GPIO 26** | 3.3 V trigger is accepted |
| HC-SR04 (optional) | ECHO | **GPIO 27** | **Through a 1 kΩ/2 kΩ divider** |
| HC-SR04 (optional) | VCC | 5 V | From the 5 V pin / separate 5 V supply |
| Green LED | Anode via 220 Ω | **GPIO 18** | Cathode to GND |
| Yellow LED | Anode via 220 Ω | **GPIO 19** | Cathode to GND |
| Red LED | Anode via 220 Ω | **GPIO 23** | Cathode to GND |
| MH-FMD buzzer | Signal | **GPIO 32** | `BUZZER_PIN`; configure `BUZZER_ACTIVE_HIGH` to match the module |

**Pins deliberately avoided:** GPIO 6–11 (SPI flash), GPIO 34–39 (input only), GPIO 0/2/12/15
(boot strapping), GPIO 1/3 (USB serial).

If your board is **not** an ESP32-WROOM-32 DevKit, compare its pinout before wiring. ESP32-S3,
ESP32-C3 and ESP32-S2 boards have different GPIO capabilities: on S3/C3 some pins used here
have different functions, and 3.3 V/5 V pin positions differ. Do not assume compatibility.

---

## D. Component-to-ESP32 wiring

Work with **everything powered off**. Connect grounds first, then signals, then power.

### D.1 Common ground — the rule that prevents most failures

Every component that exchanges a signal with the ESP32 must share a ground reference:
the DS18B20s, BME680, OLED, both DHT11s, the LED cathodes, the buzzer driver, the HC-SR04,
and the **MOSFET driver's ground**. The 12 V supply's negative terminal joins the same
ground node. Without it, the MOSFET gate voltage has no reference and the fan behaves
erratically — or the ESP32 is damaged.

### D.2 3.3 V versus 5 V

| Component | Use | Why |
|---|---|---|
| DS18B20 | 3.3 V | Works at 3.3 V; keeps DATA at a safe level |
| BME680 | 3.3 V | Breakout is a 3.3 V device (some accept 5 V via regulator) |
| SSD1306 | 3.3 V | Most modules are 3.3 V; 5 V versions exist — check the label |
| DHT11 | 3.3 V preferred | If your module needs 5 V, its DATA output is 5 V and must be divided |
| HC-SR04 | **5 V** | Its ECHO output is 5 V, so it **must** be divided down |
| ESP32 GPIO | **3.3 V only** | 5 V on a GPIO can destroy the pin |

### D.3 The three DS18B20 probes on one bus

All three probes connect in parallel:

* All **red** wires → 3.3 V
* All **black** wires → GND
* All **yellow** wires → the same DATA line → GPIO 4
* One **4.7 kΩ** resistor between that DATA line and 3.3 V

Wire colours are a convention, not a standard: some probes use different colours, and
swapping VCC and GND will destroy a probe. Verify with the datasheet or a continuity test.

Each probe has a unique 64-bit ROM address. The firmware binds **addresses** to
upper/middle/lower positions, so the order in which probes are discovered does not matter —
provided you fill in the addresses in `config.h` (see [H.9](#h9-identify-the-three-ds18b20-addresses)).

### D.4 BME680 and OLED on one I²C bus

Both devices share GPIO 21 (SDA) and GPIO 22 (SCL). I²C is a bus: two wires, many devices,
each with its own address. The OLED is normally `0x3C`; the BME680 is `0x76` (or `0x77` if its
SDO pad is tied high). The firmware tries both BME680 addresses.

Some breakout boards include I²C pull-ups; with two boards on the bus you can end up with
parallel pull-ups that are still acceptable (typically 2.2–10 kΩ effective). If the bus is
unreliable at longer wires, lower the I²C clock — it is already set to 100 kHz in `config.h`.

### D.5 The two DHT11 sensors

* Internal DHT11 DATA → GPIO 16.
* External DHT11 DATA → GPIO 17.
* VCC → 3.3 V (or 5 V only if the module requires it — then divide DATA), GND → common GND.

Bare DHT11 sensors need a **10 kΩ pull-up** from DATA to VCC. Most 3-pin modules already
include one. DHT11 cannot be read faster than about once per second; the firmware uses 5 s.

### D.6 Fan and MOSFET driver — the 12 V circuit

```
ESP32 GPIO 25 ──► driver control input (PWM)
ESP32 GND     ──► driver GND (required)
12 V supply + ──► driver 12 V input AND fan +
12 V supply − ──► driver GND AND ESP32 GND
driver switched output ──► fan −
```

* The fan **never** connects to a GPIO. A GPIO can supply roughly 12 mA; a blower needs
  hundreds of milliamps and 12 V.
* Use a **logic-level** MOSFET module rated above the fan current, with a flyback diode
  (many modules include one).
* Verify the module's terminal labels before wiring. Typical low-side modules are labelled
  `VIN+`, `VIN−`/`GND`, `PWM`/`SIG`, and `OUT+`/`OUT−` or `V+`/`V−`, but this is **not**
  standardised. With the module unpowered, use a multimeter continuity test to identify which
  terminal is switched to ground.
* If your module has a separate `VCC`/logic pin, feed it 3.3 V and keep the fan supply on `VIN`.
* Fuse the 12 V rail (for example a 1 A fuse) and keep mains-powered supplies away from
  anything wet.

### D.7 HC-SR04 with the ECHO voltage divider

HC-SR04 ECHO outputs ~5 V. A divider protects GPIO 27:

```
ECHO ──[ 1 kΩ ]──┬──► GPIO 27
                 │
              [ 2 kΩ ]
                 │
                GND
```

The junction sits at `5 V × 2/(1+2) ≈ 3.33 V`. That is acceptable for an ESP32 input, but a
dedicated level shifter is the cleaner solution. Never connect ECHO directly.

TRIG accepts a 3.3 V pulse. VCC needs 5 V.

Mount the sensor at the container top, pointing down at the grain. Keep it clear of the fan
outlet and condensation.

### D.8 LEDs

`GPIO 18 → 220 Ω → green anode → cathode → GND`, and the same for GPIO 19 (yellow) and
GPIO 23 (red). At 3.3 V a 220 Ω resistor gives roughly 5–6 mA, comfortably inside the GPIO
limit. LED meaning is also shown as text on the OLED and dashboard so colour is never the
only channel:

| LED | Meaning |
|---|---|
| Green | NORMAL, required sensors healthy |
| Yellow | WATCH / ELEVATED, or a sensor needs verification |
| Red | CRITICAL, sensor fault, or fan lockout |

### D.9 Buzzer

Connect the MH-FMD signal input to GPIO 32 and its GND to common ESP32 GND. GPIO 26 remains
assigned to the optional HC-SR04 trigger. Check the exact MH-FMD board marking or datasheet
before connecting VCC: its acceptable supply voltage and whether its input is active-HIGH or
active-LOW vary by board version. The firmware defaults to active-HIGH; change
`BUZZER_ACTIVE_HIGH` in `firmware/include/config.h` to `0` for active-LOW. Do not connect an
unknown-voltage signal output to an ESP32 input; this pin is configured as an output.

If the module's signal input draws more current than an ESP32 GPIO can safely provide, use a
compatible transistor/driver stage. Connect VCC only to a voltage supported by that module;
3.3 V is not assumed to be supported.

Set `ENABLE_BUZZER` to `false` in `config.h` if the buzzer is not fitted.

The local buzzer stays off in normal operation. WARNING (WATCH/ELEVATED or suspicious sensor)
beeps briefly every 5 seconds, HIGH RISK (CRITICAL) gives three repeating beeps, and SENSOR
FAILURE gives a distinct three-short-beep pattern. These patterns are non-blocking and follow
the existing local risk and sensor-health reports.

---

## E. Wiring diagrams

### E.1 Full system architecture

```mermaid
flowchart LR
  subgraph FIELD["Grain container"]
    DS1["DS18B20 upper"]
    DS2["DS18B20 middle"]
    DS3["DS18B20 lower"]
    BME["BME680<br/>internal T / RH / P / gas"]
    DHTI["DHT11 internal"]
    US["HC-SR04 optional"]
    FAN["12 V blower"]
  end

  subgraph CTRL["Electronics enclosure (outside the grain)"]
    ESP["ESP32-WROOM-32"]
    OLED["SSD1306 OLED"]
    LED["3 LEDs + buzzer"]
    MOS["MOSFET driver"]
  end

  DHTO["DHT11 external<br/>ambient air"]
  PSU["12 V supply"]
  LAPTOP["Python backend<br/>Flask + SQLite"]
  DASH["Dashboard<br/>browser"]

  DS1 & DS2 & DS3 -->|OneWire GPIO 4| ESP
  BME -->|I2C 21/22| ESP
  OLED -->|I2C 21/22| ESP
  DHTI -->|GPIO 16| ESP
  DHTO -->|GPIO 17| ESP
  US -->|TRIG 26 / ECHO 27 via divider| ESP
  ESP -->|GPIO 25 PWM| MOS
  PSU --> MOS --> FAN
  ESP --> LED
  ESP -->|Wi-Fi HTTP JSON| LAPTOP
  LAPTOP --> DASH
```

### E.2 ESP32 connection diagram

```mermaid
flowchart TB
  ESP["ESP32 DevKit<br/>ESP32-WROOM-32"]

  ESP ---|"GPIO 4 · OneWire DATA + 4.7kΩ to 3.3V"| OW["DS18B20 ×3 shared bus"]
  ESP ---|"GPIO 21 SDA"| I2C["I2C bus"]
  ESP ---|"GPIO 22 SCL"| I2C
  I2C --- BME["BME680 @ 0x76/0x77"]
  I2C --- OLED["SSD1306 @ 0x3C"]
  ESP ---|"GPIO 16"| DHTI["DHT11 internal"]
  ESP ---|"GPIO 17"| DHTO["DHT11 external"]
  ESP ---|"GPIO 25 PWM"| MOS["MOSFET driver module"]
  MOS --- FAN["12 V blower"]
  PSU["12 V supply"] --- MOS
  PSU -.->|"common GND"| ESP
  ESP ---|"GPIO 26 TRIG"| US["HC-SR04"]
  US ---|"GPIO 27 ECHO via 1k/2k"| ESP
  ESP ---|"GPIO 18 / 19 / 23 · 220Ω"| LED["Green / Yellow / Red LEDs"]
  ESP ---|"GPIO 32 via driver"| BZ["Active buzzer"]
  ESP ---|"3.3 V + GND"| PWR["Sensor power rails"]
```

### E.3 Shared OneWire bus

```mermaid
flowchart LR
  V33["3.3 V"] --> R["4.7 kΩ"]
  R --> DATA["DATA node → GPIO 4"]
  DATA --- P1["DS18B20 upper<br/>red=3.3V black=GND yellow=DATA"]
  DATA --- P2["DS18B20 middle"]
  DATA --- P3["DS18B20 lower"]
  GND["GND rail"] --- P1
  GND --- P2
  GND --- P3
```

### E.4 I²C bus: BME680 and OLED

```mermaid
flowchart LR
  ESP["ESP32<br/>GPIO 21 SDA<br/>GPIO 22 SCL"] --- BUS{{"I²C bus<br/>3.3 V logic"}}
  BUS --- BME["BME680<br/>SDA / SCL / 3.3V / GND<br/>address 0x76 or 0x77"]
  BUS --- OLED["SSD1306 OLED<br/>SDA / SCL / 3.3V / GND<br/>address 0x3C"]
```

### E.5 DHT11 wiring

```mermaid
flowchart LR
  ESP["ESP32"] ---|"GPIO 16"| DI["DHT11 internal DATA"]
  ESP ---|"GPIO 17"| DE["DHT11 external DATA"]
  V33["3.3 V"] --- DI
  V33 --- DE
  GND["GND"] --- DI
  GND --- DE
  note["Bare sensors need a 10 kΩ DATA pull-up.<br/>Most modules include one."]
```

### E.6 Fan and MOSFET power circuit

```mermaid
flowchart LR
  ESP["ESP32 GPIO 25<br/>3.3 V PWM 25 kHz"] -->|"control"| DRV["MOSFET driver module<br/>logic-level, low-side"]
  PSU["12 V DC supply<br/>fused, rated for fan current"] -->|"+12 V"| DRV
  PSU -->|"+12 V"| FAN["12 V 5015 blower"]
  DRV -->|"switched −"| FAN
  PSU -->|"−"| GND(("common GND"))
  GND --- ESP
  GND --- DRV
```

> Verify the module's terminal labels. Some modules have a separate logic supply; some have
> an on-board LED that loads the PWM line; some are high-side switches. With the module
> unpowered, a multimeter continuity test tells you which output is switched.

### E.7 Ultrasonic voltage divider

```mermaid
flowchart LR
  E["HC-SR04 ECHO<br/>≈5 V"] --> R1["1 kΩ"]
  R1 --> N["junction"]
  N -->|"≈3.33 V"| GPIO["ESP32 GPIO 27"]
  N --> R2["2 kΩ"]
  R2 --> G["GND"]
```

---

## F. Sensor installation positions

Side view (electronics stay **outside** the grain):

```text
                    ┌─────────────────────────────┐
                    │  electronics enclosure      │   ← ESP32, OLED, driver,
                    │  (ESP32, OLED, MOSFET)      │      LEDs, buzzer, 12 V PSU
                    └──────────────┬──────────────┘
                                   │ cables through a sealed gland
     ┌─────────────────────────────┼─────────────────────────────┐
     │  outer demonstration box (cardboard, kept dry)            │
     │   ┌───────────────────────────────────────────────────┐   │
     │   │  food-safe inner liner                            │   │
     │   │                                                   │   │
     │   │   ● DS18B20 UPPER      ~20 % depth                │   │
     │   │   ● DS18B20 MIDDLE     ~50 % depth                │   │
     │   │   ● DS18B20 LOWER      ~80 % depth                │   │
     │   │                                                   │   │
     │   │   ◇ BME680 + DHT11 internal  (headspace, above    │   │
     │   │     the grain, sheltered from dust)               │   │
     │   │   ▭ HC-SR04 optional (top, pointing down)         │   │
     │   └───────────────────────────────────────────────────┘   │
     │        ▲ fan inlet                        fan outlet ▼    │
     └────────┼───────────────────────────────────────┬──────────┘
              │                                       │
        DHT11 EXTERNAL: outside the box, away from the fan
        exhaust, out of direct sunlight and rain
```

```mermaid
flowchart TB
  subgraph ENC["External electronics enclosure"]
    ESP["ESP32 + OLED + MOSFET + LEDs"]
    PSU["12 V PSU"]
  end
  subgraph BOX["Demonstration box (dry, food-safe liner inside)"]
    HEAD["Headspace<br/>BME680 + internal DHT11 + optional HC-SR04"]
    UP["Upper grain layer<br/>DS18B20 #1 at ~20 %"]
    MID["Middle grain layer<br/>DS18B20 #2 at ~50 %"]
    LOW["Lower grain layer<br/>DS18B20 #3 at ~80 %"]
    HEAD --> UP --> MID --> LOW
  end
  EXT["External DHT11<br/>ambient, shaded, away from fan exhaust"]
  ENC -->|"cables via gland"| BOX
  EXT --- ENC
  INLET["Fan inlet"] --> BOX
  BOX --> OUTLET["Fan outlet"]
```

Practical notes:

* Use a **food-safe inner container or liner**. Do not put grain directly against cardboard
  or electronics.
* Keep the BME680 in the headspace, sheltered from dust; its gas sensor is heated and its
  readings drift in dusty air.
* Probes should be inserted at their depths without touching each other or the container wall.
* The external DHT11 must not sit in the fan exhaust, in direct sun, or where rain reaches it.
* Leave a cable service loop so the box can be opened without pulling probes.

---

## G. Libraries and dependencies

The firmware is built with **PlatformIO**, not the Arduino IDE. Every third-party library is
declared in `platformio.ini` under `lib_deps`, and PlatformIO downloads it into
`.pio/libdeps/esp32dev/` on the first build. **Do not install libraries through the Arduino IDE
Library Manager** — a library that exists only inside the IDE is invisible to PlatformIO and
the build fails with `No such file or directory`.

### Third-party libraries declared in `lib_deps`

| `lib_deps` entry | Author | Purpose |
|---|---|---|
| `paulstoffregen/OneWire` | Paul Stoffregen | 1-Wire bus for the DS18B20 probes |
| `milesburton/DallasTemperature` | Miles Burton | DS18B20 conversion and 64-bit ROM addressing |
| `adafruit/Adafruit BME680 Library` | Adafruit | BME680 I²C driver (also pulls in Adafruit BusIO and Unified Sensor) |
| `adafruit/DHT sensor library` | Adafruit | DHT11 driver |
| `adafruit/Adafruit SSD1306` | Adafruit | SSD1306 OLED driver |
| `adafruit/Adafruit GFX Library` | Adafruit | Graphics primitives used by the OLED screens |
| `bblanchon/ArduinoJson` | Benoit Blanchon | JSON payload for `POST /api/readings` (v7 API) |

Versions are constrained in `platformio.ini` (`@^…`), so a build reproduces the tested
combination. The complete list follows.

### Verified build

`pio run` was executed on this project and finished with `[SUCCESS]`:

| Component | Version |
|---|---|
| PlatformIO Core | 6.2.0 |
| `platform = espressif32` | 9.0.0 |
| Arduino-ESP32 core (`framework-arduinoespressif32`) | 4.0.0 |
| OneWire | 2.3.8 |
| DallasTemperature | 4.0.6 |
| Adafruit BME680 Library | 2.0.6 |
| DHT sensor library | 1.4.7 |
| Adafruit SSD1306 | 2.5.18 |
| Adafruit GFX Library | 2.0.0 |
| ArduinoJson | 7.4.3 |
| xtensa-esp-elf toolchain | 15.2.0 |

Resulting binary: **RAM 55 084 B / 327 680 B (16.8 %)**, **flash 1 091 967 B / 3 145 728 B
(34.7 %)**. See `TEST_REPORT.md` section 5 for the full log summary, including the one compile
error this build exposed and fixed.

That is the complete list. Nothing else is required, and no library is vendored in the
repository. `lib_deps` also resolves the transitive dependencies (Adafruit BusIO,
Adafruit Unified Sensor) automatically.

### Provided by the ESP32 Arduino framework — never installed separately

`Arduino.h`, `Wire.h`, `WiFi.h`, `HTTPClient.h`, `WiFiClient.h`, `SPI.h`, the `ledc` PWM
functions and FreeRTOS all ship with the `espressif32` platform that PlatformIO installs for
the `env:esp32dev` environment. Do **not** add them to `lib_deps`: they are not libraries in
the registry and listing them breaks the build.

### PlatformIO installation

```bash
python3 -m pip install --upgrade platformio
pio --version          # this project was verified with PlatformIO Core 6.2.0
```

In VS Code, install the **PlatformIO IDE** extension and open the repository root — the folder
that contains `platformio.ini`.

### Board support

`platform = espressif32` tells PlatformIO which platform and Arduino-ESP32 core to install; it
happens automatically on the first `pio run`. No Boards Manager entry is needed. The PWM calls
are guarded for both core 2.x (`ledcSetup`/`ledcAttachPin`) and core 3.x (`ledcAttach`).

### Python dependencies

`requirements.txt` pins sensible ranges. The project was verified with:

* Python 3.9.6
* Flask 3.1.3
* pandas 2.3.3
* numpy 2.0.2
* scikit-learn 1.6.1
* joblib (bundled with scikit-learn)

---

## H. ESP32 firmware build and upload instructions

All commands are run from the repository root (the folder containing `platformio.ini`).

### H.1 One-time setup

```bash
python3 -m pip install --upgrade platformio
pio --version
```

VS Code: install the **PlatformIO IDE** extension, then **File → Open Folder → `GrainSafe`**
(the repository root, *not* `firmware/`). The extension picks up `platformio.ini` and adds
Build / Upload / Monitor buttons to the status bar.

### H.2 Project layout recognised by PlatformIO

| Path | Role |
|---|---|
| `platformio.ini` | board, framework, `lib_deps`, upload and monitor speed |
| `firmware/src/main.cpp` | `setup()` / `loop()`, LEDs and buzzer |
| `firmware/src/*.cpp` | sensor, reliability, risk, fan, display and communication modules |
| `firmware/include/*.h` | `config.h` plus the module headers (automatically on the include path) |
| `firmware/include/secrets.h` | your Wi-Fi credentials — git-ignored, never committed |

PlatformIO compiles every `.cpp` in `firmware/src` in one build, so the Arduino IDE rule
"the sketch folder must match the `.ino` file name" does not apply and no folder rename is
needed.

### H.3 Board and environment

| Setting | Value |
|---|---|
| environment | `esp32dev` (the only one defined) |
| `board` | `esp32dev` — ESP32 Dev Module, 4 MB flash |
| `platform` | `espressif32` |
| `framework` | `arduino` |
| `board_build.f_cpu` | 240 MHz |
| `upload_speed` | 921600 (lower to 115200 if uploads stall) |
| `monitor_speed` | 115200 |
| `board_build.partitions` | `huge_app.csv` — 3 MB application partition (the default 1.31 MB scheme was 83 % full) |

If your board is a different module (ESP32-WROVER, S3, C3), change `board` and re-check the
GPIO table in section C first — pin numbers are not portable across ESP32 variants.

### H.4 Select the serial port

PlatformIO auto-detects a single port. To list ports and pin one explicitly:

```bash
pio device list
pio run -t upload --upload-port /dev/cu.usbserial-0001
```

On macOS the port looks like `/dev/cu.usbserial-*` or `/dev/cu.SLAB_USBtoUART`; on Windows
`COM3` and up; on Linux `/dev/ttyUSB0` or `/dev/ttyACM0`. If no port appears you may need the
CP210x or CH340 USB-serial driver.

### H.5 Configure Wi-Fi and the backend address

```bash
cp firmware/include/secrets.example.h firmware/include/secrets.h
```

Edit `firmware/include/secrets.h`:

```c
#define WIFI_SSID     "your-network"
#define WIFI_PASSWORD "your-password"
#define BACKEND_HOST  "192.168.1.100"   // your laptop's LAN IP
#define BACKEND_PORT  5000
#define GRAINSAFE_DEVICE_TOKEN "same-long-random-token-as-backend"
```

`firmware/include/secrets.h` is git-ignored. Never put a real password in `config.h`.
If the file is absent the firmware still compiles and runs offline: `config.h` falls back to
empty credentials, emits a `#warning`, and `comm.begin()` prints
`no credentials configured - running offline`. That `#warning: "secrets.h not found …"` line in
the build output is expected until you create the file — it is a reminder, not a build failure.

Generate a device token with `openssl rand -hex 32`, place it in `secrets.h`, and start Flask
with the same value:

```bash
GRAINSAFE_DEVICE_TOKEN='paste-generated-token-here' python backend/app.py
```

Without the shared token, telemetry and automatic fan control continue to work, but the ESP32
will not poll or acknowledge dashboard commands.

The ESP32 only supports **2.4 GHz** Wi-Fi. It cannot resolve `localhost` — use the laptop's IP.

### H.6 Build

```bash
pio run
```

Equivalent to the **Build** button (✓) in the PlatformIO status bar. The first run downloads
the ESP32 platform, the Arduino-ESP32 core and the libraries from `lib_deps`, which takes a
few minutes; later builds reuse `.pio/`. A successful build ends with:

```
RAM:   [==        ]  xx.x% (used xxxxxx bytes from 327680 bytes)
Flash: [====      ]  xx.x% (used xxxxxx bytes from 1310720 bytes)
========================== [SUCCESS] Took xx.xx seconds ==================
```

The binary is `.pio/build/esp32dev/firmware.bin`.

To compile without a board attached (what a CI job does):

```bash
pio run -e esp32dev
```

### H.7 Upload

```bash
pio run -t upload
```

or press **Upload** (→) in the PlatformIO status bar. If it stalls at `Connecting...`, hold the
**BOOT** button until writing starts, then release. PlatformIO prints the chip ID, flash size
and the hash of the written binary.

To flash a binary built earlier without recompiling:

```bash
pio run -t upload --upload-port /dev/cu.usbserial-0001
pio run -t uploadfs          # only if you ever add a data/ filesystem
```

### H.8 Serial monitor

```bash
pio device monitor
```

or press **Monitor** (🔌) in the status bar, or `pio device monitor -b 115200 -p /dev/cu.usbserial-0001`.
You should see the pin map, the DS18B20 scan, and then a line every 15 s. `SENSOR ERROR` on the OLED and `SENSOR_FAULT` in the log mean a required sensor
is missing — see [Troubleshooting](#l-troubleshooting).

### H.9 Identify the three DS18B20 addresses

At boot the firmware prints every probe's ROM address. To map addresses to physical positions:

1. Open the Serial Monitor at 115200 baud and reset the board.
2. Note the three addresses listed by `print_onewire_addresses()`.
3. Pinch **only the upper probe** between your fingers for 20–30 s. Watch which address's
   temperature rises.
4. Repeat for the middle and lower probes.
5. Put the three addresses into `firmware/include/config.h`:

```c
#define DS18B20_ADDR_UPPER  "28FF641E811603C5"
#define DS18B20_ADDR_MIDDLE "28FF641E811603A6"
#define DS18B20_ADDR_LOWER  "28FF641E8116037F"
```

If an address is left empty, the firmware falls back to discovery order and reports
`Address not verified` — the dashboard will flag that probe as SUSPICIOUS, because a guessed
position is not trustworthy.

You can also run a bus-only scan with `grainsafe_scan_onewire_bus()` from a scratch sketch.

### H.10 Firmware configuration reference

Everything is in `firmware/include/config.h`:

| Define | Meaning |
|---|---|
| `ENABLE_ULTRASONIC` | `false` by default; enable after fitting the divider |
| `ENABLE_OLED`, `ENABLE_BUZZER` | Disable unavailable hardware |
| `DS18B20_*`, `DHT_*`, `BME_*` | Sampling intervals |
| `RELIABILITY_*` | Staleness, failure counts, stuck and disagreement tolerances |
| `RISK_*` | **DEMO ONLY** storage thresholds and persistence |
| `FAN_*` | **DEMO ONLY** ventilation interlock values |
| `ULTRASONIC_*` | Empty/full calibration distances |

Change a threshold in `config.h` **and** `backend/config.py` to keep the two rule sets aligned.

---

## I. Python backend setup

### I.1 Create a virtual environment

```bash
cd GrainSafe
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Never install with `sudo`. Everything stays inside `.venv/`.

### I.2 Run the backend

```bash
python backend/app.py
```

or

```bash
GRAINSAFE_PORT=5000 GRAINSAFE_DB=backend/data/grainsafe.db python backend/app.py
```

The database and schema are created automatically on first start at
`backend/data/grainsafe.db`. Delete that file to start a clean history.

### I.3 Find the laptop's IP address

| OS | Command |
|---|---|
| macOS | `ipconfig getifaddr en0` |
| Linux | `hostname -I` |
| Windows | `ipconfig` → IPv4 Address of the active adapter |

Put that address in `firmware/include/secrets.h` as `BACKEND_HOST`, then re-upload the firmware
(`pio run -t upload`).

Both devices must be on the **same** Wi-Fi network (no client isolation / guest network).
Allow inbound TCP 5000 in the laptop firewall if the ESP32 cannot connect.

### I.4 Verify

```bash
curl http://localhost:5000/api/health
```

Expect `{"status":"ok", "database_ok":true, ...}`.

### I.5 Optional: train the anomaly model

Collect real readings first (the dashboard shows "Collecting baseline data" until then):

```bash
python scripts/train_model.py                     # uses live rows from SQLite
python scripts/train_model.py --source simulated  # only for demonstrations
```

A baseline needs at least `AI_MIN_TRAINING_ROWS` (default 100) complete feature vectors.
A simulated baseline will never be applied to live data — that is deliberate.

---

## J. Dashboard access

Open:

```
http://localhost:5000
```

From another device on the same Wi-Fi:

```
http://<laptop-ip>:5000
```

Flask listens on `0.0.0.0`, so the LAN address works unless a firewall blocks it. The
dashboard needs no internet connection and uses no CDN.

## LIVE THERMAL HEATMAP

The Thermal Map tab contains the Chart.js matrix heatmap and the three-probe vertical profile.
The chart uses local, pinned browser builds in `dashboard/static/vendor/`; no npm install,
JavaScript bundler, CDN, or internet connection is needed when running the dashboard.

### Chart.js installation and versions

The vendored builds are Chart.js **4.5.1** and `chartjs-chart-matrix` **2.0.1**. The matrix
extension is compatible with Chart.js 3 and 4. Their MIT license texts and version details are
in `dashboard/static/vendor/README.md`. Keep the template script order: Chart.js, matrix
extension, then `thermal_matrix.js`.

### Data source and API shape

The dashboard requests the existing endpoint, scoped to the selected source and time range:

```text
GET /api/history?hours=6&limit=800&source=live
```

The response contains chronologically ordered `points`. Each point provides the actual
`received_at` / `received_ts`, `source`, three nullable `temperature` values, and the
historical `sensor_health` state for each DS18B20 layer. The API carries health transitions
forward from their recorded event time; it does not apply today's state retroactively. Live
and simulated rows remain isolated by the `source` query parameter. `/api/overview` supplies
the current source and device connection mode.

The relevant point shape is:

```json
{
  "received_at": "2026-12-04T09:30:00+00:00",
  "received_ts": 1796376600,
  "source": "live",
  "temperature": {"upper": 28.5, "middle": 29.1, "lower": null},
  "sensor_health": {
    "upper": {"state": "HEALTHY", "reason": "", "updated_at": "..."},
    "middle": {"state": "SUSPICIOUS", "reason": "Check probe", "updated_at": "..."},
    "lower": {"state": "FAILED", "reason": "Probe unavailable", "updated_at": "..."}
  }
}
```

### Heatmap and temperature colors

Each timestamp contributes exactly three matrix cells: upper, middle, and lower. The x-axis
uses the stored Unix timestamp and displays it in the browser's local time. Cell color uses a
configurable display scale in `dashboard/static/js/thermal_matrix.js`:

| Temperature | Color meaning |
|---|---|
| 10 °C and below | Cool blue |
| 25 °C | Neutral pale green |
| 40 °C and above | Warm red |

Intermediate colors blend between those stops. This is a visualization scale, not a spoilage,
safety, or fan-control threshold. Change `TEMPERATURE_SCALE.stops` in that file to adjust it.
Missing or failed readings are grey. Suspicious readings retain their measured color and get
an amber border. Empty spaces on the time axis remain empty; no measurements are interpolated.
Hover over a cell for its temperature, timestamp, sensor ID, health state and reason.

### Time range, anomaly map, and live updates

Choose **Last 1 hour**, **Last 6 hours**, or **Last 24 hours** above the chart. **Layer Anomaly
Map** compares each layer against its own baseline: the mean of that layer's first five valid
readings in the selected window. Until all three layers have five valid readings, the view
shows **COLLECTING SENSOR DATA**. The 2.5 °C elevated-deviation marker is configurable in
`DEVIATION_ALERT_C` and is only a change indicator; it does not identify spoilage.

The dashboard polls the existing API every five seconds by default. Change the
`data-poll-interval-ms` attribute on the document element in `index.html` to adjust the
interval. Requests are serialized so timer ticks do not create overlapping refreshes, and the
matrix chart instance is updated in place. The map reports **LIVE**, **SIMULATED**, or an
offline message while retaining the last successful data. Simulation uses the separate
`source=simulated` history and displays a simulation label; it is never mixed into live history.
The backend follows the source of the newest incoming reading: real ESP32 uploads select LIVE,
while simulator uploads select SIMULATED. Stop `scripts/simulator.py` and wait for the next
newer live upload to return to LIVE. Without new uploads the current source is shown as offline.

The vertical profile includes the latest temperature, sensor ID, health state, and difference
from the preceding layer. It highlights the largest valid adjacent-layer difference. The three
probe points do not measure temperatures between their positions.

### Pages

| Page | What it answers |
|---|---|
| **Overview** | Is the system running? What are the three layer temperatures? Any warning? Fan state and why? |
| **Thermal Map** | Three-point thermal profile over time, vertical profile, per-layer deviation |
| **Sensor Health** | Every sensor's reading, expected range, health, disagreement and reason |
| **Fan Control** | Commanded state, interlock values, timeline, recorded transitions |
| **History** | 1 h / 6 h / 24 h / all trends with gap-preserving charts, CSV export |
| **System** | Device link, firmware, thresholds, AI model state, simulation reset |

Colour is never the only status channel: every state also has a text label.

---

## API reference

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/readings` | Ingest one JSON reading from the ESP32 or simulator |
| GET | `/api/latest` | Latest reading + health + fan summary |
| GET | `/api/history?hours=6&limit=800&source=live` | Time series (`hours=all` for everything) |
| GET | `/api/sensors/health` | Health table, comparison and recent health events |
| GET | `/api/alerts` | Alert history (`?active=1` for open alerts) |
| GET | `/api/fan/activity` | Fan summary, timeline and backend advisory |
| GET | `/api/fan/control` | Requested mode, latest command, acknowledgements and control timeline |
| POST | `/api/fan/control` | Queue AUTO, MANUAL or OFF command from same-origin dashboard |
| POST | `/api/device/fan/commands/poll` | Authenticated ESP32 command poll and acknowledgement |
| GET | `/api/activity` | Unified timeline: faults, alerts, fan commands, anomalies, upload gaps |
| GET | `/api/overview` | Everything the dashboard needs in one call |
| GET | `/api/device/status` | Device, backend and firmware status |
| GET | `/api/export/csv` | CSV export of stored readings |
| GET | `/api/health` | Liveness/database check |
| POST | `/api/simulation/reset` | Delete simulated rows only |

The source is always explicit: `live` (hardware) or `simulated` (demonstration). Passing
`?source=` to a read endpoint selects one; the default follows the newest record.

### Fan control modes and safety

The Fan Control dashboard queues commands for the ESP32; the browser and Flask never drive
GPIO 25. The ESP32 polls `/api/device/fan/commands/poll` every
`FAN_COMMAND_POLL_INTERVAL_MS` (default 2 seconds), acknowledges a command on the next poll,
and reports its commanded state with the next sensor upload. Commands carry UUIDs and expire
after `GRAINSAFE_FAN_COMMAND_TTL_S` (default 30 seconds). Repeated polls may return an
unacknowledged delivery; firmware de-duplicates its command ID and mode changes are idempotent.

Set `GRAINSAFE_DEVICE_TOKEN` in the Flask environment and the same long random value in
`firmware/secrets.h` (copy from `firmware/secrets.example.h`). When configured, Flask requires
that token for live reading uploads and device command polling; enabled simulated uploads remain
available for local development. Dashboard writes require a same-origin request. Keep the dashboard
on a trusted local network; this project does not provide user accounts or TLS.

* **AUTO:** the ESP32 runs the existing local humidity, freshness, air humidity, dew point,
  persistence, maximum ON and minimum OFF rules, including while Wi-Fi is down.
* **MANUAL:** FAN OFF takes effect immediately. FAN ON is a request and can be blocked or
  stopped by missing/stale required readings, unsuitable outside air, minimum OFF time, or
  maximum continuous ON time. The dashboard reports the ESP32's reason.
* **OFF:** the ESP32 forces its commanded output OFF and suppresses automatic starts. The
  output pin is driven LOW at every reboot. The selected mode is stored in ESP32 NVS, so OFF
  remains OFF after reboot; MANUAL mode resumes with the fan OFF, and AUTO resumes local
  automatic operation only after its safety checks pass.

There is no tachometer or airflow switch: requested, ESP32-acknowledged, and commanded states
are recorded separately, while physical/actual fan operation remains unknown. Command IDs and
pending acknowledgements are persisted across reboots so a retried command is not re-executed.
Backend AI
anomaly scores and ventilation advisories do not participate in firmware decisions.

Manual-control wiring uses the same existing fan driver: ESP32 GPIO 25 drives the logic-level
MOSFET module input, the separate 12 V supply powers the blower, and supply/ESP32 grounds are
common. Never connect the blower directly to GPIO 25. No new physical button or GPIO was added.

For bench verification (fan supply disconnected first), check AUTO with suitable and unsuitable
outside air; MANUAL ON with suitable air and with humidity/dew-point interlocks failing; MANUAL
OFF and OFF mode; unplug a required sensor while a manual request is pending/running; and wait
past command expiry before reconnecting the device. Reboot and verify GPIO 25 remains LOW. Drop
Wi-Fi and verify the AUTO local decision continues, then restore Wi-Fi and confirm queued commands
and acknowledgements resume. Backend tests cover request validation, expiration, duplicate
delivery and acknowledgement; physical reboot/Wi-Fi behavior requires the ESP32 hardware.

Example ingest payload (missing values are `null`, never `0`):

```json
{
  "device_id": "GRAINSAFE_01",
  "firmware_version": "1.0.0",
  "source": "live",
  "uptime_ms": 120000,
  "temperature": {"upper": 28.5, "middle": 29.0, "lower": 30.1,
                  "bme680": 28.8, "dht11_internal": 29.0, "dht11_external": 27.5},
  "humidity": {"bme680_internal": 72.0, "dht11_internal": 74.0, "dht11_external": 60.0},
  "pressure_hpa": 1008.4,
  "gas_resistance_ohms": 120000,
  "sensor_health": {"ds18b20_lower": {"state": "HEALTHY", "reason": "Fresh and in range.", "value": 30.1}},
  "fan": {"commanded_state": "OFF", "mode": "AUTO", "reason": "External air unsuitable"},
  "ultrasonic": {"enabled": false, "distance_cm": null, "fill_percent": null}
}
```

Responses: `201` accepted (with validation issues listed), `400` unusable payload with
`details`, `403` simulated ingest disabled, `404` unknown endpoint.

---

## Simulation mode

The simulator sends the same contract with `"source": "simulated"`, which is stored
separately from live data and shown with a **SIMULATED** banner.

```bash
python scripts/simulator.py --list
python scripts/simulator.py --scenario lower-rise --interval 3
python scripts/simulator.py --scenario fan-cycle --count 60
python scripts/simulator.py --scenario normal --dry-run
```

| Scenario | Demonstrates |
|---|---|
| `normal` | Stable conditions, no warnings |
| `upper-rise` / `middle-rise` / `lower-rise` | One layer warming; per-layer trend and spread rules |
| `humidity-rise` | Internal RH crossing the ventilation trigger |
| `sensor-disconnect` | FAILED probe, SENSOR_FAULT, fan lockout |
| `sensor-disagreement` | BME680 vs DHT11 disagreement requiring verification |
| `external-unsuitable` | Ventilation blocked by wet external air |
| `external-suitable` | Ventilation permitted, fan commanded ON |
| `fan-cycle` | Humidity oscillation producing ON/OFF cycles |

`POST /api/simulation/reset` (or the System page button) deletes simulated rows only.

---

## K. Testing

### Automated suite

```bash
python -m unittest discover -s tests -v
# or
python -m pytest -q tests
```

100 tests cover payload validation, health normalisation, disagreement and stuck-value logic,
risk rules, Magnus/absolute-humidity maths, dew point, the full ventilation interlock,
SQLite storage, every API endpoint, CSV export, alerts, fan transitions, missing/stale data
and simulation isolation. See `TEST_REPORT.md` for results.

### JavaScript syntax

```bash
for f in dashboard/static/js/*.js; do node --check "$f"; done
node tests/test_thermal_matrix.js
```

The thermal-matrix check verifies Chart.js and matrix registration, three-cell rows, timestamp
ordering, missing/failed data, suspicious-value retention, baseline collection and deviation
calculation. It uses actual fixtures only as test inputs; none are loaded by the dashboard.

### Individual sensor tests (hardware)

| Sensor | Test | Expected |
|---|---|---|
| DS18B20 | USB power only, Serial Monitor | 3 addresses listed; realistic temperatures |
| DS18B20 | Pinch each probe in turn | Its address/temperature rises |
| DS18B20 | Unplug one probe | That zone FAILED; others unchanged |
| BME680 | Power up, watch log | "BME680 detected"; plausible T/RH/P |
| BME680 | Breathe gently near it | RH rises, gas resistance falls briefly |
| DHT11 internal | Compare with BME680 over 10 min | Within tolerance or a clear disagreement flag |
| DHT11 external | Move it outdoors / near a window | Follows ambient, not container air |
| OLED | Power cycle | Four rotating screens, readable |
| Fan | Force a safe condition (see below) | Fan spins; dashboard logs the reason |
| HC-SR04 | Hand at 10 / 20 / 30 cm | Distance changes; no reading when blocked |
| Ultrasonic divider | Multimeter at GPIO 27 | ≤ 3.3 V during echo |

### Fault injection

* Disconnect a DS18B20: the reading becomes `-127` on the bus → FAILED, not 0 °C.
* Short a probe's DATA to GND briefly: communication failure; recovery should restore HEALTHY.
* Cover the BME680 or remove it: initialisation failure, health FAILED, fan locked out.
* Block the external DHT11 (bag it): humidity skews; the fan should refuse to run on bad data.
* Disconnect the external DHT11 entirely: `SENSOR_FAULT`, fan OFF with a lockout reason.

### Fan interlock tests

Do these with the fan disconnected from its 12 V supply first, and watch the dashboard:

1. **Normal internal humidity (< 70 %RH):** fan must stay OFF ("not required").
2. **Humid internal air, dry outside:** fan ON after three consecutive samples.
3. **Humid inside, wet outside:** fan OFF with "external air" reason.
4. **Cold grain, warm humid outside:** blocked by the dew-point margin.
5. **Remove a required sensor while the fan is ON:** fan OFF immediately, lockout logged.
6. **Run past the maximum ON time:** automatic stop with the reason recorded.
7. **Restart the ESP32:** fan must be OFF at boot.

Checks 2–4 can be reproduced without hardware using the simulator scenarios.

---

## L. Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| OLED blank | Wrong address, no 3.3 V, SDA/SCL swapped, missing `Wire.begin` | Run an I²C scanner; check 0x3C; confirm GPIO 21/22 |
| BME680 not found | Not at 0x76/0x77, bad solder, 5 V on a 3.3 V part | I²C scan; try 0x77; check supply voltage |
| Wrong BME680 address | SDO pin strapped high | Use 0x77 or move the SDO jumper |
| DHT11 returns NaN | Missing pull-up, read too fast, 5 V DATA undivided, long wire | 10 kΩ pull-up, 5 s interval, level shift, shorten wire |
| DS18B20 reads -127 °C | Probe disconnected, wrong colour code, no pull-up | Check wiring, 4.7 kΩ pull-up, common ground |
| DS18B20 reads 85 °C | Power-on default: conversion not finished / unstable supply | Firmware rejects it; check supply and conversion delay |
| Only one DS18B20 found | Two probes share an address or a wire is open | Test one probe at a time; check each junction |
| Wi-Fi will not connect | 5 GHz network, wrong password, weak signal | Use 2.4 GHz; verify `secrets.h`; move closer |
| Backend unreachable | Wrong IP, firewall, Flask not running | `curl http://<ip>:5000/api/health`; allow port 5000 |
| Fan never starts | Interlock blocking (RH low, external wet, dew point, sensor fault) | Read the fan reason on the dashboard; check each gate |
| Fan runs permanently | MOSFET shorted, wrong driver module, PWM pin held high | Test the driver without the ESP32; confirm gate turns off |
| Ultrasonic readings invalid | ECHO not divided, sensor blocked, irregular grain surface | Check divider, clear the cone, accept surface error |
| Dashboard shows stale data | ESP32 offline, wrong IP, Wi-Fi dropped | Check the OFFLINE banner and `/api/device/status` |
| Dashboard says "Collecting baseline data" | Not enough valid training rows | Collect readings, then run `scripts/train_model.py` |
| Model state `source_mismatch` | Baseline trained on the other source | Train a baseline for this source |

---

## M. Calibration and limitations

### Sensor specifications (manufacturer figures — not measured here)

| Sensor | Typical accuracy | Range | Notes |
|---|---|---|---|
| DS18B20 | ±0.5 °C (-10…+85 °C) | -55…+125 °C | 0.0625 °C resolution at 12-bit |
| BME680 temperature | ±0.5 °C (0…65 °C) | -40…+85 °C | Self-heating from the gas heater |
| BME680 humidity | ±3 %RH | 0…100 %RH | Hysteresis after long exposure |
| BME680 pressure | ±0.6 hPa | 300…1100 hPa | Weather-scale changes |
| BME680 gas | **no accuracy figure** | 1 kΩ…10 MΩ | Broad VOC-related signal; needs burn-in |
| DHT11 temperature | ±2 °C | 0…50 °C | 1 °C resolution |
| DHT11 humidity | ±5 %RH | 20…90 %RH usable | Do not trust outside that band |
| HC-SR04 | ~3 mm ideal, far worse on grain | 2…400 cm | Surface angle matters more than spec |

### Reference-instrument comparison procedure

1. Let the system run for at least 30 minutes so temperatures stabilise.
2. Place a calibrated reference thermometer next to the **upper** probe, wait 10 minutes,
   record both. Repeat for middle and lower.
3. Put a reference hygrometer in the headspace next to the BME680 and internal DHT11.
   Record both readings and the reference.
4. Compare internal DHT11 and BME680 **against the reference**, not against each other.
   The system only says "disagreement — independent verification required", because it
   cannot know which sensor is right.
5. Enter offsets in the configuration if you need corrected values, and document the
   calibration date. Offsets are not applied by default.

### Provisional thresholds

Every storage threshold in `config.py` / `config.h` is marked **DEMO ONLY**. They are
demonstration values for this container, not published limits for rice. Replace them with
grain-specific guidance before making any decision, and update both files together.

Trend rules additionally require a minimum net rise (0.6 °C, `trend_min_rise_c` /
`RISK_TREND_MIN_RISE_C`) across the window, so ordinary sensor noise on a stable layer
cannot raise a warning.

### Grain moisture

Relative humidity describes the **air**, not the grain. Grain moisture content requires a
grain moisture meter or oven method. Equilibrium moisture content depends on grain type,
temperature and variety. Do not infer "safe moisture" from %RH.

### BME680 gas resistance

Gas resistance responds to many reducing/oxidising volatiles, including humidity and
temperature effects, and drifts with heater age. It is shown as an **experimental
environmental indicator**, is never used for ventilation decisions, and is never labelled
as mould or CO₂ detection.

### AI model

The Isolation Forest learns the distribution of environmental features (layer temperatures,
spread, internal RH, external conditions, trends). It flags readings that differ from that
baseline. It is unsupervised, was not trained on spoilage labels, and therefore has **no
accuracy or precision** to report. The score is not a probability. It is one of three
separate signals, and it never controls the fan.

### Fan feedback

There is no tachometer or airflow switch. Every fan value is a **commanded state**. A failed
MOSFET, a disconnected fan or a blocked impeller will not be detected. Add a hall-effect
tachometer or a differential pressure sensor if you need proof of airflow.

### Ultrasonic level

An irregular, sloping or cratered grain surface scatters the echo. Fill percentage is a
rough indication based on calibrated empty/full distances, not a mass measurement.

---

## N. Safety

* **Never power the fan from an ESP32 GPIO.** Use the MOSFET driver and a separate 12 V supply.
* Keep the 12 V rail physically separate from the 3.3 V logic, joined only at the common ground.
* Use a **logic-level** MOSFET rated above the fan current, with a flyback diode.
* Ensure the required **common ground** between the ESP32 and the driver.
* Never connect a 5 V signal (HC-SR04 ECHO, 5 V DHT11 output) directly to an ESP32 GPIO.
* Fuse the 12 V supply and use insulated, strain-relieved wiring.
* Keep electronics outside the grain chamber, away from dust and moisture.
* The cardboard demonstration box must stay dry and away from heat sources. It is a
  prototype enclosure, not a food-safe or fire-rated container.
* Do not leave a breadboard prototype unattended for long periods.
* If you add mains-powered equipment, have it checked by a competent person.

---

## Project structure

```
GRAINSAFE/
├── platformio.ini               PlatformIO: board, framework, lib_deps, speeds
├── README.md
├── TEST_REPORT.md
├── requirements.txt
├── .gitignore
├── .pio/                        PlatformIO build output (generated, git-ignored)
├── firmware/
│   ├── src/                     compiled sources (PlatformIO src_dir)
│   │   ├── main.cpp             setup/loop, LEDs, buzzer, serial diagnostics
│   │   ├── sensor_manager.cpp   DS18B20, BME680, DHT11, HC-SR04 acquisition
│   │   ├── reliability.cpp      HEALTHY / SUSPICIOUS / FAILED assessment
│   │   ├── risk_engine.cpp      local rule-based risk with persistence
│   │   ├── fan_controller.cpp   Magnus maths + ventilation interlock + PWM
│   │   ├── display_manager.cpp  four rotating OLED screens
│   │   └── communication.cpp    Wi-Fi + HTTP JSON upload
│   └── include/                 headers (PlatformIO include_dir)
│       ├── config.h             GPIO map, flags, DEMO thresholds
│       ├── secrets.example.h    template for Wi-Fi/backend credentials
│       ├── secrets.h            yours, git-ignored, create from the example
│       └── sensor_manager.h, reliability.h, risk_engine.h,
│           fan_controller.h, display_manager.h, communication.h
├── backend/
│   ├── app.py                   Flask app, all endpoints, dashboard hosting
│   ├── config.py                paths, thresholds, tolerances (DEMO ONLY)
│   ├── database.py              SQLite schema, writes, queries
│   ├── sensor_validation.py     payload validation + health normalisation
│   ├── feature_engineering.py   deltas, rolling stats, trends, ML features
│   ├── risk_engine.py           explainable rule-based storage risk
│   ├── fan_safety.py            ventilation maths/interlock (mirrors firmware)
│   ├── fan_activity.py          transition log, runtime, timeline
│   ├── anomaly_model.py         Isolation Forest train/load/score
│   ├── data/                    grainsafe.db, exports/, demo CSV
│   └── models/                  trained model artefacts (git-ignored)
├── dashboard/
│   ├── templates/index.html
│   └── static/
│       ├── css/style.css
│       ├── vendor/                    pinned local Chart.js + matrix extension
│       └── js/{app,charts,heatmap,sensors,fan,thermal_matrix}.js
├── scripts/
│   ├── simulator.py             ten demonstration scenarios
│   ├── train_model.py           baseline training
│   └── generate_demo_data.py    simulated training dataset
└── tests/
    ├── support.py
    ├── test_sensor_validation.py
    ├── test_risk_engine.py
    ├── test_features.py
    ├── test_fan_safety.py
    ├── test_api.py
    └── test_thermal_matrix.js
```

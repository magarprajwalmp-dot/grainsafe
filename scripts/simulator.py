#!/usr/bin/env python3
"""
GRAINSAFE — scripts/simulator.py
==============================================================================
Demonstration data source. Produces the SAME JSON contract as the ESP32, with
"source": "simulated", so the dashboard and backend can be demonstrated with no
hardware connected.

Ten controlled scenarios
------------------------
  normal                  stable storage conditions, all sensors healthy
  upper-rise              upper grain layer heats up gradually
  middle-rise             middle grain layer heats up gradually
  lower-rise              lower grain layer heats up gradually
  humidity-rise           internal humidity climbs, external air stays dry
  sensor-disconnect       lower DS18B20 drops off the bus (-127 °C / missing)
  sensor-disagreement     internal DHT11 drifts away from the BME680
  external-unsuitable     internal air humid, external air wetter still
  external-suitable       internal air humid, external air dry and cool
  fan-cycle               humidity oscillates, so the fan runs ON/OFF cycles

This is NOT a physical model of grain. It is plausible synthetic data for UI
and logic demonstration, and it is stored under a separate source so it can
never contaminate live records.

Usage
-----
  .venv/bin/python scripts/simulator.py --list
  .venv/bin/python scripts/simulator.py --scenario lower-rise --interval 3
  .venv/bin/python scripts/simulator.py --scenario normal --count 20 --dry-run
  .venv/bin/python scripts/simulator.py --scenario fan-cycle --url http://192.168.1.10:5000/api/readings

Requires the Flask backend to be running for anything except --dry-run.
==============================================================================
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path
from urllib import error, request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

import config  # noqa: E402
from fan_safety import evaluate_ventilation  # noqa: E402

DEFAULT_URL = "http://127.0.0.1:5000/api/readings"

SCENARIOS = {
    "normal": "Stable storage: cool grain, moderate internal humidity, all sensors healthy.",
    "upper-rise": "Upper grain layer warms gradually; the other layers stay stable.",
    "middle-rise": "Middle grain layer warms gradually.",
    "lower-rise": "Lower grain layer warms gradually.",
    "humidity-rise": "Internal humidity climbs while the outside air stays dry.",
    "sensor-disconnect": "Lower DS18B20 stops responding after a few samples.",
    "sensor-disagreement": "Internal DHT11 drifts away from the co-located BME680.",
    "external-unsuitable": "Internal air humid but outside air is wetter and its dew point is unsafe.",
    "external-suitable": "Internal air humid and outside air is drier and cool enough to ventilate.",
    "fan-cycle": "Humidity crosses the ventilation trigger repeatedly, producing ON/OFF cycles.",
}

ALIASES = {
    "upper-temperature-increase": "upper-rise",
    "middle-temperature-increase": "middle-rise",
    "lower-temperature-increase": "lower-rise",
    "internal-humidity-increase": "humidity-rise",
    "sensor-disconnection": "sensor-disconnect",
    "internal-sensor-disagreement": "sensor-disagreement",
    "external-air-unsuitable": "external-unsuitable",
    "external-air-suitable": "external-suitable",
    "fan-on-off-cycle": "fan-cycle",
    "normal-storage": "normal",
}


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class SimulatedDevice:
    """A synthetic GRAINSAFE device that respects the same interlock rules."""

    def __init__(self, scenario: str = "normal", seed: int = 7):
        scenario = ALIASES.get(scenario, scenario)
        if scenario not in SCENARIOS:
            raise ValueError(
                f"Unknown scenario {scenario!r}. Choose from: {', '.join(SCENARIOS)}"
            )
        self.scenario = scenario
        self.rng = random.Random(seed)
        self.step = 0
        self.started_monotonic = time.monotonic()

        self.base = {
            "upper": 26.8,
            "middle": 27.4,
            "lower": 28.0,
            "bme": 27.1,
            "dht_in": 27.3,
            "dht_ext": 23.8,
            "rh_bme": 66.0,
            "rh_dht_in": 68.0,
            "rh_ext": 52.0,
            "pressure": 1008.0,
            "gas": 132_000.0,
        }

        # Fan state machine
        self.fan_on = False
        self.fan_cycles = 0
        self.fan_total_runtime = 0.0
        self.on_since: float | None = None
        self.last_off: float | None = None
        self.last_update: float | None = None
        self.persistence = 0
        self.last_shutdown_reason = ""
        self.current_reason = "Startup: fan off by default"

    # ------------------------------------------------------------------
    # Scenario shaping
    # ------------------------------------------------------------------
    def _ramp(self, start: int, step_c: float, cap: float) -> float:
        """Ramp that starts at sample `start` and saturates at `cap`."""
        if self.step < start:
            return 0.0
        return min((self.step - start) * step_c, cap)

    def _shape(self) -> dict:
        """Return scenario-specific values; None means 'sensor unavailable'."""
        values = dict(self.base)
        scenario = self.scenario

        if scenario in ("upper-rise", "middle-rise", "lower-rise"):
            layer = scenario.split("-")[0]
            values[layer] += self._ramp(6, 0.22, 9.0)
            if layer != "upper":
                values["upper"] += self._ramp(20, 0.05, 1.2)

        if scenario == "humidity-rise":
            values["rh_bme"] = 66.0 + self._ramp(4, 1.6, 18.0)
            values["rh_dht_in"] = values["rh_bme"] + 2.0
            values["rh_ext"] = 46.0 + self._ramp(10, 0.2, 3.0)
            values["dht_ext"] = 22.5

        if scenario == "external-unsuitable":
            values["rh_bme"] = 74.0
            values["rh_dht_in"] = 75.0
            values["rh_ext"] = 88.0
            values["dht_ext"] = 27.0

        if scenario == "external-suitable":
            values["rh_bme"] = 76.0
            values["rh_dht_in"] = 77.0
            values["rh_ext"] = 44.0
            values["dht_ext"] = 20.0

        if scenario == "fan-cycle":
            # Humidity oscillates between 76 and 64 %RH with a period of ~24 samples.
            phase = math.sin(self.step / 24.0 * 2.0 * math.pi)
            values["rh_bme"] = 70.0 + phase * 6.5
            values["rh_dht_in"] = values["rh_bme"] + 1.5
            values["rh_ext"] = 45.0
            values["dht_ext"] = 21.0

        return values

    # ------------------------------------------------------------------
    # Fan control
    # ------------------------------------------------------------------
    def _update_fan(self, values: dict, now: float) -> None:
        grain_temps = [values.get("upper"), values.get("middle"), values.get("lower")]
        evaluation = evaluate_ventilation(
            internal_temp=values["bme"],
            internal_rh=values["rh_bme"],
            external_temp=values["dht_ext"],
            external_rh=values["rh_ext"],
            grain_temps=grain_temps,
            currently_on=self.fan_on,
        )

        if self.last_update is not None and self.fan_on:
            self.fan_total_runtime += now - self.last_update

        switched = False
        if self.fan_on:
            runtime = now - (self.on_since or now)
            if not evaluation.data_ok:
                self._set_off(now, "Fan stopped: required sensor data invalid.")
                switched = True
            elif runtime >= config.FAN["max_on_seconds"]:
                self._set_off(now, "Maximum continuous runtime reached; cooling-off period started.")
                switched = True
            elif not evaluation.need_ventilation:
                self._set_off(
                    now,
                    f"Internal relative humidity fell to {values['rh_bme']:.1f} %RH "
                    "(hysteresis band reached).",
                )
                switched = True
            elif not evaluation.external_air_suitable:
                self._set_off(now, "Stopped: " + evaluation.block_reason + ".")
                switched = True
            else:
                self.current_reason = (
                    f"Ventilating: internal {values['rh_bme']:.1f} %RH, external air "
                    f"{evaluation.ah_internal - evaluation.ah_external:.1f} g/m³ drier."
                )
        else:
            off_time_ok = self.last_off is None or (
                now - self.last_off >= config.FAN["min_off_seconds"]
            )
            if evaluation.allow_on and off_time_ok:
                self.persistence += 1
                if self.persistence >= config.FAN["persistence_samples"]:
                    self.fan_on = True
                    self.fan_cycles += 1
                    self.on_since = now
                    self.persistence = 0
                    self.current_reason = (
                        f"Ventilating: internal {values['rh_bme']:.1f} %RH above trigger, "
                        f"external air drier by "
                        f"{evaluation.ah_internal - evaluation.ah_external:.1f} g/m³ and dew "
                        f"point {evaluation.coldest_grain_c - evaluation.dew_point_external:.1f} °C "
                        "below the coldest grain."
                    )
                    switched = True
            else:
                self.persistence = 0
                if not evaluation.data_ok:
                    self.current_reason = "Held OFF: required sensor data invalid."
                elif not evaluation.need_ventilation:
                    self.current_reason = (
                        f"Ventilation not required: internal {values['rh_bme']:.1f} %RH is "
                        f"below the {config.FAN['rh_trigger_pct']:.0f} %RH trigger."
                    )
                else:
                    self.current_reason = "Held OFF: " + evaluation.block_reason + "."

        self.current_evaluation = evaluation
        self.last_update = now
        if switched:
            print(f"  [fan] {'ON' if self.fan_on else 'OFF'}: {self.current_reason}", file=sys.stderr)

    def _set_off(self, now: float, reason: str) -> None:
        self.fan_on = False
        self.last_off = now
        self.last_shutdown_reason = reason
        self.current_reason = reason
        self.on_since = None

    # ------------------------------------------------------------------
    # Sampling
    # ------------------------------------------------------------------
    def sample(self) -> dict:
        now = time.monotonic()
        self.step += 1

        shaped = self._shape()
        noise = lambda sigma=0.12: self.rng.gauss(0.0, sigma)  # noqa: E731

        upper = shaped["upper"] + noise()
        middle = shaped["middle"] + noise()
        lower = shaped["lower"] + noise()
        bme_temp = shaped["bme"] + noise()
        dht_in_temp = shaped["dht_in"] + noise(0.25)
        ext_temp = shaped["dht_ext"] + noise(0.3)

        rh_bme = clamp(shaped["rh_bme"] + noise(0.6), 0.0, 100.0)
        rh_dht_in = clamp(shaped["rh_dht_in"] + noise(1.0), 1.0, 100.0)
        rh_ext = clamp(shaped["rh_ext"] + noise(1.2), 1.0, 100.0)
        pressure = shaped["pressure"] + noise(0.3)

        # Gas resistance: broadly falls as volatile load / humidity rises.
        gas_base = shaped["gas"]
        gas = gas_base * (1.0 - 0.0035 * max(0.0, rh_bme - 60.0)) + noise(1500.0)

        values = {
            "upper": upper,
            "middle": middle,
            "lower": lower,
            "bme": bme_temp,
            "dht_in": dht_in_temp,
            "dht_ext": ext_temp,
            "rh_bme": rh_bme,
            "rh_ext": rh_ext,
            "rh_dht_in": rh_dht_in,
            "pressure": pressure,
            "gas": max(5_000.0, gas),
        }
        self._update_fan(values, now)

        health = self._health(values)

        payload = {
            "device_id": "GRAINSAFE_01",
            "firmware_version": "1.0.0-sim",
            "source": "simulated",
            "uptime_ms": int((now - self.started_monotonic) * 1000),
            "temperature": {
                "upper": round(values["upper"], 2),
                "middle": round(values["middle"], 2),
                "lower": None if values["lower"] is None else round(values["lower"], 2),
                "bme680": round(values["bme"], 2),
                "dht11_internal": round(values["dht_in"], 1),
                "dht11_external": round(values["dht_ext"], 1),
            },
            "humidity": {
                "bme680_internal": round(values["rh_bme"], 2),
                "dht11_internal": round(values["rh_dht_in"], 1),
                "dht11_external": round(values["rh_ext"], 1),
            },
            "pressure_hpa": round(values["pressure"], 1),
            "gas_resistance_ohms": int(values["gas"]),
            "sensor_health": health,
            "sensor_health_summary": {
                "healthy": sum(1 for node in health.values() if node["state"] == "HEALTHY"),
                "suspicious": sum(1 for node in health.values() if node["state"] == "SUSPICIOUS"),
                "failed": sum(1 for node in health.values() if node["state"] == "FAILED"),
            },
            "fan": {
                "commanded_state": "ON" if self.fan_on else "OFF",
                "mode": "AUTO",
                "reason": self.current_reason,
                "runtime_s": int(now - self.on_since) if self.fan_on and self.on_since else 0,
                "total_runtime_s": int(self.fan_total_runtime),
                "cycles": self.fan_cycles,
                "locked_out": not self.current_evaluation.data_ok,
                "last_shutdown_reason": self.last_shutdown_reason,
                "conditions": {
                    "data_ok": self.current_evaluation.data_ok,
                    "need_ventilation": self.current_evaluation.need_ventilation,
                    "external_air_suitable": self.current_evaluation.external_air_suitable,
                    "block_reason": self.current_evaluation.block_reason,
                    "internal_temp": round(values["bme"], 2),
                    "internal_rh": round(values["rh_bme"], 1),
                    "external_temp": round(values["dht_ext"], 1),
                    "external_rh": round(values["rh_ext"], 1),
                    "ah_internal_g_m3": round(self.current_evaluation.ah_internal, 2),
                    "ah_external_g_m3": round(self.current_evaluation.ah_external, 2),
                    "dew_point_external_c": round(self.current_evaluation.dew_point_external, 2),
                    "coldest_grain_c": self.current_evaluation.coldest_grain_c,
                },
            },
            "ultrasonic": {
                "enabled": False,
                "available": False,
                "distance_cm": None,
                "fill_percent": None,
            },
        }
        return payload

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------
    def _health(self, values: dict) -> dict:
        def node(label, position, state, reason, value):
            return {
                "label": label,
                "position": position,
                "state": state,
                "reason": reason,
                "value": None if value is None else round(value, 2),
            }

        nodes = {
            "ds18b20_upper": node(
                "DS18B20 upper layer", "upper", "HEALTHY",
                "Reading fresh and within range.", values["upper"]
            ),
            "ds18b20_middle": node(
                "DS18B20 middle layer", "middle", "HEALTHY",
                "Reading fresh and within range.", values["middle"]
            ),
            "ds18b20_lower": node(
                "DS18B20 lower layer", "lower", "HEALTHY",
                "Reading fresh and within range.", values["lower"]
            ),
            "bme680_internal": node(
                "BME680 (internal)", "internal", "HEALTHY",
                "Temperature, humidity and pressure valid. Gas resistance is an "
                "experimental VOC-related signal and is not interpreted as spoilage.",
                values["bme"],
            ),
            "dht11_internal": node(
                "DHT11 (internal)", "internal", "HEALTHY",
                "Co-located with the BME680; agreeing within tolerance.",
                values["rh_dht_in"],
            ),
            "dht11_external": node(
                "DHT11 (external)", "external", "HEALTHY",
                "External ambient reading valid.", values["rh_ext"]
            ),
        }

        if self.scenario == "sensor-disconnect" and self.step >= 7:
            values["lower"] = None
            nodes["ds18b20_lower"] = node(
                "DS18B20 lower layer",
                "lower",
                "FAILED",
                "No DS18B20 responding on the shared OneWire bus (raw -127 °C). "
                "Check VCC/GND/DATA and the 4.7kΩ pull-up to 3.3 V on GPIO4.",
                None,
            )

        if self.scenario == "sensor-disagreement" and self.step >= 6:
            # The DHT11 drifts away from the BME680. It is only marked
            # SUSPICIOUS once the difference actually exceeds the configured
            # tolerance, so the simulated health report and the backend agree.
            offset = min(0.5 * (self.step - 5), 4.5)
            values["dht_in"] = values["bme"] + offset
            values["rh_dht_in"] = clamp(values["rh_bme"] + offset * 2.5, 1.0, 100.0)
            temp_diff = abs(values["dht_in"] - values["bme"])
            rh_diff = abs(values["rh_dht_in"] - values["rh_bme"])
            if temp_diff > config.TEMP_DISAGREE_C or rh_diff > config.RH_DISAGREE_PCT:
                reason = (
                    "Sensor disagreement — independent verification required: BME680 "
                    f"{values['bme']:.1f} °C vs DHT11 {values['dht_in']:.1f} °C "
                    f"({temp_diff:.1f} °C apart, tolerance {config.TEMP_DISAGREE_C:.1f} °C) and "
                    f"{values['rh_bme']:.1f} %RH vs {values['rh_dht_in']:.1f} %RH "
                    f"({rh_diff:.1f} %RH apart, tolerance {config.RH_DISAGREE_PCT:.1f} %RH). "
                    "Verify with a reference thermometer and hygrometer; neither sensor "
                    "is assumed correct."
                )
                nodes["bme680_internal"]["state"] = "SUSPICIOUS"
                nodes["bme680_internal"]["reason"] = reason
                nodes["dht11_internal"]["state"] = "SUSPICIOUS"
                nodes["dht11_internal"]["reason"] = reason
                nodes["dht11_internal"]["value"] = round(values["rh_dht_in"], 2)

        return nodes


def post_payload(url: str, payload: dict, timeout: float = 5.0) -> tuple[bool, str]:
    data = json.dumps(payload).encode("utf-8")
    req = request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "X-GrainSafe-Source": "simulator"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return True, body
    except error.HTTPError as exc:
        return False, f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:300]}"
    except error.URLError as exc:
        return False, f"Connection failed: {exc.reason}"
    except Exception as exc:  # pragma: no cover
        return False, f"Unexpected error: {exc}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GRAINSAFE demonstration simulator")
    parser.add_argument("--scenario", default="normal", help="scenario name (see --list)")
    parser.add_argument("--interval", type=float, default=3.0, help="seconds between samples")
    parser.add_argument("--count", type=int, default=0, help="number of samples (0 = forever)")
    parser.add_argument("--url", default=DEFAULT_URL, help="backend ingest URL")
    parser.add_argument("--seed", type=int, default=7, help="random seed")
    parser.add_argument("--dry-run", action="store_true", help="print one payload and exit")
    parser.add_argument("--list", action="store_true", help="list scenarios and exit")
    args = parser.parse_args(argv)

    if args.list:
        print("GRAINSAFE simulation scenarios:\n")
        for name, description in SCENARIOS.items():
            print(f"  {name:<22} {description}")
        print("\nAliases accepted:", ", ".join(ALIASES))
        return 0

    try:
        device = SimulatedDevice(args.scenario, seed=args.seed)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"GRAINSAFE simulator — scenario '{args.scenario}', interval {args.interval}s")
    print("Payloads are tagged source='simulated'; live records are never touched.")

    if args.dry_run:
        print(json.dumps(device.sample(), indent=2))
        return 0

    sent = 0
    failures = 0
    try:
        while args.count == 0 or sent < args.count:
            payload = device.sample()
            ok, message = post_payload(args.url, payload)
            sent += 1
            if ok:
                try:
                    parsed = json.loads(message)
                    risk = parsed.get("server_risk", {}).get("status", "?")
                    print(
                        f"[{sent:4d}] sent · server risk {risk} · fan "
                        f"{payload['fan']['commanded_state']}"
                    )
                except json.JSONDecodeError:
                    print(f"[{sent:4d}] sent")
            else:
                failures += 1
                print(f"[{sent:4d}] FAILED: {message}", file=sys.stderr)
            if args.count == 0 or sent < args.count:
                time.sleep(max(0.2, args.interval))
    except KeyboardInterrupt:
        print("\nStopped by user.")

    if failures:
        print(f"Finished with {failures} failed upload(s) out of {sent}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

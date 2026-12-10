"""
GRAINSAFE — backend/config.py
==============================================================================
Single source of truth for backend paths, thresholds and tolerances.

Every value marked DEMO ONLY is a provisional prototype setting for a
cardboard/plastic demonstration container. None of them is a validated
grain-storage limit for rice, and none of them has been derived from a
published storage standard. Change them deliberately, and document why.

These deliberately mirror firmware/config.h so the local ESP32 rules and the
backend rules agree. If you change a threshold in one place, change it in the
other (see README section M).
==============================================================================
"""

from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
DATA_DIR = BASE_DIR / "data"
EXPORTS_DIR = DATA_DIR / "exports"
MODELS_DIR = BASE_DIR / "models"

DB_PATH = Path(os.environ.get("GRAINSAFE_DB", str(DATA_DIR / "grainsafe.db")))
MODEL_PATH = MODELS_DIR / "isolation_forest.joblib"
MODEL_META_PATH = MODELS_DIR / "isolation_forest_meta.json"
DEMO_DATASET_PATH = DATA_DIR / "demo_training_data.csv"

EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
MODELS_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------
HOST = os.environ.get("GRAINSAFE_HOST", "0.0.0.0")
PORT = int(os.environ.get("GRAINSAFE_PORT", "5000"))

DEVICE_ID_DEFAULT = "GRAINSAFE_01"
DEVICE_OFFLINE_AFTER_S = 45      # ESP32 uploads every 15 s; 3 misses = offline
FAN_COMMAND_TTL_S = int(os.environ.get("GRAINSAFE_FAN_COMMAND_TTL_S", "30"))
FAN_DEVICE_TOKEN = os.environ.get("GRAINSAFE_DEVICE_TOKEN", "")
HISTORY_DEFAULT_LIMIT = 2000
HISTORY_MAX_LIMIT = 20000
VALID_SOURCES = ("live", "simulated")

# Simulation ingest is allowed by default so the dashboard can be demonstrated
# without hardware. Simulated rows are stored with source='simulated' and are
# never mixed into live statistics.
ALLOW_SIMULATED_INGEST = os.environ.get("GRAINSAFE_ALLOW_SIM", "1") == "1"

# ---------------------------------------------------------------------------
# Plausible measurement ranges (reject outside; never clamp, never zero-fill)
# ---------------------------------------------------------------------------
SENSOR_RANGES: dict[str, tuple[float, float]] = {
    "temp_upper": (-20.0, 75.0),
    "temp_middle": (-20.0, 75.0),
    "temp_lower": (-20.0, 75.0),
    "temp_bme680": (-40.0, 85.0),
    "temp_dht_internal": (0.0, 55.0),
    "temp_dht_external": (0.0, 55.0),
    "rh_bme680_internal": (0.0, 100.0),
    "rh_dht_internal": (1.0, 100.0),
    "rh_dht_external": (1.0, 100.0),
    "pressure_hpa": (300.0, 1100.0),
    "gas_resistance_ohms": (1000.0, 10_000_000.0),
    "distance_cm": (2.0, 400.0),
    "fill_percent": (0.0, 100.0),
}

# Human-readable expected range for the dashboard health table.
SENSOR_EXPECTED_LABEL: dict[str, str] = {
    "temp_upper": "-20 … 75 °C (DS18B20)",
    "temp_middle": "-20 … 75 °C (DS18B20)",
    "temp_lower": "-20 … 75 °C (DS18B20)",
    "temp_bme680": "-40 … 85 °C (BME680)",
    "temp_dht_internal": "0 … 55 °C (DHT11)",
    "temp_dht_external": "0 … 55 °C (DHT11)",
    "rh_bme680_internal": "0 … 100 %RH",
    "rh_dht_internal": "1 … 100 %RH (DHT11 ±5 %)",
    "rh_dht_external": "1 … 100 %RH (DHT11 ±5 %)",
    "pressure_hpa": "300 … 1100 hPa",
    "gas_resistance_ohms": "1 kΩ … 10 MΩ (VOC-related only)",
    "distance_cm": "2 … 400 cm",
}

# ---------------------------------------------------------------------------
# Sensor reliability tolerances (co-located sensors only)
# ---------------------------------------------------------------------------
TEMP_DISAGREE_C = 3.0          # BME680 ±0.5 °C + DHT11 ±2 °C + margin
RH_DISAGREE_PCT = 8.0          # BME680 ±3 %RH + DHT11 ±5 %RH
DISAGREE_PERSISTENCE = 5       # consecutive samples before flagging
DISAGREE_LOOKBACK = 8          # rows examined when re-checking disagreement
STUCK_LOOKBACK = 6             # samples used for stuck-value evidence
STUCK_SELF_BAND_C = 0.05
STUCK_REF_DELTA_C = 0.8

# ---------------------------------------------------------------------------
# Rule-based risk thresholds (DEMO ONLY)
# ---------------------------------------------------------------------------
RISK = {
    "temp_watch_c": 30.0,
    "temp_elevated_c": 34.0,
    "temp_critical_c": 38.0,
    "delta_watch_c": 3.0,
    "delta_elevated_c": 5.0,
    "delta_critical_c": 7.0,
    "rh_watch_pct": 70.0,
    "rh_elevated_pct": 75.0,
    "rh_critical_pct": 80.0,
    "trend_watch_c_per_min": 0.05,
    "trend_elevated_c_per_min": 0.10,
    # A slope alone is noisy; require this much actual change across the trend
    # window before a trend rule may fire. Prevents sensor noise from raising
    # warnings on an otherwise stable layer.
    "trend_min_rise_c": 0.6,
    "persistence_samples": 3,
    "trend_window_samples": 12,
}

# ---------------------------------------------------------------------------
# Ventilation interlock parameters (DEMO ONLY)
# ---------------------------------------------------------------------------
FAN = {
    "rh_trigger_pct": 70.0,
    "rh_hysteresis_pct": 5.0,
    "min_ah_delta_g_m3": 1.5,
    "dewpoint_margin_c": 1.5,
    "min_off_seconds": 300,
    "max_on_seconds": 900,
    "persistence_samples": 3,
    "data_stale_seconds": 90,
    "pwm_percent": 70,
    "mode": "AUTO",
}

# ---------------------------------------------------------------------------
# AI anomaly model
# ---------------------------------------------------------------------------
AI_FEATURES = [
    "temp_upper",
    "temp_middle",
    "temp_lower",
    "delta_temperature",
    "temp_bme680",
    "rh_bme680_internal",
    "temp_dht_external",
    "rh_dht_external",
    "temp_trend",
    "rh_trend",
    "gas_trend",
]
AI_MIN_TRAINING_ROWS = 100      # below this we say "Collecting baseline data"
AI_CONTAMINATION = 0.03
AI_RANDOM_STATE = 42

DEMO_ONLY_NOTICE = (
    "DEMO ONLY — provisional prototype thresholds, not validated grain-storage limits."
)

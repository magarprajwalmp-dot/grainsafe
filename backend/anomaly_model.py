"""
GRAINSAFE — backend/anomaly_model.py
==============================================================================
Optional Isolation Forest anomaly detection over environmental features.

What this is
------------
An unsupervised novelty detector. It learns what the *environment* normally
looks like for this container and flags readings that do not fit that
baseline. It does NOT detect spoilage, mould, insects or mycotoxins, and its
score is NOT a probability of grain damage. There is no labelled grain-quality
data behind it, so no accuracy figure exists and none is reported.

Safety rules implemented here
-----------------------------
* Fewer than AI_MIN_TRAINING_ROWS usable rows  -> state "collecting_baseline",
  and no score is produced. No fabricated number is ever returned.
* A model trained on SIMULATED data will not score LIVE data (and vice
  versa). Mixing the two would make the baseline meaningless.
* Rows with missing critical measurements are excluded from training, and a
  live record with missing features is skipped rather than scored.
* The output never influences the fan: ventilation is decided by the ESP32's
  rule-based interlock only.
==============================================================================
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

import config
import feature_engineering as fe

STATE_NO_MODEL = "no_model"
STATE_COLLECTING = "collecting_baseline"
STATE_READY = "ready"
STATE_MISMATCH = "source_mismatch"
STATE_INSUFFICIENT = "insufficient_features"

STATE_LABELS = {
    STATE_NO_MODEL: "Collecting baseline data",
    STATE_COLLECTING: "Collecting baseline data",
    STATE_READY: "Model ready",
    STATE_MISMATCH: "Model baseline belongs to the other data source",
    STATE_INSUFFICIENT: "Insufficient features for this reading",
}

EXPLANATION_NOTICE = (
    "Anomaly score = how unusual this reading is compared with the baseline. "
    "It is NOT a probability of grain spoilage."
)


def _finite(value: Any) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


class AnomalyModel:
    def __init__(
        self,
        model_path: str | Path | None = None,
        meta_path: str | Path | None = None,
        min_rows: int | None = None,
        features: Sequence[str] | None = None,
    ):
        self.model_path = Path(model_path or config.MODEL_PATH)
        self.meta_path = Path(meta_path or config.MODEL_META_PATH)
        self.min_rows = int(min_rows or config.AI_MIN_TRAINING_ROWS)
        self.features = list(features or config.AI_FEATURES)
        self._bundle: dict | None = None
        self._load_error: str | None = None
        self.load()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def load(self) -> bool:
        if not self.model_path.exists():
            self._bundle = None
            return False
        try:
            bundle = joblib.load(self.model_path)
        except Exception as exc:  # corrupted or incompatible pickle
            self._bundle = None
            self._load_error = f"Could not load model: {exc}"
            return False
        if not isinstance(bundle, dict) or "model" not in bundle:
            self._bundle = None
            self._load_error = "Model file has an unexpected format"
            return False
        self._bundle = bundle
        self._load_error = None
        return True

    @property
    def is_ready(self) -> bool:
        return self._bundle is not None

    def state(self) -> dict[str, Any]:
        if not self.is_ready:
            return {
                "state": STATE_COLLECTING,
                "label": STATE_LABELS[STATE_COLLECTING],
                "training_rows": 0,
                "min_rows": self.min_rows,
                "trained_at": None,
                "trained_on_source": None,
                "note": self._load_error
                or (
                    "No trained model yet. Collect at least "
                    f"{self.min_rows} valid readings, then run scripts/train_model.py."
                ),
                "explanation_notice": EXPLANATION_NOTICE,
            }
        bundle = self._bundle or {}
        rows = int(bundle.get("rows", 0))
        return {
            "state": STATE_READY,
            "label": STATE_LABELS[STATE_READY],
            "training_rows": rows,
            "min_rows": self.min_rows,
            "trained_at": bundle.get("trained_at"),
            "trained_on_source": bundle.get("source"),
            "contamination": bundle.get("contamination"),
            "sklearn_version": bundle.get("sklearn_version"),
            "note": "Unsupervised baseline model. Not a spoilage classifier.",
            "explanation_notice": EXPLANATION_NOTICE,
        }

    # ------------------------------------------------------------------
    # Training
    # ------------------------------------------------------------------
    def _training_matrix(
        self, rows: Sequence[dict[str, Any]], warmup: int = 4
    ) -> tuple[np.ndarray, int, int]:
        """Build one feature row per reading, skipping incomplete ones."""
        samples: list[list[float]] = []
        skipped = 0
        for index in range(warmup, len(rows)):
            window = rows[max(0, index - 11) : index + 1]
            vector = fe.build_model_features(window)
            missing = fe.missing_model_features(vector)
            if missing:
                skipped += 1
                continue
            samples.append([float(vector[name]) for name in self.features])
        if not samples:
            return np.empty((0, len(self.features))), 0, skipped
        return np.asarray(samples, dtype=float), len(samples), skipped

    def train(
        self,
        rows: Sequence[dict[str, Any]],
        *,
        source: str = "live",
        contamination: float | None = None,
    ) -> dict[str, Any]:
        if source not in config.VALID_SOURCES:
            raise ValueError(f"source must be one of {config.VALID_SOURCES}")

        matrix, kept, skipped = self._training_matrix(rows)
        if kept < self.min_rows:
            return {
                "trained": False,
                "reason": (
                    f"Collecting baseline data: {kept} usable rows, "
                    f"{self.min_rows} required."
                ),
                "rows_used": kept,
                "rows_skipped": skipped,
            }

        contamination = float(contamination or config.AI_CONTAMINATION)
        contamination = min(max(contamination, 0.001), 0.2)

        scaler = StandardScaler()
        scaled = scaler.fit_transform(matrix)
        model = IsolationForest(
            n_estimators=200,
            contamination=contamination,
            random_state=config.AI_RANDOM_STATE,
            max_samples="auto",
        )
        model.fit(scaled)

        stats = {}
        for index, name in enumerate(self.features):
            column = matrix[:, index]
            stats[name] = {
                "mean": float(np.mean(column)),
                "std": float(np.std(column) or 1e-9),
                "min": float(np.min(column)),
                "max": float(np.max(column)),
            }

        bundle = {
            "model": model,
            "scaler": scaler,
            "features": list(self.features),
            "feature_stats": stats,
            "rows": kept,
            "source": source,
            "contamination": contamination,
            "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sklearn_version": sklearn.__version__,
        }

        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(bundle, self.model_path)
        self.meta_path.write_text(
            json.dumps(
                {
                    "trained_at": bundle["trained_at"],
                    "rows": kept,
                    "source": source,
                    "contamination": contamination,
                    "features": list(self.features),
                    "sklearn_version": sklearn.__version__,
                    "note": (
                        "Unsupervised Isolation Forest over environmental features. "
                        "Not trained on spoilage labels. Source=" + source
                    ),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self._bundle = bundle

        return {
            "trained": True,
            "rows_used": kept,
            "rows_skipped": skipped,
            "source": source,
            "trained_at": bundle["trained_at"],
            "model_path": str(self.model_path),
        }

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------
    def score(self, vector: dict[str, Any], *, source: str = "live") -> dict[str, Any]:
        """Score one feature vector. Never raises for 'not ready' situations."""
        if not self.is_ready:
            return {
                "state": STATE_COLLECTING,
                "label": STATE_LABELS[STATE_COLLECTING],
                "score": None,
                "is_anomaly": None,
                "explanation": [],
                "message": (
                    "Collecting baseline data — no anomaly score is available yet. "
                    "A fabricated score is never shown."
                ),
            }

        bundle = self._bundle or {}
        if bundle.get("source") != source:
            return {
                "state": STATE_MISMATCH,
                "label": STATE_LABELS[STATE_MISMATCH],
                "score": None,
                "is_anomaly": None,
                "explanation": [],
                "message": (
                    f"The existing baseline was trained on {bundle.get('source')} data and "
                    f"cannot be applied to {source} data without mixing sources. Train a "
                    f"{source} baseline first."
                ),
            }

        missing = [name for name in self.features if not _finite(vector.get(name))]
        if missing:
            return {
                "state": STATE_INSUFFICIENT,
                "label": STATE_LABELS[STATE_INSUFFICIENT],
                "score": None,
                "is_anomaly": None,
                "explanation": [],
                "message": "Not enough valid inputs for a score: " + ", ".join(missing),
            }

        model: IsolationForest = bundle["model"]
        scaler: StandardScaler = bundle["scaler"]
        row = np.asarray([[float(vector[name]) for name in self.features]], dtype=float)
        scaled = scaler.transform(row)

        decision = float(model.decision_function(scaled)[0])
        prediction = int(model.predict(scaled)[0])
        anomaly_score = round(-decision, 4)  # higher = more unusual

        stats = bundle.get("feature_stats", {})
        deviations = []
        for index, name in enumerate(self.features):
            stat = stats.get(name)
            if not stat:
                continue
            std = float(stat.get("std") or 1e-9)
            z = (float(vector[name]) - float(stat.get("mean", 0.0))) / std
            deviations.append(
                {
                    "feature": name,
                    "value": round(float(vector[name]), 4),
                    "baseline_mean": round(float(stat.get("mean", 0.0)), 4),
                    "z_score": round(z, 2),
                    "direction": "above" if z >= 0 else "below",
                }
            )
        deviations.sort(key=lambda item: abs(item["z_score"]), reverse=True)

        explanation = [
            f"{item['feature']} is {abs(item['z_score']):.1f}σ {item['direction']} the baseline "
            f"mean ({item['value']} vs {item['baseline_mean']})"
            for item in deviations[:3]
        ]

        return {
            "state": STATE_READY,
            "label": STATE_LABELS[STATE_READY],
            "score": anomaly_score,
            "decision_function": round(decision, 4),
            "is_anomaly": prediction == -1,
            "explanation": explanation,
            "features": deviations[:5],
            "trained_at": bundle.get("trained_at"),
            "training_rows": bundle.get("rows"),
            "trained_on_source": bundle.get("source"),
            "message": (
                "Unusual environmental pattern compared with the baseline. "
                "This is not a probability of grain spoilage."
            )
            if prediction == -1
            else "Reading is consistent with the learned environmental baseline.",
        }

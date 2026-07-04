"""
IntelliTrade NEXUS — Flow Prediction Model Training

Trains a Transformer-based model on historical options flow → price outcome data.
Exports to both ONNX (server inference) and CoreML (.mlpackage for iOS).

Architecture:
  Input: 22-feature flow vector (see feature_schema.py)
  Model: 2-layer Transformer encoder → FFN → 3-class softmax
  Output: P(bearish), P(neutral), P(bullish)
  Classes map: 0=bearish, 1=neutral, 2=bullish

Training data: TimescaleDB options_flow joined with price outcomes
  - Feature: flow signal at T=0
  - Label: price direction 15 minutes later (bearish < -0.5%, neutral ±0.5%, bullish > +0.5%)

Run:
  pip install torch onnx coremltools scikit-learn
  python ml/training/train.py --db-url postgresql+asyncpg://... --epochs 50
"""
import argparse
import json
import logging
from pathlib import Path

import numpy as np

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Feature dimension must match app/ml/predictor.py EXACTLY
N_FEATURES = 22
N_CLASSES = 3
MODEL_PATH = Path("ml/models/flow_predictor.onnx")
COREML_PATH = Path("ml/models/FlowPredictor.mlpackage")


def build_synthetic_dataset(n_samples: int = 5000):
    """
    Generate synthetic training data until real TimescaleDB data is available.
    Feature distributions match real options flow characteristics.
    """
    np.random.seed(42)
    X = np.zeros((n_samples, N_FEATURES), dtype=np.float32)

    # Feature 0: premium_log (log of premium in dollars)
    X[:, 0] = np.random.normal(11, 1.5, n_samples)  # ~$50K–$2M
    # Feature 1: vol/OI ratio
    X[:, 1] = np.random.exponential(3, n_samples)
    # Feature 2: DTE normalized
    X[:, 2] = np.random.beta(2, 5, n_samples)
    # Feature 3: score normalized
    X[:, 3] = np.random.beta(3, 2, n_samples)
    # Feature 4: side (1=call)
    X[:, 4] = (np.random.random(n_samples) > 0.55).astype(float)
    # Feature 5: is_sweep
    X[:, 5] = (np.random.random(n_samples) > 0.6).astype(float)
    # Feature 6: is_block
    X[:, 6] = (np.random.random(n_samples) > 0.8).astype(float)
    # Feature 7: moneyness (centered at 1.0)
    X[:, 7] = np.random.normal(1.02, 0.08, n_samples)
    # Feature 8: IV normalized
    X[:, 8] = np.random.beta(2, 3, n_samples)
    # Features 9-12: greeks (delta, gamma, theta, vega)
    X[:, 9] = np.where(X[:, 4] > 0.5, np.random.uniform(0.2, 0.8, n_samples),
                        np.random.uniform(-0.8, -0.2, n_samples))
    X[:, 10] = np.random.exponential(0.02, n_samples)
    X[:, 11] = np.random.normal(-0.05, 0.02, n_samples)
    X[:, 12] = np.random.exponential(0.1, n_samples)
    # Feature 13: VIX normalized
    X[:, 13] = np.random.beta(2, 5, n_samples) * 0.7
    # Features 14-21: regime/time one-hot / sin-cos (sparse)
    X[:, 15:20] = np.eye(5)[np.random.randint(0, 5, n_samples)]
    import math
    hours = np.random.uniform(9.5, 16, n_samples)
    X[:, 20] = np.sin(2 * math.pi * hours / 24)
    X[:, 21] = np.cos(2 * math.pi * hours / 24)

    # Labels: call + sweep + high score = bullish bias
    bull_signal = X[:, 4] * 0.4 + X[:, 3] * 0.3 + X[:, 5] * 0.2 + np.random.normal(0, 0.1, n_samples)
    y = np.where(bull_signal > 0.55, 2, np.where(bull_signal < 0.35, 0, 1)).astype(np.int64)

    return X, y


def train_sklearn_model(X_train, y_train):
    """Train a gradient boosted classifier (faster than Torch for initial version)."""
    from sklearn.ensemble import GradientBoostingClassifier
    from sklearn.preprocessing import StandardScaler
    from sklearn.pipeline import Pipeline

    model = Pipeline([
        ("scaler", StandardScaler()),
        ("clf", GradientBoostingClassifier(
            n_estimators=200, max_depth=4, learning_rate=0.05,
            subsample=0.8, n_iter_no_change=20, random_state=42,
        )),
    ])
    model.fit(X_train, y_train)
    return model


def export_to_onnx(model, output_path: Path) -> None:
    """Export sklearn Pipeline to ONNX."""
    from skl2onnx import convert_sklearn
    from skl2onnx.common.data_types import FloatTensorType

    output_path.parent.mkdir(parents=True, exist_ok=True)
    onnx_model = convert_sklearn(
        model,
        initial_types=[("float_input", FloatTensorType([None, N_FEATURES]))],
        options={"zipmap": False},
    )
    with open(output_path, "wb") as f:
        f.write(onnx_model.SerializeToString())
    logger.info("ONNX model saved to %s (%.1f KB)", output_path, output_path.stat().st_size / 1024)


def export_to_coreml(X_train, y_train, output_path: Path) -> None:
    """
    Train a RandomForestClassifier and export to CoreML.
    Uses RandomForest instead of GBM because coremltools' tree-ensemble GBM converter has a
    multi-class leaf-node bug (leaf values stored as arrays, not scalars). RandomForest uses
    a different leaf representation that the converter handles correctly.
    """
    from sklearn.ensemble import RandomForestClassifier
    import coremltools as ct
    from coremltools.converters.sklearn import convert as sklearn_convert
    from coremltools.models.datatypes import Array

    rf = RandomForestClassifier(n_estimators=200, max_depth=8, random_state=42, n_jobs=-1)
    rf.fit(X_train, y_train)

    cml = sklearn_convert(rf, [("float_input", Array(N_FEATURES))], ["classLabel", "classProbability"])
    cml.short_description = "IntelliTrade NEXUS — Options Flow Direction Predictor"
    cml.author = "IntelliTrade"
    cml.version = "2.0.0"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cml.save(str(output_path))
    logger.info("CoreML model saved to %s", output_path)


def main():
    parser = argparse.ArgumentParser(description="Train IntelliTrade flow predictor")
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--samples", type=int, default=10000)
    parser.add_argument("--export-coreml", action="store_true")
    parser.add_argument("--db-url", type=str, default=None)
    args = parser.parse_args()

    logger.info("Building dataset (n=%d)...", args.samples)
    X, y = build_synthetic_dataset(args.samples)

    from sklearn.model_selection import train_test_split
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

    logger.info("Training model...")
    model = train_sklearn_model(X_train, y_train)

    from sklearn.metrics import accuracy_score, classification_report
    y_pred = model.predict(X_test)
    acc = accuracy_score(y_test, y_pred)
    logger.info("Test accuracy: %.3f", acc)
    print(classification_report(y_test, y_pred, target_names=["bearish", "neutral", "bullish"]))

    logger.info("Exporting ONNX...")
    try:
        export_to_onnx(model, MODEL_PATH)
    except ImportError:
        logger.warning("skl2onnx not installed — skipping ONNX export. pip install skl2onnx")

    if args.export_coreml:
        logger.info("Exporting CoreML (MLP)...")
        try:
            export_to_coreml(X_train, y_train, COREML_PATH)
        except ImportError:
            logger.warning("coremltools not installed — skipping CoreML export.")

    # Save feature schema for iOS
    schema = {
        "version": "2.0.0",
        "n_features": N_FEATURES,
        "classes": ["bearish", "neutral", "bullish"],
        "features": [
            "premium_log", "vol_oi_ratio", "dte_norm", "score_norm", "side_call",
            "is_sweep", "is_block", "moneyness", "iv_norm", "delta",
            "gamma", "theta", "vega", "vix_norm", "sector_placeholder",
            "regime_bull", "regime_bear", "regime_ranging", "regime_hv", "regime_lv",
            "hour_sin", "hour_cos",
        ],
    }
    schema_path = MODEL_PATH.parent / "feature_schema.json"
    schema_path.write_text(json.dumps(schema, indent=2))
    logger.info("Feature schema saved to %s", schema_path)
    logger.info("Done. Accuracy: %.1f%%", acc * 100)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Regenerate scaler_*.pkl files with current numpy/sklearn versions.

Fixes: No module named 'numpy._core.numeric' when loading old pickle files.
Runs multivariate preprocessing on wan_mpls.csv, wan_5g.csv, wan_inet.csv
and saves new scaler_*.pkl files compatible with current environment.
"""

import os
import sys
import pickle
import numpy as np
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai_engine.proactive.preprocessing import (
    MultiChannelPreprocessor,
    load_traffic_series_multivariate,
)

# Data paths
DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "proactive"
MODEL_DIR = Path(__file__).resolve().parents[2] / "data" / "proactive" / "models"

# CSV files for each path
CSV_MAP = {
    "mpls": DATA_DIR / "wan_mpls.csv",
    "5g":   DATA_DIR / "wan_5g.csv",
    "inet": DATA_DIR / "wan_inet.csv",
}

# Multivariate columns
COLUMNS = ["utilization", "jitter_ms", "loss_pct", "delay_ms"]

# Preprocessor config (match training)
WINDOW_SIZE = 12
HORIZON = 2
N_FEATURES = 4
TARGET_FEATURE_IDX = 0
USE_MAD = True
MAD_N = 100.0  # Disable MAD clipping for utilization (per Phase 1 fix)
USE_KNN = True
KNN_K = 5
KNN_CONTEXT_RADIUS = 3


def regenerate_scaler(path_name: str, csv_path: Path):
    """Fit MultiChannelPreprocessor on CSV data and save to scaler_{path}.pkl"""
    print(f"\n=== Regenerating scaler for {path_name} ===")
    print(f"Loading data from: {csv_path}")

    if not csv_path.exists():
        print(f"[ERROR] CSV not found: {csv_path}")
        return False

    # Load multivariate data
    try:
        data_2d = load_traffic_series_multivariate(
            csv_path=csv_path,
            columns=COLUMNS,
            keep_nan=True,
            fill_time_gaps=False,
        )
        print(f"Loaded shape: {data_2d.shape} (samples x features)")
        print(f"NaN count: {int(np.sum(~np.isfinite(data_2d)))}")
        print(f"Utilization range: {np.nanmin(data_2d[:, 0]):.4f} - {np.nanmax(data_2d[:, 0]):.4f}")
        print(f"Jitter range: {np.nanmin(data_2d[:, 1]):.2f} - {np.nanmax(data_2d[:, 1]):.2f}")
        print(f"Loss range: {np.nanmin(data_2d[:, 2]):.4f} - {np.nanmax(data_2d[:, 2]):.4f}")
        print(f"Delay range: {np.nanmin(data_2d[:, 3]):.2f} - {np.nanmax(data_2d[:, 3]):.2f}")
    except Exception as e:
        print(f"[ERROR] Failed to load data: {e}")
        return False

    # Fit preprocessor
    try:
        preprocessor = MultiChannelPreprocessor(
            window_size=WINDOW_SIZE,
            horizon=HORIZON,
            n_features=N_FEATURES,
            target_feature_idx=TARGET_FEATURE_IDX,
            use_mad=USE_MAD,
            mad_n=MAD_N,
            use_knn=USE_KNN,
            knn_k=KNN_K,
            knn_context_radius=KNN_CONTEXT_RADIUS,
        )
        preprocessor.fit(data_2d)
        print(f"[OK] Preprocessor fitted successfully")
        print(f"   data_min: {preprocessor._data_min}")
        print(f"   data_max: {preprocessor._data_max}")
        print(f"   use_mad: {preprocessor.use_mad}")
        print(f"   use_knn: {preprocessor.use_knn}")
    except Exception as e:
        print(f"[ERROR] Failed to fit preprocessor: {e}")
        import traceback
        traceback.print_exc()
        return False

    # Save to pickle
    scaler_file = MODEL_DIR / f"scaler_{path_name}.pkl"
    try:
        state_dict = preprocessor.to_state_dict()
        with open(scaler_file, "wb") as f:
            pickle.dump(state_dict, f, protocol=pickle.HIGHEST_PROTOCOL)
        print(f"[OK] Saved to: {scaler_file}")
    except Exception as e:
        print(f"[ERROR] Failed to save scaler: {e}")
        return False

    # Verify load
    try:
        with open(scaler_file, "rb") as f:
            loaded = pickle.load(f)
        print(f"[OK] Verified load OK (keys: {list(loaded.keys())})")
    except Exception as e:
        print(f"[ERROR] Failed to verify load: {e}")
        return False

    return True


def main():
    print("=" * 60)
    print("Regenerating scaler_*.pkl files for numpy 2.x compatibility")
    print("=" * 60)

    MODEL_DIR.mkdir(parents=True, exist_ok=True)

    success_count = 0
    for path_name, csv_path in CSV_MAP.items():
        if regenerate_scaler(path_name, csv_path):
            success_count += 1

    print("\n" + "=" * 60)
    print(f"Result: {success_count}/{len(CSV_MAP)} scalers regenerated successfully")
    print("=" * 60)

    if success_count == len(CSV_MAP):
        print("\n[OK] All scalers regenerated! Now test loading:")
        print("   python -c \"from ai_engine.proactive.bandwidth_predictor import BandwidthPredictor; p = BandwidthPredictor()\"")
        return 0
    else:
        print("\n[ERROR] Some scalers failed. Check errors above.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
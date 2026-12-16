"""
ai_engine/proactive/bandwidth_predictor.py
=============================================================================
Lớp inference LSTM: dự báo bandwidth utilization trên 3 đường WAN (MPLS, 5G, INET) và
cập nhật cờ PRE-CONGESTION (Nguyên tắc 3: Admission Control).

Hỗ trợ:
  - PyTorch (.pt model file) — Native inference siêu nhanh (< 2ms)
  - Keras / TensorFlow (.keras, .h5)
  - Mock Mode (tự động kích hoạt khi chưa có weights)

Tích hợp với:
  - ProactiveEngine: gọi predict_all() mỗi 10 giây (background thread)
  - AdmissionControlManager: nhận lstm_predictions để cắm/xóa cờ

Dựa trên paper arXiv:2112.02417 — inference time < 100ms/path.
=============================================================================
"""

from __future__ import annotations

import logging
import os
import pickle
import time
from collections import deque
from pathlib import Path
from threading import Lock
from typing import Dict, Optional, Tuple

import numpy as np

logger = logging.getLogger("ai_engine.proactive.bandwidth_predictor")

# Các đường WAN mặc định trong topology Mininet (chỉ giữ MPLS, 5G, INET)
DEFAULT_WAN_PATHS = ["mpls", "5g", "inet"]  # "vpn", "lte"

# Capacity mặc định (Mbps) — đồng bộ với config/wan_paths.yaml
DEFAULT_CAPACITY_MBPS: Dict[str, float] = {
    "mpls": 100.0,
    "5g":   200.0,
    "inet": 100.0,
    # "vpn":   50.0,
    # "lte":   30.0,
}

_YAML_TO_PROACTIVE_PATH = {
    "MPLS": "mpls",
    "FIVEG": "5g",
    "INET": "inet",
}


def load_capacity_from_wan_paths(yaml_path: Optional[str] = None) -> Dict[str, float]:
    """
    Đọc bandwidth_mbps từ config/wan_paths.yaml và chuẩn hóa sang tên đường Proactive
    ('mpls', '5g', 'inet'). Fallback về DEFAULT_CAPACITY_MBPS nếu thiếu file/YAML.
    """
    resolved = (
        Path(yaml_path)
        if yaml_path
        else Path(__file__).resolve().parents[2] / "config" / "wan_paths.yaml"
    )
    capacities = dict(DEFAULT_CAPACITY_MBPS)
    if not resolved.exists():
        return capacities

    try:
        import yaml
        with open(resolved, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        paths_cfg = cfg.get("paths") or {}
        parsed: Dict[str, float] = {}
        for ctrl_name, profile in paths_cfg.items():
            proactive_name = _YAML_TO_PROACTIVE_PATH.get(str(ctrl_name).upper())
            if proactive_name and isinstance(profile, dict) and "bandwidth_mbps" in profile:
                parsed[proactive_name] = float(profile["bandwidth_mbps"])
        if parsed:
            return parsed
    except Exception as e:
        logger.warning(f"[Predictor] Không đọc được capacity từ {resolved}: {e}")

    return capacities

# Ngưỡng cờ PRE-CONGESTION
PRE_CONGESTION_FLAG_THRESHOLD  = 0.85   # Cắm cờ khi predicted util > 85%
PRE_CONGESTION_CLEAR_THRESHOLD = 0.70   # Xóa cờ khi predicted util < 70% (hysteresis)

TORCH_AVAILABLE = False
try:
    import torch
    TORCH_AVAILABLE = True
except ImportError:
    pass


class BandwidthPredictor:
    """
    Inference LSTM + quản lý sliding window per-path.

    Mỗi đường WAN có:
      - 1 model LSTM đã load (PyTorch hoặc Keras)
      - 1 BandwidthDataPreprocessor (scaler) đã load (.pkl)
      - 1 deque(maxlen=window_size) lưu lịch sử [utilization, jitter_ms, loss_pct, delay_ms] (multivariate)
      - 1 bool cờ pre_congestion
    Phase 1: Multivariate input (4 features)
    """

    def __init__(
        self,
        model_dir: str = "data/proactive/models",
        window_size: int = 12,      # Phase 1: W=12
        n_features: int = 4,        # Phase 1: 4 features
        capacity_mbps: Optional[Dict[str, float]] = None,
        flag_threshold: float = PRE_CONGESTION_FLAG_THRESHOLD,
        clear_threshold: float = PRE_CONGESTION_CLEAR_THRESHOLD,
    ):
        self.model_dir     = Path(model_dir)
        self.window_size   = window_size
        self.n_features    = n_features
        self.capacity_mbps = dict(capacity_mbps) if capacity_mbps is not None else load_capacity_from_wan_paths()
        self.flag_threshold  = flag_threshold
        self.clear_threshold = clear_threshold

        self._lock = Lock()

        # {path_name: (backend_str, model_obj)}
        self._models: Dict[str, Tuple[str, object]] = {}
        # {path_name: BandwidthDataPreprocessor / MultiChannelPreprocessor}
        self._scalers: Dict[str, object] = {}
        # {path_name: deque[np.ndarray]} - each element is [n_features,] array
        self._windows: Dict[str, deque] = {}
        # {path_name: bool}
        self._flags: Dict[str, bool] = {}
        # {path_name: float}
        self._last_predictions: Dict[str, float] = {}
        self._last_predict_ts: float = 0.0

        # Tải models từ disk
        self._load_models()

    # ------------------------------------------------------------------
    # Load models
    # ------------------------------------------------------------------

    def _load_models(self):
        """Tìm và load model PyTorch (.pt) hoặc Keras (.keras, .h5) từ model_dir."""
        if not self.model_dir.exists():
            logger.warning(f"[Predictor] Model dir không tồn tại: {self.model_dir}")
            logger.warning("[Predictor] Chạy ở chế độ MOCK (không có model thực).")
            for path_name in DEFAULT_WAN_PATHS:
                self._init_path(path_name)
            return

        for path_name in list(self.capacity_mbps.keys()):
            self._try_load_one(path_name)

        for path_name in self.capacity_mbps:
            if path_name not in self._windows:
                self._init_path(path_name)

        loaded = [p for p in self._models]
        logger.info(f"[Predictor] Đã load model cho: {loaded or '(none — mock mode)'}")

    def _try_load_one(self, path_name: str):
        """Load model + scaler cho 1 đường WAN."""
        loaded_model = False

        # 1. Thử PyTorch trước (.pt)
        pt_file = self.model_dir / f"lstm_{path_name}.pt"
        if pt_file.exists() and TORCH_AVAILABLE:
            try:
                from .lstm_model import BandwidthLSTM_Torch
                checkpoint = torch.load(str(pt_file), map_location="cpu", weights_only=False)
                hidden_units = checkpoint.get("hidden_units", 64)
                num_layers = checkpoint.get("num_layers", 2)
                # ── Đồng bộ window_size & n_features từ checkpoint ────────────────
                ckpt_ws = checkpoint.get("window_size")
                ckpt_nf = checkpoint.get("n_features", 1)  # Default 1 for backward compat
                if ckpt_ws is not None and int(ckpt_ws) != self.window_size:
                    logger.warning(
                        f"[Predictor] window_size mismatch cho {path_name}: "
                        f"constructor={self.window_size}, checkpoint={ckpt_ws}. "
                        f"Dùng giá trị từ checkpoint."
                    )
                    self.window_size = int(ckpt_ws)
                if ckpt_nf != self.n_features:
                    logger.warning(
                        f"[Predictor] n_features mismatch cho {path_name}: "
                        f"constructor={self.n_features}, checkpoint={ckpt_nf}. "
                        f"Dùng giá trị từ checkpoint."
                    )
                    self.n_features = int(ckpt_nf)
                # ───────────────────────────────────────────────────────────────
                model = BandwidthLSTM_Torch(input_size=self.n_features, hidden_units=hidden_units, num_layers=num_layers)
                model.load_state_dict(checkpoint["model_state"])
                model.eval()
                self._models[path_name] = ("torch", model)
                logger.info(f"[Predictor] Loaded PyTorch model: {pt_file.name} (input_size={self.n_features})")
                loaded_model = True
            except Exception as e:
                logger.error(f"[Predictor] Lỗi load PyTorch model {pt_file}: {e}")

        # 2. Thử Keras nếu chưa load được (.keras, .h5)
        if not loaded_model:
            for ext in [".keras", ".h5"]:
                model_file = self.model_dir / f"lstm_{path_name}{ext}"
                if model_file.exists():
                    try:
                        import tensorflow as tf
                        model = tf.keras.models.load_model(str(model_file))
                        self._models[path_name] = ("keras", model)
                        logger.info(f"[Predictor] Loaded Keras model: {model_file.name}")
                        loaded_model = True
                        break
                    except Exception as e:
                        logger.error(f"[Predictor] Lỗi load Keras model {model_file}: {e}")

        # 3. Load Scaler (hỗ trợ cả format cũ univariate và format mới multivariate)
        scaler_file = self.model_dir / f"scaler_{path_name}.pkl"
        if scaler_file.exists():
            try:
                with open(scaler_file, "rb") as f:
                    data = pickle.load(f)
                    from .preprocessing import TrafficDataPreprocessor, MultiChannelPreprocessor
                    if isinstance(data, dict):
                        # Detect multivariate format (has n_features > 1 or sklearn_scalers list)
                        n_features = data.get("n_features", 1)
                        if n_features > 1 or "sklearn_scalers" in data:
                            # New multivariate format
                            self._scalers[path_name] = MultiChannelPreprocessor.from_state_dict(
                                data, default_window_size=self.window_size
                            )
                        else:
                            # Old univariate format
                            self._scalers[path_name] = TrafficDataPreprocessor.from_state_dict(
                                data, default_window_size=self.window_size
                            )
                    else:
                        self._scalers[path_name] = data
            except Exception as e:
                logger.error(f"[Predictor] Lỗi load scaler {scaler_file}: {e}")

        self._init_path(path_name)

    def _init_path(self, path_name: str):
        """Khởi tạo sliding window multivariate rỗng (maxlen=window_size).
        Không điền sẵn số 0 — đợi đủ window_size mẫu thật mới chạy LSTM inference.
        Trước đó predict_one() sẽ fallback về mean của các mẫu có sẵn.
        """
        self._windows[path_name] = deque(maxlen=self.window_size)
        self._flags[path_name] = False
        self._last_predictions[path_name] = 0.0

    # ------------------------------------------------------------------
    # Telemetry input (Univariate - backward compat)
    # ------------------------------------------------------------------

    def push_telemetry(self, path_name: str, bw_mbps: float):
        capacity = self.capacity_mbps.get(path_name, 100.0)
        utilization = min(bw_mbps / capacity, 1.0)
        with self._lock:
            if path_name not in self._windows:
                self._init_path(path_name)
            # Backward compat: chỉ push utilization, các feature khác = 0
            zero_vec = np.zeros(self.n_features, dtype=np.float32)
            zero_vec[0] = float(utilization)
            self._windows[path_name].append(zero_vec)

    def push_telemetry_utilization(self, path_name: str, utilization: float):
        with self._lock:
            if path_name not in self._windows:
                self._init_path(path_name)
            zero_vec = np.zeros(self.n_features, dtype=np.float32)
            zero_vec[0] = float(np.clip(utilization, 0.0, 1.0))
            self._windows[path_name].append(zero_vec)

    # ------------------------------------------------------------------
    # Telemetry input (Multivariate - Phase 1)
    # ------------------------------------------------------------------

    def push_telemetry_multivariate(self, path_name: str, metrics: dict):
        """
        metrics = {'utilization': 0.5, 'jitter_ms': 5.2, 'loss_pct': 0.3, 'delay_ms': 18.5}
        Đẩy giá trị THÔ (raw) vào window — MultiChannelPreprocessor.transform() sẽ chuẩn hóa
        nhất quán với lúc train (MAD → KNN → MinMax). KHÔNG pre-scale thủ công ở đây.
        """
        feature_vec = np.array([
            float(np.clip(metrics.get('utilization', 0.0), 0.0, 1.0)),
            float(metrics.get('jitter_ms', 0.0)),      # raw jitter_ms (vd: 5.2)
            float(metrics.get('loss_pct', 0.0)),       # raw loss_pct (vd: 0.3)
            float(metrics.get('delay_ms', 0.0))        # raw delay_ms (vd: 18.5)
        ], dtype=np.float32)

        with self._lock:
            if path_name not in self._windows:
                self._init_path(path_name)
            self._windows[path_name].append(feature_vec)

    def push_all_telemetry(self, telemetry: Dict[str, float]):
        """Backward compatible: accepts {path: utilization} or {path: bw_mbps}."""
        for path_name, value in telemetry.items():
            if isinstance(value, dict):
                # Multivariate telemetry
                self.push_telemetry_multivariate(path_name, value)
            elif value > 1.5:
                self.push_telemetry(path_name, value)
            else:
                self.push_telemetry_utilization(path_name, value)

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------

    def predict_one(self, path_name: str) -> Tuple[float, bool]:
        with self._lock:
            window = list(self._windows.get(path_name, []))

        if len(window) < self.window_size:
            # Fallback: mean of utilization feature (index 0)
            pred = float(np.mean([w[0] for w in window])) if window else 0.0
        elif path_name not in self._models:
            # Mock mode: trend estimate
            pred = float(np.mean([w[0] for w in window])) if window else 0.0
        else:
            try:
                pred = self._run_inference(path_name, window)
            except Exception as e:
                logger.error(f"[Predictor] Lỗi inference {path_name}: {e}")
                pred = float(np.mean([w[0] for w in window])) if window else 0.0

        pred = float(np.clip(pred, 0.0, 1.0))

        with self._lock:
            old_flag = self._flags.get(path_name, False)
            if pred > self.flag_threshold:
                new_flag = True
                if not old_flag:
                    logger.warning(
                        f"[ALERT] [Predictor] PRE-CONGESTION cắm: "
                        f"path={path_name}, pred_util={pred:.1%} > {self.flag_threshold:.0%}"
                    )
            elif pred < self.clear_threshold:
                new_flag = False
                if old_flag:
                    logger.info(
                        f"[OK] [Predictor] PRE-CONGESTION xóa: "
                        f"path={path_name}, pred_util={pred:.1%} < {self.clear_threshold:.0%}"
                    )
            else:
                new_flag = old_flag

            self._flags[path_name] = new_flag
            self._last_predictions[path_name] = pred

        return pred, new_flag

    def _run_inference(self, path_name: str, window: list) -> float:
        backend, model = self._models[path_name]
        scaler = self._scalers.get(path_name)

        # window is list of [n_features,] arrays
        X = np.array(window, dtype=np.float32).reshape(1, self.window_size, self.n_features)

        if scaler is not None:
            try:
                # MultiChannelPreprocessor has transform method accepting [N, F]
                window_2d = X.reshape(self.window_size, self.n_features)
                window_norm = scaler.transform(window_2d, clip_bounds=True)
                X = window_norm.reshape(1, self.window_size, self.n_features)
            except Exception as e:
                logger.warning(f"[Predictor] Scaler transform failed, using raw: {e}")
                pass

        t0 = time.time()
        if backend == "torch" and TORCH_AVAILABLE:
            import torch
            with torch.no_grad():
                pred_tensor = model(torch.tensor(X, dtype=torch.float32))
                pred_norm = float(pred_tensor.numpy()[0][0])
        else:
            pred_norm = float(model.predict(X, verbose=0)[0][0])

        elapsed_ms = (time.time() - t0) * 1000
        if elapsed_ms > 100:
            logger.warning(f"[Predictor] Inference {path_name} chậm: {elapsed_ms:.1f}ms (target <100ms)")

        # Inverse transform chỉ cho target feature (utilization)
        if scaler is not None:
            try:
                pred = scaler.inverse_transform(np.array([pred_norm]))[0]
            except Exception:
                try:
                    pred = scaler.scaler.inverse_transform(np.array([[pred_norm]]))[0][0]
                except Exception:
                    pred = pred_norm
        else:
            pred = pred_norm

        return float(pred)

    def predict_all(self) -> Dict[str, Tuple[float, bool]]:
        results = {}
        for path_name in list(self._windows.keys()):
            results[path_name] = self.predict_one(path_name)
        self._last_predict_ts = time.time()
        return results

    # ------------------------------------------------------------------
    # State access
    # ------------------------------------------------------------------

    def get_flags(self) -> Dict[str, bool]:
        with self._lock:
            return dict(self._flags)

    def get_predictions(self) -> Dict[str, float]:
        with self._lock:
            return dict(self._last_predictions)

    def get_flag(self, path_name: str) -> bool:
        with self._lock:
            return self._flags.get(path_name, False)

    def get_summary(self) -> dict:
        with self._lock:
            return {
                path: {
                    "predicted_utilization": round(self._last_predictions.get(path, 0.0), 4),
                    "pre_congestion":        self._flags.get(path, False),
                    "window_size":           len(self._windows.get(path, [])),
                    "capacity_mbps":         self.capacity_mbps.get(path, 0.0),
                    "has_model":             path in self._models,
                    "backend":               self._models[path][0] if path in self._models else "none",
                }
                for path in self._windows
            }

    @property
    def is_mock_mode(self) -> bool:
        return len(self._models) == 0

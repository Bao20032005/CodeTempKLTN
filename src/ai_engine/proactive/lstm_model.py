"""
ai_engine/proactive/lstm_model.py
=============================================================================
LSTM model định nghĩa, huấn luyện và Transfer Learning dựa trên các bài báo:
  1. "Network Traffic Prediction Based on LSTM and Transfer Learning"
     IEEE Access, DOI: 10.1109/ACCESS.2022.3199372, 2022.
     (Trọng tâm: Transfer Learning giải quyết Small Sample Size cho WAN biên, 
      tối ưu kiến trúc 2-3 tầng giảm chi phí tính toán trong giám sát biên).
  2. "Predicting Bandwidth Utilization on Network Links Using Machine Learning"
     arXiv:2112.02417, 2021.

Hỗ trợ 2 Backend:
  1. PyTorch (Mặc định - hiệu năng cao, tương thích Python 3.10-3.14)
  2. TensorFlow / Keras (Tự động fallback nếu môi trường có TensorFlow)

Tính năng cốt lõi:
  - Huấn luyện cơ sở trên Miền Nguồn (Source Domain - Big Data).
  - Transfer Learning / Fine-tuning sang Miền Đích (Target Domain - Small Sample Size)
    bằng cách đóng băng tầng cơ sở (Layer Freezing) và tinh chỉnh tầng trên.
  - Cửa sổ trượt W=12 bước (120s), dự báo trước H=2 bước (20s).
=============================================================================
"""

from __future__ import annotations

import argparse
import logging
import pickle
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np

from .preprocessing import TrafficDataPreprocessor, load_traffic_series, MultiChannelPreprocessor

logger = logging.getLogger("ai_engine.proactive.lstm_model")

# ---------------------------------------------------------------------------
# Hằng số kiến trúc (theo paper arXiv:2112.02417 & IEEE Access 2022)
# ---------------------------------------------------------------------------
WINDOW_SIZE      = 12   # 12 bước × 10s = 120 giây lịch sử (Phase 1: tăng từ 6)
FORECAST_HORIZON = 2    # Dự báo 2 bước tới = 20 giây (khung 15-30s)
LSTM_UNITS       = 64   # 64 units/layer, 2 layers (gọn nhẹ)
DROPOUT_RATE     = 0.2
LEARNING_RATE    = 0.001
BATCH_SIZE       = 64
MAX_EPOCHS       = 50   # 50 epochs cho Pre-train theo chuẩn
EARLY_STOP_PAT   = 5

PRESET_CONFIGS: Dict[str, dict] = {
    "sdwan": {
        "window_size": WINDOW_SIZE,
        "horizon": FORECAST_HORIZON,
        "n_features": 4,              # Phase 1: multivariate [util, jitter, loss, delay]
        "target_feature_idx": 0,      # Predict utilization (index 0)
        "batch_size": BATCH_SIZE,
        "learning_rate": LEARNING_RATE,
        "max_epochs": MAX_EPOCHS,
        "early_stop_patience": EARLY_STOP_PAT,
    },
    "paper": {
        "window_size": 10,     # step_size = 10 (Section IV.A)
        "horizon": 1,          # Dự báo 1 bước tiếp theo
        "n_features": 1,       # Paper dùng univariate
        "target_feature_idx": 0,
        "batch_size": 10,
        "learning_rate": 0.02,
        "max_epochs": 50,
        "early_stop_patience": 50,
    },
}

# Ngưỡng mục tiêu (theo paper)
TARGET_MAPE      = 15.0   # MAPE < 15%
TARGET_RMSE      = 0.15   # RMSE < 0.15 (normalized) — điều chỉnh cho SD-WAN edge network


# ---------------------------------------------------------------------------
# Kiểm tra backend khả dụng
# ---------------------------------------------------------------------------
TORCH_AVAILABLE = False
TF_AVAILABLE = False

try:
    import torch
    import torch.nn as nn
    from torch.utils.data import DataLoader, TensorDataset
    TORCH_AVAILABLE = True
except ImportError:
    pass

try:
    import tensorflow as tf
    TF_AVAILABLE = True
except ImportError:
    pass


# ---------------------------------------------------------------------------
# 1. PyTorch Architecture (Mặc định)
# ---------------------------------------------------------------------------
if TORCH_AVAILABLE:
    class BandwidthLSTM_Torch(nn.Module):
        """
        PyTorch Simple LSTM (2 layers, 64 hidden units, Dropout 0.2, Dense 32, Dense 1).
        Khớp 100% với kiến trúc paper arXiv:2112.02417.
        Phase 1: Hỗ trợ multivariate input (input_size=4 cho [util, jitter, loss, delay])
        """
        def __init__(
            self,
            input_size: int = 4,   # Phase 1: 4 features thay vì 1
            hidden_units: int = LSTM_UNITS,
            num_layers: int = 2,
            dropout: float = DROPOUT_RATE,
        ):
            super().__init__()
            self.lstm = nn.LSTM(
                input_size=input_size,
                hidden_size=hidden_units,
                num_layers=num_layers,
                batch_first=True,
                dropout=dropout if num_layers > 1 else 0.0,
            )
            self.dropout = nn.Dropout(dropout)
            self.fc1 = nn.Linear(hidden_units, 32)
            self.relu = nn.ReLU()
            self.fc2 = nn.Linear(32, 1)  # Output vẫn là 1: predicted utilization
            self.fc_out = self.fc2  # Alias fc_out cho chuẩn thiết kế EdgeLSTMModel

        def forward(self, x):
            # x shape: [batch_size, seq_len, input_size]
            out, _ = self.lstm(x)
            # out[:, -1, :] lấy timestep cuối cùng
            out = self.dropout(out[:, -1, :])
            out = self.relu(self.fc1(out))
            out = self.fc2(out)
            return out

    # Alias EdgeLSTMModel tương đương BandwidthLSTM_Torch theo chuẩn thiết kế IEEE Access 2022
    EdgeLSTMModel = BandwidthLSTM_Torch


# ---------------------------------------------------------------------------
# Tiền xử lý dữ liệu (kế thừa pipeline 4 bước: MAD -> KNN -> MinMax -> Window)
# ---------------------------------------------------------------------------

class BandwidthDataPreprocessor(TrafficDataPreprocessor):
    """
    Tiền xử lý dữ liệu bandwidth theo 4 bước chuẩn (univariate):
      1. Lọc điểm dị biệt bằng MAD (n_sigma=3.0)
      2. Khôi phục giá trị thiếu bằng KNN Imputer (k=5)
      3. Normalize [0, 1] bằng MinMaxScaler
      4. Tạo sliding windows: X=[t-W..t], y=t+H & Train/Val/Test split 70/15/15
    Giữ lại cho backward compatibility với preset="paper" (univariate).
    """

    def __init__(
        self,
        window_size: int = WINDOW_SIZE,
        horizon: int = FORECAST_HORIZON,
        use_mad: bool = True,
        mad_n: float = 3.0,
        use_knn: bool = True,
        knn_k: int = 5,
        knn_context_radius: int = 3,
    ):
        super().__init__(
            window_size=window_size,
            horizon=horizon,
            use_mad=use_mad,
            mad_n=mad_n,
            use_knn=use_knn,
            knn_k=knn_k,
            knn_context_radius=knn_context_radius,
        )


# ---------------------------------------------------------------------------
# Trainer
# ---------------------------------------------------------------------------

class LSTMTrainer:
    """
    Huấn luyện LSTM model (Source Pre-training & Target Fine-tuning), ưu tiên PyTorch.
    Phase 1: Hỗ trợ multivariate (n_features=4) cho preset="sdwan"
    """

    def __init__(
        self,
        window_size: Optional[int] = None,
        horizon: Optional[int] = None,
        lstm_units: int = LSTM_UNITS,
        dropout_rate: float = DROPOUT_RATE,
        learning_rate: Optional[float] = None,
        batch_size: Optional[int] = None,
        max_epochs: Optional[int] = None,
        early_stop_patience: Optional[int] = None,
        output_dir: str = "data/proactive/models",
        preset: str = "sdwan",
        use_mad: bool = True,
        mad_n: float = 3.0,
        use_knn: bool = True,
        knn_k: int = 5,
        n_features: Optional[int] = None,
        target_feature_idx: Optional[int] = None,
    ):
        if preset not in PRESET_CONFIGS:
            raise ValueError(f"preset phải là một trong {list(PRESET_CONFIGS)}, nhận được {preset!r}")
        cfg = PRESET_CONFIGS[preset]

        self.preset = preset
        self.window_size = cfg["window_size"] if window_size is None else int(window_size)
        self.horizon = cfg["horizon"] if horizon is None else int(horizon)
        self.n_features = cfg.get("n_features", 1) if n_features is None else int(n_features)
        self.target_feature_idx = cfg.get("target_feature_idx", 0) if target_feature_idx is None else int(target_feature_idx)
        self.lstm_units = int(lstm_units)
        self.dropout_rate = float(dropout_rate)
        self.learning_rate = cfg["learning_rate"] if learning_rate is None else float(learning_rate)
        self.batch_size = cfg["batch_size"] if batch_size is None else int(batch_size)
        self.max_epochs = cfg["max_epochs"] if max_epochs is None else int(max_epochs)
        self.early_stop_patience = (
            cfg["early_stop_patience"] if early_stop_patience is None else int(early_stop_patience)
        )
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # Chọn preprocessor dựa trên preset / n_features
        if self.n_features > 1:
            # Multivariate (Phase 1: sdwan preset)
            from .preprocessing import MultiChannelPreprocessor
            self.preprocessor = MultiChannelPreprocessor(
                window_size=self.window_size,
                horizon=self.horizon,
                n_features=self.n_features,
                target_feature_idx=self.target_feature_idx,
                use_mad=use_mad,
                mad_n=mad_n,
                use_knn=use_knn,
                knn_k=knn_k,
                knn_context_radius=3,
            )
        else:
            # Univariate (paper preset, backward compat)
            self.preprocessor = BandwidthDataPreprocessor(
                window_size=self.window_size,
                horizon=self.horizon,
                use_mad=use_mad,
                mad_n=mad_n,
                use_knn=use_knn,
                knn_k=knn_k,
            )
        self.model = None

    def load_csv(
        self,
        csv_path: str,
        column: str = "utilization",
        fill_time_gaps: bool = False,
    ) -> np.ndarray:
        """Load CSV dữ liệu bandwidth univariate (hỗ trợ cả wan_*.csv lẫn int.csv / isp.csv)."""
        return load_traffic_series(
            csv_path=csv_path,
            column=column,
            keep_nan=True,
            fill_time_gaps=fill_time_gaps,
        )

    def load_csv_multivariate(
        self,
        csv_path: str,
        columns: list = ["utilization", "jitter_ms", "loss_pct", "delay_ms"],
        fill_time_gaps: bool = False,
    ) -> np.ndarray:
        """Load CSV dữ liệu multivariate [N, 4] cho Phase 1."""
        from .preprocessing import load_traffic_series_multivariate
        return load_traffic_series_multivariate(
            csv_path=csv_path,
            columns=columns,
            keep_nan=True,
            fill_time_gaps=fill_time_gaps,
        )

    def _prepare_supervised_splits(
        self,
        series: np.ndarray,
        train_samples: Optional[int] = None,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """
        Chuẩn hóa dữ liệu không rò rỉ (Data-Leakage-Free):
          - Fit MAD, KNN và MinMaxScaler CHỈ trên lát cắt raw thuộc tập Train.
          - Transform toàn chuỗi (clip_bounds=False để đánh giá Test trên thang đo thật).
          - Tạo sliding window và chia (Train / Val / Test).
        Hỗ trợ cả univariate [N] và multivariate [N, F].
        """
        arr = np.asarray(series, dtype=np.float64)
        if arr.ndim == 1:
            # Univariate
            arr = arr.ravel()
        elif arr.ndim == 2:
            # Multivariate
            if arr.shape[1] != self.n_features:
                raise ValueError(f"Expected {self.n_features} features, got {arr.shape[1]}")
        else:
            raise ValueError(f"Series phải là 1D hoặc 2D, nhận được {arr.ndim}D")

        n_windows = len(arr) - self.window_size - self.horizon + 1
        if n_windows < 3:
            raise ValueError(
                f"Chuỗi quá ngắn ({len(arr)} mẫu) cho window={self.window_size}, horizon={self.horizon}."
            )

        if train_samples is not None:
            n_train = min(int(train_samples), max(1, n_windows - 2))
            rem = n_windows - n_train
            n_val = max(1, rem // 2)
        else:
            n_train = max(1, int(n_windows * 0.70))
            n_val = max(1, int(n_windows * 0.15))

        train_raw_end = min(len(arr), n_train + self.window_size + self.horizon - 1)
        self.preprocessor.fit(arr[:train_raw_end])
        normalized = self.preprocessor.transform(arr, clip_bounds=False)

        X, y = self.preprocessor.make_windows(normalized)
        return (
            X[:n_train], y[:n_train],
            X[n_train : n_train + n_val], y[n_train : n_train + n_val],
            X[n_train + n_val :], y[n_train + n_val :],
        )

    def _evaluate_predictions(self, y_true_norm: np.ndarray, preds_norm: np.ndarray) -> dict:
        """Tính MAPE, RMSE (normalized), R², MAE (trên đơn vị thật sau inverse scaling)."""
        y_pred = self.preprocessor.inverse_transform(preds_norm)
        y_true = self.preprocessor.inverse_transform(y_true_norm)

        mask = np.abs(y_true) > 1e-6
        mape = float(np.mean(np.abs((y_true[mask] - y_pred[mask]) / y_true[mask])) * 100) if np.any(mask) else 0.0
        rmse = float(np.sqrt(np.mean((y_true_norm - preds_norm) ** 2)))
        ss_res = np.sum((y_true - y_pred) ** 2)
        ss_tot = np.sum((y_true - np.mean(y_true)) ** 2)
        r2 = float(1.0 - ss_res / (ss_tot + 1e-9))
        mae = float(np.mean(np.abs(y_true - y_pred)))
        return {"mape": mape, "rmse": rmse, "r2": r2, "mae": mae}

    def evaluate_classification(
        self,
        test_series: np.ndarray,
        threshold: float = 0.85,
    ) -> dict:
        """
        Đánh giá binary classification PRE-CONGESTION detection trên test set.

        Args:
            test_series: Multivariate test data [N, F] hoặc univariate [N]
            threshold: Ngưỡng PRE-CONGESTION (mặc định 0.85, đồng bộ bandwidth_predictor)

        Returns:
            Dict chứa binary classification metrics + evaluation details
        """
        from .metrics_classification import evaluate_congestion_detection, PRE_CONGESTION_THRESHOLD

        # Sử dụng threshold từ tham số hoặc constant
        thresh = threshold if threshold is not None else PRE_CONGESTION_THRESHOLD

        # Đảm bảo test_series là 2D [N, F]
        arr = np.asarray(test_series, dtype=np.float64)
        if arr.ndim == 1:
            # Univariate: reshape to [N, 1]
            arr = arr.reshape(-1, 1)

        # Kiểm tra n_features khớp
        if arr.shape[1] != self.n_features:
            raise ValueError(f"Test series có {arr.shape[1]} features, nhưng model expect {self.n_features}")

        # Gọi evaluation function
        metrics = evaluate_congestion_detection(
            predictor=self,  # self has _run_inference_single_window via BandwidthPredictor interface
            test_series=arr,
            preprocessor=self.preprocessor,
            threshold=thresh,
            window_size=self.window_size,
            horizon=self.horizon,
            target_feature_idx=self.target_feature_idx,
        )

        return metrics

    def _run_inference_single_window(self, window: np.ndarray, preprocessor) -> float:
        """
        Run inference on a single window [W, F] -> predicted utilization (inverse transformed).
        Used by evaluate_congestion_detection.
        """
        if TORCH_AVAILABLE:
            import torch
            X = window.reshape(1, self.window_size, self.n_features).astype(np.float32)

            # Normalize
            if preprocessor is not None:
                try:
                    window_2d = X.reshape(self.window_size, self.n_features)
                    window_norm = preprocessor.transform(window_2d, clip_bounds=True)
                    X = window_norm.reshape(1, self.window_size, self.n_features)
                except Exception as e:
                    logger.warning(f"[LSTM] Scaler transform failed, using raw: {e}")

            self.model.eval()
            with torch.no_grad():
                pred_norm = float(self.model(torch.tensor(X, dtype=torch.float32)).numpy()[0][0])

            # Inverse transform
            if preprocessor is not None:
                try:
                    pred = preprocessor.inverse_transform(np.array([pred_norm]))[0]
                except Exception:
                    pred = pred_norm
            else:
                pred = pred_norm

            return float(pred)
        else:
            # TensorFlow fallback
            X = window.reshape(1, self.window_size, self.n_features).astype(np.float32)
            if preprocessor is not None:
                try:
                    window_2d = X.reshape(self.window_size, self.n_features)
                    window_norm = preprocessor.transform(window_2d, clip_bounds=True)
                    X = window_norm.reshape(1, self.window_size, self.n_features)
                except Exception:
                    pass
            pred_norm = float(self.model.predict(X, verbose=0)[0][0])
            if preprocessor is not None:
                try:
                    pred = preprocessor.inverse_transform(np.array([pred_norm]))[0]
                except Exception:
                    pred = pred_norm
            else:
                pred = pred_norm
            return float(pred)

    def _save_torch_artifacts(
        self,
        model,
        path_name: str,
        extra_checkpoint: Optional[dict] = None,
    ) -> Tuple[Path, Path]:
        """Lưu PyTorch model checkpoint (.pt) và trạng thái tiền xử lý (.pkl)."""
        model_path = self.output_dir / f"lstm_{path_name}.pt"
        payload = {
            "model_state": model.state_dict(),
            "window_size": self.window_size,
            "hidden_units": self.lstm_units,
            "num_layers": 2,
            "horizon": self.horizon,
            "preset": self.preset,
            "n_features": self.n_features,
            "target_feature_idx": self.target_feature_idx,
        }
        if extra_checkpoint:
            payload.update(extra_checkpoint)
        torch.save(payload, str(model_path))

        scaler_path = self.output_dir / f"scaler_{path_name}.pkl"
        with open(scaler_path, "wb") as f:
            pickle.dump(self.preprocessor.to_state_dict(), f)
        return model_path, scaler_path

    def train(
        self,
        series: np.ndarray,
        path_name: str = "default",
        train_samples: Optional[int] = None,
        extra_metadata: Optional[dict] = None,
    ) -> dict:
        """Train model với PyTorch hoặc TensorFlow."""
        if TORCH_AVAILABLE:
            return self._train_torch(series, path_name, train_samples=train_samples, extra_metadata=extra_metadata)
        elif TF_AVAILABLE:
            return self._train_tf(series, path_name, train_samples=train_samples)
        else:
            raise RuntimeError("Cần cài đặt PyTorch (torch) hoặc TensorFlow để huấn luyện LSTM.")

    def _train_torch(
        self,
        series: np.ndarray,
        path_name: str,
        train_samples: Optional[int] = None,
        extra_metadata: Optional[dict] = None,
    ) -> dict:
        """Huấn luyện bằng PyTorch."""
        logger.info(
            f"[LSTM PyTorch] Bắt đầu training cho path={path_name}, "
            f"samples={len(series)}, preset={self.preset}, W={self.window_size}, H={self.horizon}, F={self.n_features}"
        )

        X_tr, y_tr, X_val, y_val, X_te, y_te = self._prepare_supervised_splits(
            series, train_samples=train_samples
        )
        logger.info(
            f"[LSTM PyTorch] Train: {len(X_tr)}, Val: {len(X_val)}, Test: {len(X_te)} | "
            f"Preprocess={self.preprocessor.last_stats_}"
        )

        # PyTorch Datasets
        train_ds = TensorDataset(torch.tensor(X_tr, dtype=torch.float32), torch.tensor(y_tr, dtype=torch.float32))
        val_ds   = TensorDataset(torch.tensor(X_val, dtype=torch.float32), torch.tensor(y_val, dtype=torch.float32))

        train_loader = DataLoader(train_ds, batch_size=self.batch_size, shuffle=True)
        val_loader   = DataLoader(val_ds, batch_size=self.batch_size, shuffle=False)

        model = BandwidthLSTM_Torch(
            input_size=self.n_features,  # Phase 1: multivariate input_size
            hidden_units=self.lstm_units,
            num_layers=2,
            dropout=self.dropout_rate,
        )

        criterion = nn.MSELoss()
        optimizer = torch.optim.Adam(model.parameters(), lr=self.learning_rate)
        scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="min", factor=0.5, patience=2)

        best_val_loss = float("inf")
        patience_counter = 0
        best_state = None
        epochs_run = 0

        t_start = time.time()
        for epoch in range(1, self.max_epochs + 1):
            epochs_run = epoch
            model.train()
            train_loss = 0.0
            for bx, by in train_loader:
                optimizer.zero_grad()
                pred = model(bx)
                loss = criterion(pred, by)
                loss.backward()
                optimizer.step()
                train_loss += loss.item() * len(bx)
            train_loss /= max(1, len(X_tr))

            model.eval()
            val_loss = 0.0
            with torch.no_grad():
                for bx, by in val_loader:
                    pred = model(bx)
                    loss = criterion(pred, by)
                    val_loss += loss.item() * len(bx)
            val_loss /= max(1, len(X_val))

            scheduler.step(val_loss)

            if val_loss < best_val_loss:
                best_val_loss = val_loss
                best_state = {k: v.cpu() for k, v in model.state_dict().items()}
                patience_counter = 0
            else:
                patience_counter += 1

            if epoch % 5 == 0 or epoch == 1:
                logger.info(f"  Epoch {epoch:2d}/{self.max_epochs}: train_loss={train_loss:.6f}, val_loss={val_loss:.6f}")

            if patience_counter >= self.early_stop_patience:
                logger.info(f"  [EarlyStop] Dừng tại epoch {epoch} (best_val_loss={best_val_loss:.6f})")
                break

        if best_state is not None:
            model.load_state_dict(best_state)

        self.model = model
        train_time = time.time() - t_start

        # Evaluate on Test set
        model.eval()
        with torch.no_grad():
            preds_norm = model(torch.tensor(X_te, dtype=torch.float32)).numpy().flatten()
        metrics = self._evaluate_predictions(y_te.flatten(), preds_norm)

        checkpoint_meta = dict(extra_metadata or {})
        checkpoint_meta["metrics"] = metrics
        checkpoint_meta["preprocessing_stats"] = dict(self.preprocessor.last_stats_)
        model_path, scaler_path = self._save_torch_artifacts(model, path_name, extra_checkpoint=checkpoint_meta)

        status = "[OK] ĐẠT" if metrics["mape"] < TARGET_MAPE and metrics["rmse"] < TARGET_RMSE else "[WARN] CHƯA ĐẠT"
        logger.info(
            f"[LSTM PyTorch] Xong {path_name} ({train_time:.1f}s, {epochs_run} epochs): "
            f"MAPE={metrics['mape']:.2f}% (mục tiêu<{TARGET_MAPE}%), "
            f"RMSE={metrics['rmse']:.4f} (mục tiêu<{TARGET_RMSE}), "
            f"R²={metrics['r2']:.4f} → {status}"
        )

        return {
            "path_name": path_name,
            "backend": "pytorch",
            "preset": self.preset,
            **metrics,
            "epochs_run": epochs_run,
            "best_val_loss": float(best_val_loss),
            "preprocessing": dict(self.preprocessor.last_stats_),
            "model_path": str(model_path),
            "scaler_path": str(scaler_path),
            "train_time_sec": round(train_time, 2),
            "samples": len(series),
            "train_samples": len(X_tr),
            "test_samples": len(X_te),
        }

    def _train_tf(
        self,
        series: np.ndarray,
        path_name: str,
        train_samples: Optional[int] = None,
    ) -> dict:
        """Huấn luyện bằng TensorFlow fallback."""
        from tensorflow.keras.models import Sequential
        from tensorflow.keras.layers import LSTM, Dense, Dropout
        from tensorflow.keras.optimizers import Adam
        from tensorflow.keras.callbacks import EarlyStopping, ModelCheckpoint

        X_tr, y_tr, X_val, y_val, X_te, y_te = self._prepare_supervised_splits(
            series, train_samples=train_samples
        )

        model = Sequential([
            LSTM(self.lstm_units, return_sequences=True, input_shape=(self.window_size, 1)),
            Dropout(self.dropout_rate),
            LSTM(self.lstm_units, return_sequences=False),
            Dropout(self.dropout_rate),
            Dense(32, activation="relu"),
            Dense(1),
        ])
        model.compile(optimizer=Adam(learning_rate=self.learning_rate), loss="mse", metrics=["mae"])

        model_path = self.output_dir / f"lstm_{path_name}.keras"
        callbacks = [
            EarlyStopping(monitor="val_loss", patience=self.early_stop_patience, restore_best_weights=True),
            ModelCheckpoint(filepath=str(model_path), monitor="val_loss", save_best_only=True, verbose=0),
        ]

        model.fit(X_tr, y_tr, validation_data=(X_val, y_val), epochs=self.max_epochs, batch_size=self.batch_size, callbacks=callbacks, verbose=0)

        preds_norm = model.predict(X_te, verbose=0).flatten()
        metrics = self._evaluate_predictions(y_te.flatten(), preds_norm)

        scaler_path = self.output_dir / f"scaler_{path_name}.pkl"
        with open(scaler_path, "wb") as f:
            pickle.dump(self.preprocessor.to_state_dict(), f)

        return {
            "path_name": path_name,
            "backend": "tensorflow",
            **metrics,
            "model_path": str(model_path),
            "scaler_path": str(scaler_path),
            "samples": len(series),
        }

    def finetune_from_source(
        self,
        source_model_path: str,
        series: np.ndarray,
        target_path_name: str,
        freeze_base_layer: bool = True,
        epochs: int = 10,
        lr: float = 1e-4,
        train_samples: Optional[int] = None,
    ) -> dict:
        """
        Transfer Learning / Fine-tuning từ Source Model sang Target Domain (Small Sample Size)
        theo phương pháp của bài báo IEEE Access (DOI: 10.1109/ACCESS.2022.3199372, 2022).

        - Tải trọng số từ Source Model (đã học trên dữ liệu lớn, ví dụ MPLS hoặc int.csv).
        - Đóng băng tầng LSTM 1 (Base Layer) nếu freeze_base_layer=True.
        - Huấn luyện/hiệu chỉnh tầng LSTM 2 và Fully-connected layers trên dữ liệu đích.
        """
        if not TORCH_AVAILABLE:
            raise RuntimeError("Tính năng Transfer Learning yêu cầu PyTorch backend.")

        logger.info(
            f"[Transfer Learning] Bắt đầu fine-tune cho target={target_path_name} "
            f"từ source={source_model_path}, samples={len(series)}, freeze={freeze_base_layer}"
        )

        X_tr, y_tr, X_val, y_val, X_te, y_te = self._prepare_supervised_splits(
            series, train_samples=train_samples
        )

        train_ds = TensorDataset(torch.tensor(X_tr, dtype=torch.float32), torch.tensor(y_tr, dtype=torch.float32))
        val_ds   = TensorDataset(torch.tensor(X_val, dtype=torch.float32), torch.tensor(y_val, dtype=torch.float32))
        train_loader = DataLoader(train_ds, batch_size=min(self.batch_size, max(4, len(X_tr) // 4)), shuffle=True)
        val_loader   = DataLoader(val_ds, batch_size=min(self.batch_size, max(4, len(X_val) // 4)), shuffle=False)

        model = BandwidthLSTM_Torch(
            input_size=self.n_features,  # Phase 1: multivariate input_size
            hidden_units=self.lstm_units,
            num_layers=2,
            dropout=self.dropout_rate,
        )

        # Load weights từ Source Model
        checkpoint = torch.load(source_model_path, map_location="cpu", weights_only=False)
        state_dict = checkpoint["model_state"] if "model_state" in checkpoint else checkpoint
        model.load_state_dict(state_dict)

        # Đóng băng tầng cơ sở nếu freeze_base_layer=True
        if freeze_base_layer:
            for name, param in model.named_parameters():
                param.requires_grad = ("_l0" not in name)

        criterion = nn.MSELoss()
        optimizer = torch.optim.Adam(filter(lambda p: p.requires_grad, model.parameters()), lr=lr)

        best_val_loss = float("inf")
        best_state = None
        t_start = time.time()

        for epoch in range(1, epochs + 1):
            model.train()
            for bx, by in train_loader:
                optimizer.zero_grad()
                pred = model(bx)
                loss = criterion(pred, by)
                loss.backward()
                optimizer.step()

            model.eval()
            val_loss = 0.0
            with torch.no_grad():
                for bx, by in val_loader:
                    pred = model(bx)
                    loss = criterion(pred, by)
                    val_loss += loss.item() * len(bx)
            val_loss /= max(1, len(X_val))

            if val_loss < best_val_loss:
                best_val_loss = val_loss
                best_state = {k: v.cpu() for k, v in model.state_dict().items()}

        if best_state is not None:
            model.load_state_dict(best_state)

        self.model = model
        train_time = time.time() - t_start

        # Đánh giá trên tập kiểm thử
        model.eval()
        with torch.no_grad():
            preds_norm = model(torch.tensor(X_te, dtype=torch.float32)).numpy().flatten()
        metrics = self._evaluate_predictions(y_te.flatten(), preds_norm)

        model_path, scaler_path = self._save_torch_artifacts(
            model,
            target_path_name,
            extra_checkpoint={
                "transfer_learning": True,
                "source_model": source_model_path,
                "freeze_base_layer": freeze_base_layer,
                "metrics": metrics,
            },
        )

        logger.info(
            f"[Transfer Learning] Fine-tuned {target_path_name} ({train_time:.1f}s): "
            f"MAPE={metrics['mape']:.2f}%, RMSE={metrics['rmse']:.4f}, R²={metrics['r2']:.4f}"
        )

        return {
            "path_name": target_path_name,
            "backend": "pytorch",
            "transfer_learning": True,
            "source_model": source_model_path,
            **metrics,
            "model_path": str(model_path),
            "scaler_path": str(scaler_path),
            "train_time_sec": round(train_time, 2),
            "samples": len(series),
            "train_samples": len(X_tr),
            "test_samples": len(X_te),
        }

    def finetune_from_csv(
        self,
        source_model_path: str,
        target_csv_path: str,
        target_path_name: str,
        column: str = "utilization",
        epochs: int = 10,
        lr: float = 1e-4,
        freeze_base_layer: bool = True,
        train_samples: Optional[int] = None,
        max_samples: Optional[int] = None,
        fill_time_gaps: bool = False,
    ) -> dict:
        series = self.load_csv(
            target_csv_path, column=column, fill_time_gaps=fill_time_gaps
        )
        if max_samples is not None and max_samples > 0:
            series = series[: int(max_samples)]
        return self.finetune_from_source(
            source_model_path=source_model_path,
            series=series,
            target_path_name=target_path_name,
            freeze_base_layer=freeze_base_layer,
            epochs=epochs,
            lr=lr,
            train_samples=train_samples,
        )

    def train_from_csv(
        self,
        csv_path: str,
        path_name: str = "default",
        column: str = "utilization",
        max_samples: Optional[int] = None,
        train_samples: Optional[int] = None,
        fill_time_gaps: bool = False,
    ) -> dict:
        series = self.load_csv(csv_path, column=column, fill_time_gaps=fill_time_gaps)
        if max_samples is not None and max_samples > 0:
            series = series[: int(max_samples)]
        return self.train(
            series,
            path_name=path_name,
            train_samples=train_samples,
            extra_metadata={"source_dataset": Path(csv_path).name},
        )

    def train_source_from_int(
        self,
        int_csv_path: str = "data/proactive/int.csv",
        path_name: str = "int_source",
        max_samples: Optional[int] = None,
        train_samples: Optional[int] = 10_000,
    ) -> dict:
        """
        Đọc, tiền xử lý (MAD -> KNN -> MinMax -> Sliding Window), huấn luyện và lưu
        Model Nguồn từ tập dữ liệu bài báo `int.csv`.
        """
        return self.train_from_csv(
            csv_path=int_csv_path,
            path_name=path_name,
            column="traffic",
            max_samples=max_samples,
            train_samples=train_samples,
            fill_time_gaps=True,
        )

    def train_all_paths(self, data_dir: str, column: str = "utilization") -> dict:
        data_dir_path = Path(data_dir)
        paths = ["mpls", "5g", "inet"]  # "vpn", "lte"
        results = {}
        for path_name in paths:
            csv_file = data_dir_path / f"wan_{path_name}.csv"
            if not csv_file.exists():
                continue
            try:
                metrics = self.train_from_csv(str(csv_file), path_name=path_name, column=column)
                results[path_name] = metrics
            except Exception as e:
                logger.error(f"[LSTM] Lỗi train {path_name}: {e}", exc_info=True)
                results[path_name] = {"error": str(e)}
        return results

    # Phase 1: Multivariate methods
    def train_from_csv_multivariate(
        self,
        csv_path: str,
        path_name: str = "default",
        columns: list = ["utilization", "jitter_ms", "loss_pct", "delay_ms"],
        max_samples: Optional[int] = None,
        train_samples: Optional[int] = None,
        fill_time_gaps: bool = False,
    ) -> dict:
        series = self.load_csv_multivariate(csv_path, columns=columns, fill_time_gaps=fill_time_gaps)
        if max_samples is not None and max_samples > 0:
            series = series[: int(max_samples)]
        return self.train(
            series,
            path_name=path_name,
            train_samples=train_samples,
            extra_metadata={"source_dataset": Path(csv_path).name, "multivariate": True, "columns": columns},
        )

    def train_all_paths_multivariate(self, data_dir: str, columns: list = ["utilization", "jitter_ms", "loss_pct", "delay_ms"]) -> dict:
        data_dir_path = Path(data_dir)
        paths = ["mpls", "5g", "inet"]
        results = {}
        for path_name in paths:
            csv_file = data_dir_path / f"wan_{path_name}.csv"
            if not csv_file.exists():
                continue
            try:
                metrics = self.train_from_csv_multivariate(str(csv_file), path_name=path_name, columns=columns)
                results[path_name] = metrics
            except Exception as e:
                logger.error(f"[LSTM] Lỗi train {path_name}: {e}", exc_info=True)
                results[path_name] = {"error": str(e)}
        return results

    def finetune_from_csv_multivariate(
        self,
        source_model_path: str,
        target_csv_path: str,
        target_path_name: str,
        columns: list = ["utilization", "jitter_ms", "loss_pct", "delay_ms"],
        epochs: int = 10,
        lr: float = 1e-4,
        freeze_base_layer: bool = True,
        train_samples: Optional[int] = None,
        max_samples: Optional[int] = None,
        fill_time_gaps: bool = False,
    ) -> dict:
        series = self.load_csv_multivariate(target_csv_path, columns=columns, fill_time_gaps=fill_time_gaps)
        if max_samples is not None and max_samples > 0:
            series = series[: int(max_samples)]
        return self.finetune_from_source(
            source_model_path=source_model_path,
            series=series,
            target_path_name=target_path_name,
            freeze_base_layer=freeze_base_layer,
            epochs=epochs,
            lr=lr,
            train_samples=train_samples,
        )


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    parser = argparse.ArgumentParser(
        description="Train / Transfer-Learn LSTM Bandwidth Predictor (IEEE Access 2022 & arXiv:2112.02417)"
    )
    parser.add_argument("--data", required=True, help="Đường dẫn CSV hoặc thư mục data")
    parser.add_argument("--path", default="mpls", help="Tên đường WAN hoặc tên model (vd: int_source, mpls, 5g)")
    parser.add_argument("--column", default="utilization")
    parser.add_argument("--preset", choices=["sdwan", "paper"], default="sdwan", help="Cấu hình tham số: sdwan hoặc paper")
    parser.add_argument("--epochs", type=int, default=None)
    parser.add_argument("--output", default="data/proactive/models")
    parser.add_argument("--all-paths", action="store_true", help="Train các đường WAN đang dùng (mpls, 5g, inet)")
    parser.add_argument("--transfer-from", default=None, help="Đường dẫn file .pt nguồn để Transfer Learning / Fine-tuning")
    parser.add_argument("--lr", type=float, default=None, help="Learning rate")
    parser.add_argument("--max-samples", type=int, default=None, help="Giới hạn tổng số mẫu đọc từ CSV")
    parser.add_argument("--train-samples", type=int, default=None, help="Số cửa sổ trượt dùng cho tập Train (vd: 10000 cho int.csv)")
    parser.add_argument("--no-mad", action="store_true", help="Tắt lọc outlier MAD")
    parser.add_argument("--no-knn", action="store_true", help="Tắt điền khuyết KNN")
    parser.add_argument("--mad-n", type=float, default=3.0, help="Hệ số n cho ngưỡng MAD (mặc định 3.0)")
    parser.add_argument("--knn-k", type=int, default=5, help="Số láng giềng K cho KNN Imputer (mặc định 5)")
    parser.add_argument("--no-freeze", action="store_true", help="Không đóng băng tầng khi transfer learning")
    # Phase 1: Multivariate arguments
    parser.add_argument("--multivariate", action="store_true", help="Dùng multivariate input (4 features: util, jitter, loss, delay)")
    parser.add_argument("--features", default="utilization,jitter_ms,loss_pct,delay_ms", help="Danh sách features cho multivariate (comma-separated)")
    parser.add_argument("--target-feature", default="utilization", help="Feature mục tiêu để predict (mặc định: utilization)")
    # Phase 2: Classification evaluation
    parser.add_argument("--eval-classification", action="store_true", help="Đánh giá binary classification PRE-CONGESTION trên test set")
    parser.add_argument("--threshold", type=float, default=0.85, help="Ngưỡng PRE-CONGESTION (mặc định 0.85)")
    parser.add_argument("--output-json", type=str, default=None, help="Đường dẫn file JSON để lưu classification metrics")
    args = parser.parse_args()

    lr = args.lr if args.lr is not None else (1e-4 if args.transfer_from else None)

    # Parse multivariate features
    if args.multivariate:
        feature_list = [f.strip() for f in args.features.split(",")]
        target_idx = feature_list.index(args.target_feature) if args.target_feature in feature_list else 0
        n_features = len(feature_list)
    else:
        feature_list = ["utilization"]
        target_idx = 0
        n_features = 1

    trainer = LSTMTrainer(
        preset=args.preset,
        max_epochs=args.epochs,
        learning_rate=lr,
        output_dir=args.output,
        use_mad=not args.no_mad,
        mad_n=args.mad_n,
        use_knn=not args.no_knn,
        knn_k=args.knn_k,
        n_features=n_features,
        target_feature_idx=target_idx,
    )

    fill_gaps = Path(args.data).name.lower() in {"int.csv", "isp.csv"}

    if args.transfer_from:
        print(f"\n🔄 KÍCH HOẠT TRANSFER LEARNING TỪ: {args.transfer_from}")
        if args.multivariate:
            m = trainer.finetune_from_csv_multivariate(
                source_model_path=args.transfer_from,
                target_csv_path=args.data,
                target_path_name=args.path,
                columns=feature_list,
                epochs=args.epochs or 10,
                lr=lr or 1e-4,
                freeze_base_layer=not args.no_freeze,
                train_samples=args.train_samples,
                max_samples=args.max_samples,
                fill_time_gaps=fill_gaps,
            )
        else:
            m = trainer.finetune_from_csv(
                source_model_path=args.transfer_from,
                target_csv_path=args.data,
                target_path_name=args.path,
                column=args.column,
                epochs=args.epochs or 10,
                lr=lr or 1e-4,
                freeze_base_layer=not args.no_freeze,
                train_samples=args.train_samples,
                max_samples=args.max_samples,
                fill_time_gaps=fill_gaps,
            )
        print(f"\n📊 Kết quả Transfer Learning {args.path}:")
        print(f"  Train windows: {m.get('train_samples')}")
        print(f"  Test windows : {m.get('test_samples')}")
        print(f"  Source Model: {m['source_model']}")
        print(f"  MAPE        : {m['mape']:.2f}%")
        print(f"  RMSE        : {m['rmse']:.4f}")
        print(f"  MAE         : {m['mae']:.4f}")
        print(f"  R²          : {m['r2']:.4f}")
        print(f"  Thời gian   : {m.get('train_time_sec', 0):.1f}s")
        print(f"  Target Model: {m['model_path']}")
    elif args.all_paths:
        if args.multivariate:
            res = trainer.train_all_paths_multivariate(args.data, columns=feature_list)
        else:
            res = trainer.train_all_paths(args.data, column=args.column)
        print("\n" + "=" * 60)
        print("[SUMMARY] KET QUA HUAN LUYEN LSTM")
        print("=" * 60)
        for p, m in res.items():
            if "error" in m:
                print(f"  [FAIL] {p:6s}: {m['error']}")
            else:
                ok = m["mape"] < TARGET_MAPE and m["rmse"] < TARGET_RMSE
                print(
                    f"  {'[OK]' if ok else '[WARN]'} {p:6s} [{m['backend']}]: "
                    f"MAPE={m['mape']:5.2f}% | RMSE={m['rmse']:.4f} | R2={m['r2']:.4f} | "
                    f"Time={m.get('train_time_sec', 0):.1f}s"
                )
    else:
        if args.multivariate:
            m = trainer.train_from_csv_multivariate(
                args.data,
                path_name=args.path,
                columns=feature_list,
                max_samples=args.max_samples,
                train_samples=args.train_samples,
                fill_time_gaps=fill_gaps,
            )
        else:
            m = trainer.train_from_csv(
                args.data,
                path_name=args.path,
                column=args.column,
                max_samples=args.max_samples,
                train_samples=args.train_samples,
                fill_time_gaps=fill_gaps,
            )
        print(f"\n[RESULT] Training {args.path} [preset={m.get('preset', args.preset)}]:")
        print(f"  Backend       : {m['backend']}")
        print(f"  Samples       : {m['samples']} (Train={m.get('train_samples')}, Test={m.get('test_samples')})")
        print(f"  Features      : {n_features} (target_idx={target_idx})")
        print(f"  Preprocessing : {m.get('preprocessing')}")
        print(f"  MAPE          : {m['mape']:.2f}%  (target < {TARGET_MAPE}%)")
        print(f"  RMSE          : {m['rmse']:.4f}   (target < {TARGET_RMSE})")
        print(f"  MAE           : {m['mae']:.4f}")
        print(f"  R²            : {m['r2']:.4f}")
        print(f"  Model         : {m['model_path']}")
        print(f"  Scaler        : {m['scaler_path']}")

    # Phase 2: Classification Evaluation (chạy sau khi train hoặc load model có sẵn)
    if args.eval_classification:
        print(f"\n[EVAL] DANH GIA PRE-CONGESTION CLASSIFICATION @ threshold={args.threshold:.0%}")
        print("=" * 60)

        # Load test data (phần còn lại sau train split)
        if args.multivariate:
            test_series = trainer.load_csv_multivariate(args.data, columns=feature_list, fill_time_gaps=fill_gaps)
        else:
            test_series = trainer.load_csv(args.data, column=args.column, fill_time_gaps=fill_gaps)

        if args.max_samples is not None and args.max_samples > 0:
            test_series = test_series[: int(args.max_samples)]

        # Chỉ lấy phần test (30% cuối) - giả định train đã dùng 70% đầu
        # Thực tế trainer._prepare_supervised_splits đã chia 70/15/15
        # Ở đây ta dùng toàn bộ series để evaluate (function sẽ tự tạo windows và lấy test portion)
        # Để chính xác: load model artifacts và chạy evaluation trên test set thực

        # Load model nếu chưa có (trainer.model đã được set sau train)
        if trainer.model is None:
            # Load từ checkpoint
            model_path = Path(args.output) / f"lstm_{args.path}.pt"
            if model_path.exists():
                if TORCH_AVAILABLE:
                    import torch
                    from .lstm_model import BandwidthLSTM_Torch
                    checkpoint = torch.load(str(model_path), map_location="cpu", weights_only=False)
                    hidden_units = checkpoint.get("hidden_units", 64)
                    num_layers = checkpoint.get("num_layers", 2)
                    n_features_ckpt = checkpoint.get("n_features", n_features)
                    trainer.model = BandwidthLSTM_Torch(
                        input_size=n_features_ckpt,
                        hidden_units=hidden_units,
                        num_layers=num_layers,
                        dropout=trainer.dropout_rate,
                    )
                    trainer.model.load_state_dict(checkpoint["model_state"])
                    trainer.model.eval()
                    # Load scaler
                    scaler_path = Path(args.output) / f"scaler_{args.path}.pkl"
                    if scaler_path.exists():
                        import pickle
                        with open(scaler_path, "rb") as f:
                            scaler_state = pickle.load(f)
                        from .preprocessing import MultiChannelPreprocessor, TrafficDataPreprocessor
                        if n_features_ckpt > 1 or "sklearn_scalers" in scaler_state:
                            trainer.preprocessor = MultiChannelPreprocessor.from_state_dict(scaler_state)
                        else:
                            trainer.preprocessor = TrafficDataPreprocessor.from_state_dict(scaler_state)
                else:
                    print("  [WARN] Cần PyTorch để load model")
            else:
                print(f"  [WARN] Không tìm thấy model: {model_path}")

        if trainer.model is not None:
            try:
                cls_metrics = trainer.evaluate_classification(test_series, threshold=args.threshold)

                # In báo cáo
                from .metrics_classification import print_binary_classification_report_table
                print(print_binary_classification_report_table(cls_metrics))

                # Lưu JSON nếu có output
                if args.output_json:
                    from .metrics_classification import save_metrics_json
                    save_metrics_json(cls_metrics, args.output_json)
                    print(f"\n[SAVE] Da luu classification metrics vao: {args.output_json}")

                # Tom tat nhanh cho self-healing integration
                bin_m = cls_metrics.get("binary_metrics", {})
                print(f"\n[SUMMARY] SELF-HEALING INTEGRATION SUMMARY:")
                print(f"  Precision (PPV): {bin_m.get('precision', 0):.4f}  <- True alarms / total alarms")
                print(f"  Recall (TPR)   : {bin_m.get('recall', 0):.4f}  <- Detected congested / actual congested")
                print(f"  FPR            : {bin_m.get('fpr', 0):.4f}  <- False alarm rate")
                print(f"  AUC-ROC        : {bin_m.get('auc_roc', 0):.4f}")
                print(f"  Threshold      : {args.threshold:.0%} (fixed)")

            except Exception as e:
                print(f"  [ERROR] Loi evaluation: {e}")
                import traceback
                traceback.print_exc()
        else:
            print("  [WARN] Không có model để evaluate. Hãy train trước hoặc chỉ định --transfer-from.")

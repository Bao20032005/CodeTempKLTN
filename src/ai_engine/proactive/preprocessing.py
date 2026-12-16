"""
ai_engine/proactive/preprocessing.py
=============================================================================
Module Tiền xử lý dữ liệu chuỗi thời gian lưu lượng mạng theo bài báo:
  "Network Traffic Prediction Based on LSTM and Transfer Learning"
  IEEE Access, DOI: 10.1109/ACCESS.2022.3199372, 2022 (Section III.A).

Bao gồm 4 bước chuẩn hóa theo đúng thứ tự chống rò rỉ dữ liệu (Data Leakage):
  1. MADOutlierFilter    : Phát hiện & kẹp điểm dị biệt về [median - n*MAD, median + n*MAD].
  2. KNNTimeSeriesImputer: Khôi phục giá trị thiếu (NaN) bằng K-Nearest Neighbors
                           (trung bình trọng số theo khoảng cách Euclidean).
  3. MinMax Scaling      : Chuẩn hóa dữ liệu về [0, 1] + xử lý tràn biên (out-of-bounds).
  4. Sliding Window      : Tạo cặp mẫu giám sát (X, y) dịch chuyển theo bước thời gian.

Ngoài ra cung cấp `load_traffic_series()` hỗ trợ đọc cả CSV SD-WAN (`wan_*.csv`)
lẫn CSV thực nghiệm của bài báo (`int.csv`, `isp.csv`).
=============================================================================
"""

from __future__ import annotations

import csv as csv_module
import logging
import math
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np

logger = logging.getLogger("ai_engine.proactive.preprocessing")

try:
    from sklearn.impute import KNNImputer as _SklearnKNNImputer
    from sklearn.preprocessing import MinMaxScaler as _SklearnMinMaxScaler
    SKLEARN_AVAILABLE = True
except (ImportError, OSError):
    _SklearnKNNImputer = None
    _SklearnMinMaxScaler = None
    SKLEARN_AVAILABLE = False


# ---------------------------------------------------------------------------
# Bước 1: Median Absolute Deviation (MAD) Outlier Filter
# ---------------------------------------------------------------------------

class MADOutlierFilter:
    """
    Lọc và điều chỉnh điểm dị biệt bằng Median Absolute Deviation (MAD).

    Công thức (Section III.A.1):
      - X_median = median(X_valid)
      - bias_i   = |X_i - X_median|
      - MAD      = median(bias)
      - Clip các giá trị ngoài [X_median - n * MAD, X_median + n * MAD] về ngưỡng biên.
    """

    def __init__(self, n_sigma: float = 3.0):
        if n_sigma <= 0:
            raise ValueError(f"n_sigma phải > 0, nhận được {n_sigma}")
        self.n_sigma = float(n_sigma)
        self.median_: float = 0.0
        self.mad_: float = 0.0
        self.lower_bound_: float = -np.inf
        self.upper_bound_: float = np.inf
        self.is_fitted_: bool = False

    def fit(self, series: np.ndarray) -> "MADOutlierFilter":
        arr = np.asarray(series, dtype=np.float64).ravel()
        valid = arr[np.isfinite(arr)]
        if len(valid) == 0:
            raise ValueError("Không có giá trị hữu hạn nào để fit MADOutlierFilter.")

        self.median_ = float(np.median(valid))
        bias = np.abs(valid - self.median_)
        self.mad_ = float(np.median(bias))

        if self.mad_ > 1e-12:
            margin = self.n_sigma * self.mad_
            self.lower_bound_ = self.median_ - margin
            self.upper_bound_ = self.median_ + margin
        else:
            # Chuỗi gần như hằng số (>50% giá trị giống nhau): không ép phẳng biên độ
            self.lower_bound_ = -np.inf
            self.upper_bound_ = np.inf
            logger.debug("[MAD] MAD ≈ 0; bỏ qua kẹp biên để tránh nén chuỗi hằng số.")

        self.is_fitted_ = True
        return self

    def transform(self, series: np.ndarray) -> np.ndarray:
        if not self.is_fitted_:
            raise RuntimeError("MADOutlierFilter chưa được fit.")
        arr = np.asarray(series, dtype=np.float64).copy()
        finite_mask = np.isfinite(arr)
        if np.isfinite(self.lower_bound_) and np.isfinite(self.upper_bound_):
            arr[finite_mask] = np.clip(arr[finite_mask], self.lower_bound_, self.upper_bound_)
        return arr

    def fit_transform(self, series: np.ndarray) -> np.ndarray:
        return self.fit(series).transform(series)

    def count_outliers(self, series: np.ndarray) -> int:
        if not self.is_fitted_:
            raise RuntimeError("MADOutlierFilter chưa được fit.")
        if not (np.isfinite(self.lower_bound_) and np.isfinite(self.upper_bound_)):
            return 0
        arr = np.asarray(series, dtype=np.float64)
        finite_mask = np.isfinite(arr)
        return int(np.sum((arr[finite_mask] < self.lower_bound_) | (arr[finite_mask] > self.upper_bound_)))


# ---------------------------------------------------------------------------
# Bước 2: K-Nearest Neighbors (KNN) Time-Series Imputer
# ---------------------------------------------------------------------------

def _build_context_matrix(series: np.ndarray, radius: int) -> np.ndarray:
    """
    Chuyển chuỗi 1D thành ma trận ngữ cảnh 2D shape [N, 2*radius + 1] để tính
    khoảng cách Euclidean có ý nghĩa trên chuỗi thời gian đơn biến.
    Cột giữa (index = radius) là giá trị tại thời điểm t.
    """
    arr = np.asarray(series, dtype=np.float64).ravel()
    n = len(arr)
    width = 2 * radius + 1
    mat = np.full((n, width), np.nan, dtype=np.float64)
    for offset in range(-radius, radius + 1):
        col = offset + radius
        if offset < 0:
            mat[-offset:, col] = arr[: n + offset]
        elif offset > 0:
            mat[: n - offset, col] = arr[offset:]
        else:
            mat[:, col] = arr
    return mat


def _numpy_nan_euclidean_impute(
    target_mat: np.ndarray,
    ref_mat: np.ndarray,
    center_col: int,
    n_neighbors: int,
    fallback_mean: float,
) -> np.ndarray:
    """
    Fallback thuần NumPy cho KNN Imputer dùng nan-Euclidean distance có trọng số 1/d.
    """
    result = target_mat[:, center_col].copy()
    missing_indices = np.where(~np.isfinite(result))[0]
    if len(missing_indices) == 0:
        return result

    ref_centers = ref_mat[:, center_col]
    valid_ref_mask = np.isfinite(ref_centers)
    if not np.any(valid_ref_mask):
        result[missing_indices] = fallback_mean
        return result

    ref_valid = ref_mat[valid_ref_mask]
    ref_y = ref_centers[valid_ref_mask]

    # Chỉ dùng các cột lân cận (bỏ center_col vì center_col ở target đang NaN)
    ctx_cols = [c for c in range(ref_mat.shape[1]) if c != center_col]
    ref_ctx = ref_valid[:, ctx_cols]
    ref_finite = np.isfinite(ref_ctx)

    for idx in missing_indices:
        row_ctx = target_mat[idx, ctx_cols]
        row_finite = np.isfinite(row_ctx)
        overlap = ref_finite & row_finite[None, :]
        overlap_counts = overlap.sum(axis=1)

        usable = overlap_counts > 0
        if not np.any(usable):
            result[idx] = fallback_mean
            continue

        diff = np.where(overlap[usable], ref_ctx[usable] - row_ctx[None, :], 0.0)
        # Chuẩn hóa nan-Euclidean theo tỷ lệ số chiều trùng khớp (giống sklearn)
        sq_dist = np.sum(diff ** 2, axis=1) * (len(ctx_cols) / overlap_counts[usable])
        dists = np.sqrt(sq_dist)

        k = min(n_neighbors, len(dists))
        nn_idx = np.argpartition(dists, k - 1)[:k]
        nn_dists = dists[nn_idx]
        nn_vals = ref_y[usable][nn_idx]

        zero_mask = nn_dists < 1e-12
        if np.any(zero_mask):
            result[idx] = float(np.mean(nn_vals[zero_mask]))
        else:
            weights = 1.0 / nn_dists
            result[idx] = float(np.sum(weights * nn_vals) / np.sum(weights))

    return result


class KNNTimeSeriesImputer:
    """
    Khôi phục các điểm đo bị khuyết (NaN) bằng K-Nearest Neighbors (KNN)
    tính trung bình trọng số dựa trên khoảng cách Euclidean trên cửa sổ lân cận.
    """

    def __init__(self, n_neighbors: int = 5, context_radius: int = 3):
        if n_neighbors < 1:
            raise ValueError(f"n_neighbors phải >= 1, nhận được {n_neighbors}")
        if context_radius < 1:
            raise ValueError(f"context_radius phải >= 1, nhận được {context_radius}")
        self.n_neighbors = int(n_neighbors)
        self.context_radius = int(context_radius)
        self._ref_matrix: Optional[np.ndarray] = None
        self._sklearn_imputer = None
        self._fallback_mean: float = 0.0
        self.is_fitted_: bool = False

    def fit(self, series: np.ndarray) -> "KNNTimeSeriesImputer":
        arr = np.asarray(series, dtype=np.float64).ravel()
        valid_vals = arr[np.isfinite(arr)]
        if len(valid_vals) == 0:
            raise ValueError("Không có giá trị hữu hạn nào để fit KNNTimeSeriesImputer.")

        self._fallback_mean = float(np.mean(valid_vals))
        mat = _build_context_matrix(arr, self.context_radius)
        # Chỉ lưu các hàng tham chiếu có giá trị trung tâm hợp lệ để tránh suy đoán từ chính NaN
        center_valid = np.isfinite(mat[:, self.context_radius])
        self._ref_matrix = mat[center_valid]

        if SKLEARN_AVAILABLE and _SklearnKNNImputer is not None:
            k = min(self.n_neighbors, len(self._ref_matrix))
            self._sklearn_imputer = _SklearnKNNImputer(n_neighbors=k, weights="distance")
            self._sklearn_imputer.fit(self._ref_matrix)
        else:
            self._sklearn_imputer = None

        self.is_fitted_ = True
        return self

    def transform(self, series: np.ndarray) -> np.ndarray:
        if not self.is_fitted_ or self._ref_matrix is None:
            raise RuntimeError("KNNTimeSeriesImputer chưa được fit.")

        arr = np.asarray(series, dtype=np.float64).copy()
        missing_mask = ~np.isfinite(arr)
        if not np.any(missing_mask):
            return arr

        mat = _build_context_matrix(arr, self.context_radius)
        if self._sklearn_imputer is not None:
            try:
                imputed_mat = self._sklearn_imputer.transform(mat)
                imputed_center = imputed_mat[:, self.context_radius]
                # Đảm bảo không còn NaN nếu hàng thiếu toàn bộ ngữ cảnh
                still_nan = ~np.isfinite(imputed_center)
                if np.any(still_nan):
                    imputed_center[still_nan] = self._fallback_mean
                arr[missing_mask] = imputed_center[missing_mask]
                return arr
            except Exception as e:
                logger.warning(f"[KNN] sklearn KNNImputer fallback sang NumPy: {e}")

        imputed_center = _numpy_nan_euclidean_impute(
            target_mat=mat,
            ref_mat=self._ref_matrix,
            center_col=self.context_radius,
            n_neighbors=self.n_neighbors,
            fallback_mean=self._fallback_mean,
        )
        arr[missing_mask] = imputed_center[missing_mask]
        return arr

    def fit_transform(self, series: np.ndarray) -> np.ndarray:
        return self.fit(series).transform(series)


# ---------------------------------------------------------------------------
# Đọc dữ liệu CSV đa định dạng (hỗ trợ int.csv, isp.csv, wan_*.csv)
# ---------------------------------------------------------------------------

_TIME_COL_CANDIDATES = {"time", "timestamp", "datetime", "date"}


def _parse_timestamp(raw: str) -> Optional[datetime]:
    raw = raw.strip().strip('"').strip("'")
    if not raw:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%m/%d/%Y %H:%M",
        "%m/%d/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _parse_float_or_nan(raw: object) -> float:
    if raw is None:
        return float("nan")
    s = str(raw).strip().strip('"').strip("'")
    if s == "" or s.lower() in {"nan", "na", "null", "none", "-"}:
        return float("nan")
    try:
        v = float(s)
        return v if math.isfinite(v) else float("nan")
    except ValueError:
        return float("nan")


def load_traffic_series(
    csv_path: str | Path,
    column: str = "utilization",
    keep_nan: bool = True,
    fill_time_gaps: bool = False,
    expected_interval_s: Optional[int] = None,
) -> np.ndarray:
    """
    Đọc chuỗi thời gian lưu lượng từ CSV:
      - Hỗ trợ SD-WAN CSV (`utilization`, `bytes_sent`, `bw_mbps`, ...)
      - Hỗ trợ dataset bài báo (`int.csv`, `isp.csv` với cột `Time` và cột lưu lượng thứ 2).
      - Nếu `keep_nan=True`, giữ nguyên các giá trị thiếu dưới dạng `np.nan`
        để KNNTimeSeriesImputer xử lý thay vì âm thầm loại bỏ.
    """
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy tệp dữ liệu: {path}")

    values = []
    timestamps = []

    with open(path, newline="", encoding="utf-8") as f:
        reader = csv_module.DictReader(f)
        fieldnames = reader.fieldnames or []
        if not fieldnames:
            return np.array([], dtype=np.float64)

        lower_map = {col.strip().lower(): col for col in fieldnames}
        time_col = next((lower_map[c] for c in _TIME_COL_CANDIDATES if c in lower_map), None)

        # Xác định cột giá trị mục tiêu
        target_col: Optional[str] = None
        if column in fieldnames:
            target_col = column
        elif column.lower() in lower_map:
            target_col = lower_map[column.lower()]
        elif "bytes_sent" in fieldnames:
            target_col = "__bytes_sent__"
        else:
            for col in fieldnames:
                if col != time_col:
                    target_col = col
                    break

        if target_col is None:
            raise ValueError(f"Không xác định được cột dữ liệu trong {path}")

        for row in reader:
            if target_col == "__bytes_sent__":
                b_val = _parse_float_or_nan(row.get("bytes_sent"))
                if math.isnan(b_val):
                    val = float("nan")
                else:
                    cap = _parse_float_or_nan(row.get("capacity_bps"))
                    iv = _parse_float_or_nan(row.get("interval_s"))
                    cap = 100_000_000.0 if math.isnan(cap) else cap
                    iv = 10.0 if math.isnan(iv) else iv
                    val = min((b_val * 8.0) / (cap * iv), 1.0)
            else:
                val = _parse_float_or_nan(row.get(target_col))

            if not keep_nan and math.isnan(val):
                continue

            values.append(val)
            if fill_time_gaps and time_col is not None:
                timestamps.append(_parse_timestamp(str(row.get(time_col, ""))))

    if fill_time_gaps and len(timestamps) >= 2 and all(t is not None for t in timestamps):
        diffs = [
            int((timestamps[i] - timestamps[i - 1]).total_seconds())
            for i in range(1, len(timestamps))
            if timestamps[i] > timestamps[i - 1]
        ]
        if diffs:
            step = expected_interval_s or int(np.median(diffs))
            if step > 0:
                filled_vals = [values[0]]
                for i in range(1, len(values)):
                    gap = int((timestamps[i] - timestamps[i - 1]).total_seconds())
                    missing_steps = max(0, round(gap / step) - 1)
                    if missing_steps > 0:
                        filled_vals.extend([float("nan")] * missing_steps)
                    filled_vals.append(values[i])
                values = filled_vals

    series = np.array(values, dtype=np.float64)
    n_nan = int(np.sum(~np.isfinite(series)))
    logger.info(f"[DataLoader] Load {len(series)} samples (missing/NaN={n_nan}) từ {path.name}")
    return series


# ---------------------------------------------------------------------------
# Pipeline Tiền xử lý 4 Bước thống nhất (MAD -> KNN -> Min-Max -> Window)
# ---------------------------------------------------------------------------

# =============================================================================
# Multivariate Preprocessing (Phase 1: 4 features — utilization, jitter, loss, delay)
# =============================================================================

class MultiChannelPreprocessor:
    """
    Pipeline 4 bước cho multivariate time series [N_samples, N_features]:
      1. MADOutlierFilter per-channel
      2. KNNTimeSeriesImputer per-channel
      3. MinMaxScaler per-channel (fit riêng từng feature)
      4. Sliding Window → X shape [N, W, F], y shape [N, 1] (chỉ predict utilization, target_feature_idx=0)
    """

    def __init__(
        self,
        window_size: int = 12,
        horizon: int = 2,
        n_features: int = 4,
        target_feature_idx: int = 0,
        use_mad: bool = True,
        mad_n: float = 3.0,
        use_knn: bool = True,
        knn_k: int = 5,
        knn_context_radius: int = 3,
    ):
        if n_features < 1:
            raise ValueError(f"n_features phải >= 1, nhận được {n_features}")
        if target_feature_idx < 0 or target_feature_idx >= n_features:
            raise ValueError(f"target_feature_idx phải trong [0, {n_features-1}], nhận được {target_feature_idx}")

        self.window_size = int(window_size)
        self.horizon = int(horizon)
        self.n_features = int(n_features)
        self.target_feature_idx = int(target_feature_idx)
        self.use_mad = bool(use_mad)
        self.mad_n = float(mad_n)
        self.use_knn = bool(use_knn)
        self.knn_k = int(knn_k)
        self.knn_context_radius = int(knn_context_radius)

        # Tạo n_features bộ MAD + KNN + MinMax riêng biệt
        self.mad_filters = [MADOutlierFilter(n_sigma=self.mad_n) for _ in range(self.n_features)] if self.use_mad else [None] * self.n_features
        self.knn_imputers = [KNNTimeSeriesImputer(n_neighbors=self.knn_k, context_radius=self.knn_context_radius) for _ in range(self.n_features)] if self.use_knn else [None] * self.n_features
        self.scalers = [None] * self.n_features

        self._data_min: np.ndarray = np.zeros(self.n_features)
        self._data_max: np.ndarray = np.ones(self.n_features)
        self.is_fitted_: bool = False
        self.last_stats_: Dict[str, float] = {}

    def _clean_series(self, series_2d: np.ndarray, fit_mode: bool) -> np.ndarray:
        arr = np.asarray(series_2d, dtype=np.float64).copy()
        n_samples, n_feats = arr.shape
        if n_feats != self.n_features:
            raise ValueError(f"Expected {self.n_features} features, got {n_feats}")

        n_missing_total = 0
        n_outliers_total = 0
        mad_medians = []
        mad_values = []

        for f in range(self.n_features):
            feat = arr[:, f]
            n_missing = int(np.sum(~np.isfinite(feat)))
            n_missing_total += n_missing

            if self.use_mad and self.mad_filters[f] is not None:
                if fit_mode:
                    self.mad_filters[f].fit(feat)
                n_outliers = self.mad_filters[f].count_outliers(feat)
                n_outliers_total += n_outliers
                feat = self.mad_filters[f].transform(feat)
                if fit_mode and self.mad_filters[f].is_fitted_:
                    mad_medians.append(self.mad_filters[f].median_)
                    mad_values.append(self.mad_filters[f].mad_)

            if self.use_knn and self.knn_imputers[f] is not None:
                if fit_mode:
                    self.knn_imputers[f].fit(feat)
                feat = self.knn_imputers[f].transform(feat)
            elif np.any(~np.isfinite(feat)):
                finite_idx = np.where(np.isfinite(feat))[0]
                if len(finite_idx) == 0:
                    feat[:] = 0.0
                else:
                    all_idx = np.arange(len(feat))
                    feat = np.interp(all_idx, finite_idx, feat[finite_idx])

            arr[:, f] = feat

        if fit_mode:
            self.last_stats_ = {
                "missing_imputed": n_missing_total,
                "outliers_clipped": n_outliers_total,
                "mad_medians": mad_medians,
                "mad_values": mad_values,
            }
        return arr

    def fit(self, series_2d: np.ndarray) -> "MultiChannelPreprocessor":
        cleaned = self._clean_series(series_2d, fit_mode=True)
        self._data_min = np.min(cleaned, axis=0)
        self._data_max = np.max(cleaned, axis=0)

        for f in range(self.n_features):
            if SKLEARN_AVAILABLE and _SklearnMinMaxScaler is not None:
                scaler = _SklearnMinMaxScaler(feature_range=(0, 1))
                scaler.fit(cleaned[:, f:f+1])
                self.scalers[f] = scaler
            else:
                self.scalers[f] = None

        self.is_fitted_ = True
        return self

    def transform(self, series_2d: np.ndarray, clip_bounds: bool = False) -> np.ndarray:
        if not self.is_fitted_:
            raise RuntimeError("MultiChannelPreprocessor chưa được fit. Hãy gọi fit() hoặc fit_transform() trước.")

        cleaned = self._clean_series(series_2d, fit_mode=False)
        result = np.zeros_like(cleaned, dtype=np.float32)

        for f in range(self.n_features):
            if self.scalers[f] is not None:
                normalized = self.scalers[f].transform(cleaned[:, f:f+1]).flatten()
            else:
                rng = self._data_max[f] - self._data_min[f]
                if rng < 1e-9:
                    rng = 1.0
                normalized = (cleaned[:, f] - self._data_min[f]) / rng

            if clip_bounds:
                normalized = np.clip(normalized, 0.0, 1.0)
            result[:, f] = normalized

        return result

    def fit_transform(self, series_2d: np.ndarray) -> np.ndarray:
        return self.fit(series_2d).transform(series_2d, clip_bounds=False)

    def inverse_transform(self, values: np.ndarray) -> np.ndarray:
        """
        Inverse transform chỉ cho target feature (utilization).
        values shape: [N, 1] hoặc [N]
        """
        arr = np.asarray(values, dtype=np.float64).ravel()
        f = self.target_feature_idx
        if self.scalers[f] is not None:
            return self.scalers[f].inverse_transform(arr.reshape(-1, 1)).flatten()
        rng = self._data_max[f] - self._data_min[f]
        if rng < 1e-9:
            rng = 1.0
        return arr * rng + self._data_min[f]

    def make_windows(self, normalized_2d: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """
        X shape: [N_samples, window_size, n_features]
        y shape: [N_samples, 1] (chỉ predict utilization = target_feature_idx)
        """
        X, y = [], []
        limit = len(normalized_2d) - self.window_size - self.horizon + 1
        for i in range(max(0, limit)):
            X.append(normalized_2d[i : i + self.window_size, :])  # [W, F]
            y.append(normalized_2d[i + self.window_size + self.horizon - 1, self.target_feature_idx])
        return np.array(X, dtype=np.float32), np.array(y, dtype=np.float32).reshape(-1, 1)

    def train_val_test_split(
        self, X: np.ndarray, y: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Split 70/15/15 theo thứ tự thời gian (không xáo trộn)."""
        n = len(X)
        n_train = int(n * 0.70)
        n_val = int(n * 0.15)
        return (
            X[:n_train], y[:n_train],
            X[n_train : n_train + n_val], y[n_train : n_train + n_val],
            X[n_train + n_val :], y[n_train + n_val :],
        )

    def to_state_dict(self) -> dict:
        """Xuất toàn bộ trạng thái để lưu vào scaler_*.pkl."""
        mad_medians = []
        mad_values = []
        mad_lowers = []
        mad_uppers = []
        for f in range(self.n_features):
            if self.mad_filters[f] and self.mad_filters[f].is_fitted_:
                mad_medians.append(self.mad_filters[f].median_)
                mad_values.append(self.mad_filters[f].mad_)
                mad_lowers.append(self.mad_filters[f].lower_bound_)
                mad_uppers.append(self.mad_filters[f].upper_bound_)
            else:
                mad_medians.append(None)
                mad_values.append(None)
                mad_lowers.append(None)
                mad_uppers.append(None)

        knn_imputers = []
        for f in range(self.n_features):
            if self.knn_imputers[f] and self.knn_imputers[f].is_fitted_:
                knn_imputers.append(self.knn_imputers[f])
            else:
                knn_imputers.append(None)

        sklearn_scalers = []
        for f in range(self.n_features):
            if self.scalers[f] is not None:
                sklearn_scalers.append(self.scalers[f])
            else:
                sklearn_scalers.append(None)

        return {
            "min": self._data_min,
            "max": self._data_max,
            "sklearn_scalers": sklearn_scalers,
            "window_size": self.window_size,
            "horizon": self.horizon,
            "n_features": self.n_features,
            "target_feature_idx": self.target_feature_idx,
            "use_mad": self.use_mad,
            "mad_n": self.mad_n,
            "mad_medians": mad_medians,
            "mad_values": mad_values,
            "mad_lower_bounds": mad_lowers,
            "mad_upper_bounds": mad_uppers,
            "use_knn": self.use_knn,
            "knn_k": self.knn_k,
            "knn_context_radius": self.knn_context_radius,
            "knn_imputers": knn_imputers,
        }

    @classmethod
    def from_state_dict(cls, state: dict, default_window_size: int = 12) -> "MultiChannelPreprocessor":
        """Khôi phục Preprocessor từ dict lưu trong scaler_*.pkl."""
        pre = cls(
            window_size=state.get("window_size", default_window_size),
            horizon=state.get("horizon", 2),
            n_features=state.get("n_features", 4),
            target_feature_idx=state.get("target_feature_idx", 0),
            use_mad=state.get("use_mad", True),
            mad_n=state.get("mad_n", 3.0),
            use_knn=state.get("use_knn", True),
            knn_k=state.get("knn_k", 5),
            knn_context_radius=state.get("knn_context_radius", 3),
        )
        pre._data_min = np.asarray(state.get("min", np.zeros(pre.n_features)), dtype=np.float64)
        pre._data_max = np.asarray(state.get("max", np.ones(pre.n_features)), dtype=np.float64)

        sklearn_scalers = state.get("sklearn_scalers", [None] * pre.n_features)
        for f in range(pre.n_features):
            pre.scalers[f] = sklearn_scalers[f] if f < len(sklearn_scalers) else None

        mad_medians = state.get("mad_medians", [None] * pre.n_features)
        mad_values = state.get("mad_values", [None] * pre.n_features)
        mad_lowers = state.get("mad_lower_bounds", [None] * pre.n_features)
        mad_uppers = state.get("mad_upper_bounds", [None] * pre.n_features)
        for f in range(pre.n_features):
            if pre.mad_filters[f] is not None and mad_medians[f] is not None:
                pre.mad_filters[f].median_ = float(mad_medians[f])
                pre.mad_filters[f].mad_ = float(mad_values[f])
                pre.mad_filters[f].lower_bound_ = float(mad_lowers[f])
                pre.mad_filters[f].upper_bound_ = float(mad_uppers[f])
                pre.mad_filters[f].is_fitted_ = True
            else:
                pre.mad_filters[f] = None
                pre.use_mad = False

        knn_imputers = state.get("knn_imputers", [None] * pre.n_features)
        for f in range(pre.n_features):
            if knn_imputers[f] is not None:
                pre.knn_imputers[f] = knn_imputers[f]
            else:
                pre.knn_imputers[f] = None
                pre.use_knn = False

        pre.is_fitted_ = True
        return pre


def load_traffic_series_multivariate(
    csv_path: str | Path,
    columns: list = ["utilization", "jitter_ms", "loss_pct", "delay_ms"],
    keep_nan: bool = True,
    fill_time_gaps: bool = False,
    expected_interval_s: Optional[int] = None,
) -> np.ndarray:
    """
    Đọc CSV multivariate trả về array shape [N, 4] với cột:
    [utilization, jitter_ms, loss_pct, delay_ms]
    """
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy tệp dữ liệu: {path}")

    values = {col: [] for col in columns}

    with open(path, newline="", encoding="utf-8") as f:
        reader = csv_module.DictReader(f)
        fieldnames = reader.fieldnames or []
        if not fieldnames:
            return np.array([], dtype=np.float64).reshape(0, len(columns))

        lower_map = {col.strip().lower(): col for col in fieldnames}

        # Map columns to actual CSV column names
        target_cols = {}
        for col in columns:
            if col in fieldnames:
                target_cols[col] = col
            elif col.lower() in lower_map:
                target_cols[col] = lower_map[col.lower()]
            elif col == "utilization" and "bytes_sent" in fieldnames:
                target_cols[col] = "__bytes_sent__"
            else:
                # Fallback: dùng cột đầu tiên không phải time
                for fn in fieldnames:
                    if fn not in lower_map.values() or fn not in _TIME_COL_CANDIDATES:
                        target_cols[col] = fn
                        break

        for row in reader:
            for col in columns:
                csv_col = target_cols.get(col)
                if not csv_col:
                    val = float("nan")
                elif csv_col == "__bytes_sent__":
                    b_val = _parse_float_or_nan(row.get("bytes_sent"))
                    if math.isnan(b_val):
                        val = float("nan")
                    else:
                        cap = _parse_float_or_nan(row.get("capacity_bps"))
                        iv = _parse_float_or_nan(row.get("interval_s"))
                        cap = 100_000_000.0 if math.isnan(cap) else cap
                        iv = 10.0 if math.isnan(iv) else iv
                        val = min((b_val * 8.0) / (cap * iv), 1.0)
                else:
                    val = _parse_float_or_nan(row.get(csv_col))

                if not keep_nan and math.isnan(val):
                    val = 0.0
                values[col].append(val)

    # Chuyển sang numpy array [N, F]
    n_samples = len(values[columns[0]])
    result = np.zeros((n_samples, len(columns)), dtype=np.float64)
    for i, col in enumerate(columns):
        result[:, i] = values[col]

    n_nan = int(np.sum(~np.isfinite(result)))
    logger.info(f"[DataLoader Multi] Load {n_samples} samples x {len(columns)} features (missing/NaN={n_nan}) từ {path.name}")
    return result


class TrafficDataPreprocessor:
    """
    Pipeline tiền xử lý chuẩn 4 bước:
      1. MADOutlierFilter (n_sigma=3.0)
      2. KNNTimeSeriesImputer (k=5)
      3. MinMax Scaling về [0, 1]
      4. Sliding Window (X, y) & Train/Val/Test split 70/15/15 (theo thứ tự thời gian)
    """

    def __init__(
        self,
        window_size: int = 12,
        horizon: int = 2,
        use_mad: bool = True,
        mad_n: float = 3.0,
        use_knn: bool = True,
        knn_k: int = 5,
        knn_context_radius: int = 3,
    ):
        self.window_size = int(window_size)
        self.horizon = int(horizon)
        self.use_mad = bool(use_mad)
        self.mad_n = float(mad_n)
        self.use_knn = bool(use_knn)
        self.knn_k = int(knn_k)
        self.knn_context_radius = int(knn_context_radius)

        self.mad_filter: Optional[MADOutlierFilter] = (
            MADOutlierFilter(n_sigma=self.mad_n) if self.use_mad else None
        )
        self.knn_imputer: Optional[KNNTimeSeriesImputer] = (
            KNNTimeSeriesImputer(n_neighbors=self.knn_k, context_radius=self.knn_context_radius)
            if self.use_knn
            else None
        )
        self.scaler = None
        self._data_min: float = 0.0
        self._data_max: float = 1.0
        self.is_fitted_: bool = False
        self.last_stats_: Dict[str, float] = {}

    def _clean_series(self, series: np.ndarray, fit_mode: bool) -> np.ndarray:
        arr = np.asarray(series, dtype=np.float64).copy()
        n_missing_in = int(np.sum(~np.isfinite(arr)))
        n_outliers = 0

        if self.use_mad and self.mad_filter is not None:
            if fit_mode:
                self.mad_filter.fit(arr)
            n_outliers = self.mad_filter.count_outliers(arr)
            arr = self.mad_filter.transform(arr)

        if self.use_knn and self.knn_imputer is not None:
            if fit_mode:
                self.knn_imputer.fit(arr)
            arr = self.knn_imputer.transform(arr)
        elif np.any(~np.isfinite(arr)):
            # Nếu tắt KNN mà vẫn có NaN, nội suy tuyến tính đơn giản để tránh NaN lan vào model
            finite_idx = np.where(np.isfinite(arr))[0]
            if len(finite_idx) == 0:
                arr[:] = 0.0
            else:
                all_idx = np.arange(len(arr))
                arr = np.interp(all_idx, finite_idx, arr[finite_idx])

        if fit_mode:
            self.last_stats_ = {
                "missing_imputed": n_missing_in,
                "outliers_clipped": n_outliers,
                "mad_median": self.mad_filter.median_ if self.mad_filter else 0.0,
                "mad_value": self.mad_filter.mad_ if self.mad_filter else 0.0,
            }
        return arr

    def fit(self, series: np.ndarray) -> "TrafficDataPreprocessor":
        cleaned = self._clean_series(series, fit_mode=True)
        self._data_min = float(np.min(cleaned))
        self._data_max = float(np.max(cleaned))

        if SKLEARN_AVAILABLE and _SklearnMinMaxScaler is not None:
            self.scaler = _SklearnMinMaxScaler(feature_range=(0, 1))
            self.scaler.fit(cleaned.reshape(-1, 1))
        else:
            self.scaler = None

        self.is_fitted_ = True
        return self

    def transform(self, series: np.ndarray, clip_bounds: bool = False) -> np.ndarray:
        if not self.is_fitted_:
            raise RuntimeError("Preprocessor chưa được fit. Hãy gọi fit() hoặc fit_transform() trước.")

        cleaned = self._clean_series(series, fit_mode=False)

        if self.scaler is not None:
            normalized = self.scaler.transform(cleaned.reshape(-1, 1)).flatten()
        else:
            rng = self._data_max - self._data_min
            if rng < 1e-9:
                rng = 1.0
            normalized = (cleaned - self._data_min) / rng

        if clip_bounds:
            normalized = np.clip(normalized, 0.0, 1.0)
        return normalized

    def fit_transform(self, series: np.ndarray) -> np.ndarray:
        return self.fit(series).transform(series, clip_bounds=False)

    def inverse_transform(self, values: np.ndarray) -> np.ndarray:
        arr = np.asarray(values, dtype=np.float64)
        if self.scaler is not None:
            return self.scaler.inverse_transform(arr.reshape(-1, 1)).flatten()
        rng = self._data_max - self._data_min
        if rng < 1e-9:
            rng = 1.0
        return arr * rng + self._data_min

    def make_windows(self, normalized: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """
        Tạo cặp (X, y) dạng sliding window.
        X shape: [N_samples, window_size, 1]
        y shape: [N_samples, 1]
        """
        X, y = [], []
        limit = len(normalized) - self.window_size - self.horizon + 1
        for i in range(max(0, limit)):
            X.append(normalized[i : i + self.window_size])
            y.append(normalized[i + self.window_size + self.horizon - 1])
        X_arr = np.array(X, dtype=np.float32).reshape(-1, self.window_size, 1)
        y_arr = np.array(y, dtype=np.float32).reshape(-1, 1)
        return X_arr, y_arr

    def train_val_test_split(
        self, X: np.ndarray, y: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Split 70/15/15 theo thứ tự thời gian (không xáo trộn)."""
        n = len(X)
        n_train = int(n * 0.70)
        n_val = int(n * 0.15)
        return (
            X[:n_train], y[:n_train],
            X[n_train : n_train + n_val], y[n_train : n_train + n_val],
            X[n_train + n_val :], y[n_train + n_val :],
        )

    def to_state_dict(self) -> dict:
        """Xuất toàn bộ trạng thái tiền xử lý để lưu vào scaler_*.pkl."""
        return {
            "min": self._data_min,
            "max": self._data_max,
            "sklearn_scaler": self.scaler,
            "window_size": self.window_size,
            "horizon": self.horizon,
            "use_mad": self.use_mad,
            "mad_n": self.mad_n,
            "mad_median": self.mad_filter.median_ if (self.mad_filter and self.mad_filter.is_fitted_) else None,
            "mad_value": self.mad_filter.mad_ if (self.mad_filter and self.mad_filter.is_fitted_) else None,
            "mad_lower": self.mad_filter.lower_bound_ if (self.mad_filter and self.mad_filter.is_fitted_) else None,
            "mad_upper": self.mad_filter.upper_bound_ if (self.mad_filter and self.mad_filter.is_fitted_) else None,
            "use_knn": self.use_knn,
            "knn_k": self.knn_k,
            "knn_context_radius": self.knn_context_radius,
            "knn_imputer": self.knn_imputer if (self.knn_imputer and self.knn_imputer.is_fitted_) else None,
        }

    @classmethod
    def from_state_dict(cls, state: dict, default_window_size: int = 12) -> "TrafficDataPreprocessor":
        """Khôi phục Preprocessor từ dict lưu trong scaler_*.pkl (hỗ trợ cả format cũ)."""
        pre = cls(
            window_size=state.get("window_size", default_window_size),
            horizon=state.get("horizon", 2),
            use_mad=state.get("use_mad", state.get("mad_median") is not None),
            mad_n=state.get("mad_n", 3.0),
            use_knn=state.get("use_knn", state.get("knn_imputer") is not None),
            knn_k=state.get("knn_k", 5),
            knn_context_radius=state.get("knn_context_radius", 3),
        )
        pre._data_min = float(state.get("min", 0.0))
        pre._data_max = float(state.get("max", 1.0))
        pre.scaler = state.get("sklearn_scaler")
        if pre.scaler is not None and hasattr(pre.scaler, "data_min_") and pre.scaler.data_min_ is not None:
            pre._data_min = float(pre.scaler.data_min_[0])
            pre._data_max = float(pre.scaler.data_max_[0])

        if pre.mad_filter is not None and state.get("mad_median") is not None:
            pre.mad_filter.median_ = float(state["mad_median"])
            pre.mad_filter.mad_ = float(state["mad_value"])
            pre.mad_filter.lower_bound_ = float(state["mad_lower"])
            pre.mad_filter.upper_bound_ = float(state["mad_upper"])
            pre.mad_filter.is_fitted_ = True
        else:
            pre.use_mad = False
            pre.mad_filter = None

        if state.get("knn_imputer") is not None:
            pre.knn_imputer = state["knn_imputer"]
        else:
            pre.use_knn = False
            pre.knn_imputer = None

        pre.is_fitted_ = True
        return pre

"""
dataset_loader.py — Module 3, Bước 1
======================================
Đọc & tiền xử lý tệp CSV telemetry để cấp dữ liệu cho SDNGymEnv.

Trách nhiệm:
  - Parse CSV 15 cột do Module 2 (Telemetry Collector) tạo ra.
  - Trích xuất 8 cột số liệu (8D state vector).
  - Encode chuỗi fault_label → integer phi_t.
  - Chuẩn hóa các cột counter bằng MinMaxScaler (fit trên toàn bộ dataset).
  - Hỗ trợ 2 chế độ lấy mẫu: sequential (duyệt tuần tự) và random_episode.
  - Trả về (state_vector: np.ndarray float32, phi_t: int, duration: float, metadata: dict).

Ánh xạ phi_t:
  NONE          → 0
  SOFT_WARNING  → 1
  TEMP_WARNING  → 2
  FLOW_ERROR    → 3
  PORT_FAULT    → 4
  LINK_FAULT    → 5
  FAUCET_RELOAD → 6

Cột CSV (15 cột):
  timestamp, ccpu, cres_mem, cvirt_mem, fsent, ferr, fconn, fdisc, pdown,
  fault_label, duration_seconds, target_dpid, target_port, error_cookie, data_quality

8D State Vector (chỉ 8 cột số liệu đầu):
  [ccpu, cres_mem, cvirt_mem, fsent, ferr, fconn, fdisc, pdown]

Tham chiếu: Model_Research_and_Implementation_Plan.md §6.1 (Bảng State Vector)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
try:
    from sklearn.preprocessing import MinMaxScaler
except (ImportError, OSError):
    class MinMaxScaler:  # type: ignore
        def __init__(self, feature_range=(0, 1)):
            self.feature_range = feature_range
            self.data_min_ = None
            self.data_max_ = None
        def fit_transform(self, X):
            X = np.asarray(X)
            self.data_min_ = X.min(axis=0)
            self.data_max_ = X.max(axis=0)
            rng = np.where(self.data_max_ - self.data_min_ == 0, 1.0, self.data_max_ - self.data_min_)
            return (X - self.data_min_) / rng
        def transform(self, X):
            X = np.asarray(X)
            rng = np.where(self.data_max_ - self.data_min_ == 0, 1.0, self.data_max_ - self.data_min_)
            return (X - self.data_min_) / rng

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Hằng số ánh xạ fault label → integer phi_t
# ---------------------------------------------------------------------------
FAULT_LABEL_MAP: Dict[str, int] = {
    "NONE": 0,
    "SOFT_WARNING": 1,
    "TEMP_WARNING": 2,
    "FLOW_ERROR": 3,
    "PORT_FAULT": 4,
    "LINK_FAULT": 5,
    "FAUCET_RELOAD": 6,
}

# Tên nghịch đảo (integer → chuỗi) để debug & logging
INV_FAULT_LABEL_MAP: Dict[int, str] = {v: k for k, v in FAULT_LABEL_MAP.items()}

# 8 cột tạo thành state vector theo §6.1
STATE_COLUMNS: List[str] = [
    "ccpu",
    "cres_mem",
    "cvirt_mem",
    "fsent",
    "ferr",
    "fconn",
    "fdisc",
    "pdown",
]

# Cột metadata ngữ cảnh (dùng bởi Execution Engine ở Module 4+)
METADATA_COLUMNS: List[str] = ["target_dpid", "target_port", "error_cookie"]


class DatasetLoader:
    """
    Tải & tiền xử lý telemetry CSV cho SDNGymEnv.

    Parameters
    ----------
    csv_path : str | Path
        Đường dẫn đến tệp sdn_telemetry_dataset.csv.
    normalize : bool
        Nếu True, áp dụng MinMaxScaler trên 8 cột state. Mặc định True.
    mode : str
        'sequential' — duyệt từ đầu đến cuối, wrap-around khi hết.
        'random_episode' — shuffle ngẫu nhiên mỗi lần reset().
    seed : int | None
        Seed cho numpy RNG (dùng ở random_episode mode).
    filter_quality : bool
        Nếu True, lọc bỏ các hàng có data_quality != 'OK'.

    Attributes
    ----------
    n_samples : int
        Số hàng dữ liệu hợp lệ sau khi lọc.
    state_dim : int
        Luôn bằng 8 (số chiều state vector).
    fault_labels : List[int]
        Mảng phi_t đã encode cho toàn bộ dataset.
    """

    def __init__(
        self,
        csv_path: str | Path,
        normalize: bool = True,
        mode: str = "sequential",
        seed: Optional[int] = 42,
        filter_quality: bool = True,
    ) -> None:
        self.csv_path = Path(csv_path)
        self.normalize = normalize
        self.mode = mode
        self.seed = seed
        self.filter_quality = filter_quality

        self._rng = np.random.default_rng(seed)
        self._cursor: int = 0
        self._episode_indices: Optional[np.ndarray] = None

        self._load_and_preprocess()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load_and_preprocess(self) -> None:
        """Đọc CSV, validate, normalize và encode labels."""
        if not self.csv_path.exists():
            raise FileNotFoundError(
                f"[DatasetLoader] Không tìm thấy dataset: {self.csv_path}"
            )

        df = pd.read_csv(self.csv_path, parse_dates=["timestamp"])
        logger.info(
            "[DatasetLoader] Đọc %d hàng từ %s", len(df), self.csv_path.name
        )

        # Lọc chất lượng dữ liệu
        if self.filter_quality and "data_quality" in df.columns:
            before = len(df)
            df = df[df["data_quality"] == "OK"].copy()
            logger.info(
                "[DatasetLoader] Lọc data_quality='OK': %d → %d hàng",
                before,
                len(df),
            )

        # Chuẩn hóa tên cột: hỗ trợ cả c_cpu, p_down, f_err lẫn ccpu, pdown, ferr
        rename_map = {
            "c_cpu": "ccpu",
            "c_res_mem": "cres_mem",
            "c_virt_mem": "cvirt_mem",
            "f_sent": "fsent",
            "f_err": "ferr",
            "f_conn": "fconn",
            "f_disc": "fdisc",
            "p_down": "pdown",
            "duration_seconds": "duration",
        }
        df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

        if len(df) == 0:
            raise ValueError("[DatasetLoader] Dataset rỗng sau khi lọc.")

        # Validate 8 cột state tồn tại
        missing = [c for c in STATE_COLUMNS if c not in df.columns]
        if missing:
            raise ValueError(
                f"[DatasetLoader] Thiếu cột state: {missing}"
            )

        # Validate fault_label tồn tại
        if "fault_label" not in df.columns:
            raise ValueError("[DatasetLoader] Thiếu cột 'fault_label'.")

        # Trích xuất raw state matrix (float64 → float32)
        raw_states: np.ndarray = df[STATE_COLUMNS].values.astype(np.float32)

        # Chuẩn hóa MinMax
        if self.normalize:
            self._scaler = MinMaxScaler(feature_range=(0.0, 1.0))
            self._states: np.ndarray = self._scaler.fit_transform(
                raw_states
            ).astype(np.float32)
            logger.info("[DatasetLoader] Đã chuẩn hóa MinMax trên %d mẫu.", len(df))
        else:
            self._scaler = None
            self._states = raw_states

        # Encode fault label
        unknown_labels = set(df["fault_label"].unique()) - set(FAULT_LABEL_MAP.keys())
        if unknown_labels:
            logger.warning(
                "[DatasetLoader] Nhãn không xác định (sẽ ánh xạ → NONE=0): %s",
                unknown_labels,
            )
        self._phi: np.ndarray = np.array(
            [FAULT_LABEL_MAP.get(str(lbl).strip(), 0) for lbl in df["fault_label"]],
            dtype=np.int32,
        )

        # Duration (hỗ trợ cả cột 'duration' lẫn 'duration_seconds')
        if "duration" in df.columns:
            self._durations: np.ndarray = (
                df["duration"].fillna(0.0).values.astype(np.float32)
            )
        elif "duration_seconds" in df.columns:
            self._durations = (
                df["duration_seconds"].fillna(0.0).values.astype(np.float32)
            )
        else:
            self._durations = np.zeros(len(df), dtype=np.float32)

        # Metadata (context cho Execution Engine)
        self._metadata: List[Dict] = []
        for _, row in df.iterrows():
            meta: Dict = {}
            for col in METADATA_COLUMNS:
                val = row.get(col, None)
                meta[col] = None if (pd.isna(val) or str(val).strip() in ("", "-1")) else val
            self._metadata.append(meta)

        self.n_samples: int = len(df)
        self.state_dim: int = len(STATE_COLUMNS)
        self.fault_labels: List[int] = self._phi.tolist()

        logger.info(
            "[DatasetLoader] Sẵn sàng: %d mẫu, %d chiều, chế độ='%s'.",
            self.n_samples,
            self.state_dim,
            self.mode,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """
        Đặt lại con trỏ đọc.
        - sequential: quay về index 0.
        - random_episode: shuffle toàn bộ chỉ số.
        """
        self._cursor = 0
        if self.mode == "random_episode":
            self._episode_indices = self._rng.permutation(self.n_samples)
            logger.debug("[DatasetLoader] reset() — đã shuffle %d index.", self.n_samples)
        else:
            self._episode_indices = None

    def get_sample(self) -> Tuple[np.ndarray, int, float, Dict]:
        """
        Trả về 1 mẫu tiếp theo.

        Returns
        -------
        state : np.ndarray, shape=(8,), dtype=float32
            Vector trạng thái s_t đã chuẩn hóa.
        phi_t : int
            Nhãn lỗi đã encode (0..6).
        duration : float
            Thời gian kéo dài lỗi δ_t (giây).
        metadata : dict
            {'target_dpid': ..., 'target_port': ..., 'error_cookie': ...}
        """
        if self._episode_indices is not None:
            # random_episode mode
            idx = int(self._episode_indices[self._cursor % self.n_samples])
        else:
            # sequential mode
            idx = self._cursor % self.n_samples

        self._cursor += 1
        return (
            self._states[idx].copy(),
            int(self._phi[idx]),
            float(self._durations[idx]),
            dict(self._metadata[idx]),
        )

    def peek_sample(self, offset: int = 0) -> Tuple[np.ndarray, int, float, Dict]:
        """
        Nhìn trước (không tiến con trỏ) tại offset relative từ cursor hiện tại.
        Dùng trong step() để lấy s_{t+1} mà không tiêu thụ thêm mẫu.
        """
        if self._episode_indices is not None:
            idx = int(self._episode_indices[(self._cursor + offset) % self.n_samples])
        else:
            idx = (self._cursor + offset) % self.n_samples
        return (
            self._states[idx].copy(),
            int(self._phi[idx]),
            float(self._durations[idx]),
            dict(self._metadata[idx]),
        )

    def inverse_transform(self, state: np.ndarray) -> np.ndarray:
        """Giải chuẩn hóa state vector (cho logging/debug)."""
        if self._scaler is not None:
            return self._scaler.inverse_transform(state.reshape(1, -1)).flatten().astype(np.float32)
        return state.copy().astype(np.float32)

    def transform(self, raw_state: np.ndarray) -> np.ndarray:
        """Chuẩn hóa raw state vector theo scaler đã fit."""
        if self._scaler is not None:
            return self._scaler.transform(raw_state.reshape(1, -1)).flatten().astype(np.float32)
        return raw_state.copy().astype(np.float32)

    @staticmethod
    def decode_fault_label(phi_t: int) -> str:
        """Chuyển đổi integer phi_t → tên chuỗi (cho logging)."""
        return INV_FAULT_LABEL_MAP.get(phi_t, f"UNKNOWN({phi_t})")

    def get_class_distribution(self) -> Dict[str, int]:
        """Thống kê phân bố nhãn lỗi trong dataset (kiểm tra tính đa dạng)."""
        dist: Dict[str, int] = {}
        for phi in self._phi:
            label = INV_FAULT_LABEL_MAP.get(int(phi), "UNKNOWN")
            dist[label] = dist.get(label, 0) + 1
        return dist

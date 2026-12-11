"""
sdn_gym_env.py — Module 3, Bước 3
=====================================
Custom Gymnasium Environment cho bài toán Tự phục hồi Mạng SDN.

Tuân thủ Gymnasium API (gymnasium >= 0.26):
  - observation_space : Box(shape=(8,), low=0.0, high=1.0, dtype=float32)
  - action_space      : Discrete(4)  — {0: No-op, 1: Reset ports, 2: Restart switch, 3: Bespoke self-heal}
  - reset(seed, options) → (obs, info)
  - step(action)         → (obs, reward, terminated, truncated, info)

Luồng bước thời gian:
  t=0        : reset() → s_0
  t=1        : step(a_0) → [thực thi a_0] → load s_1 từ dataset → tính r_0 → trả về
  ...
  t=T        : terminated=True khi hết episode_length hoặc dataset

Thiết kế Episode:
  episode_length xác định số bước tối đa mỗi tập huấn luyện.
  Nếu dataset cạn (wrap-around), môi trường tự động reset DatasetLoader.
  truncated=True khi đạt episode_length mà không có điều kiện kết thúc tự nhiên.
  terminated=True chỉ khi toàn bộ dataset đã được duyệt (chế độ sequential) — 
  trong thực tế, stable-baselines3 sẽ gọi reset() sau mỗi episode kết thúc.

Tham chiếu: Model_Research_and_Implementation_Plan.md §4 (Module 3), §6, §7 (Pseudocode 2)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np

try:
    import gymnasium as gym
    from gymnasium import spaces
    GYM_API = "gymnasium"
except ImportError:
    import gym
    from gym import spaces
    GYM_API = "gym"

from ai_engine.environment.dataset_loader import (
    FAULT_LABEL_MAP,
    DatasetLoader,
    STATE_COLUMNS,
)
from ai_engine.environment.reward_calculator import EFFECTIVE_ACTIONS, RewardCalculator

logger = logging.getLogger(__name__)

# Chiều số liệu state vector
STATE_DIM: int = 8
# Số action rời rạc
N_ACTIONS: int = 4
# Index cột p_down, f_err, f_disc trong STATE_COLUMNS
IDX_FERR: int = STATE_COLUMNS.index("ferr")    # index 4
IDX_FDISC: int = STATE_COLUMNS.index("fdisc")  # index 6
IDX_PDOWN: int = STATE_COLUMNS.index("pdown")  # index 7


class SDNGymEnv(gym.Env):
    """
    Custom Gymnasium Environment cho Tự phục hồi Mạng SDN.

    Parameters
    ----------
    dataset_csv : str | Path
        Đường dẫn đến sdn_telemetry_dataset.csv.
    episode_length : int
        Số bước tối đa mỗi tập huấn luyện. Mặc định 200.
    mode : str
        'sequential' hoặc 'random_episode' (xem DatasetLoader).
    normalize : bool
        Chuẩn hóa state vector với MinMaxScaler.
    seed : int | None
        Seed RNG cho DatasetLoader.
    reward_clip : float | None
        Clip phần thưởng (None = không clip).
    render_mode : str | None
        Không có render thực sự; giữ để tương thích API.

    Attributes
    ----------
    observation_space : gym.spaces.Box
        Shape (8,), dtype float32, range [0, 1] (sau normalize).
    action_space : gym.spaces.Discrete
        4 actions: {0, 1, 2, 3}.
    """

    metadata = {"render_modes": []}

    def __init__(
        self,
        dataset_csv: str | Path = "data/sdn_telemetry_dataset.csv",
        episode_length: int = 200,
        mode: str = "sequential",
        normalize: bool = True,
        seed: Optional[int] = 42,
        reward_clip: Optional[float] = None,
        render_mode: Optional[str] = None,
    ) -> None:
        super().__init__()

        self.render_mode = render_mode
        self.episode_length = episode_length

        # --- Observation & Action spaces ---
        self.observation_space = spaces.Box(
            low=0.0,
            high=1.0,
            shape=(STATE_DIM,),
            dtype=np.float32,
        )
        self.action_space = spaces.Discrete(N_ACTIONS)

        # --- DatasetLoader ---
        self._loader = DatasetLoader(
            csv_path=dataset_csv,
            normalize=normalize,
            mode=mode,
            seed=seed,
        )

        # --- RewardCalculator ---
        self._reward_calc = RewardCalculator(clip_reward=reward_clip)

        # --- Episode state ---
        self._step_count: int = 0
        self._current_obs: np.ndarray = np.zeros(STATE_DIM, dtype=np.float32)
        self._current_phi: int = FAULT_LABEL_MAP["NONE"]
        self._current_csv_phi: int = FAULT_LABEL_MAP["NONE"]
        self._current_duration: float = 0.0
        self._current_metadata: Dict = {}
        self._is_healed: bool = False

        # --- Logging & introspection ---
        self._episode_rewards: list = []
        self._total_episodes: int = 0

        logger.info(
            "[SDNGymEnv] Khởi tạo thành công.\n"
            "  Dataset : %s (%d mẫu)\n"
            "  Mode    : %s | Episode length: %d\n"
            "  Obs dim : %d | Actions: %d\n"
            "  API     : %s",
            Path(dataset_csv).name,
            self._loader.n_samples,
            mode,
            episode_length,
            STATE_DIM,
            N_ACTIONS,
            GYM_API,
        )

        # Log phân bố nhãn để verify tính đa dạng dataset
        dist = self._loader.get_class_distribution()
        logger.info("[SDNGymEnv] Phân bố nhãn dataset: %s", dist)

    # ------------------------------------------------------------------
    # Gymnasium API — reset()
    # ------------------------------------------------------------------

    def reset(
        self,
        *,
        seed: Optional[int] = None,
        options: Optional[Dict[str, Any]] = None,
    ) -> Tuple[np.ndarray, Dict]:
        """
        Đặt lại môi trường về đầu tập mới.

        Returns
        -------
        observation : np.ndarray, shape=(8,)
            Trạng thái quan sát đầu tiên s_0.
        info : dict
            {'phi_t': int, 'fault_label': str, 'duration': float, 'metadata': dict}
        """
        super().reset(seed=seed)

        # Reset DatasetLoader (shuffle nếu random_episode)
        self._loader.reset()
        self._step_count = 0
        self._total_episodes += 1
        self._is_healed = False

        # Lấy mẫu đầu tiên
        obs, phi, duration, metadata = self._loader.get_sample()
        self._current_obs = obs
        self._current_phi = phi
        self._current_csv_phi = phi
        self._current_duration = duration
        self._current_metadata = metadata
        self._is_healed = False

        self._episode_rewards = []

        info = self._build_info(phi, duration, metadata)
        logger.debug(
            "[SDNGymEnv] reset() — Episode %d | s_0 φ=%s",
            self._total_episodes,
            DatasetLoader.decode_fault_label(phi),
        )
        return obs.copy(), info

    # ------------------------------------------------------------------
    # Gymnasium API — step()
    # ------------------------------------------------------------------

    def step(
        self, action: int
    ) -> Tuple[np.ndarray, float, bool, bool, Dict]:
        """
        Thực hiện 1 bước thời gian.

        Pseudocode (Algorithm 2 trong kế hoạch):
          1. Thực thi action a_t (stub — trong env dựa CSV, không gọi live SDN).
          2. Chuyển sang trạng thái kế tiếp s_{t+1} từ DatasetLoader.
          3. Tính r_t dựa trên (φ_{t+1}, a_t, p_down_{t+1}, f_err_{t+1}, δ_{t+1}).
          4. Kiểm tra điều kiện kết thúc episode.
          5. Trả về (s_{t+1}, r_t, terminated, truncated, info).

        Parameters
        ----------
        action : int
            Hành động a_t ∈ {0, 1, 2, 3}.

        Returns
        -------
        obs : np.ndarray, shape=(8,)
            Trạng thái kế tiếp s_{t+1}.
        reward : float
            Phần thưởng r_t.
        terminated : bool
            True nếu tập kết thúc tự nhiên (dataset hết).
        truncated : bool
            True nếu đạt episode_length.
        info : dict
            Thông tin debug & introspection.
        """
        assert self.action_space.contains(action), f"Action {action} không hợp lệ."

        # ---- Bước 1: Log hành động (stub execution) ----
        self._log_action_execution(action, self._current_phi)

        # Lưu lại thông tin bước t hiện tại (nơi action được thực thi)
        step_phi = self._current_phi
        step_duration = self._current_duration
        step_metadata = self._current_metadata

        # Trạng thái hiện tại self._current_obs (đã normalize) -> inverse transform để lấy raw p_down, f_err
        raw_current = self._loader.inverse_transform(self._current_obs)
        p_down_raw = float(raw_current[IDX_PDOWN])
        f_err_raw = float(raw_current[IDX_FERR])

        # ---- Động học mô phỏng Closed-loop Transition Dynamics ----
        is_fault = (step_phi != FAULT_LABEL_MAP["NONE"])
        effective_acts = EFFECTIVE_ACTIONS.get(step_phi, {0})
        is_effective = (int(action) in effective_acts)

        recovery_occurred = False
        if is_fault:
            if is_effective:
                # Hành động khôi phục thành công!
                self._is_healed = True
                recovery_occurred = True
            else:
                # Không khôi phục được, sự cố tiếp tục kéo dài
                self._current_duration += 10.0

        # ---- Bước 2: Tính phần thưởng r_t dựa trên trạng thái s_t HIỆN TẠI ----
        reward = self._reward_calc.compute(
            phi_next=step_phi,
            action=int(action),
            p_down=p_down_raw,
            f_err=f_err_raw,
            duration=step_duration,
        )
        self._episode_rewards.append(reward)

        # ---- Bước 3: Lấy trạng thái kế tiếp s_{t+1} từ dataset ----
        next_obs, next_csv_phi, next_duration, next_metadata = self._loader.get_sample()
        self._step_count += 1

        # Nhận diện ranh giới kịch bản sự cố từ dữ liệu CSV gốc
        if next_csv_phi != self._current_csv_phi:
            self._is_healed = False
            self._current_csv_phi = next_csv_phi

        if self._is_healed:
            # Mạng đã được Agent sửa lành: duy trì trạng thái bình thường (pdown=0, ferr=0, fdisc=0)
            next_phi = FAULT_LABEL_MAP["NONE"]
            next_duration = 0.0
            raw_next = self._loader.inverse_transform(next_obs)
            raw_next[IDX_PDOWN] = 0.0
            raw_next[IDX_FERR] = 0.0
            raw_next[IDX_FDISC] = 0.0
            next_obs = self._loader.transform(raw_next)
        elif is_fault and not is_effective:
            # Nếu chưa sửa được lỗi, tiếp tục duy trì lỗi ở bước sau
            next_phi = next_csv_phi
            raw_next = self._loader.inverse_transform(next_obs)
            if raw_next[IDX_PDOWN] == 0.0 and p_down_raw > 0.0:
                raw_next[IDX_PDOWN] = p_down_raw
            next_obs = self._loader.transform(raw_next)
            next_duration = self._current_duration
        else:
            next_phi = next_csv_phi

        # ---- Bước 4: Kiểm tra kết thúc ----
        terminated: bool = False
        truncated: bool = self._step_count >= self.episode_length

        # ---- Cập nhật trạng thái nội tại sang t+1 ----
        self._current_obs = next_obs
        self._current_phi = next_phi
        self._current_duration = next_duration
        self._current_metadata = next_metadata

        info = self._build_info(step_phi, step_duration, step_metadata)
        info.update(
            {
                "action": int(action),
                "reward": reward,
                "step": self._step_count,
                "p_down_raw": p_down_raw,
                "f_err_raw": f_err_raw,
                "next_phi": next_phi,
                "recovery_success": recovery_occurred,
                "is_fault": is_fault,
                "is_healed": self._is_healed,
            }
        )

        logger.debug(
            "[SDNGymEnv] step %d | a=%d | φ=%s | r=%.3f | trunc=%s",
            self._step_count,
            action,
            DatasetLoader.decode_fault_label(step_phi),
            reward,
            truncated,
        )
        return next_obs.copy(), reward, terminated, truncated, info

    # ------------------------------------------------------------------
    # Gymnasium API — render() / close()
    # ------------------------------------------------------------------

    def render(self) -> None:
        """Không có render trực quan; in tóm tắt episode hiện tại."""
        ep_reward = sum(self._episode_rewards)
        print(
            f"[SDNGymEnv] Episode {self._total_episodes} | "
            f"Step {self._step_count}/{self.episode_length} | "
            f"Cumulative reward: {ep_reward:.2f}"
        )

    def close(self) -> None:
        logger.info(
            "[SDNGymEnv] close() — Tổng số episode: %d.", self._total_episodes
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_info(
        self, phi: int, duration: float, metadata: Dict
    ) -> Dict[str, Any]:
        return {
            "phi_t": phi,
            "fault_label": DatasetLoader.decode_fault_label(phi),
            "duration": duration,
            "metadata": metadata,
            "episode_num": self._total_episodes,
        }

    def _log_action_execution(self, action: int, current_phi: int) -> None:
        """
        Ghi log mô tả hành động (trong môi trường CSV-based,
        không gọi Faucet thực sự — stub cho huấn luyện offline).
        
        Khi triển khai live (online), đây là nơi gọi:
          action=1 → faucet_controller.reset_affected_ports(metadata)
          action=2 → faucet_controller.restart_affected_switch(metadata)
          action=3 → faucet_controller.trigger_bespoke_self_heal(metadata)
        """
        action_names = {
            0: "No-op (giữ nguyên)",
            1: "Reset ports",
            2: "Restart switch",
            3: "Bespoke self-heal",
        }
        logger.debug(
            "[SDNGymEnv] Thực thi: '%s' | Trạng thái hiện tại φ='%s'",
            action_names.get(action, "?"),
            DatasetLoader.decode_fault_label(current_phi),
        )

    # ------------------------------------------------------------------
    # Introspection helpers (dùng cho evaluate.py)
    # ------------------------------------------------------------------

    @property
    def episode_reward_sum(self) -> float:
        """Tổng thưởng episode hiện tại."""
        return float(sum(self._episode_rewards))

    @property
    def current_fault_label(self) -> str:
        """Nhãn lỗi hiện tại (chuỗi)."""
        return DatasetLoader.decode_fault_label(self._current_phi)

    def get_reward_stats(self) -> Dict[str, float]:
        """Thống kê phần thưởng episode hiện tại."""
        if not self._episode_rewards:
            return {}
        arr = np.array(self._episode_rewards)
        return {
            "mean": float(np.mean(arr)),
            "std": float(np.std(arr)),
            "min": float(np.min(arr)),
            "max": float(np.max(arr)),
            "sum": float(np.sum(arr)),
            "n_steps": len(arr),
        }

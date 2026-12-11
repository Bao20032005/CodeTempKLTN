"""
train.py — Giai Đoạn 3: Huấn Luyện PPO Agent (10,000 Timesteps)
==================================================================
Huấn luyện PPO Agent (stable-baselines3) trên Custom SDN Gym Environment.

Kiến trúc MLP Policy (§Bước 3):
  s_t ∈ ℝ^8 → Dense(64, tanh) → Dense(64, tanh) → Dense(4, linear) → Softmax → a_t

Hyperparameters (§Giai Đoạn 3 & Vòng Lặp Huấn Luyện):
  policy        = "MlpPolicy"  (64 × 64 hidden units, tanh activation)
  learning_rate = 2.5e-4       (Adam optimizer)
  clip_range    = 0.35         (ε trong L^CLIP: clip(r_t, 0.65, 1.35))
  n_steps       = 2048         (rollout buffer — thu thập trước khi update)
  batch_size    = 64           (mini-batch cho 10 epochs update)
  n_epochs      = 10
  gamma         = 0.99         (discount factor)
  gae_lambda    = 0.95         (GAE advantage estimation)
  ent_coef      = 0.01         (c₂ — entropy bonus L^ENT)
  vf_coef       = 0.5          (c₁ — value function loss L^VF)
  max_grad_norm = 0.5

Hàm mục tiêu:
  L(θ) = L^CLIP(θ) − c₁·L^VF(θ) + c₂·L^ENT(θ)

KPI Nghiệm thu:
  ep_rew_mean  ≥ 1,550
  ep_len_mean  ≥ 2,200 bước
  approx_kl    < 0.02 ổn định

FIX từ kế hoạch: Dùng hyperparams.get() thay vì hyperparams.pop()
                 Thêm policy_kwargs=dict(net_arch=[64, 64]) explicit

Cách sử dụng:
  python -m ai_engine.ppo_agent.train --csv data/sdn_telemetry_dataset.csv --steps 10000
  python -m ai_engine.ppo_agent.train --steps 50000 --ep-len 200 --seed 42
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Optional

# Fix Windows console UTF-8 encoding
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import numpy as np

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Hyperparameters theo §Giai Đoạn 3 (PPO_Implementation_Plan.md)
# ---------------------------------------------------------------------------
DEFAULT_HYPERPARAMS: dict = {
    "policy": "MlpPolicy",
    "learning_rate": 2.5e-4,       # Adam lr
    "clip_range": 0.35,            # ε_clip = 0.35 → clip(r, 0.65, 1.35)
    "n_steps": 2048,               # Rollout buffer size
    "batch_size": 64,              # Mini-batch cho 10 epochs
    "n_epochs": 10,
    "gamma": 0.99,                 # Discount factor γ
    "gae_lambda": 0.95,            # GAE λ
    "ent_coef": 0.04,              # Giải pháp 1: tăng entropy bonus c₂ từ 0.01 lên 0.04 chống premature collapse
    "vf_coef": 0.5,                # c₁: Value function coefficient
    "max_grad_norm": 0.5,
    "normalize_advantage": True,   # Giải pháp 1: chuẩn hóa advantage để cân bằng gradient giữa fault và NONE
    "verbose": 1,
}

# Explicit MLP architecture [64, 64] tanh (§Bước 3 / §Vòng Lặp)
DEFAULT_POLICY_KWARGS: dict = {
    "net_arch": [64, 64],          # 2 hidden layers, 64 units mỗi lớp
    # activation_fn mặc định của SB3 MlpPolicy là tanh — đúng spec
}

DEFAULT_TOTAL_TIMESTEPS: int = 10_000
DEFAULT_EPISODE_LENGTH: int = 2200
DEFAULT_MODEL_SAVE_PATH: str = "data/models/ppo_sdn_base_model"
DEFAULT_TENSORBOARD_LOG: str = "data/models/ppo_sdn_tensorboard"


class PPOTrainer:
    """
    Giai Đoạn 3: Huấn Luyện PPO Agent trên SDNGymEnv.

    Pipeline:
      1. Build SDNGymEnv từ dataset CSV.
      2. Build PPO(MlpPolicy, env, clip_range=0.35, lr=2.5e-4, ...).
         - policy_kwargs = {'net_arch': [64, 64]} để explicit.
         - Dùng hyperparams.get() KHÔNG dùng .pop() (fix từ kế hoạch).
      3. model.learn(total_timesteps, tb_log_name="PPO_SDN_Base").
      4. Lưu model → data/models/ppo_sdn_base_model.zip.

    Parameters
    ----------
    dataset_csv : str | Path
        Đường dẫn sdn_telemetry_dataset.csv.
    total_timesteps : int
        Tổng số timestep huấn luyện. Mặc định 10,000.
    model_save_path : str
        Nơi lưu model (không cần .zip — SB3 tự thêm).
    tensorboard_log : str
        Thư mục log TensorBoard.
    episode_length : int
        Độ dài episode Gym environment.
    hyperparams : dict | None
        Override DEFAULT_HYPERPARAMS. Nếu None dùng mặc định.
    policy_kwargs : dict | None
        Override DEFAULT_POLICY_KWARGS (net_arch, activation_fn).
    seed : int
        Seed reproducibility.
    """

    def __init__(
        self,
        dataset_csv: str | Path = "data/sdn_telemetry_dataset.csv",
        total_timesteps: int = DEFAULT_TOTAL_TIMESTEPS,
        model_save_path: str = DEFAULT_MODEL_SAVE_PATH,
        tensorboard_log: str = DEFAULT_TENSORBOARD_LOG,
        episode_length: int = DEFAULT_EPISODE_LENGTH,
        hyperparams: Optional[dict] = None,
        policy_kwargs: Optional[dict] = None,
        seed: int = 42,
    ) -> None:
        self.dataset_csv = Path(dataset_csv)
        self.total_timesteps = total_timesteps
        self.model_save_path = str(model_save_path)
        self.tensorboard_log = str(tensorboard_log)
        self.episode_length = episode_length
        # Merge override — KHÔNG dùng dict.pop() tránh side-effect
        self.hyperparams: dict = {**DEFAULT_HYPERPARAMS, **(hyperparams or {})}
        self.policy_kwargs: dict = {**DEFAULT_POLICY_KWARGS, **(policy_kwargs or {})}
        self.seed = seed

        self._model = None
        self._env = None

        # Tạo thư mục output
        Path(model_save_path).parent.mkdir(parents=True, exist_ok=True)
        Path(tensorboard_log).mkdir(parents=True, exist_ok=True)

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    def _build_env(self):
        """Khởi tạo SDNGymEnv với dataset CSV."""
        from ai_engine.environment.sdn_gym_env import SDNGymEnv
        env = SDNGymEnv(
            dataset_csv=str(self.dataset_csv),
            episode_length=self.episode_length,
            mode="sequential",
            normalize=True,
            seed=self.seed,
        )
        return env

    def _build_model(self, env):
        """
        Khởi tạo PPO model.

        FIX: Dùng hyperparams.get("policy") thay vì hyperparams.pop("policy")
             để tránh xóa key và lỗi khi gọi train() nhiều lần.
        """
        try:
            from stable_baselines3 import PPO
        except ImportError:
            raise ImportError(
                "[PPOTrainer] stable-baselines3 chưa cài:\n"
                "  pip install stable-baselines3[extra] tensorboard"
            )

        # FIX: .get() thay vì .pop() — giữ nguyên hyperparams dict
        policy = self.hyperparams.get("policy", "MlpPolicy")

        # Tất cả params trừ "policy" và "verbose" (truyền riêng)
        ppo_kwargs = {
            k: v
            for k, v in self.hyperparams.items()
            if k not in ("policy", "verbose")
        }

        model = PPO(
            policy=policy,
            env=env,
            seed=self.seed,
            tensorboard_log=self.tensorboard_log,
            policy_kwargs=self.policy_kwargs,   # explicit [64,64] tanh
            verbose=self.hyperparams.get("verbose", 1),
            **ppo_kwargs,
        )

        # Log architecture để xác nhận
        logger.info(
            "[PPOTrainer] PPO model tạo thành công:\n"
            "  Policy    : %s\n"
            "  net_arch  : %s\n"
            "  LR        : %.2e | ε_clip: %.2f\n"
            "  n_steps   : %d | batch: %d | epochs: %d\n"
            "  γ: %.3f | GAE λ: %.3f | ent_coef: %.3f | vf_coef: %.3f",
            policy,
            self.policy_kwargs.get("net_arch", "default"),
            self.hyperparams["learning_rate"],
            self.hyperparams["clip_range"],
            self.hyperparams["n_steps"],
            self.hyperparams["batch_size"],
            self.hyperparams["n_epochs"],
            self.hyperparams["gamma"],
            self.hyperparams["gae_lambda"],
            self.hyperparams["ent_coef"],
            self.hyperparams["vf_coef"],
        )
        return model

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    def train(self) -> None:
        """
        Chạy toàn bộ pipeline Giai Đoạn 3:
          1. SDNGymEnv
          2. PPO(MlpPolicy)
          3. model.learn(total_timesteps)
          4. model.save(path)
        """
        logger.info(
            "[PPOTrainer] ═══ BẮT ĐẦU GIAI ĐOẠN 3: HUẤN LUYỆN PPO ═══\n"
            "  Dataset   : %s\n"
            "  Timesteps : %d\n"
            "  Episode L : %d\n"
            "  Seed      : %d",
            self.dataset_csv.name,
            self.total_timesteps,
            self.episode_length,
            self.seed,
        )

        t0 = time.time()

        # Bước 1: Môi trường
        self._env = self._build_env()
        logger.info("[PPOTrainer] ✅ SDNGymEnv sẵn sàng (%d mẫu).", self._env._loader.n_samples)

        # Bước 2: Model
        self._model = self._build_model(self._env)
        logger.info("[PPOTrainer] ✅ PPO Model khởi tạo.")

        # Bước 3: Huấn luyện
        self._model.learn(
            total_timesteps=self.total_timesteps,
            tb_log_name="PPO_SDN_Base",
            reset_num_timesteps=True,
        )
        elapsed = time.time() - t0
        logger.info(
            "[PPOTrainer] ✅ Huấn luyện hoàn thành: %d timesteps trong %.1fs.",
            self.total_timesteps,
            elapsed,
        )

        # Bước 4: Lưu model
        self._model.save(self.model_save_path)
        logger.info("[PPOTrainer] ✅ Model lưu → %s.zip", self.model_save_path)

        print(
            f"\n{'='*65}\n"
            f"  ✅ GIAI ĐOẠN 3 HOÀN THÀNH — PPO Training\n"
            f"  Timesteps  : {self.total_timesteps:,}\n"
            f"  Thời gian  : {elapsed:.1f}s\n"
            f"  Model      : {self.model_save_path}.zip\n"
            f"  TensorBoard: tensorboard --logdir {self.tensorboard_log}\n"
            f"\n  KPI cần đạt:\n"
            f"    rollout/ep_rew_mean ≥ 1,550\n"
            f"    rollout/ep_len_mean ≥ 2,200\n"
            f"    train/approx_kl    < 0.02\n"
            f"{'='*65}\n"
        )

    def load(self, model_path: Optional[str] = None) -> None:
        """Tải model đã huấn luyện từ file .zip."""
        try:
            from stable_baselines3 import PPO
        except ImportError:
            raise ImportError("[PPOTrainer] Cần cài stable-baselines3")

        path = model_path or self.model_save_path
        if self._env is None:
            self._env = self._build_env()
        self._model = PPO.load(path, env=self._env)
        logger.info("[PPOTrainer] Đã tải model từ: %s", path)

    @property
    def model(self):
        """Truy cập stable-baselines3 PPO model trực tiếp."""
        return self._model

    @property
    def env(self):
        """Truy cập SDNGymEnv."""
        return self._env


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args():
    parser = argparse.ArgumentParser(
        description="Giai Đoạn 3: Huấn luyện PPO Agent cho Tự phục hồi Mạng SDN"
    )
    parser.add_argument(
        "--csv",
        default="data/sdn_telemetry_dataset.csv",
        help="Đường dẫn tệp CSV telemetry",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=DEFAULT_TOTAL_TIMESTEPS,
        help="Tổng số timesteps (mặc định: 10,000)",
    )
    parser.add_argument(
        "--save",
        default=DEFAULT_MODEL_SAVE_PATH,
        help="Đường dẫn lưu model",
    )
    parser.add_argument(
        "--ep-len",
        type=int,
        default=DEFAULT_EPISODE_LENGTH,
        help="Độ dài episode (bước, mặc định 2200 theo Table 7 Makiyah et al.)",
    )
    parser.add_argument(
        "--ent-coef",
        type=float,
        default=0.04,
        help="Hệ số Entropy c2 chống premature collapse (mặc định: 0.04)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    print("\n" + "=" * 65)
    print("  GIAI ĐOẠN 3: HUẤN LUYỆN PPO AGENT")
    print("=" * 65)

    trainer = PPOTrainer(
        dataset_csv=args.csv,
        total_timesteps=args.steps,
        model_save_path=args.save,
        episode_length=args.ep_len,
        hyperparams={"ent_coef": args.ent_coef},
        seed=args.seed,
    )
    trainer.train()

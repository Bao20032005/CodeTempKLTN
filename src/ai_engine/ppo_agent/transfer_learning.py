"""
transfer_learning.py — Giai Đoạn 5: Transfer Learning sang Topology Lớn Hơn
=============================================================================
Fine-tune PPO Base Model sang Linear 8-switch và Fat-tree 16-switch topology.

Chiến lược (§Giai Đoạn 5):
  Phase 2a: Fine-tune Base → Linear  8-switch  (5,000 steps, lr=1e-4)
            KPI target: Episode Reward ≥ 1,442 (≤ 7%  suy giảm so với 1,550)
  Phase 2b: Fine-tune Base → Fat-tree 16-switch (5,000 steps, lr=1e-4)
            KPI target: Episode Reward ≥ 1,386 (≤ 12% suy giảm so với 1,550)

Nguyên tắc Transfer Learning:
  1. Load pre-trained weights từ ppo_sdn_base_model.zip
  2. Tạo SDNGymEnv mới với dataset topology mục tiêu
  3. PPO.load(base_model, env=new_env) — SB3 giữ nguyên policy weights
  4. Fine-tune 5,000 steps với lr=1e-4 (thấp hơn lr base 2.5e-4)
  5. Lưu model fine-tuned

Fallback: Nếu linear/fattree CSV chưa có, dùng base dataset với warning.
  (Trong lab CSV-based chưa có Mininet live, đây là hành vi bình thường)

Cách sử dụng:
  # Fine-tune cả 2 topology
  python -m ai_engine.ppo_agent.transfer_learning

  # Fine-tune chỉ linear
  python -m ai_engine.ppo_agent.transfer_learning --topology linear

  # Chỉ định CSV riêng
  python -m ai_engine.ppo_agent.transfer_learning \\
    --linear-csv data/sdn_telemetry_linear.csv \\
    --fattree-csv data/sdn_telemetry_fattree.csv
"""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
MODELS_DIR = Path("data/models")

# KPI nghiệm thu (§Giai Đoạn 5)
TL_KPI: dict = {
    "linear":  {"min_reward": 1_442, "max_drop_pct": 7.0},
    "fattree": {"min_reward": 1_386, "max_drop_pct": 12.0},
}

MODEL_NAMES: dict = {
    "base":    "ppo_sdn_base_model",
    "linear":  "ppo_sdn_linear_model",
    "fattree": "ppo_sdn_fattree_model",
}

# Fine-tune learning rate (nhỏ hơn base lr=2.5e-4)
FINE_TUNE_LR: float = 1e-4


class TransferLearner:
    """
    Giai Đoạn 5: Tinh chỉnh PPO Base Model sang topology mạng lớn hơn.

    Parameters
    ----------
    base_model_path : str | Path
        Đường dẫn model cơ sở (không cần .zip).
    base_dataset_csv : str | Path
        Dataset CSV của Base Topology (fallback nếu topology CSV chưa có).
    linear_dataset_csv : str | Path | None
        Dataset CSV của Linear 8-switch topology.
    fattree_dataset_csv : str | Path | None
        Dataset CSV của Fat-tree 16-switch topology.
    fine_tune_steps : int
        Số timesteps fine-tune mỗi topology. Mặc định 5,000.
    episode_length : int
    models_dir : str | Path
    """

    def __init__(
        self,
        base_model_path: str | Path = "data/models/ppo_sdn_base_model",
        base_dataset_csv: str | Path = "data/sdn_telemetry_dataset.csv",
        linear_dataset_csv: Optional[str | Path] = None,
        fattree_dataset_csv: Optional[str | Path] = None,
        fine_tune_steps: int = 5_000,
        episode_length: int = 200,
        models_dir: str | Path = "data/models",
    ) -> None:
        self.base_model_path    = Path(base_model_path)
        self.base_dataset_csv   = Path(base_dataset_csv)
        self.linear_dataset_csv = Path(linear_dataset_csv) if linear_dataset_csv else None
        self.fattree_dataset_csv= Path(fattree_dataset_csv) if fattree_dataset_csv else None
        self.fine_tune_steps    = fine_tune_steps
        self.episode_length     = episode_length
        self.models_dir         = Path(models_dir)
        self.models_dir.mkdir(parents=True, exist_ok=True)

    # -----------------------------------------------------------------------
    # Private helpers
    # -----------------------------------------------------------------------

    def _check_base_model(self) -> bool:
        """Kiểm tra base model tồn tại."""
        model_zip = Path(str(self.base_model_path) + ".zip")
        if not model_zip.exists():
            logger.error(
                "[TransferLearner] ❌ Base model không tìm thấy: %s\n"
                "  → Chạy Giai Đoạn 3 trước: python -m ai_engine.ppo_agent.train",
                model_zip,
            )
            return False
        logger.info("[TransferLearner] ✅ Base model tìm thấy: %s", model_zip)
        return True

    def _resolve_dataset(self, topology: str) -> Path:
        """
        Trả về đường dẫn dataset cho topology.
        Fallback về base dataset nếu topology CSV chưa có.
        """
        mapping = {
            "linear":  self.linear_dataset_csv,
            "fattree": self.fattree_dataset_csv,
        }
        candidate = mapping.get(topology)
        if candidate and candidate.exists():
            logger.info("[TransferLearner] ✅ Dataset %s: %s", topology, candidate.name)
            return candidate

        logger.warning(
            "[TransferLearner] ⚠️  Dataset '%s' topology chưa có (path=%s).\n"
            "  → Dùng base dataset làm fallback: %s\n"
            "  → Để kết quả chính xác, cần tạo dataset riêng bằng Mininet %s topology.",
            topology, candidate, self.base_dataset_csv.name, topology,
        )
        return self.base_dataset_csv

    def _make_env(self, dataset_csv: Path, seed: int = 0):
        """Khởi tạo SDNGymEnv với dataset CSV."""
        from ai_engine.environment.sdn_gym_env import SDNGymEnv
        return SDNGymEnv(
            dataset_csv=str(dataset_csv),
            episode_length=self.episode_length,
            mode="sequential",
            normalize=True,
            seed=seed,
        )

    def _load_ppo(self, model_path: Path, env):
        """Tải PPO model và gắn env mới."""
        try:
            from stable_baselines3 import PPO
        except ImportError:
            raise ImportError(
                "[TransferLearner] Cần cài stable-baselines3:\n"
                "  pip install stable-baselines3[extra]"
            )
        model = PPO.load(str(model_path), env=env)
        return model

    def _fine_tune(
        self,
        topology: str,
        source_model_path: Path,
        save_path: Path,
        tb_log_name: str,
    ) -> Optional[float]:
        """
        Pipeline fine-tune cho 1 topology.

        Luồng (§Giai Đoạn 5):
          1. Resolve dataset (topology CSV hoặc fallback base).
          2. Khởi tạo SDNGymEnv với dataset mới.
          3. PPO.load(source_model_path, env=new_env).
          4. Điều chỉnh lr = 1e-4 (thấp hơn base lr).
          5. model.learn(fine_tune_steps, reset_num_timesteps=False).
          6. model.save(save_path).

        Returns: reward trung bình ước lượng (None nếu không đo được)
        """
        dataset_csv = self._resolve_dataset(topology)
        kpi = TL_KPI.get(topology, {})

        logger.info(
            "[TransferLearner] ═══ Fine-tune → %s TOPOLOGY ═══\n"
            "  Source model : %s.zip\n"
            "  Dataset      : %s\n"
            "  Fine-tune    : %d steps | lr=%.2e\n"
            "  KPI target   : Episode Reward ≥ %d",
            topology.upper(),
            source_model_path,
            dataset_csv.name,
            self.fine_tune_steps,
            FINE_TUNE_LR,
            kpi.get("min_reward", "N/A"),
        )

        t0 = time.time()

        # Bước 2: Môi trường mới
        env = self._make_env(dataset_csv)

        # Bước 3: Load pre-trained weights
        model = self._load_ppo(source_model_path, env)
        logger.info("[TransferLearner] ✅ Pre-trained weights loaded.")

        # Bước 4: Điều chỉnh learning rate thấp hơn cho fine-tune
        model.learning_rate = FINE_TUNE_LR
        logger.info("[TransferLearner] Fine-tune lr = %.2e", FINE_TUNE_LR)

        # Bước 5: Fine-tune
        model.learn(
            total_timesteps=self.fine_tune_steps,
            tb_log_name=tb_log_name,
            reset_num_timesteps=False,  # Tiếp tục timestep counter từ base
        )
        elapsed = time.time() - t0

        # Bước 6: Lưu model
        model.save(str(save_path))
        logger.info("[TransferLearner] ✅ Model lưu → %s.zip", save_path)
        env.close()

        print(
            f"\n{'='*65}\n"
            f"  ✅ GIAI ĐOẠN 5 — Transfer Learning → {topology.upper()} DONE\n"
            f"  Fine-tune steps : {self.fine_tune_steps:,}\n"
            f"  Fine-tune lr    : {FINE_TUNE_LR:.2e}\n"
            f"  Thời gian       : {elapsed:.1f}s\n"
            f"  Model           : {save_path}.zip\n"
            f"  KPI target      : Ep.Reward ≥ {kpi.get('min_reward', 'N/A')}\n"
            f"                    (suy giảm ≤ {kpi.get('max_drop_pct','?')}% so với base 1,550)\n"
            f"{'='*65}\n"
        )
        return None

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    def fine_tune_linear(self) -> None:
        """Phase 2a: Fine-tune Base → Linear 8-switch topology."""
        if not self._check_base_model():
            return
        save_path = self.models_dir / MODEL_NAMES["linear"]
        self._fine_tune(
            topology="linear",
            source_model_path=self.base_model_path,
            save_path=save_path,
            tb_log_name="PPO_SDN_Linear_TL",
        )

    def fine_tune_fattree(self) -> None:
        """Phase 2b: Fine-tune Base → Fat-tree 16-switch topology."""
        if not self._check_base_model():
            return
        save_path = self.models_dir / MODEL_NAMES["fattree"]
        self._fine_tune(
            topology="fattree",
            source_model_path=self.base_model_path,
            save_path=save_path,
            tb_log_name="PPO_SDN_Fattree_TL",
        )

    def run_all(self) -> None:
        """Chạy Transfer Learning cả 2 topology."""
        logger.info("[TransferLearner] ═══ BẮT ĐẦU GIAI ĐOẠN 5: TRANSFER LEARNING ═══")
        self.fine_tune_linear()
        self.fine_tune_fattree()
        logger.info("[TransferLearner] ═══ GIAI ĐOẠN 5 HOÀN THÀNH ═══")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args():
    parser = argparse.ArgumentParser(
        description="Giai Đoạn 5: Transfer Learning PPO sang topology lớn hơn"
    )
    parser.add_argument("--base-model", default="data/models/ppo_sdn_base_model")
    parser.add_argument("--base-csv",   default="data/sdn_telemetry_dataset.csv")
    parser.add_argument("--linear-csv", default=None,
                        help="CSV của Linear 8-switch topology (nếu có)")
    parser.add_argument("--fattree-csv", default=None,
                        help="CSV của Fat-tree 16-switch topology (nếu có)")
    parser.add_argument("--steps",  type=int, default=5_000,
                        help="Số fine-tune timesteps (mặc định 5,000)")
    parser.add_argument("--ep-len", type=int, default=200)
    parser.add_argument(
        "--topology",
        choices=["linear", "fattree", "all"],
        default="all",
        help="Topology cần fine-tune",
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
    print("  GIAI ĐOẠN 5: TRANSFER LEARNING")
    print("=" * 65)

    learner = TransferLearner(
        base_model_path=args.base_model,
        base_dataset_csv=args.base_csv,
        linear_dataset_csv=args.linear_csv,
        fattree_dataset_csv=args.fattree_csv,
        fine_tune_steps=args.steps,
        episode_length=args.ep_len,
    )

    if args.topology == "linear":
        learner.fine_tune_linear()
    elif args.topology == "fattree":
        learner.fine_tune_fattree()
    else:
        learner.run_all()

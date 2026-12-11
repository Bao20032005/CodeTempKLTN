"""
evaluate.py — Giai Đoạn 4: Đánh Giá Định Lượng & So Sánh Baseline (Makiyah et al., 2026)
========================================================================================
Đánh giá định lượng PPO agent sau khi huấn luyện, xuất Bảng 6 (Table 6) và Bảng 8 (Table 8).

Nội dung đánh giá:
  1. Bảng 6 (Table 6): So sánh 3 phương pháp (No-Healing / Rule-Based / PPO_FH2) qua 5 KPIs:
     - Mean Recovery Time (T_recovery) [bước và giây: 1 bước = 10s telemetry]
     - Packet Loss Proxy (PL_proxy %) [tiêu chí <= 3.2%]
     - OpenFlow Error Rate (OF_error_rate) [tiêu chí <= 0.38 lỗi/bước]
     - Cumulative Episode Reward
     - Success Recovery Rate (SRR %) [tiêu chí >= 85%]
  2. Bảng 8 (Table 8): State-Conditional Policy Matrix — tỷ lệ chọn action cho từng loại lỗi:
     - NONE          -> action 0 (No-op)         [kỳ vọng ~91.2%, tiêu chuẩn > 85%]
     - PORT_FAULT    -> action 1 (Reset ports)   [kỳ vọng ~62.5%]
     - FLOW_ERROR    -> action 3 (Self-heal)     [kỳ vọng ~47.1%]
     - FAUCET_RELOAD -> action 2 (Restart switch)[kỳ vọng ~61.3%]

Chính sách Rule-Based (baseline):
  if p_down > 0  -> action 1 (Reset ports)
  elif f_err > 0 -> action 3 (Self-heal)
  elif f_disc > 0-> action 2 (Restart switch)
  else           -> action 0 (No-op)

Cách sử dụng:
  python -m ai_engine.ppo_agent.evaluate --model data/models/ppo_sdn_base_model
  python -m ai_engine.ppo_agent.evaluate --csv data/sdn_telemetry_dataset.csv \\
                                          --model data/models/ppo_sdn_base_model \\
                                          --episodes 50 --ep-len 200
"""

from __future__ import annotations

import argparse
import logging
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from ai_engine.environment.dataset_loader import (
    FAULT_LABEL_MAP,
    DatasetLoader,
    INV_FAULT_LABEL_MAP,
    STATE_COLUMNS,
)
from ai_engine.environment.sdn_gym_env import SDNGymEnv

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
IDX_PDOWN = STATE_COLUMNS.index("pdown")   # 7
IDX_FERR  = STATE_COLUMNS.index("ferr")    # 4
IDX_FDISC = STATE_COLUMNS.index("fdisc")   # 6

N_EPISODES_DEFAULT = 50   # 50 kịch bản đánh giá
TELEMETRY_INTERVAL_SEC = 10.0  # 1 bước = 10 giây polling telemetry

# KPI thresholds (Makiyah et al., 2026 Table 6 & Table 8)
KPI_NONE_ACTION0   = 0.85   # NONE -> action 0 > 85% (bài báo đạt 91.2%)
KPI_PORT_ACTION1   = 0.62   # PORT_FAULT -> action 1 > 62% (bài báo đạt 62.5%)
KPI_FLOW_ACTION3   = 0.47   # FLOW_ERROR -> action 3 > 47% (bài báo đạt 47.1%)
KPI_FAUCET_ACTION2 = 0.61   # FAUCET_RELOAD -> action 2 > 61% (bài báo đạt 61.3%)
KPI_PL_PROXY       = 3.2    # <= 3.2%
KPI_OF_ERROR       = 0.38   # <= 0.38 lỗi/bước
KPI_SRR            = 85.0   # >= 85%
KPI_T_RECOVERY_SEC = 26.0   # <= 26 giây (2.6 bước)


# ---------------------------------------------------------------------------
# Baseline Policies
# ---------------------------------------------------------------------------

def no_healing_policy(_obs: np.ndarray) -> int:
    """Baseline: luôn No-op (không can thiệp)."""
    return 0


def rule_based_policy(obs: np.ndarray, loader: DatasetLoader) -> int:
    """
    Rule-Based Reactive (baseline):
      p_down > 0  -> action 1
      f_err  > 0  -> action 3
      f_disc > 0  -> action 2
      else        -> action 0
    """
    raw = loader.inverse_transform(obs)
    p_down = float(raw[IDX_PDOWN])
    f_err  = float(raw[IDX_FERR])
    f_disc = float(raw[IDX_FDISC])
    if p_down > 0:
        return 1
    elif f_err > 0:
        return 3
    elif f_disc > 0:
        return 2
    return 0


# ---------------------------------------------------------------------------
# Episode Stats Tracker
# ---------------------------------------------------------------------------

class _EpisodeStats:
    """Theo dõi thống kê 1 episode."""

    def __init__(self):
        self.rewards: List[float] = []
        self.steps_with_fault: int = 0
        self.total_steps: int = 0
        self.f_err_total: float = 0.0
        self.recovery_successes: int = 0
        self.recovery_times: List[int] = []
        self._current_fault_duration: int = 0
        # State-Conditional: {fault_label: [action, action, ...]}
        self.action_by_fault: Dict[str, List[int]] = defaultdict(list)

    def update(
        self,
        reward: float,
        phi_t: int,
        p_down_raw: float,
        f_err_raw: float,
        action: int,
        recovery_success: bool = False,
        is_fault: bool = False,
    ) -> None:
        self.rewards.append(reward)
        self.total_steps += 1

        label = INV_FAULT_LABEL_MAP.get(phi_t, "UNKNOWN")
        self.action_by_fault[label].append(action)

        if is_fault or p_down_raw > 0:
            self.steps_with_fault += 1
            self._current_fault_duration += 1

        self.f_err_total += f_err_raw

        # Phục hồi thành công khi hành động khôi phục có hiệu lực trên sự cố
        if recovery_success:
            self.recovery_successes += 1
            if self._current_fault_duration > 0:
                self.recovery_times.append(self._current_fault_duration)
                self._current_fault_duration = 0
        elif not is_fault:
            self._current_fault_duration = 0

    @property
    def pl_proxy(self) -> float:
        """Packet Loss proxy (%)."""
        return (self.steps_with_fault / max(self.total_steps, 1)) * 100.0

    @property
    def of_error_rate(self) -> float:
        return self.f_err_total / max(self.total_steps, 1)

    @property
    def episode_reward(self) -> float:
        return float(sum(self.rewards))


# ---------------------------------------------------------------------------
# Evaluator
# ---------------------------------------------------------------------------

class SDNEvaluator:
    """
    Giai Đoạn 4: Đánh Giá định lượng 3 phương pháp phục hồi mạng SDN.
    """

    def __init__(
        self,
        dataset_csv: str | Path = "data/sdn_telemetry_dataset.csv",
        model_path: Optional[str | Path] = None,
        n_episodes: int = N_EPISODES_DEFAULT,
        episode_length: int = 200,
    ) -> None:
        self.dataset_csv = Path(dataset_csv)
        self.model_path = Path(model_path) if model_path else None
        self.n_episodes = n_episodes
        self.episode_length = episode_length

        self._results: Dict[str, List[dict]] = {
            "no_healing": [],
            "rule_based": [],
            "ppo_fh2": [],
        }
        self._action_by_fault: Dict[str, Dict[str, List[int]]] = {
            "no_healing": defaultdict(list),
            "rule_based": defaultdict(list),
            "ppo_fh2": defaultdict(list),
        }

    def _make_env(self, seed: int = 0) -> SDNGymEnv:
        return SDNGymEnv(
            dataset_csv=str(self.dataset_csv),
            episode_length=self.episode_length,
            mode="sequential",
            normalize=True,
            seed=seed,
        )

    def _run_episode(
        self,
        env: SDNGymEnv,
        policy_name: str,
        ppo_model=None,
    ) -> Tuple[dict, Dict[str, List[int]]]:
        """Chạy 1 episode. Trả về (stats_dict, action_by_fault)."""
        obs, info = env.reset()
        stats = _EpisodeStats()
        prev_phi = info["phi_t"]

        for _ in range(self.episode_length):
            if policy_name == "no_healing":
                action = no_healing_policy(obs)
            elif policy_name == "rule_based":
                action = rule_based_policy(obs, env._loader)
            elif policy_name == "ppo_fh2" and ppo_model is not None:
                action, _ = ppo_model.predict(obs, deterministic=True)
                action = int(action)
            else:
                action = 0

            obs, reward, terminated, truncated, info = env.step(action)

            stats.update(
                reward=reward,
                phi_t=info["phi_t"],
                p_down_raw=info.get("p_down_raw", 0.0),
                f_err_raw=info.get("f_err_raw", 0.0),
                action=action,
                recovery_success=info.get("recovery_success", False),
                is_fault=info.get("is_fault", False),
            )

            if terminated or truncated:
                break

        return {
            "episode_reward": stats.episode_reward,
            "pl_proxy": stats.pl_proxy,
            "of_error_rate": stats.of_error_rate,
            "n_steps": stats.total_steps,
            "recovery_successes": stats.recovery_successes,
            "recovery_times": stats.recovery_times,
            "steps_with_fault": stats.steps_with_fault,
        }, dict(stats.action_by_fault)

    def _run_method(
        self,
        policy_name: str,
        ppo_model=None,
    ) -> None:
        """Chạy n_episodes cho 1 phương pháp."""
        env = self._make_env()
        for ep in range(self.n_episodes):
            result, ab_fault = self._run_episode(env, policy_name, ppo_model)
            self._results[policy_name].append(result)
            for fault, actions in ab_fault.items():
                self._action_by_fault[policy_name][fault].extend(actions)
            if (ep + 1) % 10 == 0:
                logger.info(
                    "[Evaluator] %s — %d/%d episodes done",
                    policy_name, ep + 1, self.n_episodes,
                )
        env.close()

    def evaluate_no_healing(self) -> None:
        logger.info("[Evaluator] Đánh giá No-Healing Baseline (%d eps)...", self.n_episodes)
        self._run_method("no_healing")
        logger.info("[Evaluator] No-Healing DONE.")

    def evaluate_rule_based(self) -> None:
        logger.info("[Evaluator] Đánh giá Rule-Based Reactive (%d eps)...", self.n_episodes)
        self._run_method("rule_based")
        logger.info("[Evaluator] Rule-Based DONE.")

    def evaluate_ppo(self) -> None:
        """Đánh giá PPO_FH2 Model."""
        if self.model_path is None:
            logger.warning("[Evaluator] Không có model_path. Bỏ qua PPO eval.")
            return

        model_zip = Path(str(self.model_path) + ".zip")
        if not model_zip.exists():
            logger.warning(
                "[Evaluator] Model không tồn tại: %s\n"
                "  Chạy trước: python -m ai_engine.ppo_agent.train",
                model_zip,
            )
            return

        try:
            from stable_baselines3 import PPO
        except ImportError:
            logger.error("[Evaluator] stable-baselines3 chưa cài.")
            return

        logger.info("[Evaluator] Đánh giá PPO_FH2 (%d eps)...", self.n_episodes)
        env = self._make_env()
        model = PPO.load(str(self.model_path), env=env)
        self._run_method("ppo_fh2", ppo_model=model)
        env.close()
        logger.info("[Evaluator] PPO_FH2 DONE.")

    def run_all(self) -> None:
        """Chạy cả 3 phương pháp."""
        self.evaluate_no_healing()
        self.evaluate_rule_based()
        self.evaluate_ppo()

    def compute_summary(self, method: str) -> dict:
        data = self._results.get(method, [])
        if not data:
            return {}
        pl        = [r["pl_proxy"] for r in data]
        of_rate   = [r["of_error_rate"] for r in data]
        rewards   = [r["episode_reward"] for r in data]
        n_steps   = [r["n_steps"] for r in data]
        recoveries= [r["recovery_successes"] for r in data]
        all_rec_times = [t for r in data for t in r.get("recovery_times", [])]

        if all_rec_times:
            mean_rec_steps = float(np.mean(all_rec_times))
            std_rec_steps = float(np.std(all_rec_times))
        else:
            mean_rec_steps = float(np.mean(n_steps))  # Không phục hồi (No-healing)
            std_rec_steps = 0.0

        episodes_with_recovery = sum(1 for r in data if r["recovery_successes"] > 0)
        return {
            "method": method,
            "n_episodes": len(data),
            "t_recovery_steps_mean": mean_rec_steps,
            "t_recovery_steps_std": std_rec_steps,
            "t_recovery_sec_mean": mean_rec_steps * TELEMETRY_INTERVAL_SEC,
            "t_recovery_sec_std": std_rec_steps * TELEMETRY_INTERVAL_SEC,
            "pl_proxy_mean_%": float(np.mean(pl)),
            "pl_proxy_std_%": float(np.std(pl)),
            "of_error_rate_mean": float(np.mean(of_rate)),
            "of_error_rate_std": float(np.std(of_rate)),
            "episode_reward_mean": float(np.mean(rewards)),
            "episode_reward_std": float(np.std(rewards)),
            "avg_steps": float(np.mean(n_steps)),
            "srr_%": float(episodes_with_recovery / max(len(data), 1) * 100),
            "total_recoveries": int(sum(recoveries)),
        }

    # -----------------------------------------------------------------------
    # Bảng 8 (Table 8) — State-Conditional Policy Matrix
    # -----------------------------------------------------------------------

    def print_policy_matrix(self, method: str = "ppo_fh2") -> None:
        """In Bảng 8 (Table 8) theo Makiyah et al. (2026)."""
        ab = self._action_by_fault.get(method, {})
        if not ab:
            print(f"\n  (Chưa có dữ liệu cho '{method}')")
            return

        print("\n" + "=" * 98)
        print(f"  BẢNG 8 (TABLE 8) — MA TRẬN PHÂN BỐ HÀNH ĐỘNG THEO SỰ CỐ (STATE-CONDITIONAL POLICY) — {method.upper()}")
        print("=" * 98)
        print(
            f"  {'Sự cố (phi_t)':<16} | "
            f"{'a=0 (NO_OP)':<12} | "
            f"{'a=1 (PORTS)':<12} | "
            f"{'a=2 (SWITCH)':<13} | "
            f"{'a=3 (FLOW)':<11} | "
            f"{'Mẫu':<6} | "
            f"{'KPI Đối Chiếu'}"
        )
        print("  " + "-" * 94)

        target_faults = [
            ("NONE", 0, KPI_NONE_ACTION0, "91.2%"),
            ("PORT_FAULT", 1, KPI_PORT_ACTION1, "62.5%"),
            ("FLOW_ERROR", 3, KPI_FLOW_ACTION3, "47.1%"),
            ("LINK_FAULT", (1, 2), 0.75, "78.9% (a1:47.3% + a2:31.6%)"),
            ("FAUCET_RELOAD", 2, KPI_FAUCET_ACTION2, "61.3%"),
            ("SOFT_WARNING", 0, 0.70, "73.5%"),
            ("TEMP_WARNING", 0, 0.80, "84.1%"),
        ]

        for fault, primary_act, threshold, paper_benchmark in target_faults:
            actions = ab.get(fault, [])
            if not actions:
                continue
            n = len(actions)
            probs = {a: actions.count(a) / n for a in range(4)}

            kpi_status = ""
            if fault == "NONE":
                kpi_status = f"{'✅ PASS' if probs[0] >= threshold else '❌ FAIL'} (Target a0 > {threshold:.0%}, Bài báo: {paper_benchmark})"
            elif fault == "PORT_FAULT":
                kpi_status = f"{'✅ PASS' if probs[1] >= threshold else '❌ FAIL'} (Target a1 > {threshold:.0%}, Bài báo: {paper_benchmark})"
            elif fault == "FLOW_ERROR":
                kpi_status = f"{'✅ PASS' if probs[3] >= threshold else '❌ FAIL'} (Target a3 > {threshold:.0%}, Bài báo: {paper_benchmark})"
            elif fault == "FAUCET_RELOAD":
                kpi_status = f"{'✅ PASS' if probs[2] >= threshold else '❌ FAIL'} (Target a2 > {threshold:.0%}, Bài báo: {paper_benchmark})"
            elif fault == "LINK_FAULT":
                link_recovery_prob = probs[1] + probs[2]
                kpi_status = f"{'✅ PASS' if link_recovery_prob >= threshold else '❌ FAIL'} (Target a1+a2 > {threshold:.0%}: {link_recovery_prob:.1%}, Bài báo: {paper_benchmark})"
            elif fault == "SOFT_WARNING":
                kpi_status = f"{'✅ PASS' if probs[0] >= threshold else '❌ FAIL'} (Target a0 > {threshold:.0%}, Bài báo: {paper_benchmark})"
            elif fault == "TEMP_WARNING":
                kpi_status = f"{'✅ PASS' if probs[0] >= threshold else '❌ FAIL'} (Target a0 > {threshold:.0%}, Bài báo: {paper_benchmark})"
            else:
                kpi_status = "ℹ️ Tham khảo"

            print(
                f"  {fault:<16} | "
                f"{probs[0]:.1%}{'':>6} | "
                f"{probs[1]:.1%}{'':>6} | "
                f"{probs[2]:.1%}{'':>7} | "
                f"{probs[3]:.1%}{'':>5} | "
                f"{n:>5} | "
                f"{kpi_status}"
            )
        print("=" * 98)

    # -----------------------------------------------------------------------
    # Bảng 6 (Table 6) — Baseline Performance Comparison
    # -----------------------------------------------------------------------

    def print_comparison_table(self) -> None:
        """In Bảng 6 (Table 6) theo Makiyah et al. (2026)."""
        methods = ["no_healing", "rule_based", "ppo_fh2"]
        summaries = {m: self.compute_summary(m) for m in methods}

        print("\n" + "=" * 105)
        print("  BẢNG 6 (TABLE 6) — SO SÁNH HIỆU NĂNG VỚI CÁC PHƯƠNG PHÁP BASELINE (Makiyah et al., 2026)")
        print("=" * 105)
        header = (
            f"{'Phương pháp':<22} | "
            f"{'T_recovery (s)':<18} | "
            f"{'PL_proxy (%)':<14} | "
            f"{'OF_error_rate':<14} | "
            f"{'Ep.Reward':<12} | "
            f"{'SRR (%)':<8}"
        )
        print(header)
        print("-" * 105)

        label_map = {
            "no_healing": "No-Healing Baseline",
            "rule_based": "Rule-Based Reactive",
            "ppo_fh2":    "PPO_FH2 (Đề xuất)",
        }

        for method in methods:
            s = summaries.get(method, {})
            if not s:
                print(f"  {label_map[method]:<22} | {'N/A':>18} | {'N/A':>14} | {'N/A':>14} | {'N/A':>12} | {'N/A':>8}")
                continue
            
            t_rec_str = f"{s['t_recovery_sec_mean']:.1f}s (±{s['t_recovery_sec_std']:.1f})"
            if method == "no_healing":
                t_rec_str = "Không phục hồi"

            print(
                f"  {label_map[method]:<22} | "
                f"{t_rec_str:>18} | "
                f"{s['pl_proxy_mean_%']:>12.2f}% | "
                f"{s['of_error_rate_mean']:>14.4f} | "
                f"{s['episode_reward_mean']:>12.1f} | "
                f"{s['srr_%']:>7.1f}%"
            )

        print("=" * 105)

        ppo_s = summaries.get("ppo_fh2", {})
        print("\n  🎯 NGHIỆM THU ĐỐI CHIẾU VỚI BÀI BÁO (Makiyah et al., 2026 Table 6):")
        if ppo_s:
            pl  = ppo_s["pl_proxy_mean_%"]
            of  = ppo_s["of_error_rate_mean"]
            srr = ppo_s["srr_%"]
            trec = ppo_s["t_recovery_sec_mean"]
            print(f"  1. Thời gian phục hồi (T_rec)  <= {KPI_T_RECOVERY_SEC:.1f}s  : {trec:.1f}s   -> {'✅ ĐẠT' if trec <= KPI_T_RECOVERY_SEC else '⚠️ CẦN TỐI ƯU'}")
            print(f"  2. Tỷ lệ mất gói (PL_proxy)    <= {KPI_PL_PROXY}%  : {pl:.2f}%   -> {'✅ ĐẠT' if pl <= KPI_PL_PROXY else '⚠️ CẦN TỐI ƯU'}")
            print(f"  3. Tỷ lệ lỗi OF (OF_error)     <= {KPI_OF_ERROR}  : {of:.4f} -> {'✅ ĐẠT' if of <= KPI_OF_ERROR else '⚠️ CẦN TỐI ƯU'}")
            print(f"  4. Tỷ lệ thành công (SRR)      >= {KPI_SRR}%  : {srr:.1f}%   -> {'✅ ĐẠT' if srr >= KPI_SRR else '⚠️ CẦN TỐI ƯU'}")
        else:
            print("  (Chưa có kết quả PPO — chạy huấn luyện trước: python -m ai_engine.ppo_agent.train)")
        print()

        self.print_policy_matrix("ppo_fh2")
        print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args():
    parser = argparse.ArgumentParser(
        description="Giai Đoạn 4: Đánh giá hiệu năng và xuất Bảng 6 & Bảng 8 theo Makiyah et al. (2026)"
    )
    parser.add_argument("--csv", default="data/sdn_telemetry_dataset.csv")
    parser.add_argument(
        "--model",
        default="data/models/ppo_sdn_base_model",
        help="Path model PPO (không cần .zip)",
    )
    parser.add_argument("--episodes", type=int, default=N_EPISODES_DEFAULT)
    parser.add_argument("--ep-len", type=int, default=200)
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

    print("\n" + "=" * 70)
    print("  GIAI ĐOẠN 4: ĐÁNH GIÁ ĐỊNH LƯỢNG — XUẤT BẢNG 6 & BẢNG 8 (Makiyah et al.)")
    print("=" * 70)

    evaluator = SDNEvaluator(
        dataset_csv=args.csv,
        model_path=args.model,
        n_episodes=args.episodes,
        episode_length=args.ep_len,
    )
    evaluator.run_all()
    evaluator.print_comparison_table()

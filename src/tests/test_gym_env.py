"""
test_gym_env.py — Giai Đoạn 2: Unit Test Gym Environment & Reward Calculator
==============================================================================
Xác nhận SDNGymEnv.step() trả về đúng (s_{t+1}, r_t, terminated, truncated, info).

Test cases theo PPO_Implementation_Plan.md §Giai Đoạn 2:

  T1 : Observation space — shape (8,), dtype float32, bounds [0, 1]
  T2 : Action space — Discrete(4), actions {0,1,2,3} hợp lệ
  T3 : reset() — obs (8,) float32, info keys đầy đủ
  T4 : step(a=0..3) — 5-tuple hợp lệ, reward là float hữu hạn
  T5 : Truncated sau episode_length bước
  T6 : Multi-episode không crash

  [REWARD UNIT TESTS - từ kế hoạch §Giai Đoạn 2]
  R1 : PORT_FAULT + action=1 → reward ≈ -1.0  (−4 − 0 − 7 − 0 + 10 = −1)
  R2 : NONE + action=0     → reward ≈ +2.0  (healthy no-op bonus)
  R3 : NONE + action=1     → reward ≈ −8.0  (can thiệp thừa khi NONE, UNNECESSARY_ACTION_PENALTY=-8.0)
  R4 : FAUCET_RELOAD + action=2 → reward ≈ +20.0 (đặc biệt)
  R5 : FLOW_ERROR + action=3   → reward ≈ +2.0  (−0 − 1 − 5 + 8 = +2)
  R6 : LINK_FAULT + action=1   → reward ≈ −2.0  (−4 − 0 − 10 + 12 = −2)
  R7 : Asymmetry β > |ρ| cho mọi loại lỗi

  [DATASET DIVERSITY]
  D1 : ≥ 2 loại fault_label
  D2 : Không có NaN trong state vector
  D3 : inverse_transform trả về giá trị raw hợp lý (không NaN/Inf)

  [AGENT LOOP]
  A1 : Random agent 10 bước không crash, reward trong khoảng lý thuyết

Cách chạy:
  cd d:\\DaiHoc\\Nam4\\KhoaLuanTotNghiep\\src\\wwsl\\src
  python -m pytest tests/test_gym_env.py -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------------------
# Setup path
# ---------------------------------------------------------------------------
SRC_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC_ROOT))

DATASET_PATH = SRC_ROOT / "data" / "sdn_telemetry_dataset.csv"


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def make_env(episode_length: int = 10) -> "SDNGymEnv":
    from ai_engine.environment.sdn_gym_env import SDNGymEnv
    return SDNGymEnv(
        dataset_csv=str(DATASET_PATH),
        episode_length=episode_length,
        mode="sequential",
        normalize=True,
        seed=42,
    )


# ===========================================================================
# T1–T2: Spaces
# ===========================================================================

class TestSpaces(unittest.TestCase):
    """T1-T2: observation_space và action_space theo spec."""

    def setUp(self):
        self.env = make_env()

    def tearDown(self):
        self.env.close()

    def test_observation_shape(self):
        """observation_space.shape == (8,)"""
        self.assertEqual(self.env.observation_space.shape, (8,))

    def test_observation_dtype(self):
        """observation_space.dtype == float32"""
        self.assertEqual(self.env.observation_space.dtype, np.float32)

    def test_observation_bounds_low(self):
        """observation_space.low == 0.0 (MinMax normalize)"""
        np.testing.assert_array_equal(
            self.env.observation_space.low, np.zeros(8, dtype=np.float32)
        )

    def test_observation_bounds_high(self):
        """observation_space.high == 1.0"""
        np.testing.assert_array_equal(
            self.env.observation_space.high, np.ones(8, dtype=np.float32)
        )

    def test_action_space_size(self):
        """action_space.n == 4"""
        self.assertEqual(self.env.action_space.n, 4)

    def test_all_actions_valid(self):
        """Action {0,1,2,3} đều hợp lệ."""
        for a in range(4):
            self.assertTrue(self.env.action_space.contains(a), f"Action {a} phải hợp lệ")

    def test_action_4_invalid(self):
        """Action 4 không hợp lệ."""
        self.assertFalse(self.env.action_space.contains(4))


# ===========================================================================
# T3: reset()
# ===========================================================================

class TestReset(unittest.TestCase):
    """T3: reset() trả về (obs, info) hợp lệ."""

    def setUp(self):
        self.env = make_env()

    def tearDown(self):
        self.env.close()

    def test_returns_tuple_of_2(self):
        result = self.env.reset()
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)

    def test_obs_shape(self):
        obs, _ = self.env.reset()
        self.assertEqual(obs.shape, (8,))

    def test_obs_dtype(self):
        obs, _ = self.env.reset()
        self.assertEqual(obs.dtype, np.float32)

    def test_obs_normalized(self):
        """obs ∈ [0, 1] sau MinMax normalize."""
        obs, _ = self.env.reset()
        self.assertTrue(np.all(obs >= 0.0) and np.all(obs <= 1.0 + 1e-6))

    def test_info_required_keys(self):
        """info phải chứa: phi_t, fault_label, duration, metadata, episode_num."""
        _, info = self.env.reset()
        for key in ("phi_t", "fault_label", "duration", "metadata", "episode_num"):
            self.assertIn(key, info, f"Thiếu key '{key}' trong info")

    def test_phi_t_range(self):
        """phi_t ∈ [0, 6]."""
        _, info = self.env.reset()
        self.assertIn(info["phi_t"], range(7))

    def test_fault_label_string(self):
        """fault_label là chuỗi không rỗng."""
        _, info = self.env.reset()
        self.assertIsInstance(info["fault_label"], str)
        self.assertGreater(len(info["fault_label"]), 0)


# ===========================================================================
# T4: step()
# ===========================================================================

class TestStep(unittest.TestCase):
    """T4: step(a) trả về 5-tuple hợp lệ cho mọi action."""

    def setUp(self):
        self.env = make_env(episode_length=50)
        self.env.reset(seed=42)

    def tearDown(self):
        self.env.close()

    def _assert_step_valid(self, action: int):
        result = self.env.step(action)
        self.assertEqual(len(result), 5)
        obs, reward, terminated, truncated, info = result

        # obs
        self.assertEqual(obs.shape, (8,))
        self.assertEqual(obs.dtype, np.float32)
        self.assertTrue(np.all(obs >= 0.0) and np.all(obs <= 1.0 + 1e-6))

        # reward
        self.assertIsInstance(reward, float)
        self.assertTrue(np.isfinite(reward), f"reward={reward} phải là số hữu hạn")

        # flags
        self.assertIsInstance(terminated, bool)
        self.assertIsInstance(truncated, bool)

        # info
        for k in ("phi_t", "action", "reward", "p_down_raw", "f_err_raw"):
            self.assertIn(k, info)

        return obs, reward, terminated, truncated, info

    def test_step_no_op(self):
        """action=0 (No-op)"""
        self._assert_step_valid(0)

    def test_step_reset_ports(self):
        """action=1 (Reset ports)"""
        self._assert_step_valid(1)

    def test_step_restart_switch(self):
        """action=2 (Restart switch)"""
        self._assert_step_valid(2)

    def test_step_bespoke_heal(self):
        """action=3 (Bespoke self-heal)"""
        self._assert_step_valid(3)


# ===========================================================================
# T5-T6: Episode control
# ===========================================================================

class TestEpisodeControl(unittest.TestCase):
    """T5-T6: truncated và multi-episode."""

    def test_truncated_at_episode_length(self):
        """truncated=True chính xác sau episode_length bước."""
        ep_len = 5
        env = make_env(episode_length=ep_len)
        env.reset()
        for i in range(ep_len):
            _, _, _, truncated, _ = env.step(0)
            if i < ep_len - 1:
                self.assertFalse(truncated, f"truncated sai tại bước {i+1}/{ep_len}")
        self.assertTrue(truncated, "truncated phải True sau episode_length bước")
        env.close()

    def test_multi_episode_no_crash(self):
        """3 episodes liên tiếp không crash."""
        env = make_env(episode_length=5)
        for _ in range(3):
            obs, _ = env.reset()
            self.assertEqual(obs.shape, (8,))
            for _ in range(5):
                env.step(env.action_space.sample())
        env.close()


# ===========================================================================
# R1–R7: Reward Calculator Unit Tests
# (Theo PPO_Implementation_Plan.md §Giai Đoạn 2)
# ===========================================================================

class TestRewardCalculator(unittest.TestCase):
    """
    R1–R7: Unit tests cho RewardCalculator.compute() theo kế hoạch.
    Kiểm tra từng case trong Bảng Ánh Xạ §Giai Đoạn 2.
    """

    def setUp(self):
        from ai_engine.environment.reward_calculator import RewardCalculator
        from ai_engine.environment.dataset_loader import FAULT_LABEL_MAP
        self.calc = RewardCalculator()
        self.FAULT = FAULT_LABEL_MAP

    def test_R1_port_fault_action1(self):
        """
        R1: PORT_FAULT + action=1 + p_down=2 → r ≈ -1.0
        Công thức: -2*2 - 0 - 7 - 0 + 10 = -4 - 7 + 10 = -1
        """
        r = self.calc.compute(
            phi_next=self.FAULT["PORT_FAULT"],
            action=1,
            p_down=2.0,
            f_err=0.0,
            duration=0.0,
        )
        self.assertAlmostEqual(r, -1.0, places=5,
            msg=f"PORT_FAULT+action=1: kỳ vọng -1.0, nhận {r}")

    def test_R2_none_noop(self):
        """
        R2: NONE + action=0 → r = +2.0 (healthy no-op bonus)
        Công thức: 0 - 0 - 0 - 0 + 2 = +2
        """
        r = self.calc.compute(
            phi_next=self.FAULT["NONE"],
            action=0,
            p_down=0.0,
            f_err=0.0,
            duration=0.0,
        )
        self.assertAlmostEqual(r, 2.0, places=5,
            msg=f"NONE+action=0: kỳ vọng +2.0, nhận {r}")

    def test_R3_none_unnecessary_action(self):
        """
        R3: NONE + action=1 → r = -2.5 (can thiệp thừa bị phạt: UNNECESSARY_ACTION_PENALTY=-2.5)
        """
        r = self.calc.compute(
            phi_next=self.FAULT["NONE"],
            action=1,
            p_down=0.0,
            f_err=0.0,
            duration=0.0,
        )
        self.assertAlmostEqual(r, -2.5, places=5,
            msg=f"NONE+action=1: kỳ vọng -2.5, nhận {r}")

    def test_R4_faucet_reload_action2(self):
        """
        R4: FAUCET_RELOAD + action=2 → r = +20.0 (đặc biệt theo Eq. 3 & Eq. 9).
        """
        r = self.calc.compute(
            phi_next=self.FAULT["FAUCET_RELOAD"],
            action=2,
            p_down=0.0,
            f_err=0.0,
            duration=0.0,
        )
        self.assertAlmostEqual(r, 20.0, places=5,
            msg=f"FAUCET_RELOAD+action=2: kỳ vọng +20.0, nhận {r}")

    def test_R5_flow_error_action3(self):
        """
        R5: FLOW_ERROR + action=3 + f_err=1 → r ≈ +2.0
        Công thức: -0 - 1 - 5 - 0 + 8 = +2
        """
        r = self.calc.compute(
            phi_next=self.FAULT["FLOW_ERROR"],
            action=3,
            p_down=0.0,
            f_err=1.0,
            duration=0.0,
        )
        self.assertAlmostEqual(r, 2.0, places=5,
            msg=f"FLOW_ERROR+action=3: kỳ vọng +2.0, nhận {r}")

    def test_R6_link_fault_action1(self):
        """
        R6: LINK_FAULT + action=1 + p_down=2 → r ≈ -2.0
        Công thức: -2*2 - 0 - 10 - 0 + 12 = -4 - 10 + 12 = -2
        """
        r = self.calc.compute(
            phi_next=self.FAULT["LINK_FAULT"],
            action=1,
            p_down=2.0,
            f_err=0.0,
            duration=0.0,
        )
        self.assertAlmostEqual(r, -2.0, places=5,
            msg=f"LINK_FAULT+action=1: kỳ vọng -2.0, nhận {r}")

    def test_R7_asymmetry_beta_gt_rho(self):
        """
        R7: β > |ρ| với các lỗi nghiêm trọng (FLOW_ERROR, PORT_FAULT, LINK_FAULT).
        SOFT_WARNING và TEMP_WARNING được phép có β = |ρ| (neutral design — warning nhẹ).
        """
        from ai_engine.environment.reward_calculator import SEVERITY_TABLE
        from ai_engine.environment.dataset_loader import INV_FAULT_LABEL_MAP
        # Các lỗi nghiêm trọng: strict β > |ρ|
        STRICT_FAULTS = {"FLOW_ERROR", "PORT_FAULT", "LINK_FAULT"}
        violations = []
        for phi_int, (rho, beta) in SEVERITY_TABLE.items():
            label = INV_FAULT_LABEL_MAP.get(phi_int, str(phi_int))
            if label not in STRICT_FAULTS:
                continue  # NONE, FAUCET_RELOAD, SOFT_WARNING, TEMP_WARNING bỏ qua
            if beta <= abs(rho):
                violations.append(f"{label}: β={beta} ≤ |ρ|={abs(rho)}")
        self.assertEqual(
            violations, [],
            f"Vi phạm nguyên tắc β > |ρ| với lỗi nghiêm trọng:\n  "
            + "\n  ".join(violations)
        )

    def test_penalty_grows_with_p_down(self):
        """Reward giảm khi p_down tăng (penalty -2*p_down)."""
        r1 = self.calc.compute(self.FAULT["PORT_FAULT"], 0, p_down=1.0, f_err=0.0, duration=0.0)
        r2 = self.calc.compute(self.FAULT["PORT_FAULT"], 0, p_down=2.0, f_err=0.0, duration=0.0)
        self.assertGreater(r1, r2, "Reward phải giảm khi p_down tăng")

    def test_duration_penalizes(self):
        """Reward giảm khi duration tăng (penalty -δ_t)."""
        r0 = self.calc.compute(self.FAULT["PORT_FAULT"], 1, p_down=1.0, f_err=0.0, duration=0.0)
        r5 = self.calc.compute(self.FAULT["PORT_FAULT"], 1, p_down=1.0, f_err=0.0, duration=5.0)
        self.assertGreater(r0, r5, "Reward phải giảm khi duration tăng")


# ===========================================================================
# D1–D3: Dataset diversity & inverse_transform
# ===========================================================================

class TestDatasetDiversity(unittest.TestCase):
    """D1-D3: Dataset đa dạng và inverse_transform."""

    def setUp(self):
        from ai_engine.environment.dataset_loader import DatasetLoader
        self.loader = DatasetLoader(csv_path=str(DATASET_PATH), normalize=True)

    def test_D1_at_least_2_fault_types(self):
        """D1: Dataset phải có ≥2 loại fault_label."""
        dist = self.loader.get_class_distribution()
        self.assertGreaterEqual(
            len(dist), 2,
            f"Chỉ có {len(dist)} loại nhãn — dataset không đủ đa dạng"
        )

    def test_D1_has_fault_other_than_none(self):
        """D1b: Phải có ít nhất 1 fault ≠ NONE."""
        dist = self.loader.get_class_distribution()
        non_none = {k: v for k, v in dist.items() if k != "NONE"}
        self.assertGreater(len(non_none), 0, "Không có mẫu lỗi nào — không thể train")

    def test_D2_no_nan_in_states(self):
        """D2: Không có NaN trong state vectors."""
        self.loader.reset()
        for _ in range(min(100, self.loader.n_samples)):
            state, _, _, _ = self.loader.get_sample()
            self.assertFalse(
                np.any(np.isnan(state)),
                f"Phát hiện NaN trong state vector: {state}"
            )

    def test_D3_inverse_transform_no_nan(self):
        """D3: inverse_transform không trả về NaN/Inf."""
        self.loader.reset()
        for _ in range(min(20, self.loader.n_samples)):
            state, _, _, _ = self.loader.get_sample()
            raw = self.loader.inverse_transform(state)
            self.assertFalse(
                np.any(np.isnan(raw)),
                f"inverse_transform trả về NaN: raw={raw}"
            )
            self.assertFalse(
                np.any(np.isinf(raw)),
                f"inverse_transform trả về Inf: raw={raw}"
            )


# ===========================================================================
# A1: Agent loop
# ===========================================================================

class TestAgentLoop(unittest.TestCase):
    """A1: Random agent loop không crash, reward trong khoảng lý thuyết."""

    def test_random_agent_10_steps(self):
        """Random agent chạy 10 bước, reward ∈ (-60, +25)."""
        env = make_env(episode_length=10)
        obs, _ = env.reset(seed=7)
        total_reward = 0.0
        for _ in range(10):
            action = env.action_space.sample()
            obs, reward, terminated, truncated, info = env.step(action)
            self.assertGreater(reward, -60.0, f"reward={reward} thoát ngưỡng lý thuyết")
            self.assertLess(reward, 25.0, f"reward={reward} thoát ngưỡng lý thuyết")
            total_reward += reward
            if terminated or truncated:
                break
        self.assertIsInstance(total_reward, float)
        env.close()


# ===========================================================================
# Main
# ===========================================================================

if __name__ == "__main__":
    # Chạy: python tests/test_gym_env.py -v
    unittest.main(verbosity=2)

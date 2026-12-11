"""
test_reward.py — Bước 4b
==========================
Unit tests cho RewardCalculator (Module 3) theo chuẩn Makiyah et al. (2026).
"""

import sys
import unittest
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC_ROOT))

from ai_engine.environment.dataset_loader import FAULT_LABEL_MAP
from ai_engine.environment.reward_calculator import (
    EFFECTIVE_ACTIONS,
    FAUCET_RELOAD_BONUS,
    HEALTHY_NOOP_BONUS,
    SEVERITY_TABLE,
    UNNECESSARY_ACTION_PENALTY,
    RewardCalculator,
)


class TestRewardCalculatorSpecialCases(unittest.TestCase):
    """R1: Ca đặc biệt FAUCET_RELOAD (Eq. 3 & Eq. 9)."""

    def setUp(self):
        self.calc = RewardCalculator()
        self.PHI_RELOAD = FAULT_LABEL_MAP["FAUCET_RELOAD"]

    def test_faucet_reload_action2_gets_bonus(self):
        """FAUCET_RELOAD + action 2 (Restart switch) nhận +20.0."""
        r = self.calc.compute(self.PHI_RELOAD, 2, p_down=0.0, f_err=0.0, duration=0.0)
        self.assertAlmostEqual(r, FAUCET_RELOAD_BONUS, places=4)

    def test_faucet_reload_other_actions_penalized(self):
        """FAUCET_RELOAD + action khác không được +20 và bị phạt."""
        for a in [0, 1, 3]:
            r = self.calc.compute(self.PHI_RELOAD, a, p_down=0.0, f_err=0.0, duration=0.0)
            self.assertLess(r, 0.0)


class TestRewardCalculatorNormalOperation(unittest.TestCase):
    """R2-R3: Trạng thái bình thường (NONE) theo Eq. 4."""

    def setUp(self):
        self.calc = RewardCalculator()
        self.PHI_NONE = FAULT_LABEL_MAP["NONE"]

    def test_none_noop_reward(self):
        """R2: NONE + action=0 -> +2.0."""
        r = self.calc.compute(self.PHI_NONE, 0, p_down=0.0, f_err=0.0, duration=0.0)
        self.assertAlmostEqual(r, HEALTHY_NOOP_BONUS, places=4)

    def test_none_unnecessary_action_penalty(self):
        """R3: NONE + can thiệp thừa -> phạt UNNECESSARY_ACTION_PENALTY."""
        for a in (1, 2, 3):
            r = self.calc.compute(self.PHI_NONE, a, p_down=0.0, f_err=0.0, duration=0.0)
            self.assertAlmostEqual(r, UNNECESSARY_ACTION_PENALTY, places=4)

    def test_warnings_favor_noop(self):
        """Cảnh báo nhẹ ưu tiên No-op (+1.5), phạt can thiệp thừa (-2.5)."""
        for w in ["TEMP_WARNING", "SOFT_WARNING"]:
            phi = FAULT_LABEL_MAP[w]
            r_noop = self.calc.compute(phi, 0, p_down=0.0, f_err=0.0, duration=0.0)
            r_ports = self.calc.compute(phi, 1, p_down=0.0, f_err=0.0, duration=0.0)
            self.assertAlmostEqual(r_noop, 1.5, places=4)
            self.assertAlmostEqual(r_ports, UNNECESSARY_ACTION_PENALTY, places=4)
            self.assertGreater(r_noop, r_ports)


class TestRewardCalculatorFaultCases(unittest.TestCase):
    """R4-R8: Các trường hợp lỗi theo Eq. 4."""

    def setUp(self):
        self.calc = RewardCalculator()

    def test_link_fault_healing_formula(self):
        """R4: LINK_FAULT + action=1: -2*1 - 0 - 10 - 0 + 12 = 0.0."""
        phi = FAULT_LABEL_MAP["LINK_FAULT"]
        rho, beta = SEVERITY_TABLE[phi]  # (10, 12)
        p_down, f_err, duration = 1.0, 0.0, 0.0

        expected = -2.0 * p_down - f_err - abs(rho) - duration + beta
        r = self.calc.compute(phi, 1, p_down=p_down, f_err=f_err, duration=duration)
        self.assertAlmostEqual(r, expected, places=4)

    def test_port_fault_healing_formula(self):
        """R5: PORT_FAULT + action=1: -2*1 - 0 - 7 - 2 + 10 = -1.0."""
        phi = FAULT_LABEL_MAP["PORT_FAULT"]
        rho, beta = SEVERITY_TABLE[phi]  # (7, 10)
        p_down, f_err, duration = 1.0, 0.0, 2.0

        expected = -2.0 * p_down - f_err - abs(rho) - duration + beta
        r = self.calc.compute(phi, 1, p_down=p_down, f_err=f_err, duration=duration)
        self.assertAlmostEqual(r, expected, places=4)

    def test_flow_error_bespoke_formula(self):
        """R6: FLOW_ERROR + action=3: -2*0 - 1 - 5 - 5 + 8 = -3.0."""
        phi = FAULT_LABEL_MAP["FLOW_ERROR"]
        rho, beta = SEVERITY_TABLE[phi]  # (5, 8)
        p_down, f_err, duration = 0.0, 1.0, 5.0

        expected = -2.0 * p_down - f_err - abs(rho) - duration + beta
        r = self.calc.compute(phi, 3, p_down=p_down, f_err=f_err, duration=duration)
        self.assertAlmostEqual(r, expected, places=4)

    def test_link_fault_noop_worse_than_healing(self):
        """R7: Khi có lỗi, healing action luôn cho reward cao hơn no-op."""
        phi = FAULT_LABEL_MAP["LINK_FAULT"]
        r_noop = self.calc.compute(phi, 0, p_down=1.0, f_err=0.0, duration=0.0)
        r_heal = self.calc.compute(phi, 1, p_down=1.0, f_err=0.0, duration=0.0)
        self.assertGreater(r_heal, r_noop)

    def test_port_fault_noop_worse_than_healing(self):
        """PORT_FAULT: healing phải tốt hơn no-op."""
        phi = FAULT_LABEL_MAP["PORT_FAULT"]
        r_noop = self.calc.compute(phi, 0, p_down=1.0, f_err=0.0, duration=0.0)
        r_heal = self.calc.compute(phi, 1, p_down=1.0, f_err=0.0, duration=0.0)
        self.assertGreater(r_heal, r_noop)


class TestRewardCalculatorAsymmetry(unittest.TestCase):
    """R9: Tính bất đối xứng beta >= rho (Table 2)."""

    def test_beta_geq_rho_for_all_fault_types(self):
        from ai_engine.environment.dataset_loader import INV_FAULT_LABEL_MAP
        excluded = {"NONE", "FAUCET_RELOAD"}

        for phi_int, (rho, beta) in SEVERITY_TABLE.items():
            label = INV_FAULT_LABEL_MAP.get(phi_int, str(phi_int))
            if label in excluded:
                continue
            with self.subTest(fault_label=label):
                self.assertGreaterEqual(
                    beta,
                    abs(rho),
                    f"{label}: beta={beta} phải >= rho={abs(rho)}",
                )


class TestRewardCalculatorFiniteness(unittest.TestCase):
    """R10: Reward luôn là float hữu hạn và không crash."""

    def test_all_phi_and_actions_finite(self):
        import math
        calc = RewardCalculator()
        for phi in range(7):
            for action in range(4):
                r = calc.compute(phi, action, p_down=0.5, f_err=0.5, duration=1.0)
                self.assertIsInstance(r, float)
                self.assertTrue(math.isfinite(r))


if __name__ == "__main__":
    unittest.main(verbosity=2)

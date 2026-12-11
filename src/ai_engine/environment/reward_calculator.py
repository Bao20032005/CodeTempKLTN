"""
reward_calculator.py — Module 3, Bước 2
==========================================
Hàm phần thưởng có trọng số nghiêm trọng (Severity-Weighted Reward Function).
Tuân thủ Makiyah et al. (2026) Eq. 3, Eq. 4 và Action-Fault Alignment cho SDN Self-Healing.

Công thức chính:
  1. Sự cố Controller FAUCET_RELOAD (Eq. 3 & Eq. 9):
     r_t = +20.0            [nếu a_t == 2: RESTART_SWITCH khôi phục datapath]
     r_t = -1.0 - delta_t   [nếu a_t in {1, 3}: can thiệp sai loại khi reload]
     r_t = -2.0 - delta_t   [nếu a_t == 0: NO_OP bỏ mặc controller lỗi]

  2. Trạng thái Mạng Bình thường NONE (Eq. 4):
     r_t = +2.0             [nếu a_t == 0: No-op bonus khi mạng khỏe]
     r_t = -2.0             [nếu a_t in {1, 2, 3}: can thiệp thừa gây gián đoạn]

  3. Sự cố Lỗi Mạng Hạ tầng (Eq. 4 & Action-Fault Alignment Table 8):
     r_fault = -2.0 * p_down - 1.0 * f_err - rho(phi_t) - delta_t
               + beta(phi_t)  [nếu a_t in EFFECTIVE_ACTIONS[phi_t]: hành động khôi phục chuẩn xác]
               - 1.0          [nếu a_t in {1, 2, 3} nhưng sai loại can thiệp]

Bảng tham số rho và beta (Bảng 2 trong bài báo):
  ┌──────────────┬────────┬───────────────────────────────────────────┐
  │ phi_t        │ rho    │ beta (Thưởng hành động chuẩn xác)         │
  ├──────────────┼────────┼───────────────────────────────────────────┤
  │ LINK_FAULT   │  10.0  │ +12.0 (a=1 RESET_PORTS hoặc a=2 RESTART)  │
  │ PORT_FAULT   │   7.0  │ +10.0 (a=1 RESET_PORTS)                   │
  │ FLOW_ERROR   │   5.0  │  +8.0 (a=3 BESPOKE_SELF_HEAL)             │
  │ SOFT_WARNING │   2.0  │  +2.0 (a=0 NO_OP hoặc a=3 BESPOKE)        │
  │ TEMP_WARNING │   1.0  │  +1.0 (a=0 NO_OP hoặc a=3 BESPOKE)        │
  │ NONE         │   0.0  │  no-op: +2.0 / can thiệp thừa: -2.0       │
  │ FAUCET_RELOAD│   0.0  │ +20.0 (a=2 RESTART_SWITCH)                │
  └──────────────┴────────┴───────────────────────────────────────────┘
"""

from __future__ import annotations

import logging
from typing import Dict, Set, Tuple

from ai_engine.environment.dataset_loader import FAULT_LABEL_MAP, INV_FAULT_LABEL_MAP

logger = logging.getLogger(__name__)

# Bảng tham số mức phạt rho và thưởng phục hồi beta (Table 2 Makiyah et al., 2026)
SEVERITY_TABLE: Dict[int, Tuple[float, float]] = {
    FAULT_LABEL_MAP["NONE"]:          (0.0,   0.0),
    FAULT_LABEL_MAP["SOFT_WARNING"]:  (2.0,   2.0),
    FAULT_LABEL_MAP["TEMP_WARNING"]:  (1.0,   1.0),
    FAULT_LABEL_MAP["FLOW_ERROR"]:    (5.0,   8.0),
    FAULT_LABEL_MAP["PORT_FAULT"]:    (7.0,  10.0),
    FAULT_LABEL_MAP["LINK_FAULT"]:    (10.0, 12.0),
    FAULT_LABEL_MAP["FAUCET_RELOAD"]: (0.0,  20.0),
}

# Tập các hành động can thiệp phục hồi
HEALING_ACTIONS = frozenset({1, 2, 3})

# Mapping các hành động thực sự có hiệu quả khôi phục theo từng loại sự cố (Table 8)
EFFECTIVE_ACTIONS: Dict[int, Set[int]] = {
    FAULT_LABEL_MAP["PORT_FAULT"]:    {1},       # RESET_PORTS
    FAULT_LABEL_MAP["LINK_FAULT"]:    {1, 2},    # RESET_PORTS (47%) hoặc RESTART_SWITCH (32%)
    FAULT_LABEL_MAP["FLOW_ERROR"]:    {3},       # BESPOKE_SELF_HEAL (48%)
    FAULT_LABEL_MAP["FAUCET_RELOAD"]: {2},       # RESTART_SWITCH (62%)
    FAULT_LABEL_MAP["SOFT_WARNING"]:  {0, 3},    # NO_OP ưu tiên (74%), hoặc BESPOKE
    FAULT_LABEL_MAP["TEMP_WARNING"]:  {0, 3},    # NO_OP ưu tiên (84%), hoặc BESPOKE
    FAULT_LABEL_MAP["NONE"]:          {0},       # NO_OP duy trì trạng thái khỏe (91%)
}

# Thưởng No-op khi mạng bình thường
HEALTHY_NOOP_BONUS: float = 2.0
# Phạt can thiệp thừa khi mạng bình thường (giải pháp 2: tăng từ -1.0 lên -2.5)
UNNECESSARY_ACTION_PENALTY: float = -2.5
# Thưởng phục hồi Controller FAUCET_RELOAD
FAUCET_RELOAD_BONUS: float = 20.0
# Chi phí can thiệp sai loại khi có lỗi
WRONG_ACTION_PENALTY: float = -1.0


class RewardCalculator:
    """
    Hàm tính phần thưởng r_t theo chuẩn Makiyah et al. (2026) kết hợp Action-Fault Alignment.
    """

    def __init__(
        self,
        severity_table: Dict[int, Tuple[float, float]] | None = None,
        clip_reward: float | None = None,
    ) -> None:
        self._table = severity_table if severity_table is not None else SEVERITY_TABLE
        self._clip = clip_reward
        self._verify_asymmetry()

    def _verify_asymmetry(self) -> None:
        """Kiểm tra nguyên tắc beta >= rho theo Bảng 2."""
        for phi_int, (rho, beta) in self._table.items():
            label = INV_FAULT_LABEL_MAP.get(phi_int, str(phi_int))
            if label in ("NONE", "FAUCET_RELOAD"):
                continue
            if beta < abs(rho):
                logger.warning("[RewardCalculator] beta=%f < rho=%f cho %s", beta, abs(rho), label)

    def compute(
        self,
        phi_next: int | str,
        action: int,
        p_down: float,
        f_err: float,
        duration: float,
    ) -> float:
        """
        Tính toán phần thưởng r_t theo Eq. 3 & Eq. 4.
        """
        if isinstance(phi_next, str):
            phi_int = FAULT_LABEL_MAP.get(phi_next, 0)
            phi_str = phi_next
        else:
            phi_int = int(phi_next)
            phi_str = INV_FAULT_LABEL_MAP.get(phi_int, "NONE")

        # ----------------------------------------------------------
        # 1. Trường hợp đặc biệt: FAUCET_RELOAD (Eq. 3 & Eq. 9)
        # ----------------------------------------------------------
        if phi_str == "FAUCET_RELOAD":
            if action == 2:  # Đặt đúng RESTART_SWITCH
                r_t = FAUCET_RELOAD_BONUS
            elif action in HEALING_ACTIONS:
                r_t = -1.0 - float(duration)
            else:  # action == 0 (NO_OP)
                r_t = -2.0 - float(duration)
            return self._clip_if_needed(r_t)

        # ----------------------------------------------------------
        # 2. Trường hợp Mạng Khỏe Mạnh & Cảnh Báo Nhẹ: NONE, TEMP_WARNING, SOFT_WARNING
        # Theo Makiyah et al. (2026) Table 8: ưu tiên No-op (NONE: 91.2%, TEMP: 84.1%, SOFT: 73.5%)
        # Tránh can thiệp thừa (đặc biệt là reset ports a=1) khi cổng không bị Down!
        # ----------------------------------------------------------
        if phi_str in ("NONE", "TEMP_WARNING", "SOFT_WARNING"):
            if action == 0:
                # No-op bonus: duy trì ổn định không gây gián đoạn mạng
                r_t = HEALTHY_NOOP_BONUS if phi_str == "NONE" else 1.5
            elif action == 3 and phi_str == "SOFT_WARNING":
                # Cho phép tinh chỉnh flow nhẹ cho SOFT_WARNING
                r_t = 1.0
            else:
                # Can thiệp thừa (đặc biệt là reset ports a=1 hoặc restart switch a=2 khi không down)
                r_t = UNNECESSARY_ACTION_PENALTY  # -2.5
            return self._clip_if_needed(r_t)

        # ----------------------------------------------------------
        # 3. Trường hợp Sự Cố Mạng Nghiêm Trọng (PORT_FAULT, LINK_FAULT, FLOW_ERROR)
        # ----------------------------------------------------------
        rho, beta = self._table.get(phi_int, (0.0, 0.0))
        rho = abs(rho)

        # Phạt nền hạ tầng: -2*p_down - f_err - rho - delta_t
        r_fault = -2.0 * float(p_down) - 1.0 * float(f_err) - float(rho) - float(duration)

        effective_acts = EFFECTIVE_ACTIONS.get(phi_int, {1, 2, 3})
        if action in effective_acts:
            # Thưởng phục hồi khi chọn đúng hành động có hiệu quả
            r_fault += beta
        elif action in HEALING_ACTIONS:
            # Can thiệp sai loại
            r_fault += WRONG_ACTION_PENALTY

        return self._clip_if_needed(float(r_fault))

    def _clip_if_needed(self, r: float) -> float:
        if self._clip is not None:
            return float(max(-self._clip, min(self._clip, r)))
        return float(r)

    def get_severity_table(self) -> Dict[str, Tuple[float, float]]:
        return {
            INV_FAULT_LABEL_MAP.get(k, str(k)): v
            for k, v in self._table.items()
        }

    def expected_reward_range(self) -> Tuple[float, float]:
        return (-45.0, FAUCET_RELOAD_BONUS)


def calculate_reward(
    action: int,
    phi_t: str | int,
    duration_t: float,
    p_down: float,
    f_err: float,
) -> float:
    calc = RewardCalculator()
    return calc.compute(
        phi_next=phi_t,
        action=action,
        p_down=p_down,
        f_err=f_err,
        duration=duration_t,
    )

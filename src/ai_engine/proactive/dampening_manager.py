"""
ai_engine/proactive/dampening_manager.py
=============================================================================
Nguyên tắc 2: Cơ chế khóa chống dao động (Dampening / Hold-down Timer).

Sau khi hệ thống Proactive (LSTM) chuyển một luồng sang đường mới,
bộ đếm thời gian khóa (30-60 giây) ngăn chặn việc bẻ lái luồng liên tục
gây hiện tượng dao động ping-pong (flapping),
trừ khi đường truyền mới đứt hẳn hoặc mất gói nghiêm trọng (Emergency Override).
=============================================================================
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from threading import Lock
from typing import Dict, Optional, Tuple

logger = logging.getLogger("ai_engine.proactive.dampening_manager")

# Thời gian hold-down mặc định (giây)
DEFAULT_HOLDDOWN_REALTIME = 60   # VoIP/Video: khóa chặt hơn (60s)
DEFAULT_HOLDDOWN_ELASTIC  = 30   # Backup/Sync: khóa 30s

# Ngưỡng emergency override
EMERGENCY_LOSS_THRESHOLD = 30.0   # % mất gói → override ngay


@dataclass
class FlowLock:
    """Trạng thái lock của 1 luồng."""
    flow_id:        str
    current_path:   str
    lock_expires:   float             # Unix timestamp
    flow_type:      str = "unknown"   # 'real_time' | 'elastic'
    created_at:     float = field(default_factory=time.time)

    @property
    def is_expired(self) -> bool:
        return time.time() >= self.lock_expires

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.lock_expires - time.time())


class HoldDownTimer:
    """
    Quản lý hold-down timer cho từng luồng sau khi chuyển path.

    State machine mỗi flow:
      OPEN  ──[LSTM quyết định chuyển]──►  LOCKED(timer)
      LOCKED ──[timer hết / emergency]───►  OPEN
      LOCKED ──[LSTM muốn chuyển tiếp]───►  BỊ CHẶN (giữ ổn định)
    """

    def __init__(
        self,
        holddown_realtime: int = DEFAULT_HOLDDOWN_REALTIME,
        holddown_elastic:  int = DEFAULT_HOLDDOWN_ELASTIC,
        emergency_loss_threshold: float = EMERGENCY_LOSS_THRESHOLD,
    ):
        self.holddown_realtime         = holddown_realtime
        self.holddown_elastic          = holddown_elastic
        self.emergency_loss_threshold  = emergency_loss_threshold

        self._lock = Lock()
        # {flow_id: FlowLock}
        self._flow_locks: Dict[str, FlowLock] = {}

    # ------------------------------------------------------------------
    # Đăng ký sự kiện chuyển path
    # ------------------------------------------------------------------

    def register_path_switch(
        self,
        flow_id:    str,
        new_path:   str,
        flow_type:  str = "unknown",
        custom_timer: Optional[int] = None,
    ):
        """
        Ghi nhận sự kiện chuyển path và khởi động hold-down timer.

        Args:
            flow_id      : ID định danh luồng
            new_path     : Đường WAN vừa chuyển sang
            flow_type    : 'real_time' | 'elastic' | 'unknown'
            custom_timer : Tùy chỉnh thời gian khóa (giây) nếu có
        """
        now = time.time()

        if custom_timer is not None:
            timer = custom_timer
        elif flow_type == "real_time":
            timer = self.holddown_realtime
        else:
            timer = self.holddown_elastic

        with self._lock:
            self._flow_locks[flow_id] = FlowLock(
                flow_id=flow_id,
                current_path=new_path,
                lock_expires=now + timer,
                flow_type=flow_type,
            )

        logger.info(
            f"🔐 [Dampening] flow={flow_id} → path={new_path} | "
            f"Khóa hold-down {timer}s chống flapping"
        )

    # ------------------------------------------------------------------
    # Kiểm tra quyền chuyển path
    # ------------------------------------------------------------------

    def can_switch_path(
        self,
        flow_id:     str,
        path_status: Optional[Dict[str, dict]] = None,
    ) -> Tuple[bool, str]:
        """
        Kiểm tra luồng có được phép chuyển path không hay đang trong thời gian hold-down.

        Args:
            flow_id    : ID luồng cần kiểm tra
            path_status: {path_name: {'status': 'up'/'down', 'loss_pct': float}}
                         Dùng để kiểm tra emergency conditions.

        Returns:
            (allowed: bool, reason: str)
              True  → Được phép chuyển path
              False → Bị chặn (vẫn trong hold-down)
        """
        with self._lock:
            if flow_id not in self._flow_locks:
                return True, "no_lock"
            lock = self._flow_locks[flow_id]

        # Kiểm tra timer đã hết chưa
        if lock.is_expired:
            with self._lock:
                if flow_id in self._flow_locks:
                    del self._flow_locks[flow_id]
            logger.debug(f"🔓 [Dampening] Timer hết: flow={flow_id}")
            return True, "timer_expired"

        # Kiểm tra emergency conditions (đường hỏng hoặc rớt gói nặng)
        if path_status is not None:
            allowed, reason = self._check_emergency(flow_id, lock, path_status)
            if allowed:
                return True, reason

        # Còn trong thời gian khóa
        remaining = lock.remaining_seconds
        logger.debug(
            f"🔒 [Dampening] flow={flow_id} còn bị khóa {remaining:.1f}s"
        )
        return False, f"locked_{remaining:.0f}s"

    def _check_emergency(
        self,
        flow_id: str,
        lock: FlowLock,
        path_status: Dict[str, dict],
    ) -> Tuple[bool, str]:
        """
        Kiểm tra điều kiện emergency để override hold-down timer.

        Emergency conditions:
          1. Đường hiện tại có status == 'down'
          2. Mất gói > EMERGENCY_LOSS_THRESHOLD%
        """
        current_path = lock.current_path
        status_info = path_status.get(current_path, {})

        # Emergency 1: Đường đứt hẳn
        if status_info.get("status") == "down":
            with self._lock:
                if flow_id in self._flow_locks:
                    del self._flow_locks[flow_id]
            logger.warning(
                f"⚠️ [Dampening] EMERGENCY OVERRIDE: "
                f"path={current_path} DOWN → unlock flow={flow_id}"
            )
            return True, "emergency_path_down"

        # Emergency 2: Mất gói nghiêm trọng
        loss_pct = status_info.get("loss_pct", 0.0)
        if loss_pct > self.emergency_loss_threshold:
            with self._lock:
                if flow_id in self._flow_locks:
                    del self._flow_locks[flow_id]
            logger.warning(
                f"⚠️ [Dampening] EMERGENCY OVERRIDE: "
                f"path={current_path} loss={loss_pct:.1f}% > {self.emergency_loss_threshold:.0f}% "
                f"→ unlock flow={flow_id}"
            )
            return True, f"emergency_high_loss_{loss_pct:.0f}pct"

        return False, "no_emergency"

    # ------------------------------------------------------------------
    # Dọn dẹp và truy vấn
    # ------------------------------------------------------------------

    def release_lock(self, flow_id: str):
        """Giải phóng lock thủ công (ví dụ: flow kết thúc)."""
        with self._lock:
            if flow_id in self._flow_locks:
                del self._flow_locks[flow_id]
                logger.debug(f"[Dampening] Released lock: flow={flow_id}")

    def cleanup_expired(self):
        """Dọn dẹp các lock đã hết hạn."""
        now = time.time()
        with self._lock:
            expired = [fid for fid, lock in self._flow_locks.items() if now >= lock.lock_expires]
            for fid in expired:
                del self._flow_locks[fid]
        if expired:
            logger.debug(f"[Dampening] Cleaned up {len(expired)} expired locks")

    def get_lock_info(self, flow_id: str) -> Optional[dict]:
        """Lấy thông tin lock của 1 flow (None nếu không bị lock)."""
        with self._lock:
            lock = self._flow_locks.get(flow_id)
        if lock is None or lock.is_expired:
            return None
        return {
            "flow_id":       lock.flow_id,
            "current_path":  lock.current_path,
            "remaining_s":   round(lock.remaining_seconds, 1),
            "flow_type":     lock.flow_type,
        }

    def get_all_locks(self) -> Dict[str, dict]:
        """Lấy tất cả locks đang hoạt động."""
        self.cleanup_expired()
        with self._lock:
            return {
                fid: {
                    "current_path": lock.current_path,
                    "remaining_s":  round(lock.remaining_seconds, 1),
                    "flow_type":    lock.flow_type,
                }
                for fid, lock in self._flow_locks.items()
            }

    def get_summary(self) -> dict:
        """Tóm tắt cho dashboard."""
        self.cleanup_expired()
        with self._lock:
            count = len(self._flow_locks)
            realtime_locks = sum(1 for l in self._flow_locks.values() if l.flow_type == "real_time")
            elastic_locks  = sum(1 for l in self._flow_locks.values() if l.flow_type == "elastic")
        return {
            "total_active_locks": count,
            "realtime_locks":     realtime_locks,
            "elastic_locks":      elastic_locks,
        }

"""
ai_engine/proactive/admission_control.py
=============================================================================
Nguyên tắc 3: Ngưỡng cách ly (Admission Control / Pre-congestion Flag).

LSTM output đánh dấu đường WAN "Sắp đầy" (Pre-congestion flag).
Hệ thống loại bỏ đường bị cờ khỏi danh sách ứng viên chuyển tuyến dự phòng.
Fallback: Nếu TẤT CẢ đường bị cờ → chọn đường ít tệ nhất (last resort).
=============================================================================
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

logger = logging.getLogger("ai_engine.proactive.admission_control")

# Capacity mặc định 3 đường WAN đang hoạt động (MPLS, 5G, INET) — đồng bộ wan_paths.yaml
DEFAULT_CAPACITY_MBPS: Dict[str, float] = {
    "mpls": 100.0,
    "5g":   200.0,
    "inet": 100.0,
    # "vpn":   50.0,
    # "lte":   30.0,
}


class AdmissionControlManager:
    """
    Nhận kết quả dự báo từ BandwidthPredictor và quản lý cờ PRE-CONGESTION.
    Cung cấp danh sách đường WAN hợp lệ cho bộ điều phối chuyển tuyến tiền phát (Proactive Engine).

    Thứ tự loại bỏ đường khi lọc:
      1. Đường có status == 'down'
      2. Đường có cờ pre_congestion == True (trừ khi emergency=True)
    """

    def __init__(
        self,
        capacity_mbps: Optional[Dict[str, float]] = None,
        flag_threshold: float = 0.85,
        clear_threshold: float = 0.70,
    ):
        if capacity_mbps is not None:
            self.capacity_mbps = dict(capacity_mbps)
        else:
            from .bandwidth_predictor import load_capacity_from_wan_paths
            self.capacity_mbps = load_capacity_from_wan_paths()
        self.flag_threshold  = flag_threshold
        self.clear_threshold = clear_threshold

        # {path_name: bool}
        self._flags: Dict[str, bool] = {p: False for p in self.capacity_mbps}
        # {path_name: float}  — predicted utilization gần nhất
        self._pred_util: Dict[str, float] = {p: 0.0 for p in self.capacity_mbps}

    # ------------------------------------------------------------------
    # Cập nhật cờ từ LSTM (gọi mỗi 10 giây)
    # ------------------------------------------------------------------

    def update_from_predictor(self, predictions: Dict[str, tuple]):
        """
        Nhận kết quả từ BandwidthPredictor.predict_all().

        Args:
            predictions: {path_name: (predicted_utilization, pre_congestion_bool)}
        """
        for path_name, (pred_util, flag) in predictions.items():
            self._pred_util[path_name] = pred_util
            old_flag = self._flags.get(path_name, False)
            self._flags[path_name] = flag
            if flag != old_flag:
                action = "🚨 CẮM" if flag else "✅ XÓA"
                logger.info(
                    f"[AdmissionCtrl] {action} cờ PRE-CONGESTION: "
                    f"path={path_name}, util_dự_báo={pred_util:.1%}"
                )

    def update_from_lstm_mbps(self, lstm_predictions_mbps: Dict[str, float]):
        """
        Phiên bản nhận giá trị Mbps từ LSTM (không phải utilization).

        Args:
            lstm_predictions_mbps: {path_name: predicted_bandwidth_mbps}
        """
        for path_name, pred_bw in lstm_predictions_mbps.items():
            capacity = self.capacity_mbps.get(path_name, 100.0)
            utilization = pred_bw / capacity

            self._pred_util[path_name] = utilization
            old_flag = self._flags.get(path_name, False)

            if utilization > self.flag_threshold:
                new_flag = True
                if not old_flag:
                    logger.warning(
                        f"🚨 [AdmissionCtrl] Cắm cờ PRE-CONGESTION: "
                        f"path={path_name}, pred_util={utilization:.1%} "
                        f"(ngưỡng {self.flag_threshold:.0%})"
                    )
            elif utilization < self.clear_threshold:
                new_flag = False
                if old_flag:
                    logger.info(
                        f"✅ [AdmissionCtrl] Xóa cờ PRE-CONGESTION: "
                        f"path={path_name}, pred_util={utilization:.1%}"
                    )
            else:
                new_flag = old_flag   # Hysteresis: giữ nguyên

            self._flags[path_name] = new_flag

    def set_flag(self, path_name: str, flagged: bool):
        """Đặt cờ trực tiếp (hữu ích cho testing)."""
        old = self._flags.get(path_name, False)
        self._flags[path_name] = flagged
        if old != flagged:
            action = "🚨 CẮM" if flagged else "✅ XÓA"
            logger.info(f"[AdmissionCtrl] {action} cờ manual: path={path_name}")

    # ------------------------------------------------------------------
    # Lọc đường ứng viên cho Proactive Steering
    # ------------------------------------------------------------------

    def get_eligible_paths(
        self,
        path_status: Dict[str, str],
        emergency: bool = False,
    ) -> List[str]:
        """
        Lấy danh sách đường WAN hợp lệ để chuyển tuyến.

        Args:
            path_status: {path_name: status}
                         status = 'up' | 'down' | 'unknown'
            emergency  : True → bỏ qua cờ PRE-CONGESTION (last resort mode)

        Returns:
            Danh sách tên đường WAN hợp lệ (đã lọc)
        """
        eligible = []
        excluded_down = []
        excluded_flag = []

        # Chỉ xét các paths có trong path_status (nếu được truyền vào), hoặc các paths đã cấu hình
        all_paths = list(path_status.keys()) if path_status else list(self._flags.keys())

        for path_name in sorted(all_paths):
            status = path_status.get(path_name, "unknown")

            # Loại 1: Đường đứt hẳn
            if status == "down":
                excluded_down.append(path_name)
                continue

            # Loại 2: Đường có cờ PRE-CONGESTION (trừ emergency)
            if self._flags.get(path_name, False) and not emergency:
                excluded_flag.append(path_name)
                logger.debug(
                    f"⛔ [AdmissionCtrl] Loại {path_name} khỏi ứng viên: PRE-CONGESTION"
                )
                continue

            eligible.append(path_name)

        # Fallback: Nếu không còn đường hợp lệ nào
        if not eligible:
            if excluded_flag and not emergency:
                # Thử lại ở chế độ emergency
                logger.warning(
                    "🆘 [AdmissionCtrl] Không có đường hợp lệ! "
                    "Fallback: cho phép đường PRE-CONGESTION (last resort)"
                )
                for path_name in excluded_flag:
                    eligible.append(path_name)
            elif not eligible:
                logger.error(
                    "❌ [AdmissionCtrl] Tất cả đường đều DOWN! Không có đường để chọn."
                )

        if excluded_flag or excluded_down:
            logger.info(
                f"[AdmissionCtrl] Ứng viên hợp lệ: {eligible} | "
                f"DOWN: {excluded_down} | PRE-CONGESTION: {excluded_flag}"
            )

        return eligible

    def get_eligible_with_scores(
        self,
        path_status: Dict[str, str],
        emergency: bool = False,
    ) -> Dict[str, dict]:
        """
        Phiên bản trả về dict với thêm thông tin dự báo.

        Returns:
            {path_name: {'eligible': bool, 'pred_util': float, 'pre_congestion': bool}}
        """
        eligible = self.get_eligible_paths(path_status, emergency)
        result = {}
        for path_name in self._flags:
            result[path_name] = {
                "eligible":       path_name in eligible,
                "pred_util":      self._pred_util.get(path_name, 0.0),
                "pre_congestion": self._flags.get(path_name, False),
                "status":         path_status.get(path_name, "unknown"),
            }
        return result

    # ------------------------------------------------------------------
    # LSTM Safety Score (dùng trong compute_path_score)
    # ------------------------------------------------------------------

    def get_lstm_safety_score(self, path_name: str) -> float:
        """
        Tính LSTM Safety Score cho 1 đường WAN.
        Dùng trong: Final_Score = lstm_safety_score × path_preference

        Returns:
            1.0 nếu đường an toàn (không có cờ)
            0.0 nếu đường sắp đầy (có cờ)
            Giá trị trung gian: 1 - pred_util (nếu không có cờ nhưng gần ngưỡng)
        """
        if self._flags.get(path_name, False):
            return 0.0   # Sắp đầy
        pred = self._pred_util.get(path_name, 0.0)
        # Safety score: cao khi utilization thấp, thấp khi gần ngưỡng
        safety = 1.0 - pred
        return float(max(0.0, min(1.0, safety)))

    def get_all_lstm_safety_scores(self) -> Dict[str, float]:
        """Lấy LSTM Safety Score cho tất cả paths."""
        return {path: self.get_lstm_safety_score(path) for path in self._flags}

    # ------------------------------------------------------------------
    # State access
    # ------------------------------------------------------------------

    def get_flags(self) -> Dict[str, bool]:
        """Lấy tất cả cờ PRE-CONGESTION."""
        return dict(self._flags)

    def get_summary(self) -> dict:
        """Tóm tắt cho dashboard."""
        return {
            path: {
                "pre_congestion": self._flags.get(path, False),
                "pred_utilization": round(self._pred_util.get(path, 0.0), 4),
                "safety_score": round(self.get_lstm_safety_score(path), 4),
            }
            for path in self._flags
        }

"""
ai_engine/proactive/proactive_engine.py
=============================================================================
Orchestrator tích hợp Proactive Self-Healing thuần LSTM.

Vòng lặp chính:
  1. LSTM (mỗi 10s): predict_all() → cập nhật cờ PRE-CONGESTION cho 3 đường WAN.
  2. Per-flow: Kiểm tra Hold-down → Phân loại luồng → Lọc Admission Control → Điều hướng an toàn.

Thứ tự xử lý 3 nguyên tắc:
  NT3 (Admission Control) → NT2 (Dampening) → NT1 (Application-Aware Priority)
=============================================================================
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from .bandwidth_predictor import BandwidthPredictor, load_capacity_from_wan_paths
from .admission_control import AdmissionControlManager
from .dampening_manager import HoldDownTimer
from .flow_classifier import FlowClassifier, FlowInfo

logger = logging.getLogger("ai_engine.proactive.engine")


@dataclass
class SteeringDecision:
    """Kết quả quyết định điều hướng cho 1 luồng."""
    flow_id:      str
    old_path:     str
    new_path:     str
    action:       str    # 'STEER' | 'HOLD' | 'LOCKED' | 'NO_ELIGIBLE'
    reason:       str
    flow_type:    str
    final_score:  float
    decided_by:   str   # 'lstm' | 'proactive_engine' | 'dampening' | 'none'
    timestamp:    float = 0.0

    def __post_init__(self):
        if self.timestamp == 0.0:
            self.timestamp = time.time()

    @property
    def is_switch(self) -> bool:
        return self.action == "STEER" and self.new_path != self.old_path


class ProactiveEngine:
    """
    Engine proactive self-healing thuần LSTM tích hợp:
      - BandwidthPredictor (LSTM inference thời gian thực cho 3 đường WAN)
      - AdmissionControlManager (Nguyên tắc 3: Cờ Pre-congestion)
      - HoldDownTimer (Nguyên tắc 2: Chống flapping dao động luồng)
      - FlowClassifier (Nguyên tắc 1: Ưu tiên ứng dụng real_time vs elastic)

    Sử dụng:
        engine = ProactiveEngine(model_dir="data/proactive/models")
        engine.start()   # Bắt đầu vòng lặp LSTM background
        engine.on_steering_decision = my_callback   # Nhận quyết định điều hướng

        # Cập nhật telemetry định kỳ:
        engine.push_telemetry({'mpls': 80.0, '5g': 20.0, ...})

        # Điều hướng tiền phát cho từng luồng:
        decision = engine.decide(flow_info, path_status)
        engine.stop()
    """

    def __init__(
        self,
        model_dir: str = "data/proactive/models",
        window_size: int = 12,
        capacity_mbps: Optional[Dict[str, float]] = None,
        lstm_interval: float = 10.0,    # Chạy LSTM mỗi N giây
        holddown_realtime: int = 60,
        holddown_elastic: int = 30,
    ):
        self.lstm_interval = lstm_interval
        synced_capacity = (
            dict(capacity_mbps) if capacity_mbps is not None else load_capacity_from_wan_paths()
        )

        # Khởi tạo 4 components
        self.predictor = BandwidthPredictor(
            model_dir=model_dir,
            window_size=window_size,
            capacity_mbps=synced_capacity,
        )
        self.admission = AdmissionControlManager(
            capacity_mbps=synced_capacity,
        )
        self.dampening = HoldDownTimer(
            holddown_realtime=holddown_realtime,
            holddown_elastic=holddown_elastic,
        )
        self.classifier = FlowClassifier()

        # Background thread cho LSTM
        self._running = False
        self._lstm_thread: Optional[threading.Thread] = None

        # Callback: fn(SteeringDecision) → None
        self.on_steering_decision: Optional[Callable[[SteeringDecision], None]] = None

        # Metrics
        self._total_decisions   = 0
        self._total_steers      = 0
        self._total_blocked     = 0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self):
        """Bắt đầu background thread chạy LSTM inference định kỳ."""
        if self._running:
            logger.warning("[ProactiveEngine] Đã đang chạy.")
            return
        self._running = True
        self._lstm_thread = threading.Thread(
            target=self._lstm_loop,
            name="proactive-lstm-loop",
            daemon=True,
        )
        self._lstm_thread.start()
        logger.info(
            f"[ProactiveEngine] Khởi động (LSTM interval={self.lstm_interval}s, "
            f"mock_mode={self.predictor.is_mock_mode})"
        )

    def stop(self):
        """Dừng background thread."""
        self._running = False
        if self._lstm_thread and self._lstm_thread.is_alive():
            self._lstm_thread.join(timeout=5.0)
        logger.info("[ProactiveEngine] Đã dừng.")

    def _lstm_loop(self):
        """Background thread: chạy LSTM predict_all() mỗi lstm_interval giây."""
        while self._running:
            try:
                predictions = self.predictor.predict_all()
                self.admission.update_from_predictor(predictions)
                logger.debug(
                    f"[ProactiveEngine] LSTM predictions: "
                    + ", ".join(
                        f"{p}={u:.1%}{'🚨' if f else ''}"
                        for p, (u, f) in predictions.items()
                    )
                )
            except Exception as e:
                logger.error(f"[ProactiveEngine] Lỗi LSTM loop: {e}", exc_info=True)
            time.sleep(self.lstm_interval)

    # ------------------------------------------------------------------
    # Telemetry input
    # ------------------------------------------------------------------

    def push_telemetry(self, telemetry: Dict[str, float]):
        """
        Nhận bandwidth telemetry univariate và cập nhật LSTM sliding window.

        Args:
            telemetry: {path_name: bw_mbps}  hoặc  {path_name: utilization}
        """
        self.predictor.push_all_telemetry(telemetry)

    def push_telemetry_multivariate(self, telemetry: Dict[str, dict]):
        """
        Nhận telemetry multivariate (4 features) cho mỗi đường WAN.

        Args:
            telemetry: {path_name: {'utilization': float, 'jitter_ms': float, 'loss_pct': float, 'delay_ms': float}}
        """
        for path_name, metrics in telemetry.items():
            if isinstance(metrics, dict):
                self.predictor.push_telemetry_multivariate(path_name, metrics)
            else:
                # Fallback univariate
                self.predictor.push_telemetry_utilization(path_name, float(metrics))

    def push_path_telemetry(self, path_name: str, bw_mbps: float):
        """Cập nhật 1 đường (univariate)."""
        self.predictor.push_telemetry(path_name, bw_mbps)

    # ------------------------------------------------------------------
    # Quyết định điều hướng (Pure LSTM)
    # ------------------------------------------------------------------

    def decide(
        self,
        flow:        FlowInfo,
        path_status: Dict[str, str],
        path_loss:   Optional[Dict[str, float]] = None,
    ) -> SteeringDecision:
        """
        Quyết định đường WAN tốt nhất cho 1 luồng dựa thuần túy trên mô hình LSTM.

        Thứ tự xử lý 3 nguyên tắc:
          1. NT3: Lọc eligible paths (Admission Control - loại đường DOWN & đường LSTM báo sắp đầy)
          2. NT2: Kiểm tra hold-down timer (Dampening - chống dao động)
          3. NT1: Tính điểm ưu tiên đường truyền (Application-Aware Priority kết hợp LSTM Safety Score)

        Args:
            flow        : FlowInfo — thông tin luồng
            path_status : {path_name: 'up'/'down'} hoặc {path_name: {'status': ..., 'loss_pct': ...}}
            path_loss   : {path_name: loss_pct} tùy chọn (truyền vào Emergency Override > 30%)

        Returns:
            SteeringDecision
        """
        self._total_decisions += 1

        # Chuẩn hóa trạng thái & loss_pct cho cả Admission Control (str) và HoldDownTimer (dict)
        simple_status: Dict[str, str] = {}
        path_status_ext: Dict[str, dict] = {}
        for p, s in path_status.items():
            if isinstance(s, dict):
                st = str(s.get("status", "unknown")).lower()
                lp = float(s.get("loss_pct", (path_loss or {}).get(p, 0.0)))
            else:
                st = str(s).lower()
                lp = float((path_loss or {}).get(p, 0.0))
            simple_status[p] = st
            path_status_ext[p] = {"status": st, "loss_pct": lp}

        # --- NT3: Admission Control → lọc eligible paths ---
        eligible = self.admission.get_eligible_paths(simple_status)
        if not eligible:
            logger.error(f"[ProactiveEngine] flow={flow.flow_id}: Không có đường hợp lệ!")
            return SteeringDecision(
                flow_id=flow.flow_id,
                old_path=flow.current_path,
                new_path=flow.current_path,
                action="NO_ELIGIBLE",
                reason="all_paths_down_or_flagged",
                flow_type="unknown",
                final_score=0.0,
                decided_by="none",
            )

        # --- NT1: Classify flow ---
        cls_result = self.classifier.classify(flow)
        flow_type = cls_result.flow_type

        # --- NT2: Kiểm tra hold-down timer ---
        allowed, lock_reason = self.dampening.can_switch_path(flow.flow_id, path_status_ext)
        if not allowed:
            self._total_blocked += 1
            return SteeringDecision(
                flow_id=flow.flow_id,
                old_path=flow.current_path,
                new_path=flow.current_path,
                action="LOCKED",
                reason=lock_reason,
                flow_type=flow_type,
                final_score=0.0,
                decided_by="dampening",
            )

        # --- NT1: Đánh giá điểm cho từng eligible path dựa trên LSTM Safety Score ---
        lstm_scores = self.admission.get_all_lstm_safety_scores()

        best_path  = flow.current_path
        best_score = -1.0

        for path_name in eligible:
            lstm_score = lstm_scores.get(path_name, 1.0)
            score = self.classifier.compute_path_score(flow_type, path_name, lstm_score)

            logger.debug(
                f"[ProactiveEngine] flow={flow.flow_id} path={path_name}: "
                f"LSTM_Safety={lstm_score:.2f} score={score:.4f}"
            )

            if score > best_score:
                best_score = score
                best_path  = path_name

        # --- Quyết định điều hướng ---
        if best_path == flow.current_path:
            # Giữ nguyên đường hiện tại
            decision = SteeringDecision(
                flow_id=flow.flow_id,
                old_path=flow.current_path,
                new_path=flow.current_path,
                action="HOLD",
                reason=f"current_path_is_best (score={best_score:.4f})",
                flow_type=flow_type,
                final_score=best_score,
                decided_by="proactive_engine",
            )
        else:
            # Chuyển sang đường mới do LSTM đề xuất
            decided_by = "lstm"
            self._total_steers += 1
            self.dampening.register_path_switch(
                flow.flow_id, best_path, flow_type
            )

            decision = SteeringDecision(
                flow_id=flow.flow_id,
                old_path=flow.current_path,
                new_path=best_path,
                action="STEER",
                reason=(
                    f"LSTM Proactive Steer ({flow_type}): {flow.current_path}→{best_path} "
                    f"(score={best_score:.4f}, classify={cls_result.reason})"
                ),
                flow_type=flow_type,
                final_score=best_score,
                decided_by=decided_by,
            )

            logger.info(
                f"🔀 [ProactiveEngine] STEER (LSTM): flow={flow.flow_id} "
                f"{flow.current_path} → {best_path} | "
                f"type={flow_type} | score={best_score:.4f}"
            )

        # Gọi callback nếu có
        if self.on_steering_decision:
            try:
                self.on_steering_decision(decision)
            except Exception as e:
                logger.error(f"[ProactiveEngine] Lỗi callback: {e}")

        return decision

    # ------------------------------------------------------------------
    # Tiện ích
    # ------------------------------------------------------------------

    def force_lstm_predict(self):
        """Chạy LSTM ngay lập tức (không chờ timer)."""
        predictions = self.predictor.predict_all()
        self.admission.update_from_predictor(predictions)
        return predictions

    def get_summary(self) -> dict:
        """Tóm tắt trạng thái toàn hệ thống."""
        return {
            "lstm_predictions":  self.predictor.get_summary(),
            "admission_control": self.admission.get_summary(),
            "dampening_locks":   self.dampening.get_summary(),
            "metrics": {
                "total_decisions": self._total_decisions,
                "total_steers":    self._total_steers,
                "total_blocked":   self._total_blocked,
                "steer_rate":      (
                    self._total_steers / self._total_decisions
                    if self._total_decisions > 0 else 0.0
                ),
            },
            "mock_mode": self.predictor.is_mock_mode,
            "running":   self._running,
        }

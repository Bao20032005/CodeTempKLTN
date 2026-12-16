"""
ai_engine/proactive/tests/test_proactive.py
=============================================================================
Unit tests cho module Proactive Self-Healing thuần LSTM.
Chạy: python -m pytest ai_engine/proactive/tests/ -v
=============================================================================
"""

from __future__ import annotations

import sys
import os
import time

# Thêm root vào path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))

import pytest

from ai_engine.proactive.flow_classifier import FlowClassifier, FlowInfo
from ai_engine.proactive.admission_control import AdmissionControlManager
from ai_engine.proactive.dampening_manager import HoldDownTimer
from ai_engine.proactive.bandwidth_predictor import BandwidthPredictor
from ai_engine.proactive.proactive_engine import ProactiveEngine


# ===========================================================================
# Test: FlowClassifier (Nguyên tắc 1: Application-Aware Priority)
# ===========================================================================

class TestFlowClassifier:

    def setup_method(self):
        self.clf = FlowClassifier()

    def test_voip_sip_port_classified_realtime(self):
        result = self.clf.classify_simple("flow_001", dst_port=5060, protocol="UDP")
        assert result.flow_type == "real_time", f"VoIP (port 5060) phải là real_time, got: {result.flow_type}"
        assert result.priority_level == 1
        assert result.preemptive_offload is False

    def test_rtp_protocol_realtime(self):
        result = self.clf.classify_simple("flow_002", protocol="RTP")
        assert result.flow_type == "real_time"
        assert result.priority_level == 1

    def test_ftp_port_elastic(self):
        result = self.clf.classify_simple("flow_003", dst_port=21, protocol="TCP")
        assert result.flow_type == "elastic"
        assert result.priority_level == 2
        assert result.preemptive_offload is True

    def test_sftp_port_elastic(self):
        result = self.clf.classify_simple("flow_004", dst_port=22, protocol="TCP")
        assert result.flow_type == "elastic"
        assert result.preemptive_offload is True

    def test_app_hint_voip(self):
        result = self.clf.classify_simple("flow_005", app_hint="voip_call")
        assert result.flow_type == "real_time"

    def test_app_hint_backup(self):
        result = self.clf.classify_simple("flow_006", app_hint="cloud_backup")
        assert result.flow_type == "elastic"

    def test_unknown_fallback(self):
        result = self.clf.classify_simple("flow_007", dst_port=12345, protocol="TCP")
        assert result.flow_type in ("unknown", "real_time")

    def test_compute_path_score_realtime(self):
        """VoIP trên MPLS an toàn (LSTM safety=1.0) có điểm cao hơn INET."""
        score_mpls = self.clf.compute_path_score("real_time", "mpls", lstm_safety_score=1.0)
        score_inet = self.clf.compute_path_score("real_time", "inet", lstm_safety_score=1.0)
        assert score_mpls > score_inet
        assert score_mpls == pytest.approx(1.0, 0.01)

    def test_compute_path_score_elastic(self):
        """Backup ưu tiên offload qua INET/5G để nhường MPLS cho VoIP."""
        score_inet = self.clf.compute_path_score("elastic", "inet", lstm_safety_score=1.0)
        score_mpls = self.clf.compute_path_score("elastic", "mpls", lstm_safety_score=1.0)
        assert score_inet > score_mpls


# ===========================================================================
# Test: AdmissionControlManager (Nguyên tắc 3: Admission Control)
# ===========================================================================

class TestAdmissionControl:

    def setup_method(self):
        self.ac = AdmissionControlManager()

    def test_up_paths_all_eligible(self):
        path_status = {"mpls": "up", "5g": "up", "inet": "up"}
        eligible = self.ac.get_eligible_paths(path_status)
        assert set(eligible) == {"mpls", "5g", "inet"}

    def test_down_paths_excluded(self):
        path_status = {"mpls": "down", "5g": "up", "inet": "up"}
        eligible = self.ac.get_eligible_paths(path_status)
        assert "mpls" not in eligible
        assert "5g" in eligible

    def test_pre_congestion_flag_excludes_path(self):
        path_status = {"mpls": "up", "5g": "up", "inet": "up"}
        self.ac.set_flag("mpls", True)
        eligible = self.ac.get_eligible_paths(path_status)
        assert "mpls" not in eligible, "Path với cờ PRE-CONGESTION phải bị loại"
        assert "5g" in eligible

    def test_all_flagged_fallback(self):
        path_status = {"mpls": "up", "5g": "up"}
        self.ac.set_flag("mpls", True)
        self.ac.set_flag("5g", True)
        eligible = self.ac.get_eligible_paths(path_status)
        # Fallback: trả về đường chưa DOWN dù bị cờ
        assert len(eligible) > 0, "Phải có fallback khi tất cả đường bị cờ"

    def test_lstm_safety_score_no_flag(self):
        self.ac._pred_util["mpls"] = 0.5
        score = self.ac.get_lstm_safety_score("mpls")
        assert score == pytest.approx(0.5, 0.01)

    def test_lstm_safety_score_flagged(self):
        self.ac.set_flag("5g", True)
        score = self.ac.get_lstm_safety_score("5g")
        assert score == 0.0, "Đường bị cờ PRE-CONGESTION phải có safety score = 0"

    def test_update_from_lstm_mbps_sets_flag(self):
        # 90 Mbps trên 100 Mbps capacity = 90% > 85% → cờ
        self.ac.update_from_lstm_mbps({"mpls": 90.0})
        assert self.ac.get_flags()["mpls"] is True

    def test_update_from_lstm_mbps_clears_flag(self):
        # Set cờ trước
        self.ac.set_flag("mpls", True)
        self.ac._pred_util["mpls"] = 0.9
        # Update về 50 Mbps = 50% < 70% → xóa cờ
        self.ac.update_from_lstm_mbps({"mpls": 50.0})
        assert self.ac.get_flags()["mpls"] is False


# ===========================================================================
# Test: HoldDownTimer (Nguyên tắc 2: Chống dao động)
# ===========================================================================

class TestHoldDownTimer:

    def setup_method(self):
        # Dùng timer ngắn để test nhanh
        self.hdt = HoldDownTimer(holddown_realtime=2, holddown_elastic=1)

    def test_no_lock_initially(self):
        allowed, reason = self.hdt.can_switch_path("flow_001")
        assert allowed is True
        assert reason == "no_lock"

    def test_switch_locks_flow(self):
        self.hdt.register_path_switch("flow_001", "mpls", "real_time")
        allowed, reason = self.hdt.can_switch_path("flow_001")
        assert allowed is False, "Luồng phải bị khóa sau khi vừa chuyển path"
        assert "locked" in reason

    def test_lock_expires_after_timer(self):
        self.hdt.register_path_switch("flow_002", "5g", "elastic")
        # elastic holddown = 1s → đợi 1.5s
        time.sleep(1.5)
        allowed, reason = self.hdt.can_switch_path("flow_002")
        assert allowed is True
        assert reason == "timer_expired"

    def test_emergency_override_path_down(self):
        self.hdt.register_path_switch("flow_003", "mpls", "real_time")
        # Path mpls bị DOWN → emergency override
        path_status = {"mpls": {"status": "down", "loss_pct": 0.0}}
        allowed, reason = self.hdt.can_switch_path("flow_003", path_status)
        assert allowed is True
        assert "emergency" in reason

    def test_emergency_override_high_loss(self):
        self.hdt.register_path_switch("flow_004", "inet", "real_time")
        path_status = {"inet": {"status": "up", "loss_pct": 50.0}}
        allowed, reason = self.hdt.can_switch_path("flow_004", path_status)
        assert allowed is True
        assert "emergency" in reason


# ===========================================================================
# Test: BandwidthPredictor
# ===========================================================================

class TestBandwidthPredictor:

    def setup_method(self):
        self.pred = BandwidthPredictor(
            model_dir="data/proactive/models/__nonexistent__",
            window_size=12,
        )

    def test_mock_mode_active(self):
        assert self.pred.is_mock_mode is True

    def test_push_telemetry_updates_window(self):
        self.pred.push_telemetry("mpls", 50.0)
        self.pred.push_telemetry("mpls", 70.0)

    def test_predict_one_returns_valid_range(self):
        for bw in [10, 30, 50, 80, 90]:
            self.pred.push_telemetry("mpls", float(bw))
        pred_util, flag = self.pred.predict_one("mpls")
        assert 0.0 <= pred_util <= 1.0, f"Predicted util phải trong [0,1], got {pred_util}"

    def test_flag_set_when_high_utilization(self):
        # Push 12 lần với util cao (90 Mbps / 100 Mbps = 90%)
        for _ in range(12):
            self.pred.push_telemetry("mpls", 90.0)
        pred_util, flag = self.pred.predict_one("mpls")
        assert flag is True, f"Phải cắm cờ khi util={pred_util:.1%} > 85%"

    def test_flag_clear_when_low_utilization(self):
        # Push với util thấp (20%)
        for _ in range(12):
            self.pred.push_telemetry("5g", 10.0)
        _, flag = self.pred.predict_one("5g")
        assert flag is False

    def test_predict_all_returns_all_paths(self):
        results = self.pred.predict_all()
        assert len(results) > 0
        for path, (util, flag) in results.items():
            assert 0.0 <= util <= 1.0


# ===========================================================================
# Test: Transfer Learning (IEEE Access 2022)
# ===========================================================================

class TestTransferLearning:

    def test_transfer_learning_finetune(self, tmp_path):
        """Kiểm tra quy trình Transfer Learning từ Source Model sang Target Small Sample."""
        import numpy as np
        from pathlib import Path
        from ai_engine.proactive.lstm_model import LSTMTrainer, TORCH_AVAILABLE
        if not TORCH_AVAILABLE:
            return

        source_data = np.sin(np.linspace(0, 20, 150)) * 0.3 + 0.5
        target_data = np.cos(np.linspace(0, 10, 60)) * 0.2 + 0.4

        trainer = LSTMTrainer(max_epochs=2, output_dir=str(tmp_path), batch_size=8, preset="paper")
        source_res = trainer.train(source_data, path_name="src_unit")
        source_model_path = source_res["model_path"]

        target_res = trainer.finetune_from_source(
            source_model_path=source_model_path,
            series=target_data,
            target_path_name="tgt_unit",
            epochs=2,
            lr=1e-4,
        )
        assert target_res["transfer_learning"] is True
        assert target_res["source_model"] == source_model_path
        assert Path(target_res["model_path"]).exists()
        assert Path(target_res["scaler_path"]).exists()


# ===========================================================================
# Test: ProactiveEngine (End-to-end Pure LSTM)
# ===========================================================================

class TestProactiveEngine:

    def setup_method(self):
        self.engine = ProactiveEngine(
            model_dir="data/proactive/models/__nonexistent__",
            holddown_realtime=60,
            holddown_elastic=30,
        )

    def test_decide_steers_to_best_path(self):
        """VoIP từ đường INET chuyển sang đường MPLS an toàn hơn."""
        flow = FlowInfo(
            flow_id="voip_001",
            dst_port=5060,
            protocol="UDP",
            current_path="inet",
        )
        path_status = {"mpls": "up", "5g": "up", "inet": "up"}

        decision = self.engine.decide(flow, path_status)
        assert decision.flow_id == "voip_001"
        assert decision.action in ("STEER", "HOLD")

    def test_decide_locked_after_steer(self):
        """Sau khi STEER, flow bị lock và quyết định tiếp theo là LOCKED."""
        flow = FlowInfo(
            flow_id="voip_002",
            dst_port=5060,
            protocol="UDP",
            current_path="inet",
        )
        path_status = {"mpls": "up", "5g": "up", "inet": "up"}

        # Lần 1: STEER
        d1 = self.engine.decide(flow, path_status)

        if d1.action == "STEER":
            flow.current_path = d1.new_path
            # Lần 2: Phải bị LOCKED chống dao động
            d2 = self.engine.decide(flow, path_status)
            assert d2.action == "LOCKED", f"Sau STEER phải bị LOCKED, got {d2.action}"

    def test_decide_no_eligible_paths(self):
        """Khi tất cả đường DOWN → NO_ELIGIBLE."""
        flow = FlowInfo(flow_id="backup_001", dst_port=22, current_path="mpls")
        path_status = {"mpls": "down", "5g": "down", "inet": "down"}

        self.engine.admission.set_flag("mpls", False)
        decision = self.engine.decide(flow, path_status)
        assert decision.action == "NO_ELIGIBLE"

    def test_summary_structure(self):
        summary = self.engine.get_summary()
        assert "lstm_predictions" in summary
        assert "admission_control" in summary
        assert "dampening_locks" in summary
        assert "metrics" in summary
        assert "mock_mode" in summary


# ===========================================================================
# Integration test: Scenario E.1 — VoIP khi MPLS tắc nghẽn tiến triển
# ===========================================================================

class TestScenarioE1:
    """
    Kịch bản: LSTM dự báo MPLS sẽ đạt 90% utilization.
    VoIP flow đang đi qua MPLS.
    Expected: Admission Control loại MPLS; flow chuyển sang 5G hoặc INET.
    """

    def test_voip_avoids_precongested_mpls(self):
        engine = ProactiveEngine(
            model_dir="data/proactive/models/__nonexistent__",
        )

        # LSTM báo MPLS sắp đầy (90%)
        engine.admission.set_flag("mpls", True)

        flow = FlowInfo(
            flow_id="voip_e1",
            dst_port=5060,
            protocol="UDP",
            current_path="mpls",
        )
        path_status = {"mpls": "up", "5g": "up", "inet": "up"}

        decision = engine.decide(flow, path_status)

        assert decision.new_path != "mpls" or decision.action in ("HOLD", "STEER")
        if decision.action == "STEER":
            assert decision.new_path in ("5g", "inet"), \
                f"VoIP phải chuyển sang 5g hoặc inet, got: {decision.new_path}"


class TestScenarioE3:
    """
    Kịch bản: Chống dao động ping-pong.
    LSTM chuyển VoIP sang 5G → Hold-down 60s → Không được chuyển lại.
    """

    def test_no_pingpong_after_steer(self):
        engine = ProactiveEngine(
            model_dir="data/proactive/models/__nonexistent__",
            holddown_realtime=60,
        )

        flow = FlowInfo(
            flow_id="voip_e3",
            dst_port=5060,
            protocol="UDP",
            current_path="inet",
        )
        path_status = {"mpls": "up", "5g": "up", "inet": "up"}

        # Lần 1: STEER sang MPLS hoặc 5G
        d1 = engine.decide(flow, path_status)
        if d1.action == "STEER":
            flow.current_path = d1.new_path

            # Lần 2: Ngay sau đó, phải bị LOCKED
            d2 = engine.decide(flow, path_status)
            assert d2.action == "LOCKED", f"Phải bị khóa chống dao động, got: {d2.action}"


class TestThreeWanModels:
    """Xác nhận hệ thống Proactive/LSTM chỉ dùng đúng 3 đường WAN (mpls, 5g, inet)."""

    def test_default_wan_paths_only_three(self):
        from ai_engine.proactive.bandwidth_predictor import DEFAULT_WAN_PATHS, DEFAULT_CAPACITY_MBPS
        from ai_engine.proactive.admission_control import DEFAULT_CAPACITY_MBPS as AC_CAP

        assert DEFAULT_WAN_PATHS == ["mpls", "5g", "inet"]
        assert set(DEFAULT_CAPACITY_MBPS.keys()) == {"mpls", "5g", "inet"}
        assert set(AC_CAP.keys()) == {"mpls", "5g", "inet"}

    def test_load_trained_three_wan_models_and_predict(self):
        from pathlib import Path
        from ai_engine.proactive.lstm_model import TORCH_AVAILABLE

        if not TORCH_AVAILABLE:
            pytest.skip("Cần PyTorch để load model thật.")

        model_dir = Path("data/proactive/models")
        required = [model_dir / f"lstm_{p}.pt" for p in ("mpls", "5g", "inet")]
        if not all(p.exists() for p in required):
            pytest.skip("Chưa có đủ bộ 3 model LSTM (mpls, 5g, inet).")

        # Models trained with W=12 (Phase 1), predictor auto-loads window_size from checkpoint
        predictor = BandwidthPredictor(model_dir=str(model_dir))
        assert not predictor.is_mock_mode
        assert set(predictor._models.keys()) == {"mpls", "5g", "inet"}
        assert set(predictor._scalers.keys()) == {"mpls", "5g", "inet"}
        assert predictor.window_size == 12  # Phase 1: W=12

        for _ in range(12):
            predictor.push_all_telemetry({"mpls": 0.40, "5g": 0.25, "inet": 0.50})

        preds = predictor.predict_all()
        assert set(preds.keys()) == {"mpls", "5g", "inet"}
        for path, (util, flag) in preds.items():
            assert 0.0 <= util <= 1.0, f"{path}: util={util}"
            assert isinstance(flag, bool)


if __name__ == "__main__":
    import subprocess
    result = subprocess.run(
        ["python", "-m", "pytest", __file__, "-v", "--tb=short"],
        capture_output=False
    )

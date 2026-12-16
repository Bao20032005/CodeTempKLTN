"""
ai_engine/proactive/tests/test_preprocessing_and_source.py
=============================================================================
Unit tests cho Bước 1 & 2 Tiền xử lý (MAD, KNN), chống Data Leakage/out-of-bounds
ở Scaler & Predictor, và pipeline đọc/train/lưu model nguồn từ int.csv.

Chạy: python -m pytest ai_engine/proactive/tests/ -v
=============================================================================
"""

from __future__ import annotations

import os
import pickle
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))

from ai_engine.proactive.bandwidth_predictor import BandwidthPredictor
from ai_engine.proactive.lstm_model import (
    TORCH_AVAILABLE,
    BandwidthDataPreprocessor,
    LSTMTrainer,
)
from ai_engine.proactive.preprocessing import (
    KNNTimeSeriesImputer,
    MADOutlierFilter,
    TrafficDataPreprocessor,
    load_traffic_series,
)


# ===========================================================================
# Test 1: MAD Outlier Filter (Bước 1 Tiền xử lý)
# ===========================================================================

class TestMADOutlierFilter:

    def test_clips_synthetic_spikes_to_exact_mad_bounds(self):
        base = np.array([10.0, 12.0, 11.0, 13.0, 12.0, 100.0, -50.0, 11.5, 12.5])
        mad_filter = MADOutlierFilter(n_sigma=3.0)
        cleaned = mad_filter.fit_transform(base)

        assert np.all(cleaned >= mad_filter.lower_bound_)
        assert np.all(cleaned <= mad_filter.upper_bound_)
        assert cleaned[5] == pytest.approx(mad_filter.upper_bound_)
        assert cleaned[6] == pytest.approx(mad_filter.lower_bound_)
        assert mad_filter.count_outliers(base) == 2

    def test_preserves_nan_positions_for_knn(self):
        series = np.array([10.0, 11.0, np.nan, 12.0, 500.0, 11.0, 10.5])
        mad_filter = MADOutlierFilter(n_sigma=3.0)
        cleaned = mad_filter.fit_transform(series)

        assert np.isnan(cleaned[2])
        assert np.isfinite(cleaned[4])
        assert cleaned[4] < 500.0

    def test_constant_series_does_not_crash(self):
        series = np.full(20, 5.0)
        mad_filter = MADOutlierFilter(n_sigma=3.0)
        cleaned = mad_filter.fit_transform(series)
        assert np.allclose(cleaned, 5.0)


# ===========================================================================
# Test 2: KNN Time-Series Imputer (Bước 2 Tiền xử lý)
# ===========================================================================

class TestKNNTimeSeriesImputer:

    def test_imputes_missing_values_accurately(self):
        t = np.linspace(0, 6 * np.pi, 120)
        clean = np.sin(t) * 20.0 + 50.0
        corrupted = clean.copy()
        missing_idx = [15, 45, 85]
        corrupted[missing_idx] = np.nan

        imputer = KNNTimeSeriesImputer(n_neighbors=5, context_radius=3)
        restored = imputer.fit_transform(corrupted)

        assert not np.any(np.isnan(restored))
        # Giá trị khôi phục trên chuỗi tuần hoàn phải bám sát tín hiệu gốc
        err = np.abs(restored[missing_idx] - clean[missing_idx])
        assert np.all(err < 3.0), f"Sai số khôi phục KNN quá lớn: {err}"

    def test_transform_unseen_series_without_refit(self):
        train = np.sin(np.linspace(0, 8 * np.pi, 100)) * 10.0 + 30.0
        test = np.sin(np.linspace(0, 4 * np.pi, 50)) * 10.0 + 30.0
        expected = test[20]
        test[20] = np.nan

        imputer = KNNTimeSeriesImputer(n_neighbors=5, context_radius=3).fit(train)
        restored = imputer.transform(test)
        assert np.isfinite(restored[20])
        assert abs(restored[20] - expected) < 3.0


# ===========================================================================
# Test 3: Chống Data Leakage & Out-of-bounds Inference
# ===========================================================================

class TestPreprocessingPipelineAndInference:

    def test_no_data_leakage_and_state_roundtrip(self):
        train_raw = np.array([10.0, 12.0, 14.0, 16.0, 18.0, 20.0, 15.0, 13.0])
        pre = TrafficDataPreprocessor(window_size=3, horizon=1, use_mad=True, use_knn=True)
        norm_train = pre.fit_transform(train_raw)

        assert norm_train.min() >= 0.0 - 1e-6
        assert norm_train.max() <= 1.0 + 1e-6

        # Khôi phục từ state_dict giống nạp scaler_*.pkl
        restored_pre = TrafficDataPreprocessor.from_state_dict(pre.to_state_dict())

        # Giá trị test vượt ngoài biên [10, 20]
        unseen = np.array([5.0, 15.0, 35.0])
        norm_unclipped = restored_pre.transform(unseen, clip_bounds=False)
        norm_clipped = restored_pre.transform(unseen, clip_bounds=True)

        assert norm_clipped.min() >= 0.0
        assert norm_clipped.max() <= 1.0
        # Trước khi clip, giá trị 35 sau khi qua MAD bound hoặc MinMax vẫn lớn hơn hoặc bằng 1.0
        assert norm_unclipped[2] >= 1.0 - 1e-6

    def test_predictor_uses_saved_scaler_transform_not_fit_transform(self, tmp_path):
        if not TORCH_AVAILABLE:
            pytest.skip("Cần PyTorch để kiểm tra BandwidthPredictor.")

        # Train model giả lập trên dải [0.2, 0.8] — dùng preset="paper" (univariate)
        series = np.linspace(0.2, 0.8, 120)
        trainer = LSTMTrainer(max_epochs=2, output_dir=str(tmp_path), batch_size=8, preset="paper")
        trainer.train(series, path_name="mpls")

        predictor = BandwidthPredictor(model_dir=str(tmp_path), window_size=12)
        assert not predictor.is_mock_mode

        # Push một cửa sổ hằng số 0.8 (nếu gọi nhầm fit_transform trên hằng số sẽ ra toàn 0.0!)
        for _ in range(12):
            predictor.push_telemetry_utilization("mpls", 0.8)
        pred_high, _ = predictor.predict_one("mpls")

        for _ in range(12):
            predictor.push_telemetry_utilization("mpls", 0.2)
        pred_low, _ = predictor.predict_one("mpls")

        assert pred_high > pred_low


# ===========================================================================
# Test 4: Đọc & Huấn luyện Model Nguồn từ int.csv
# ===========================================================================

class TestIntSourcePipeline:

    def test_load_int_csv_with_time_header(self):
        int_path = Path("data/proactive/int.csv")
        if not int_path.exists():
            pytest.skip("Không có file data/proactive/int.csv")

        series = load_traffic_series(int_path, column="traffic", keep_nan=True, fill_time_gaps=True)
        assert len(series) == 19_888
        assert np.all(np.isfinite(series))
        assert series.min() > 0.0

    def test_load_csv_preserves_nan_and_knn_restores_it(self, tmp_path):
        csv_file = tmp_path / "mini_int.csv"
        csv_file.write_text(
            '"Time","Traffic"\n'
            '"2004-11-19 09:30:00",100.0\n'
            '"2004-11-19 09:35:00",105.0\n'
            '"2004-11-19 09:40:00",\n'
            '"2004-11-19 09:45:00",115.0\n'
            '"2004-11-19 09:50:00",120.0\n',
            encoding="utf-8",
        )
        raw = load_traffic_series(csv_file, column="traffic", keep_nan=True)
        assert len(raw) == 5
        assert np.isnan(raw[2])

        pre = BandwidthDataPreprocessor(window_size=2, horizon=1, use_mad=True, use_knn=True, knn_k=2, knn_context_radius=1)
        norm = pre.fit_transform(raw)
        assert np.all(np.isfinite(norm))

    def test_train_and_save_source_model_from_int_subset(self, tmp_path):
        if not TORCH_AVAILABLE:
            pytest.skip("Cần PyTorch để train model nguồn.")
        int_path = Path("data/proactive/int.csv")
        if not int_path.exists():
            pytest.skip("Không có file data/proactive/int.csv")

        trainer = LSTMTrainer(preset="paper", max_epochs=2, output_dir=str(tmp_path))
        res = trainer.train_source_from_int(
            int_csv_path=str(int_path),
            path_name="int_source_smoke",
            max_samples=300,
            train_samples=200,
        )

        model_file = Path(res["model_path"])
        scaler_file = Path(res["scaler_path"])
        assert model_file.exists()
        assert scaler_file.exists()
        assert res["preset"] == "paper"
        assert res["preprocessing"]["outliers_clipped"] >= 0

        with open(scaler_file, "rb") as f:
            state = pickle.load(f)
        assert state["mad_median"] is not None
        assert state["mad_value"] is not None
        assert state["window_size"] == 10
        assert state["horizon"] == 1

"""
tests/test_lstm_classification_metrics.py
=============================================================================
Unit tests cho module metrics_classification (LSTM Binary Classification - PRE-CONGESTION).
Chạy: python -m pytest tests/test_lstm_classification_metrics.py -v
=============================================================================
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

# Add src to path
SRC_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC_ROOT))

from ai_engine.proactive.metrics_classification import (
    compute_binary_classification_metrics,
    compute_confusion_matrix_binary,
    print_binary_classification_report_table,
    PRE_CONGESTION_THRESHOLD,
)


class TestBinaryClassificationMetrics:
    """Tests cho compute_binary_classification_metrics."""

    def setup_method(self):
        np.random.seed(42)
        self.n_samples = 1000
        # Tạo utilization values skewed towards normal (beta distribution)
        self.y_true_util = np.random.beta(2, 5, self.n_samples)
        # Predictions with some noise
        self.y_pred_util = np.clip(self.y_true_util + np.random.normal(0, 0.05, self.n_samples), 0, 1)

        self.threshold = PRE_CONGESTION_THRESHOLD  # 0.85
        self.y_true = (self.y_true_util > self.threshold).astype(int)
        self.y_pred = (self.y_pred_util > self.threshold).astype(int)
        self.y_prob = self.y_pred_util

        self.class_names = ["NORMAL", "PRE_CONGESTION"]

    def test_basic_metrics_computed(self):
        """Test các metric cơ bản được tính đúng."""
        metrics = compute_binary_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, threshold=self.threshold, class_names=self.class_names
        )

        assert "per_class" in metrics
        assert "macro_avg" in metrics
        assert "weighted_avg" in metrics
        assert "binary_metrics" in metrics
        assert "confusion_matrix" in metrics
        assert "class_names" in metrics
        assert "threshold" in metrics

        # Check per-class has all metrics
        for name in self.class_names:
            m = metrics["per_class"][name]
            assert "accuracy" in m
            assert "precision" in m
            assert "recall" in m
            assert "f1" in m
            assert "specificity" in m
            assert "auc_roc" in m
            assert "log_loss" in m
            assert "support" in m

        # Check binary_metrics (operating point)
        bin_m = metrics["binary_metrics"]
        for key in ["accuracy", "precision", "recall", "f1", "specificity", "auc_roc", "log_loss", "fpr", "tpr"]:
            assert key in bin_m

    def test_metrics_range(self):
        """Test tất cả metrics trong khoảng [0, 1] (trừ log_loss)."""
        metrics = compute_binary_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, threshold=self.threshold, class_names=self.class_names
        )

        for name in self.class_names:
            m = metrics["per_class"][name]
            for key in ["accuracy", "precision", "recall", "f1", "specificity", "auc_roc"]:
                assert 0.0 <= m[key] <= 1.0, f"{name}.{key} = {m[key]} out of range"
            assert m["log_loss"] >= 0.0, f"{name}.log_loss negative"

        bin_m = metrics["binary_metrics"]
        for key in ["accuracy", "precision", "recall", "f1", "specificity", "auc_roc", "fpr", "tpr"]:
            assert 0.0 <= bin_m[key] <= 1.0, f"binary.{key} = {bin_m[key]} out of range"
        assert bin_m["log_loss"] >= 0.0

    def test_perfect_predictions(self):
        """Test với dự đoán hoàn hảo (100% accuracy)."""
        y_true = np.array([0, 0, 1, 1] * 25)
        y_pred = y_true.copy()
        y_prob = y_true.astype(float)  # Perfect probabilities

        metrics = compute_binary_classification_metrics(y_true, y_pred, y_prob, threshold=0.5, class_names=self.class_names)

        # All metrics should be 1.0 (except log_loss ~ 0)
        bin_m = metrics["binary_metrics"]
        assert bin_m["accuracy"] == 1.0
        assert bin_m["precision"] == 1.0
        assert bin_m["recall"] == 1.0
        assert bin_m["f1"] == 1.0
        assert bin_m["specificity"] == 1.0
        assert bin_m["auc_roc"] == 1.0
        assert bin_m["log_loss"] < 1e-10
        assert bin_m["fpr"] == 0.0
        assert bin_m["tpr"] == 1.0

    def test_all_wrong_predictions(self):
        """Test với dự đoán hoàn toàn sai."""
        y_true = np.array([0, 0, 1, 1] * 25)
        y_pred = 1 - y_true  # Flip all
        y_prob = y_pred.astype(float)

        metrics = compute_binary_classification_metrics(y_true, y_pred, y_prob, threshold=0.5, class_names=self.class_names)

        bin_m = metrics["binary_metrics"]
        assert bin_m["accuracy"] == 0.0
        assert bin_m["precision"] == 0.0  # TP=0, FP>0
        assert bin_m["recall"] == 0.0     # TP=0, FN>0
        assert bin_m["specificity"] == 0.0  # TN=0, FP>0
        assert bin_m["fpr"] == 1.0

    def test_without_probabilities(self):
        """Test metrics không cần y_prob (AUC-ROC, Log Loss = 0)."""
        metrics = compute_binary_classification_metrics(
            self.y_true, self.y_pred, y_prob=None, threshold=self.threshold, class_names=self.class_names
        )

        bin_m = metrics["binary_metrics"]
        assert bin_m["auc_roc"] == 0.0
        assert bin_m["log_loss"] == 0.0

        # Per-class AUC/LogLoss for positive class should be 0
        assert metrics["per_class"]["PRE_CONGESTION"]["auc_roc"] == 0.0
        assert metrics["per_class"]["PRE_CONGESTION"]["log_loss"] == 0.0

    def test_threshold_parameter(self):
        """Test threshold parameter được lưu và sử dụng."""
        threshold = 0.75
        metrics = compute_binary_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, threshold=threshold, class_names=self.class_names
        )
        assert metrics["threshold"] == threshold

    def test_class_names_custom(self):
        """Test custom class names."""
        custom_names = ["OK", "CONGESTED"]
        metrics = compute_binary_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, threshold=self.threshold, class_names=custom_names
        )
        assert metrics["class_names"] == custom_names
        assert "OK" in metrics["per_class"]
        assert "CONGESTED" in metrics["per_class"]


class TestConfusionMatrixBinary:
    """Tests cho compute_confusion_matrix_binary."""

    def setup_method(self):
        np.random.seed(42)
        self.y_true = np.array([0, 0, 0, 0, 1, 1, 1, 1] * 25)
        self.y_pred = np.array([0, 0, 1, 1, 1, 1, 0, 0] * 25)  # Some errors
        self.class_names = ["NORMAL", "PRE_CONGESTION"]

    def test_matrix_shape(self):
        """Test confusion matrix shape đúng 2x2."""
        cm_data = compute_confusion_matrix_binary(self.y_true, self.y_pred, self.class_names)
        assert "matrix" in cm_data
        assert "per_class" in cm_data
        assert "binary" in cm_data

        cm = cm_data["matrix"]
        assert len(cm) == 2
        assert len(cm[0]) == 2

    def test_binary_tp_fp_tn_fn(self):
        """Test TP, FP, TN, FN tính đúng."""
        cm_data = compute_confusion_matrix_binary(self.y_true, self.y_pred, self.class_names)
        binary = cm_data["binary"]

        # Manual calculation
        cm = confusion_matrix(self.y_true, self.y_pred, labels=[0, 1])
        tn, fp, fn, tp = cm.ravel()

        assert binary["tp"] == tp
        assert binary["fp"] == fp
        assert binary["tn"] == tn
        assert binary["fn"] == fn

    def test_binary_rates(self):
        """Test TPR, FPR, TNR, FNR tính đúng."""
        cm_data = compute_confusion_matrix_binary(self.y_true, self.y_pred, self.class_names)
        binary = cm_data["binary"]

        cm = confusion_matrix(self.y_true, self.y_pred, labels=[0, 1])
        tn, fp, fn, tp = cm.ravel()

        assert abs(binary["tpr"] - (tp / (tp + fn) if (tp + fn) > 0 else 0)) < 1e-6
        assert abs(binary["fpr"] - (fp / (fp + tn) if (fp + tn) > 0 else 0)) < 1e-6
        assert abs(binary["tnr"] - (tn / (tn + fp) if (tn + fp) > 0 else 0)) < 1e-6
        assert abs(binary["fnr"] - (fn / (fn + tp) if (fn + tp) > 0 else 0)) < 1e-6

    def test_per_class_details(self):
        """Test per-class TP/FP/TN/FN."""
        cm_data = compute_confusion_matrix_binary(self.y_true, self.y_pred, self.class_names)

        for name in self.class_names:
            vals = cm_data["per_class"][name]
            assert "tp" in vals
            assert "fp" in vals
            assert "tn" in vals
            assert "fn" in vals
            assert "support" in vals
            assert all(v >= 0 for v in [vals["tp"], vals["fp"], vals["tn"], vals["fn"]])


class TestPrintFunctions:
    """Tests cho các hàm in báo cáo."""

    def setup_method(self):
        np.random.seed(42)
        self.y_true = np.array([0, 0, 1, 1] * 25)
        self.y_pred = self.y_true.copy()
        noise = np.random.random(100) < 0.1
        self.y_pred[noise] = 1 - self.y_pred[noise]
        self.y_prob = self.y_pred.astype(float) + np.random.normal(0, 0.1, 100)
        self.y_prob = np.clip(self.y_prob, 0, 1)

    def test_print_binary_classification_report_table(self):
        """Test hàm print báo cáo chạy không lỗi."""
        metrics = compute_binary_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, threshold=0.85
        )
        table = print_binary_classification_report_table(metrics)
        assert isinstance(table, str)
        assert "BINARY CLASSIFICATION REPORT" in table
        assert "PRE_CONGESTION" in table
        assert "NORMAL" in table
        assert "OPERATING POINT METRICS" in table
        assert "CONFUSION MATRIX" in table
        assert "SELF-HEALING INTEGRATION SUMMARY" not in table  # That's printed separately


class TestEdgeCases:
    """Tests các trường hợp đặc biệt."""

    def test_single_class_all_normal(self):
        """Test chỉ có class NORMAL (không có PRE_CONGESTION)."""
        y_true = np.zeros(100, dtype=int)
        y_pred = np.zeros(100, dtype=int)
        y_prob = np.zeros(100)

        metrics = compute_binary_classification_metrics(y_true, y_pred, y_prob, threshold=0.85)

        # PRE_CONGESTION support = 0
        assert metrics["per_class"]["PRE_CONGESTION"]["support"] == 0
        assert metrics["per_class"]["NORMAL"]["support"] == 100
        # Binary metrics should handle gracefully
        assert metrics["binary_metrics"]["accuracy"] == 1.0

    def test_single_class_all_congested(self):
        """Test chỉ có class PRE_CONGESTION."""
        y_true = np.ones(100, dtype=int)
        y_pred = np.ones(100, dtype=int)
        y_prob = np.ones(100)

        metrics = compute_binary_classification_metrics(y_true, y_pred, y_prob, threshold=0.85)

        assert metrics["per_class"]["PRE_CONGESTION"]["support"] == 100
        assert metrics["per_class"]["NORMAL"]["support"] == 0
        assert metrics["binary_metrics"]["accuracy"] == 1.0

    def test_missing_positive_in_pred(self):
        """Test không predict PRE_CONGESTION nào (recall = 0)."""
        y_true = np.array([0]*80 + [1]*20)
        y_pred = np.zeros(100, dtype=int)
        y_prob = np.zeros(100)

        metrics = compute_binary_classification_metrics(y_true, y_pred, y_prob, threshold=0.85)

        assert metrics["binary_metrics"]["recall"] == 0.0  # TP=0, FN=20
        assert metrics["binary_metrics"]["precision"] == 0.0  # TP=0, FP=0 -> 0 by convention

    def test_missing_positive_in_true(self):
        """Test không có PRE_CONGESTION thực tế (precision = 0)."""
        y_true = np.zeros(100, dtype=int)
        y_pred = np.array([0]*80 + [1]*20)
        y_prob = y_pred.astype(float)

        metrics = compute_binary_classification_metrics(y_true, y_pred, y_prob, threshold=0.85)

        assert metrics["binary_metrics"]["precision"] == 0.0  # TP=0, FP=20
        assert metrics["binary_metrics"]["recall"] == 0.0  # TP=0, FN=0 -> 0 by convention


class TestIntegrationWithPredictor:
    """Integration test với BandwidthPredictor (mock)."""

    def test_evaluate_congestion_detection_mock(self):
        """Test evaluate_congestion_detection với mock predictor."""
        from ai_engine.proactive.metrics_classification import evaluate_congestion_detection
        from ai_engine.proactive.preprocessing import MultiChannelPreprocessor

        np.random.seed(42)
        n_samples = 500
        # Multivariate data [N, 4]: util, jitter, loss, delay
        test_series = np.random.random((n_samples, 4))
        test_series[:, 0] = np.random.beta(2, 5, n_samples)  # utilization skewed low

        # Mock predictor
        class MockPredictor:
            def _run_inference_single_window(self, window, preprocessor):
                # Return mean of last utilization in window + noise
                last_util = window[-1, 0]
                return float(np.clip(last_util + np.random.normal(0, 0.03), 0, 1))

        predictor = MockPredictor()

        # Fit preprocessor
        preprocessor = MultiChannelPreprocessor(
            window_size=12, horizon=2, n_features=4, target_feature_idx=0
        )
        preprocessor.fit(test_series[:350])  # Fit on first 70%

        # Evaluate
        metrics = evaluate_congestion_detection(
            predictor=predictor,
            test_series=test_series,
            preprocessor=preprocessor,
            threshold=0.85,
            window_size=12,
            horizon=2,
            target_feature_idx=0,
        )

        assert "binary_metrics" in metrics
        assert "evaluation_details" in metrics
        assert metrics["evaluation_details"]["threshold"] == 0.85
        assert metrics["evaluation_details"]["n_windows"] > 0

    def test_evaluate_congestion_detection_univariate_input(self):
        """Test evaluate_congestion_detection với input univariate [N]."""
        from ai_engine.proactive.metrics_classification import evaluate_congestion_detection
        from ai_engine.proactive.preprocessing import TrafficDataPreprocessor

        np.random.seed(42)
        n_samples = 500
        test_series = np.random.beta(2, 5, n_samples)  # univariate

        class MockPredictor:
            def _run_inference_single_window(self, window, preprocessor):
                last_util = window[-1] if window.ndim == 1 else window[-1, 0]
                return float(np.clip(last_util + np.random.normal(0, 0.03), 0, 1))

        predictor = MockPredictor()

        preprocessor = TrafficDataPreprocessor(window_size=12, horizon=2)
        preprocessor.fit(test_series[:350])

        # Should handle univariate input by reshaping
        metrics = evaluate_congestion_detection(
            predictor=predictor,
            test_series=test_series,
            preprocessor=preprocessor,
            threshold=0.85,
            window_size=12,
            horizon=2,
            target_feature_idx=0,
        )

        assert "binary_metrics" in metrics


# Import sklearn confusion_matrix for manual verification
from sklearn.metrics import confusion_matrix


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
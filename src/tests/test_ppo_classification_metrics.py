"""
tests/test_ppo_classification_metrics.py
=============================================================================
Unit tests cho module metrics_classification (PPO).
Chạy: python -m pytest tests/test_ppo_classification_metrics.py -v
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

from ai_engine.ppo_agent.metrics_classification import (
    compute_classification_metrics,
    compute_confusion_matrix_detailed,
    print_classification_report_table,
    print_confusion_matrix_table,
)


class TestClassificationMetrics:
    """Tests cho compute_classification_metrics."""

    def setup_method(self):
        np.random.seed(42)
        # Tạo data cân bằng 4 classes
        self.n_classes = 4
        self.n_samples = 1000
        self.y_true = np.repeat(np.arange(self.n_classes), self.n_samples // self.n_classes)
        np.random.shuffle(self.y_true)

        # Simulate predictions với ~85% accuracy
        self.y_pred = self.y_true.copy()
        noise_mask = np.random.random(self.n_samples) < 0.15
        self.y_pred[noise_mask] = np.random.randint(0, self.n_classes, noise_mask.sum())

        # Probabilities
        self.y_prob = np.random.random((self.n_samples, self.n_classes))
        for i in range(self.n_samples):
            self.y_prob[i, self.y_pred[i]] += 3.0
        self.y_prob = np.exp(self.y_prob) / np.exp(self.y_prob).sum(axis=1, keepdims=True)

        self.class_names = ["NONE", "PORT_FAULT", "FLOW_ERROR", "FAUCET_RELOAD"]

    def test_basic_metrics_computed(self):
        """Test các metric cơ bản được tính đúng."""
        metrics = compute_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, self.class_names
        )

        assert "per_class" in metrics
        assert "macro_avg" in metrics
        assert "weighted_avg" in metrics
        assert "micro_avg" in metrics
        assert "confusion_matrix" in metrics
        assert "class_names" in metrics

        # Check per-class has all 7 metrics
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

    def test_metrics_range(self):
        """Test tất cả metrics trong khoảng [0, 1] (trừ log_loss)."""
        metrics = compute_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, self.class_names
        )

        for name in self.class_names:
            m = metrics["per_class"][name]
            for key in ["accuracy", "precision", "recall", "f1", "specificity", "auc_roc"]:
                assert 0.0 <= m[key] <= 1.0, f"{name}.{key} = {m[key]} out of range"
            assert m["log_loss"] >= 0.0, f"{name}.log_loss negative"

    def test_perfect_predictions(self):
        """Test với dự đoán hoàn hảo (100% accuracy)."""
        y_true = np.array([0, 1, 2, 3] * 10)
        y_pred = y_true.copy()

        # Probabilities perfect
        y_prob = np.zeros((40, 4))
        for i, label in enumerate(y_true):
            y_prob[i, label] = 1.0

        metrics = compute_classification_metrics(y_true, y_pred, y_prob, self.class_names)

        # All per-class metrics should be 1.0 (except log_loss ~ 0)
        for name in self.class_names:
            m = metrics["per_class"][name]
            assert m["accuracy"] == 1.0
            assert m["precision"] == 1.0
            assert m["recall"] == 1.0
            assert m["f1"] == 1.0
            assert m["specificity"] == 1.0
            assert m["auc_roc"] == 1.0
            assert m["log_loss"] < 1e-10  # Near zero

        # Macro avg should be 1.0
        for key in ["accuracy", "precision", "recall", "f1", "specificity", "auc_roc"]:
            assert metrics["macro_avg"][key] == 1.0
        assert metrics["macro_avg"]["log_loss"] < 1e-10

    def test_all_wrong_predictions(self):
        """Test với dự đoán hoàn toàn sai."""
        y_true = np.array([0, 1, 2, 3] * 10)
        y_pred = np.array([1, 2, 3, 0] * 10)  # Shift by 1

        y_prob = np.zeros((40, 4))
        for i, label in enumerate(y_pred):
            y_prob[i, label] = 1.0

        metrics = compute_classification_metrics(y_true, y_pred, y_prob, self.class_names)

        # Accuracy per class should be 0 (or very low)
        for name in self.class_names:
            m = metrics["per_class"][name]
            # In one-vs-rest, if we always predict wrong class, accuracy might not be 0
            # but precision/recall for that class should be 0
            assert m["precision"] == 0.0 or m["recall"] == 0.0

    def test_without_probabilities(self):
        """Test metrics không cần y_prob (AUC-ROC, Log Loss = 0)."""
        metrics = compute_classification_metrics(
            self.y_true, self.y_pred, y_prob=None, class_names=self.class_names
        )

        for name in self.class_names:
            m = metrics["per_class"][name]
            assert m["auc_roc"] == 0.0
            assert m["log_loss"] == 0.0

    def test_micro_vs_macro(self):
        """Test micro và macro averages được tính."""
        metrics = compute_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, self.class_names
        )

        # Micro accuracy should equal global accuracy
        global_acc = np.mean(self.y_true == self.y_pred)
        assert abs(metrics["micro_avg"]["accuracy"] - global_acc) < 1e-6

        # Macro is unweighted mean
        macro_prec = np.mean([metrics["per_class"][n]["precision"] for n in self.class_names])
        assert abs(metrics["macro_avg"]["precision"] - macro_prec) < 1e-6

    def test_weighted_avg_by_support(self):
        """Test weighted average tính theo support."""
        metrics = compute_classification_metrics(
            self.y_true, self.y_pred, self.y_prob, self.class_names
        )

        # Weighted precision = sum(prec_i * support_i) / total_support
        total_support = sum(metrics["per_class"][n]["support"] for n in self.class_names)
        weighted_prec = sum(
            metrics["per_class"][n]["precision"] * metrics["per_class"][n]["support"]
            for n in self.class_names
        ) / total_support
        assert abs(metrics["weighted_avg"]["precision"] - weighted_prec) < 1e-6


class TestConfusionMatrixDetailed:
    """Tests cho compute_confusion_matrix_detailed."""

    def setup_method(self):
        np.random.seed(42)
        self.y_true = np.array([0, 1, 2, 3] * 25)
        self.y_pred = np.array([0, 1, 2, 3] * 20 + [1, 0, 3, 2] * 5)  # Some errors
        self.class_names = ["NONE", "PORT_FAULT", "FLOW_ERROR", "FAUCET_RELOAD"]

    def test_matrix_shape(self):
        """Test confusion matrix shape đúng."""
        cm_data = compute_confusion_matrix_detailed(
            self.y_true, self.y_pred, self.class_names
        )
        assert "matrix" in cm_data
        assert "per_class" in cm_data
        assert "class_names" in cm_data

        cm = cm_data["matrix"]
        assert len(cm) == 4
        assert len(cm[0]) == 4

    def test_per_class_tp_fp_tn_fn(self):
        """Test TP, FP, TN, FN per class tính đúng."""
        cm_data = compute_confusion_matrix_detailed(
            self.y_true, self.y_pred, self.class_names
        )

        for name in self.class_names:
            vals = cm_data["per_class"][name]
            assert "tp" in vals
            assert "fp" in vals
            assert "tn" in vals
            assert "fn" in vals
            assert "support" in vals
            # TP + FN = support (actual positives)
            assert vals["tp"] + vals["fn"] == vals["support"]
            # All non-negative
            assert all(v >= 0 for v in [vals["tp"], vals["fp"], vals["tn"], vals["fn"]])

    def test_precision_recall_from_cm(self):
        """Test precision, recall tính từ TP/FP/FN khớp với sklearn."""
        cm_data = compute_confusion_matrix_detailed(
            self.y_true, self.y_pred, self.class_names
        )

        for name in self.class_names:
            vals = cm_data["per_class"][name]
            tp, fp, fn = vals["tp"], vals["fp"], vals["fn"]

            if tp + fp > 0:
                prec = tp / (tp + fp)
                assert abs(vals["precision"] - prec) < 1e-6
            if tp + fn > 0:
                rec = tp / (tp + fn)
                assert abs(vals["recall"] - rec) < 1e-6


class TestPrintFunctions:
    """Tests cho các hàm in báo cáo."""

    def setup_method(self):
        np.random.seed(42)
        self.y_true = np.array([0, 1, 2, 3] * 25)
        self.y_pred = self.y_true.copy()
        noise = np.random.random(100) < 0.1
        self.y_pred[noise] = np.random.randint(0, 4, noise.sum())
        self.class_names = ["NONE", "PORT_FAULT", "FLOW_ERROR", "FAUCET_RELOAD"]

    def test_print_classification_report_table(self):
        """Test hàm print báo cáo chạy không lỗi."""
        metrics = compute_classification_metrics(
            self.y_true, self.y_pred, None, self.class_names
        )
        table = print_classification_report_table(metrics, self.class_names)
        assert isinstance(table, str)
        assert "CLASSIFICATION REPORT" in table
        for name in self.class_names:
            assert name in table

    def test_print_confusion_matrix_table(self):
        """Test hàm print confusion matrix chạy không lỗi."""
        cm_data = compute_confusion_matrix_detailed(
            self.y_true, self.y_pred, self.class_names
        )
        table = print_confusion_matrix_table(cm_data)
        assert isinstance(table, str)
        assert "CONFUSION MATRIX" in table
        for name in self.class_names:
            assert name in table


class TestEdgeCases:
    """Tests các trường hợp đặc biệt."""

    def test_single_class(self):
        """Test chỉ có 1 class (degenerate case)."""
        y_true = np.zeros(10, dtype=int)
        y_pred = np.zeros(10, dtype=int)
        y_prob = np.ones((10, 1))

        metrics = compute_classification_metrics(y_true, y_pred, y_prob, ["Class_0"])
        assert metrics["per_class"]["Class_0"]["accuracy"] == 1.0
        assert metrics["per_class"]["Class_0"]["support"] == 10

    def test_missing_class_in_pred(self):
        """Test class có trong true nhưng không có trong pred."""
        y_true = np.array([0, 0, 0, 1, 1, 1])
        y_pred = np.array([0, 0, 0, 0, 0, 0])  # Never predicts class 1
        y_prob = np.zeros((6, 2))
        y_prob[:, 0] = 1.0

        metrics = compute_classification_metrics(y_true, y_pred, y_prob, ["A", "B"])
        # Class B: precision = 0 (no TP), recall = 0 (all FN)
        assert metrics["per_class"]["B"]["precision"] == 0.0
        assert metrics["per_class"]["B"]["recall"] == 0.0

    def test_missing_class_in_true(self):
        """Test class có trong pred nhưng không có trong true."""
        y_true = np.array([0, 0, 0, 0, 0, 0])
        y_pred = np.array([0, 0, 0, 1, 1, 1])  # Predicts class 1 but no true class 1
        y_prob = np.zeros((6, 2))
        for i, p in enumerate(y_pred):
            y_prob[i, p] = 1.0

        metrics = compute_classification_metrics(y_true, y_pred, y_prob, ["A", "B"])
        # Class B: precision = 0 (all FP), recall = undefined (no support) -> 0
        assert metrics["per_class"]["B"]["support"] == 0
        # Precision = TP/(TP+FP) = 0/3 = 0
        assert metrics["per_class"]["B"]["precision"] == 0.0

    def test_negative_log_loss(self):
        """Test log_loss không bao giờ âm."""
        y_true = np.array([0, 1, 2, 3] * 10)
        y_pred = y_true.copy()
        y_prob = np.random.random((40, 4))
        y_prob = np.exp(y_prob) / np.exp(y_prob).sum(axis=1, keepdims=True)

        metrics = compute_classification_metrics(y_true, y_pred, y_prob, ["A", "B", "C", "D"])

        for name in ["A", "B", "C", "D"]:
            assert metrics["per_class"][name]["log_loss"] >= 0.0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
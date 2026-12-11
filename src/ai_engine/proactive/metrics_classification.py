"""
ai_engine/proactive/metrics_classification.py
=============================================================================
Module tính toán các chỉ số đánh giá phân loại nhị phân (Binary Classification)
cho PRE-CONGESTION detection trong Self-Healing SDN/SD-WAN.

Hỗ trợ:
- Accuracy, Precision, Recall, F1-Score, Specificity, AUC-ROC, Log Loss
- Confusion matrix chi tiết (TP, FP, TN, FN)
- FPR, TPR tại operating threshold (85%)
- Pretty table output cho báo cáo/khoa học
- JSON serialization cho integration với self-healing pipeline
=============================================================================
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    precision_recall_fscore_support,
    roc_auc_score,
    log_loss,
    confusion_matrix,
)

logger = logging.getLogger("ai_engine.proactive.metrics_classification")

# Ngưỡng PRE-CONGESTION cố định (đồng bộ với bandwidth_predictor.py)
PRE_CONGESTION_THRESHOLD = 0.85


# ---------------------------------------------------------------------------
# Core Metrics Computation
# ---------------------------------------------------------------------------

def compute_binary_classification_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    y_prob: Optional[np.ndarray] = None,
    threshold: float = PRE_CONGESTION_THRESHOLD,
    class_names: Optional[List[str]] = None,
) -> Dict:
    """
    Tính toán đầy đủ các chỉ số phân loại nhị phân cho PRE-CONGESTION detection.

    Args:
        y_true: Ground truth binary labels (n_samples,) - 1: PRE-CONGESTION, 0: NORMAL
        y_pred: Predicted binary labels (n_samples,) - 1: PRE-CONGESTION, 0: NORMAL
        y_prob: Predicted probabilities (n_samples,) - probability of class 1 (PRE-CONGESTION)
        threshold: Ngưỡng PRE-CONGESTION (mặc định 0.85)
        class_names: Tên 2 class (vd: ["NORMAL", "PRE_CONGESTION"])

    Returns:
        Dict chứa:
        - per_class: metrics cho từng class (NORMAL, PRE_CONGESTION)
        - macro_avg: trung bình không trọng số
        - weighted_avg: trung bình trọng số theo support
        - binary_metrics: {accuracy, precision, recall, f1, specificity, auc_roc, log_loss, fpr, tpr}
        - confusion_matrix: ma trận confusion 2x2
        - support: số mẫu per class
        - threshold: ngưỡng sử dụng
    """
    # Ensure arrays
    y_true = np.asarray(y_true).ravel().astype(int)
    y_pred = np.asarray(y_pred).ravel().astype(int)

    if class_names is None:
        class_names = ["NORMAL", "PRE_CONGESTION"]

    n_classes = 2

    # Basic metrics per class (precision, recall, f1, support)
    precision, recall, f1, support = precision_recall_fscore_support(
        y_true, y_pred, labels=[0, 1], average=None, zero_division=0
    )

    # Accuracy per class (one-vs-rest)
    per_class_acc = []
    per_class_spec = []
    for c in range(n_classes):
        y_true_bin = (y_true == c).astype(int)
        y_pred_bin = (y_pred == c).astype(int)

        acc = accuracy_score(y_true_bin, y_pred_bin)
        per_class_acc.append(acc)

        tn, fp, fn, tp = confusion_matrix(y_true_bin, y_pred_bin, labels=[0, 1]).ravel()
        spec = tn / (tn + fp) if (tn + fp) > 0 else 0.0
        per_class_spec.append(spec)

    # AUC-ROC and Log Loss (require probabilities)
    auc_roc = 0.0
    logloss = 0.0
    if y_prob is not None:
        y_prob = np.asarray(y_prob).ravel()
        # AUC-ROC
        try:
            auc_val = roc_auc_score(y_true, y_prob)
            auc_roc = float(auc_val) if np.isfinite(auc_val) else 0.0
        except ValueError:
            auc_roc = 0.0
        # Log Loss
        try:
            ll_val = log_loss(y_true, y_prob, labels=[0, 1])
            logloss = float(ll_val) if np.isfinite(ll_val) else 0.0
        except ValueError:
            logloss = 0.0

    # Confusion matrix 2x2
    cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
    tn, fp, fn, tp = cm.ravel()

    # Binary metrics (class 1 = PRE_CONGESTION positive class)
    accuracy = float((tp + tn) / (tp + tn + fp + fn)) if (tp + tn + fp + fn) > 0 else 0.0
    precision_pos = float(tp / (tp + fp)) if (tp + fp) > 0 else 0.0
    recall_pos = float(tp / (tp + fn)) if (tp + fn) > 0 else 0.0  # TPR = Sensitivity
    f1_pos = float(2 * tp / (2 * tp + fp + fn)) if (2 * tp + fp + fn) > 0 else 0.0
    specificity = float(tn / (tn + fp)) if (tn + fp) > 0 else 0.0  # TNR
    fpr = float(fp / (fp + tn)) if (fp + tn) > 0 else 0.0  # False Positive Rate
    tpr = recall_pos  # True Positive Rate = Recall

    # Per-class dict
    per_class = {}
    for i, name in enumerate(class_names):
        per_class[name] = {
            "accuracy": float(per_class_acc[i]),
            "precision": float(precision[i]),
            "recall": float(recall[i]),
            "f1": float(f1[i]),
            "specificity": float(per_class_spec[i]),
            "auc_roc": auc_roc if i == 1 else 0.0,  # AUC only meaningful for positive class
            "log_loss": logloss if i == 1 else 0.0,
            "support": int(support[i]),
        }

    # Macro average (unweighted mean)
    macro_avg = {
        "accuracy": float(np.mean(per_class_acc)),
        "precision": float(np.mean(precision)),
        "recall": float(np.mean(recall)),
        "f1": float(np.mean(f1)),
        "specificity": float(np.mean(per_class_spec)),
        "auc_roc": auc_roc,
        "log_loss": logloss,
    }

    # Weighted average (by support)
    total_support = sum(support)
    if total_support > 0:
        weighted_avg = {
            "accuracy": float(np.average(per_class_acc, weights=support)),
            "precision": float(np.average(precision, weights=support)),
            "recall": float(np.average(recall, weights=support)),
            "f1": float(np.average(f1, weights=support)),
            "specificity": float(np.average(per_class_spec, weights=support)),
            "auc_roc": auc_roc,
            "log_loss": logloss,
        }
    else:
        weighted_avg = macro_avg.copy()

    return {
        "per_class": per_class,
        "macro_avg": macro_avg,
        "weighted_avg": weighted_avg,
        "binary_metrics": {
            "accuracy": accuracy,
            "precision": precision_pos,
            "recall": recall_pos,
            "f1": f1_pos,
            "specificity": specificity,
            "auc_roc": auc_roc,
            "log_loss": logloss,
            "fpr": fpr,
            "tpr": tpr,
        },
        "confusion_matrix": cm.tolist(),
        "class_names": class_names,
        "threshold": threshold,
    }


def compute_confusion_matrix_binary(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    class_names: Optional[List[str]] = None,
) -> Dict:
    """
    Tính confusion matrix chi tiết nhị phân với TP, FP, TN, FN.

    Returns:
        Dict với:
        - matrix: confusion matrix 2x2
        - per_class: {class_name: {tp, fp, tn, fn, support}}
        - class_names: list tên class
        - binary: {tp, fp, tn, fn, tpr, fpr, tnr, fnr}
    """
    y_true = np.asarray(y_true).ravel().astype(int)
    y_pred = np.asarray(y_pred).ravel().astype(int)

    if class_names is None:
        class_names = ["NORMAL", "PRE_CONGESTION"]

    cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
    tn, fp, fn, tp = cm.ravel()

    per_class = {}
    for i, name in enumerate(class_names):
        if i == 0:  # NORMAL class
            per_class[name] = {
                "tp": int(tn),  # True Normal
                "fp": int(fn),  # Predicted Normal but actually Congested
                "tn": int(tp),  # True Congested
                "fn": int(fp),  # Predicted Congested but actually Normal
                "support": int(cm[i, :].sum()),
            }
        else:  # PRE_CONGESTION class
            per_class[name] = {
                "tp": int(tp),
                "fp": int(fp),
                "tn": int(tn),
                "fn": int(fn),
                "support": int(cm[i, :].sum()),
            }

    return {
        "matrix": cm.tolist(),
        "per_class": per_class,
        "class_names": class_names,
        "binary": {
            "tp": int(tp),
            "fp": int(fp),
            "tn": int(tn),
            "fn": int(fn),
            "tpr": float(tp / (tp + fn)) if (tp + fn) > 0 else 0.0,  # Sensitivity/Recall
            "fpr": float(fp / (fp + tn)) if (fp + tn) > 0 else 0.0,
            "tnr": float(tn / (tn + fp)) if (tn + fp) > 0 else 0.0,  # Specificity
            "fnr": float(fn / (fn + tp)) if (fn + tp) > 0 else 0.0,
        },
    }


# ---------------------------------------------------------------------------
# End-to-End Evaluation: PRE-CONGESTION Detection
# ---------------------------------------------------------------------------

def evaluate_congestion_detection(
    predictor,
    test_series: np.ndarray,
    preprocessor,
    threshold: float = PRE_CONGESTION_THRESHOLD,
    window_size: int = 12,
    horizon: int = 2,
    target_feature_idx: int = 0,
) -> Dict:
    """
    Đánh giá end-to-end khả năng phát hiện PRE-CONGESTION của LSTM predictor.

    Quy trình:
    1. Tạo sliding windows từ test_series (multivariate [N, F] hoặc univariate [N])
    2. Dự báo utilization (target_feature_idx) cho từng window
    3. Inverse transform về đơn vị thật
    4. Binarize ground truth: actual_util > threshold -> 1 (PRE_CONGESTION)
    5. Binarize prediction: pred_util > threshold -> 1 (PRE_CONGESTION)
    6. Tính classification metrics

    Args:
        predictor: BandwidthPredictor instance (đã load model)
        test_series: Multivariate test data [N, F] hoặc univariate [N]
        preprocessor: MultiChannelPreprocessor hoặc TrafficDataPreprocessor đã fit
        threshold: Ngưỡng PRE-CONGESTION (mặc định 0.85)
        window_size: Kích thước cửa sổ trượt
        horizon: Khoảng dự báo
        target_feature_idx: Index của feature utilization (mặc định 0)

    Returns:
        Dict metrics từ compute_binary_classification_metrics + thông tin chi tiết
    """
    # Ensure 2D array [N, F]
    arr = np.asarray(test_series, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr.reshape(-1, 1)
    elif arr.ndim != 2:
        raise ValueError(f"test_series phải là 1D hoặc 2D, nhận được {arr.ndim}D")

    n_features = arr.shape[1]
    if target_feature_idx >= n_features:
        raise ValueError(f"target_feature_idx={target_feature_idx} >= n_features={n_features}")

    # Tạo windows từ test series
    n_samples = len(arr)
    n_windows = n_samples - window_size - horizon + 1
    if n_windows <= 0:
        raise ValueError(f"Test series quá ngắn ({n_samples}) cho window={window_size}, horizon={horizon}")

    X_list = []
    y_true_util_list = []
    for i in range(n_windows):
        X_list.append(arr[i:i + window_size, :])
        # Ground truth utilization tại t + window_size + horizon - 1
        y_true_util_list.append(arr[i + window_size + horizon - 1, target_feature_idx])

    X = np.array(X_list, dtype=np.float32)  # [N_windows, W, F]
    y_true_util = np.array(y_true_util_list, dtype=np.float64)  # [N_windows]

    # Predict từng window
    y_pred_util_list = []
    for i in range(n_windows):
        window = X[i]  # [W, F]
        pred = predictor._run_inference_single_window(window, preprocessor)
        y_pred_util_list.append(pred)

    y_pred_util = np.array(y_pred_util_list, dtype=np.float64)

    # Binarize tại threshold
    y_true_bin = (y_true_util > threshold).astype(int)
    y_pred_bin = (y_pred_util > threshold).astype(int)
    y_prob = y_pred_util  # Probability = predicted utilization (0-1)

    # Compute metrics
    metrics = compute_binary_classification_metrics(
        y_true=y_true_bin,
        y_pred=y_pred_bin,
        y_prob=y_prob,
        threshold=threshold,
        class_names=["NORMAL", "PRE_CONGESTION"],
    )

    # Thêm thông tin chi tiết cho debugging/analysis
    metrics["evaluation_details"] = {
        "n_windows": n_windows,
        "threshold": threshold,
        "y_true_utilization": y_true_util.tolist(),
        "y_pred_utilization": y_pred_util.tolist(),
        "pre_congestion_rate_true": float(np.mean(y_true_bin)),
        "pre_congestion_rate_pred": float(np.mean(y_pred_bin)),
    }

    return metrics


# ---------------------------------------------------------------------------
# Pretty Output Functions
# ---------------------------------------------------------------------------

def print_binary_classification_report_table(metrics: Dict) -> str:
    """
    Tạo bảng đẹp cho báo cáo/khoa học từ kết quả compute_binary_classification_metrics.

    Returns:
        String formatted table
    """
    lines = []

    # Header
    lines.append("=" * 100)
    lines.append("  BINARY CLASSIFICATION REPORT — PRE-CONGESTION DETECTION (SD-WAN Self-Healing)")
    lines.append("=" * 100)
    lines.append(f"  Operating Threshold: {metrics.get('threshold', 0.85):.0%}")
    lines.append("")

    # Per-class table
    lines.append(
        f"  {'Class':<18} | "
        f"{'Accuracy':>8} | "
        f"{'Precision':>9} | "
        f"{'Recall':>7} | "
        f"{'F1-Score':>8} | "
        f"{'Specificity':>11} | "
        f"{'AUC-ROC':>8} | "
        f"{'Log Loss':>8} | "
        f"{'Support':>7}"
    )
    lines.append("  " + "-" * 96)

    per_class = metrics.get("per_class", {})
    for name in ["NORMAL", "PRE_CONGESTION"]:
        m = per_class.get(name, {})
        lines.append(
            f"  {name:<18} | "
            f"{m.get('accuracy', 0):>8.4f} | "
            f"{m.get('precision', 0):>9.4f} | "
            f"{m.get('recall', 0):>7.4f} | "
            f"{m.get('f1', 0):>8.4f} | "
            f"{m.get('specificity', 0):>11.4f} | "
            f"{m.get('auc_roc', 0):>8.4f} | "
            f"{m.get('log_loss', 0):>8.4f} | "
            f"{m.get('support', 0):>7d}"
        )

    lines.append("  " + "-" * 96)

    # Averages
    for avg_name, avg_key in [("Macro Avg", "macro_avg"), ("Weighted Avg", "weighted_avg")]:
        avg = metrics.get(avg_key, {})
        lines.append(
            f"  {avg_name:<18} | "
            f"{avg.get('accuracy', 0):>8.4f} | "
            f"{avg.get('precision', 0):>9.4f} | "
            f"{avg.get('recall', 0):>7.4f} | "
            f"{avg.get('f1', 0):>8.4f} | "
            f"{avg.get('specificity', 0):>11.4f} | "
            f"{avg.get('auc_roc', 0):>8.4f} | "
            f"{avg.get('log_loss', 0):>8.4f} | "
            f"{'':>7}"
        )

    lines.append("=" * 100)

    # Binary metrics summary (operating point)
    bin_metrics = metrics.get("binary_metrics", {})
    lines.append("\n  OPERATING POINT METRICS @ threshold = {:.0%}:".format(metrics.get('threshold', 0.85)))
    lines.append("  " + "-" * 60)
    lines.append(
        f"  {'Metric':<20} | {'Value':>10} | {'Interpretation'}"
    )
    lines.append("  " + "-" * 60)
    lines.append(f"  {'Accuracy':<20} | {bin_metrics.get('accuracy', 0):>10.4f} | Overall correctness")
    lines.append(f"  {'Precision (PPV)':<20} | {bin_metrics.get('precision', 0):>10.4f} | Of predicted congested, how many truly congested")
    lines.append(f"  {'Recall / TPR':<20} | {bin_metrics.get('recall', 0):>10.4f} | Of truly congested, how many detected (Sensitivity)")
    lines.append(f"  {'Specificity / TNR':<20} | {bin_metrics.get('specificity', 0):>10.4f} | Of truly normal, how many correctly normal")
    lines.append(f"  {'FPR':<20} | {bin_metrics.get('fpr', 0):>10.4f} | False alarm rate (1 - Specificity)")
    lines.append(f"  {'F1-Score':<20} | {bin_metrics.get('f1', 0):>10.4f} | Harmonic mean of Precision & Recall")
    lines.append(f"  {'AUC-ROC':<20} | {bin_metrics.get('auc_roc', 0):>10.4f} | Threshold-independent discriminability")
    lines.append(f"  {'Log Loss':<20} | {bin_metrics.get('log_loss', 0):>10.4f} | Probability calibration quality")
    lines.append("=" * 100)

    # Confusion matrix
    cm = metrics.get("confusion_matrix", [[0, 0], [0, 0]])
    lines.append("\n  CONFUSION MATRIX:")
    lines.append("  " + "-" * 40)
    lines.append(f"  {'':<18} | {'Pred NORMAL':>12} | {'Pred CONGEST':>12}")
    lines.append("  " + "-" * 40)
    lines.append(f"  {'True NORMAL':<18} | {cm[0][0]:>12d} | {cm[0][1]:>12d}")
    lines.append(f"  {'True PRE_CONGEST':<18} | {cm[1][0]:>12d} | {cm[1][1]:>12d}")
    lines.append("=" * 100)

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Export Functions
# ---------------------------------------------------------------------------

def save_metrics_json(metrics: Dict, output_path: Union[str, Path]) -> None:
    """Lưu metrics ra file JSON (được self-healing pipeline đọc)."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    def convert(obj):
        if isinstance(obj, (np.integer, np.floating)):
            return float(obj)
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        elif isinstance(obj, dict):
            return {k: convert(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [convert(v) for v in obj]
        return obj

    metrics_serializable = convert(metrics)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(metrics_serializable, f, indent=2, ensure_ascii=False)

    logger.info(f"[Metrics] Đã lưu binary classification metrics vào {output_path}")


def load_metrics_json(input_path: Union[str, Path]) -> Dict:
    """Đọc metrics từ file JSON."""
    with open(input_path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# CLI for Testing
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Test binary classification metrics with synthetic data")
    parser.add_argument("--n-samples", type=int, default=1000)
    parser.add_argument("--threshold", type=float, default=0.85)
    parser.add_argument("--output", type=str, default=None)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)

    # Generate synthetic data
    np.random.seed(42)
    n = args.n_samples

    # Simulate utilization values
    y_true_util = np.random.beta(2, 5, n)  # Skewed towards lower utilization
    y_pred_util = y_true_util + np.random.normal(0, 0.05, n)
    y_pred_util = np.clip(y_pred_util, 0, 1)

    # Binarize
    y_true = (y_true_util > args.threshold).astype(int)
    y_pred = (y_pred_util > args.threshold).astype(int)
    y_prob = y_pred_util

    # Compute metrics
    metrics = compute_binary_classification_metrics(y_true, y_pred, y_prob, threshold=args.threshold)

    # Print report
    print(print_binary_classification_report_table(metrics))

    if args.output:
        save_metrics_json(metrics, args.output)
        print(f"\nSaved to {args.output}")
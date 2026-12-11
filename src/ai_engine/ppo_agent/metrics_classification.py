"""
ai_engine/ppo_agent/metrics_classification.py
=============================================================================
Module tính toán các chỉ số đánh giá phân loại chuẩn (Classification Metrics)
cho PPO Agent trong bài toán Self-Healing SDN.

Hỗ trợ:
- Accuracy, Precision, Recall, F1-Score, Specificity, AUC-ROC, Log Loss
- Per-class metrics + Macro/Micro averaging
- Confusion matrix chi tiết per class (TP, FP, TN, FN)
- Pretty table output cho báo cáo/khoa học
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
    classification_report,
)

logger = logging.getLogger("ai_engine.ppo_agent.metrics_classification")


# ---------------------------------------------------------------------------
# Core Metrics Computation
# ---------------------------------------------------------------------------

def compute_classification_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    y_prob: Optional[np.ndarray] = None,
    class_names: Optional[List[str]] = None,
) -> Dict:
    """
    Tính toán đầy đủ các chỉ số phân loại chuẩn.

    Args:
        y_true: Ground truth labels (n_samples,)
        y_pred: Predicted labels (n_samples,)
        y_prob: Predicted probabilities (n_samples, n_classes) - optional, needed for AUC-ROC & Log Loss
        class_names: Danh sách tên class (vd: ["NONE", "PORT_FAULT", ...])

    Returns:
        Dict chứa:
        - per_class: metrics cho từng class
        - macro_avg: trung bình không trọng số
        - micro_avg: trung bình có trọng số (global)
        - weighted_avg: trung bình trọng số theo support
        - confusion_matrix: ma trận confusion (n_classes x n_classes)
        - support: số mẫu per class
    """
    # Ensure arrays
    y_true = np.asarray(y_true).ravel()
    y_pred = np.asarray(y_pred).ravel()

    n_classes = len(np.unique(np.concatenate([y_true, y_pred])))
    if class_names is None:
        class_names = [f"Class_{i}" for i in range(n_classes)]

    # Basic metrics per class (precision, recall, f1, support)
    precision, recall, f1, support = precision_recall_fscore_support(
        y_true, y_pred, labels=range(n_classes), average=None, zero_division=0
    )

    # Accuracy per class (one-vs-rest)
    per_class_acc = []
    per_class_spec = []
    for c in range(n_classes):
        # One-vs-rest: class c vs all others
        y_true_bin = (y_true == c).astype(int)
        y_pred_bin = (y_pred == c).astype(int)

        # Accuracy for this class
        acc = accuracy_score(y_true_bin, y_pred_bin)
        per_class_acc.append(acc)

        # Specificity = TN / (TN + FP)
        tn, fp, fn, tp = confusion_matrix(y_true_bin, y_pred_bin, labels=[0, 1]).ravel()
        spec = tn / (tn + fp) if (tn + fp) > 0 else 0.0
        per_class_spec.append(spec)

    # AUC-ROC and Log Loss (require probabilities)
    per_class_auc = [0.0] * n_classes
    per_class_logloss = [0.0] * n_classes

    if y_prob is not None:
        y_prob = np.asarray(y_prob)
        if y_prob.ndim == 1:
            y_prob = y_prob.reshape(-1, 1)

        # Ensure y_prob has correct shape
        if y_prob.shape[1] >= n_classes:
            for c in range(n_classes):
                y_true_bin = (y_true == c).astype(int)
                y_prob_c = y_prob[:, c]

                # AUC-ROC
                try:
                    auc = roc_auc_score(y_true_bin, y_prob_c)
                    per_class_auc[c] = float(auc)
                except ValueError:
                    per_class_auc[c] = 0.0

                # Log Loss
                try:
                    ll = log_loss(y_true_bin, y_prob_c, labels=[0, 1])
                    per_class_logloss[c] = float(ll)
                except ValueError:
                    per_class_logloss[c] = 0.0

    # Build per-class dict
    per_class = {}
    for i, name in enumerate(class_names):
        per_class[name] = {
            "accuracy": float(per_class_acc[i]),
            "precision": float(precision[i]),
            "recall": float(recall[i]),
            "f1": float(f1[i]),
            "specificity": float(per_class_spec[i]),
            "auc_roc": float(per_class_auc[i]),
            "log_loss": float(per_class_logloss[i]),
            "support": int(support[i]),
        }

    # Macro average (unweighted mean)
    macro_avg = {
        "accuracy": float(np.mean(per_class_acc)),
        "precision": float(np.mean(precision)),
        "recall": float(np.mean(recall)),
        "f1": float(np.mean(f1)),
        "specificity": float(np.mean(per_class_spec)),
        "auc_roc": float(np.mean(per_class_auc)),
        "log_loss": float(np.mean(per_class_logloss)),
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
            "auc_roc": float(np.average(per_class_auc, weights=support)),
            "log_loss": float(np.average(per_class_logloss, weights=support)),
        }
    else:
        weighted_avg = macro_avg.copy()

    # Micro average (global TP/FP/TN/FN)
    # For micro, we compute global TP/FP/FN across all classes
    cm = confusion_matrix(y_true, y_pred, labels=range(n_classes))
    tp_micro = np.trace(cm)
    fp_micro = cm.sum(axis=0) - np.diag(cm)
    fn_micro = cm.sum(axis=1) - np.diag(cm)
    tn_micro = cm.sum() - (fp_micro + fn_micro + tp_micro)

    # Micro precision/recall/f1
    prec_micro = tp_micro / (tp_micro + fp_micro.sum()) if (tp_micro + fp_micro.sum()) > 0 else 0
    rec_micro = tp_micro / (tp_micro + fn_micro.sum()) if (tp_micro + fn_micro.sum()) > 0 else 0
    f1_micro = 2 * prec_micro * rec_micro / (prec_micro + rec_micro) if (prec_micro + rec_micro) > 0 else 0
    acc_micro = tp_micro / cm.sum() if cm.sum() > 0 else 0
    spec_micro = tn_micro.sum() / (tn_micro.sum() + fp_micro.sum()) if (tn_micro.sum() + fp_micro.sum()) > 0 else 0

    micro_avg = {
        "accuracy": float(acc_micro),
        "precision": float(prec_micro),
        "recall": float(rec_micro),
        "f1": float(f1_micro),
        "specificity": float(spec_micro),
        "auc_roc": float(np.mean(per_class_auc)),  # Macro for AUC
        "log_loss": float(np.mean(per_class_logloss)),
    }

    return {
        "per_class": per_class,
        "macro_avg": macro_avg,
        "weighted_avg": weighted_avg,
        "micro_avg": micro_avg,
        "confusion_matrix": cm.tolist(),
        "class_names": class_names,
    }


def compute_confusion_matrix_detailed(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    class_names: Optional[List[str]] = None,
) -> Dict:
    """
    Tính confusion matrix chi tiết với TP, FP, TN, FN per class.

    Returns:
        Dict với:
        - matrix: confusion matrix (n_classes x n_classes)
        - per_class: {class_name: {tp, fp, tn, fn, support}}
        - class_names: list tên class
    """
    y_true = np.asarray(y_true).ravel()
    y_pred = np.asarray(y_pred).ravel()

    n_classes = len(np.unique(np.concatenate([y_true, y_pred])))
    if class_names is None:
        class_names = [f"Class_{i}" for i in range(n_classes)]

    cm = confusion_matrix(y_true, y_pred, labels=range(n_classes))

    per_class = {}
    for i, name in enumerate(class_names):
        tp = int(cm[i, i])
        fp = int(cm[:, i].sum() - tp)
        fn = int(cm[i, :].sum() - tp)
        tn = int(cm.sum() - tp - fp - fn)
        support = int(cm[i, :].sum())

        per_class[name] = {
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
            "support": support,
            "precision": tp / (tp + fp) if (tp + fp) > 0 else 0.0,
            "recall": tp / (tp + fn) if (tp + fn) > 0 else 0.0,
            "specificity": tn / (tn + fp) if (tn + fp) > 0 else 0.0,
            "f1": 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) > 0 else 0.0,
        }

    return {
        "matrix": cm.tolist(),
        "per_class": per_class,
        "class_names": class_names,
    }


# ---------------------------------------------------------------------------
# Pretty Output Functions
# ---------------------------------------------------------------------------

def print_classification_report_table(metrics: Dict, class_names: Optional[List[str]] = None) -> str:
    """
    Tao bang dep cho bao cao/khoa hoc tu ket qua compute_classification_metrics.

    Returns:
        String formatted table
    """
    lines = []

    # Header
    lines.append("=" * 110)
    lines.append("  CLASSIFICATION REPORT — PPO Self-Healing SDN")
    lines.append("=" * 110)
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
    lines.append("  " + "-" * 106)

    per_class = metrics.get("per_class", {})
    if class_names is None:
        class_names = list(per_class.keys())

    for name in class_names:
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

    lines.append("  " + "-" * 106)

    # Averages
    for avg_name, avg_key in [("Macro Avg", "macro_avg"), ("Weighted Avg", "weighted_avg"), ("Micro Avg", "micro_avg")]:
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

    lines.append("=" * 110)

    return "\n".join(lines)


def print_confusion_matrix_table(cm_data: Dict) -> str:
    """
    In confusion matrix dạng bảng đẹp.
    """
    lines = []
    cm = cm_data.get("matrix", [])
    class_names = cm_data.get("class_names", [])
    n = len(cm)

    lines.append("\n" + "=" * 80)
    lines.append("  MA TRẬN NHẦM LẪN (CONFUSION MATRIX)")
    lines.append("=" * 80)

    # Header
    header = "  True \\ Pred  |" + "".join([f" {name:>10}" for name in class_names])
    lines.append(header)
    lines.append("  " + "-" * (14 + 11 * n))

    for i, row in enumerate(cm):
        row_str = f"  {class_names[i]:<12} |" + "".join([f" {val:>10d}" for val in row])
        lines.append(row_str)

    lines.append("=" * 80)

    # Per-class detail
    per_class = cm_data.get("per_class", {})
    lines.append("\n  CHI TIẾT TỪNG CLASS (TP, FP, TN, FN):")
    lines.append("  " + "-" * 80)
    lines.append(
        f"  {'Class':<18} | {'TP':>5} | {'FP':>5} | {'TN':>5} | {'FN':>5} | {'Support':>7} | "
        f"{'Prec':>6} | {'Rec':>6} | {'Spec':>6} | {'F1':>6}"
    )
    lines.append("  " + "-" * 80)

    for name, vals in per_class.items():
        lines.append(
            f"  {name:<18} | {vals['tp']:>5} | {vals['fp']:>5} | {vals['tn']:>5} | {vals['fn']:>5} | "
            f"{vals['support']:>7} | {vals['precision']:>6.4f} | {vals['recall']:>6.4f} | "
            f"{vals['specificity']:>6.4f} | {vals['f1']:>6.4f}"
        )

    lines.append("=" * 80)

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Export Functions
# ---------------------------------------------------------------------------

def save_metrics_json(metrics: Dict, output_path: Union[str, Path]) -> None:
    """Lưu metrics ra file JSON."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Convert numpy types to Python types for JSON serialization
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

    logger.info(f"[Metrics] Đã lưu classification metrics vào {output_path}")


def load_metrics_json(input_path: Union[str, Path]) -> Dict:
    """Đọc metrics từ file JSON."""
    with open(input_path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# CLI for Testing
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Test classification metrics with synthetic data")
    parser.add_argument("--n-samples", type=int, default=1000)
    parser.add_argument("--n-classes", type=int, default=4)
    parser.add_argument("--output", type=str, default=None)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)

    # Generate synthetic data
    np.random.seed(42)
    y_true = np.random.randint(0, args.n_classes, args.n_samples)

    # Simulate model with ~85% accuracy
    y_pred = y_true.copy()
    noise_mask = np.random.random(args.n_samples) < 0.15
    y_pred[noise_mask] = np.random.randint(0, args.n_classes, noise_mask.sum())

    # Simulate probabilities (softmax-like)
    y_prob = np.random.random((args.n_samples, args.n_classes))
    for i in range(args.n_samples):
        y_prob[i, y_pred[i]] += 2.0  # Boost predicted class
    y_prob = np.exp(y_prob) / np.exp(y_prob).sum(axis=1, keepdims=True)

    class_names = [f"Class_{i}" for i in range(args.n_classes)]

    # Compute metrics
    metrics = compute_classification_metrics(y_true, y_pred, y_prob, class_names)

    # Print report
    print(print_classification_report_table(metrics, class_names))

    cm_data = compute_confusion_matrix_detailed(y_true, y_pred, class_names)
    print(print_confusion_matrix_table(cm_data))

    if args.output:
        save_metrics_json(metrics, args.output)
        print(f"\nSaved to {args.output}")
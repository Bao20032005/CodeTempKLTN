"""
ai_engine/evaluate_all.py
================================================================================
Unified Evaluation CLI for Self-Healing SDN/SD-WAN Models

Single entry point to evaluate both:
- PPO (Reactive Self-Healing) — Multi-class classification metrics (Table 6, Table 8)
- LSTM (Proactive Self-Healing) — Binary classification metrics (PRE-CONGESTION detection)

Usage:
    python -m ai_engine.evaluate_all --model-type ppo --output results/ppo_classification.json
    python -m ai_engine.evaluate_all --model-type lstm --path mpls --output results/lstm_classification.json
    python -m ai_engine.evaluate_all --model-type both --output-dir results/
    python -m ai_engine.evaluate_all --model-type lstm --path all --output-dir results/eval_20261211
================================================================================
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("ai_engine.evaluate_all")


# ---------------------------------------------------------------------------
# PPO Evaluation Wrapper
# ---------------------------------------------------------------------------

def evaluate_ppo(
    dataset_csv: str = "data/sdn_telemetry_dataset.csv",
    model_path: str = "data/models/ppo_sdn_base_model",
    n_episodes: int = 50,
    episode_length: int = 200,
) -> Dict[str, Any]:
    """
    Evaluate PPO model and return standardized classification metrics.

    Returns:
        Dict with keys matching the standard format for JSON serialization
    """
    try:
        from ai_engine.ppo_agent.evaluate import SDNEvaluator
        from ai_engine.ppo_agent.metrics_classification import (
            compute_classification_metrics,
            save_metrics_json
        )
        from stable_baselines3 import PPO
    except ImportError as e:
        logger.error(f"PPO evaluation requires stable-baselines3: {e}")
        return {"error": str(e), "model_type": "ppo"}

    logger.info(f"[PPO] Starting evaluation with {n_episodes} episodes...")

    evaluator = SDNEvaluator(
        dataset_csv=dataset_csv,
        model_path=model_path,
        n_episodes=n_episodes,
        episode_length=episode_length,
    )

    # Run all three methods
    evaluator.evaluate_no_healing()
    evaluator.evaluate_rule_based()
    evaluator.evaluate_ppo()

    # Collect predictions for PPO model
    eval_env = evaluator._make_env()
    model_zip = Path(str(model_path) + ".zip")

    if not model_zip.exists():
        logger.warning(f"[PPO] Model not found: {model_zip}")
        eval_env.close()
        return {"error": f"Model not found: {model_zip}", "model_type": "ppo"}

    model = PPO.load(str(model_path), env=eval_env)

    y_true_list = []
    y_pred_list = []
    y_prob_list = []

    logger.info("[PPO] Collecting predictions for classification metrics...")
    import torch
    for _ in range(n_episodes):
        obs, info = eval_env.reset()
        for _ in range(episode_length):
            action, _ = model.predict(obs, deterministic=True)
            action = int(action)

            # Get action probabilities - need to convert to torch tensor
            obs_tensor = torch.as_tensor(obs, dtype=torch.float32).unsqueeze(0)
            with torch.no_grad():
                action_probs = model.policy.get_distribution(obs_tensor).distribution.probs.cpu().numpy()[0]

            phi_t = info["phi_t"]

            y_true_list.append(phi_t)
            y_pred_list.append(action)
            y_prob_list.append(action_probs)

            obs, reward, terminated, truncated, info = eval_env.step(action)

            if terminated or truncated:
                break

    eval_env.close()

    y_true = np.array(y_true_list)
    y_pred = np.array(y_pred_list)
    y_prob = np.array(y_prob_list)

    # Compute classification metrics
    # Use only classes that actually appear in the data
    unique_classes = np.unique(np.concatenate([y_true, y_pred]))
    from ai_engine.environment.dataset_loader import INV_FAULT_LABEL_MAP
    class_names = [INV_FAULT_LABEL_MAP.get(int(i), f"Class_{int(i)}") for i in unique_classes]

    metrics = compute_classification_metrics(y_true, y_pred, y_prob, class_names)

    # Add PPO-specific summary (Table 6 style)
    ppo_summary = evaluator.compute_summary("ppo_fh2")
    metrics["ppo_table6_summary"] = ppo_summary
    metrics["model_type"] = "ppo"

    logger.info("[PPO] Evaluation complete.")
    return metrics


# ---------------------------------------------------------------------------
# LSTM Evaluation Wrapper
# ---------------------------------------------------------------------------

def evaluate_lstm(
    data_path: str,
    path_name: str,
    model_dir: str = "data/proactive/models",
    preset: str = "sdwan",
    multivariate: bool = True,
    threshold: float = 0.85,
    max_samples: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Evaluate LSTM model for PRE-CONGESTION classification.

    Args:
        data_path: Path to CSV file (e.g., data/proactive/wan_mpls.csv)
        path_name: WAN path name (mpls, 5g, inet)
        model_dir: Directory containing model artifacts
        preset: Preset configuration (sdwan or paper)
        multivariate: Use multivariate input (4 features)
        threshold: PRE-CONGESTION threshold (default 0.85)
        max_samples: Limit number of samples

    Returns:
        Dict with binary classification metrics in standard format
    """
    try:
        from ai_engine.proactive.lstm_model import LSTMTrainer
        from ai_engine.proactive.metrics_classification import save_metrics_json
    except ImportError as e:
        logger.error(f"LSTM evaluation import failed: {e}")
        return {"error": str(e), "model_type": "lstm", "path": path_name}

    logger.info(f"[LSTM:{path_name}] Starting classification evaluation...")

    # Determine features
    if multivariate:
        feature_list = ["utilization", "jitter_ms", "loss_pct", "delay_ms"]
        target_idx = 0
        n_features = 4
    else:
        feature_list = ["utilization"]
        target_idx = 0
        n_features = 1

    trainer = LSTMTrainer(
        preset=preset,
        output_dir=model_dir,
        n_features=n_features,
        target_feature_idx=target_idx,
    )

    # Load test data
    if multivariate:
        test_series = trainer.load_csv_multivariate(data_path, columns=feature_list)
    else:
        test_series = trainer.load_csv(data_path, column="utilization")

    if max_samples is not None and max_samples > 0:
        test_series = test_series[: int(max_samples)]

    # Load model artifacts
    model_path = Path(model_dir) / f"lstm_{path_name}.pt"
    scaler_path = Path(model_dir) / f"scaler_{path_name}.pkl"

    if not model_path.exists():
        logger.warning(f"[LSTM:{path_name}] Model not found: {model_path}")
        return {"error": f"Model not found: {model_path}", "model_type": "lstm", "path": path_name}

    if not scaler_path.exists():
        logger.warning(f"[LSTM:{path_name}] Scaler not found: {scaler_path}")
        return {"error": f"Scaler not found: {scaler_path}", "model_type": "lstm", "path": path_name}

    # Load model
    try:
        import torch
        from ai_engine.proactive.lstm_model import BandwidthLSTM_Torch
        import pickle

        checkpoint = torch.load(str(model_path), map_location="cpu", weights_only=False)
        hidden_units = checkpoint.get("hidden_units", 64)
        num_layers = checkpoint.get("num_layers", 2)
        n_features_ckpt = checkpoint.get("n_features", n_features)

        trainer.model = BandwidthLSTM_Torch(
            input_size=n_features_ckpt,
            hidden_units=hidden_units,
            num_layers=num_layers,
            dropout=trainer.dropout_rate,
        )
        trainer.model.load_state_dict(checkpoint["model_state"])
        trainer.model.eval()

        # Load scaler
        with open(scaler_path, "rb") as f:
            scaler_state = pickle.load(f)

        from ai_engine.proactive.preprocessing import MultiChannelPreprocessor, TrafficDataPreprocessor
        if n_features_ckpt > 1 or "sklearn_scalers" in scaler_state:
            trainer.preprocessor = MultiChannelPreprocessor.from_state_dict(scaler_state)
        else:
            trainer.preprocessor = TrafficDataPreprocessor.from_state_dict(scaler_state)

    except Exception as e:
        logger.error(f"[LSTM:{path_name}] Failed to load model: {e}")
        return {"error": f"Failed to load model: {e}", "model_type": "lstm", "path": path_name}

    # Run classification evaluation
    try:
        cls_metrics = trainer.evaluate_classification(test_series, threshold=threshold)
        cls_metrics["path"] = path_name
        cls_metrics["model_type"] = "lstm"
        logger.info(f"[LSTM:{path_name}] Evaluation complete.")
        return cls_metrics
    except Exception as e:
        logger.error(f"[LSTM:{path_name}] Evaluation failed: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e), "model_type": "lstm", "path": path_name}


def evaluate_lstm_all_paths(
    data_dir: str = "data/proactive",
    model_dir: str = "data/proactive/models",
    preset: str = "sdwan",
    multivariate: bool = True,
    threshold: float = 0.85,
    max_samples: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Evaluate LSTM classification for all 3 WAN paths (mpls, 5g, inet).

    Returns:
        Dict with per-path results and aggregate summary
    """
    paths = ["mpls", "5g", "inet"]
    results = {}

    for path in paths:
        data_path = Path(data_dir) / f"wan_{path}.csv"
        if not data_path.exists():
            logger.warning(f"[LSTM:all] Data file not found: {data_path}")
            results[path] = {"error": f"Data file not found: {data_path}", "path": path}
            continue

        results[path] = evaluate_lstm(
            data_path=str(data_path),
            path_name=path,
            model_dir=model_dir,
            preset=preset,
            multivariate=multivariate,
            threshold=threshold,
            max_samples=max_samples,
        )

    # Compute aggregate summary
    valid_results = {k: v for k, v in results.items() if "error" not in v}
    if valid_results:
        summary = {
            "paths_evaluated": list(valid_results.keys()),
            "total_paths": len(paths),
            "successful_paths": len(valid_results),
            "aggregate_metrics": compute_aggregate_metrics(valid_results),
        }
    else:
        summary = {
            "paths_evaluated": [],
            "total_paths": len(paths),
            "successful_paths": 0,
            "aggregate_metrics": {},
        }

    return {
        "model_type": "lstm",
        "evaluation_mode": "batch_all_paths",
        "threshold": threshold,
        "preset": preset,
        "multivariate": multivariate,
        "per_path_results": results,
        "summary": summary,
    }


def compute_aggregate_metrics(per_path_results: Dict[str, Dict]) -> Dict[str, float]:
    """Compute aggregate metrics across all paths."""
    metrics_keys = ["accuracy", "precision", "recall", "f1", "specificity", "auc_roc", "log_loss"]
    aggregate = {}

    for key in metrics_keys:
        values = []
        for path, result in per_path_results.items():
            bin_m = result.get("binary_metrics", {})
            if key in bin_m and np.isfinite(bin_m[key]):
                values.append(bin_m[key])

        if values:
            aggregate[f"{key}_mean"] = float(np.mean(values))
            aggregate[f"{key}_std"] = float(np.std(values))
            aggregate[f"{key}_min"] = float(np.min(values))
            aggregate[f"{key}_max"] = float(np.max(values))
        else:
            aggregate[f"{key}_mean"] = 0.0
            aggregate[f"{key}_std"] = 0.0
            aggregate[f"{key}_min"] = 0.0
            aggregate[f"{key}_max"] = 0.0

    return aggregate


# ---------------------------------------------------------------------------
# Output Helpers
# ---------------------------------------------------------------------------

def save_results_json(results: Dict[str, Any], output_path: Path) -> None:
    """Save results to JSON file with proper numpy serialization."""
    class NumpyEncoder(json.JSONEncoder):
        def default(self, obj):
            if isinstance(obj, (np.integer,)):
                return int(obj)
            if isinstance(obj, (np.floating,)):
                return float(obj)
            if isinstance(obj, np.ndarray):
                return obj.tolist()
            if isinstance(obj, np.bool_):
                return bool(obj)
            return super().default(obj)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, cls=NumpyEncoder, indent=2, ensure_ascii=False)
    logger.info(f"[SAVE] Results saved to: {output_path}")


def print_summary(results: Dict[str, Any]) -> None:
    """Print a human-readable summary of evaluation results."""
    model_type = results.get("model_type", "unknown")

    print("\n" + "=" * 80)
    print(f"  UNIFIED EVALUATION SUMMARY — {model_type.upper()}")
    print("=" * 80)

    if model_type == "ppo":
        if "error" in results:
            print(f"  [ERROR] {results['error']}")
        else:
            macro = results.get("macro_avg", {})
            print(f"  Macro Accuracy : {macro.get('accuracy', 0):.4f}")
            print(f"  Macro Precision: {macro.get('precision', 0):.4f}")
            print(f"  Macro Recall   : {macro.get('recall', 0):.4f}")
            print(f"  Macro F1       : {macro.get('f1', 0):.4f}")
            print(f"  Macro AUC-ROC  : {macro.get('auc_roc', 0):.4f}")
            print(f"  Macro Log Loss : {macro.get('log_loss', 0):.4f}")

            table6 = results.get("ppo_table6_summary", {})
            if table6:
                print(f"\n  Table 6 Summary:")
                print(f"    T_recovery   : {table6.get('t_recovery_sec_mean', 0):.1f}s")
                print(f"    PL_proxy     : {table6.get('pl_proxy_mean_%', 0):.2f}%")
                print(f"    OF_error     : {table6.get('of_error_rate_mean', 0):.4f}")
                print(f"    SRR          : {table6.get('srr_%', 0):.1f}%")

    elif model_type == "lstm":
        if results.get("evaluation_mode") == "batch_all_paths":
            summary = results.get("summary", {})
            agg = summary.get("aggregate_metrics", {})
            print(f"  Paths evaluated: {summary.get('successful_paths', 0)}/{summary.get('total_paths', 0)}")
            print(f"  Threshold      : {results.get('threshold', 0.85):.0%}")
            print(f"  Aggregate Metrics:")
            for key in ["accuracy", "precision", "recall", "f1", "specificity", "auc_roc", "log_loss"]:
                mean_key = f"{key}_mean"
                if mean_key in agg:
                    print(f"    {key:14s}: {agg[mean_key]:.4f} (±{agg[f'{key}_std']:.4f})")

            print(f"\n  Per-Path Results:")
            for path, res in results.get("per_path_results", {}).items():
                if "error" in res:
                    print(f"    {path:6s}: [ERROR] {res['error']}")
                else:
                    bin_m = res.get("binary_metrics", {})
                    print(f"    {path:6s}: Acc={bin_m.get('accuracy',0):.4f} "
                          f"Prec={bin_m.get('precision',0):.4f} "
                          f"Rec={bin_m.get('recall',0):.4f} "
                          f"F1={bin_m.get('f1',0):.4f} "
                          f"AUC={bin_m.get('auc_roc',0):.4f}")
        else:
            if "error" in results:
                print(f"  [ERROR] {results['error']}")
            else:
                bin_m = results.get("binary_metrics", {})
                print(f"  Path           : {results.get('path', 'unknown')}")
                print(f"  Threshold      : {results.get('threshold', 0.85):.0%}")
                print(f"  Accuracy       : {bin_m.get('accuracy', 0):.4f}")
                print(f"  Precision (PPV): {bin_m.get('precision', 0):.4f}")
                print(f"  Recall (TPR)   : {bin_m.get('recall', 0):.4f}")
                print(f"  F1-Score       : {bin_m.get('f1', 0):.4f}")
                print(f"  Specificity    : {bin_m.get('specificity', 0):.4f}")
                print(f"  AUC-ROC        : {bin_m.get('auc_roc', 0):.4f}")
                print(f"  Log Loss       : {bin_m.get('log_loss', 0):.4f}")
                print(f"  FPR            : {bin_m.get('fpr', 0):.4f}")

    print("=" * 80)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Unified Evaluation CLI for PPO (Reactive) and LSTM (Proactive) Self-Healing Models",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Evaluate PPO only
  python -m ai_engine.evaluate_all --model-type ppo --output results/ppo_eval.json

  # Evaluate LSTM for single path
  python -m ai_engine.evaluate_all --model-type lstm --path mpls --output results/lstm_mpls.json

  # Evaluate LSTM for all paths (batch)
  python -m ai_engine.evaluate_all --model-type lstm --path all --output-dir results/batch_eval

  # Evaluate both models
  python -m ai_engine.evaluate_all --model-type both --output-dir results/full_eval

  # Custom data and model paths
  python -m ai_engine.evaluate_all --model-type both \
      --ppo-data data/sdn_telemetry_dataset.csv \
      --ppo-model data/models/ppo_sdn_base_model \
      --lstm-data data/proactive \
      --lstm-model data/proactive/models \
      --output-dir results/custom_eval
"""
    )

    # Model selection
    parser.add_argument(
        "--model-type",
        choices=["ppo", "lstm", "both"],
        default="both",
        help="Which model(s) to evaluate (default: both)"
    )

    # Output options
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output JSON file path (for single model/path evaluation)"
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="results",
        help="Output directory for batch evaluation (default: results)"
    )

    # PPO-specific options
    parser.add_argument(
        "--ppo-data",
        type=str,
        default="data/sdn_telemetry_dataset.csv",
        help="PPO dataset CSV path"
    )
    parser.add_argument(
        "--ppo-model",
        type=str,
        default="data/models/ppo_sdn_base_model",
        help="PPO model path (without .zip)"
    )
    parser.add_argument(
        "--ppo-episodes",
        type=int,
        default=50,
        help="Number of PPO evaluation episodes"
    )
    parser.add_argument(
        "--ppo-ep-len",
        type=int,
        default=200,
        help="PPO episode length"
    )

    # LSTM-specific options
    parser.add_argument(
        "--path",
        type=str,
        default="all",
        help="LSTM WAN path: mpls, 5g, inet, or all (default: all)"
    )
    parser.add_argument(
        "--lstm-data",
        type=str,
        default="data/proactive",
        help="LSTM data directory (containing wan_mpls.csv, wan_5g.csv, wan_inet.csv)"
    )
    parser.add_argument(
        "--lstm-model",
        type=str,
        default="data/proactive/models",
        help="LSTM model directory (containing lstm_*.pt and scaler_*.pkl)"
    )
    parser.add_argument(
        "--preset",
        choices=["sdwan", "paper"],
        default="sdwan",
        help="LSTM preset configuration"
    )
    parser.add_argument(
        "--multivariate",
        action="store_true",
        default=True,
        help="Use multivariate input (4 features) [default: True]"
    )
    parser.add_argument(
        "--univariate",
        action="store_true",
        help="Use univariate input (1 feature: utilization only)"
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.85,
        help="PRE-CONGESTION threshold (default: 0.85)"
    )
    parser.add_argument(
        "--max-samples",
        type=int,
        default=None,
        help="Limit number of samples for evaluation"
    )

    # Logging
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging level"
    )

    return parser.parse_args()


def main():
    args = _parse_args()

    # Setup logging
    logging.getLogger().setLevel(getattr(logging, args.log_level))

    # Determine multivariate setting
    multivariate = args.multivariate and not args.univariate

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    print("\n" + "=" * 80)
    print("  UNIFIED EVALUATION CLI — Self-Healing SDN/SD-WAN")
    print("=" * 80)
    print(f"  Model Type     : {args.model_type}")
    print(f"  Output Dir     : {output_dir}")
    print(f"  Timestamp      : {timestamp}")
    print("=" * 80)

    all_results = {}

    # Evaluate PPO
    if args.model_type in ["ppo", "both"]:
        print("\n[PHASE] Evaluating PPO (Reactive Self-Healing)...")
        ppo_results = evaluate_ppo(
            dataset_csv=args.ppo_data,
            model_path=args.ppo_model,
            n_episodes=args.ppo_episodes,
            episode_length=args.ppo_ep_len,
        )
        all_results["ppo"] = ppo_results

        # Save PPO results
        if args.output and args.model_type == "ppo":
            save_results_json(ppo_results, Path(args.output))
        else:
            ppo_output = output_dir / f"ppo_classification_{timestamp}.json"
            save_results_json(ppo_results, ppo_output)

        print_summary(ppo_results)

    # Evaluate LSTM
    if args.model_type in ["lstm", "both"]:
        print("\n[PHASE] Evaluating LSTM (Proactive Self-Healing)...")

        if args.path.lower() == "all":
            # Batch evaluation for all paths
            lstm_results = evaluate_lstm_all_paths(
                data_dir=args.lstm_data,
                model_dir=args.lstm_model,
                preset=args.preset,
                multivariate=multivariate,
                threshold=args.threshold,
                max_samples=args.max_samples,
            )
            all_results["lstm"] = lstm_results

            # Save batch results
            lstm_output = output_dir / f"lstm_classification_all_{timestamp}.json"
            save_results_json(lstm_results, lstm_output)

            # Also save summary
            summary_output = output_dir / f"lstm_summary_{timestamp}.json"
            save_results_json(lstm_results.get("summary", {}), summary_output)

        else:
            # Single path evaluation
            data_path = Path(args.lstm_data) / f"wan_{args.path}.csv"
            if not data_path.exists():
                logger.error(f"Data file not found: {data_path}")
                lstm_results = {"error": f"Data file not found: {data_path}", "path": args.path}
            else:
                lstm_results = evaluate_lstm(
                    data_path=str(data_path),
                    path_name=args.path,
                    model_dir=args.lstm_model,
                    preset=args.preset,
                    multivariate=multivariate,
                    threshold=args.threshold,
                    max_samples=args.max_samples,
                )
            all_results["lstm"] = lstm_results

            # Save single path results
            if args.output and args.model_type == "lstm":
                save_results_json(lstm_results, Path(args.output))
            else:
                lstm_output = output_dir / f"lstm_classification_{args.path}_{timestamp}.json"
                save_results_json(lstm_results, lstm_output)

        print_summary(lstm_results)

    # Save combined results if both models
    if args.model_type == "both":
        combined_output = output_dir / f"unified_evaluation_{timestamp}.json"
        combined = {
            "timestamp": timestamp,
            "model_types": ["ppo", "lstm"],
            "ppo": all_results.get("ppo", {}),
            "lstm": all_results.get("lstm", {}),
        }
        save_results_json(combined, combined_output)
        print(f"\n[SAVE] Combined results saved to: {combined_output}")

    print("\n[OK] Unified evaluation complete!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
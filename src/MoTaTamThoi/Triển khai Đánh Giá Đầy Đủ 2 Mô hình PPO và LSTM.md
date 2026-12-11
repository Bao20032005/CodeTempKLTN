# Plan: Triển khai Đánh Giá Đầy Đủ 2 Mô hình PPO và LSTM

## Context
Hệ thống Self-Healing SDN/SD-WAN có 2 mô hình ML chính:
1. **PPO (Reactive Self-Healing)** - Phân loại 4 action dựa trên 8D state vector, đánh giá qua Table 6 & Table 8 (Makiyah et al., 2026)
2. **Pure-LSTM + Transfer Learning (Proactive Self-Healing)** - Dự báo bandwidth utilization 3 đường WAN, đánh giá MAPE/RMSE/R²/MAE

**Vấn đề**: Hiện tại chỉ có các metrics đặc thù domain (MAPE, RMSE cho LSTM; PL_proxy, T_rec, SRR cho PPO). Cần bổ sung **standard ML classification metrics** (accuracy, precision, recall, f1-score, specificity, auc-roc, log loss) để so sánh công bằng, xuất báo cáo khoa học, và ablation study.

## Current State Analysis

### PPO Evaluation (ai_engine/ppo_agent/evaluate.py)
- **Đã có**: Table 6 (T_rec, PL_proxy, OF_error, SRR, Ep.Reward), Table 8 (State-Conditional Policy Matrix)
- **Thiếu**: Classification metrics per-fault-class (confusion matrix, precision/recall/F1 per action, ROC-AUC, log loss)
- **Data**: `sdn_telemetry_dataset.csv` (100k timesteps, 8 fault labels, 4 actions)

### LSTM Evaluation (ai_engine/proactive/lstm_model.py)
- **Đã có**: `_evaluate_predictions()` tính MAPE, RMSE, MAE, R² trên test set (regression metrics)
- **Thiếu**: Classification metrics cho congestion flag (PRE-CONGESTION binary classification), confusion matrix, AUC-ROC
- **Data**: 3 CSV files (wan_mpls.csv, wan_5g.csv, wan_inet.csv) - 60,480 samples each, 4 features

## Implementation Plan

### Phase 1: PPO Classification Metrics Module ✅ **HOÀN THÀNH (11/12/2026)**
**File**: `ai_engine/ppo_agent/metrics_classification.py` (NEW)

```python
# Functions implemented:
def compute_classification_metrics(y_true, y_pred, y_prob=None, class_names=None):
    """Compute: accuracy, precision, recall, f1, specificity, auc-roc, log_loss per class + macro/micro avg"""
    
def compute_confusion_matrix_detailed(y_true, y_pred, class_names):
    """Per-class TP, FP, TN, FN, specificity"""
    
def print_classification_report_table(metrics, class_names):
    """Pretty table for thesis/report"""
```

**Integration**: Modified `SDNEvaluator.evaluate_ppo()` to collect `y_true` (phi_t), `y_pred` (action), `y_prob` (action_probs) and call new metrics.

**Test Results**: 16/16 PASSED (`tests/test_ppo_classification_metrics.py`)

### Phase 2: LSTM Classification Metrics Module ✅ **HOÀN THÀNH (11/12/2026)**
**File**: `ai_engine/proactive/metrics_classification.py` (NEW)

```python
# Functions implemented:
def compute_binary_classification_metrics(y_true, y_pred, y_prob, threshold=0.85):
    """For PRE-CONGESTION flag: accuracy, precision, recall, f1, specificity, auc-roc, log_loss"""
    
def evaluate_congestion_detection(predictor, test_data, threshold=0.85):
    """Evaluate LSTM's ability to detect congestion (util > 85%)"""
```

**Integration**: Added `evaluate_classification()` method to `LSTMTrainer` + CLI flags `--eval-classification`, `--threshold`, `--output-json`

**Test Results**: 18/18 PASSED (`tests/test_lstm_classification_metrics.py`)

### Phase 3: Unified Evaluation CLI ⏳ **TIẾP THEO**
**File**: `ai_engine/evaluate_all.py` (NEW)

```python
# Single entry point:
python -m ai_engine.evaluate_all --model-type ppo --output results/ppo_classification.json
python -m ai_engine.evaluate_all --model-type lstm --path mpls --output results/lstm_classification.json
python -m ai_engine.evaluate_all --model-type both --output-dir results/
```

### Phase 4: Update Existing Evaluation Scripts
- `ai_engine/ppo_agent/evaluate.py`: Import and call classification metrics after Table 6/8 (Phase 1 ✅)
- `ai_engine/proactive/lstm_model.py`: Add optional classification evaluation in `_evaluate_predictions()` (Phase 2 ✅)

## Critical Files to Modify

| File | Change Type | Description | Status |
|------|-------------|-------------|--------|
| `ai_engine/ppo_agent/metrics_classification.py` | NEW | Core PPO classification metrics | ✅ **DONE** |
| `ai_engine/proactive/metrics_classification.py` | NEW | Core LSTM binary classification metrics | ✅ **DONE** |
| `ai_engine/ppo_agent/evaluate.py` | MODIFY | Integrate classification metrics into `SDNEvaluator` | ✅ **DONE (Phase 1)** |
| `ai_engine/proactive/lstm_model.py` | MODIFY | Add congestion detection evaluation | ✅ **DONE (Phase 2)** |
| `ai_engine/evaluate_all.py` | NEW | Unified CLI for both models | ⏳ **NEXT** |
| `tests/test_ppo_classification_metrics.py` | NEW | Unit tests for PPO metrics | ✅ **DONE** |
| `tests/test_lstm_classification_metrics.py` | NEW | Unit tests for LSTM metrics | ✅ **DONE** |

## Reusable Components
- `sklearn.metrics`: `accuracy_score`, `precision_recall_fscore_support`, `roc_auc_score`, `log_loss`, `confusion_matrix`, `classification_report`
- Existing: `FAULT_LABEL_MAP`, `INV_FAULT_LABEL_MAP` (8 fault classes), `STATE_COLUMNS`
- PPO: `SDNEvaluator._run_episode()` already collects actions per fault - extend to collect probabilities
- LSTM: `BandwidthPredictor.predict_one()` returns (util, flag) - add probability output

## Verification Steps

```bash
# 1. Test PPO classification metrics
python -m pytest tests/test_ppo_classification_metrics.py -v

# 2. Test LSTM classification metrics  
python -m pytest tests/test_lstm_classification_metrics.py -v

# 3. Run full PPO evaluation with new metrics
python -m ai_engine.ppo_agent.evaluate --model data/models/ppo_sdn_base_model --episodes 50

# 4. Run LSTM evaluation with congestion detection
python -m ai_engine.proactive.lstm_model --data data/proactive/wan_mpls.csv --path mpls --eval-classification

# 5. Run unified evaluation (Phase 3)
python -m ai_engine.evaluate_all --model-type both --output-dir results/eval_$(date +%Y%m%d)

# 6. Verify output files contain all 7 metrics per class
cat results/eval_*/ppo_classification.json | jq '.per_class[] | {class, accuracy, precision, recall, f1, specificity, auc_roc, log_loss}'
cat results/eval_*/lstm_classification.json | jq '.binary_metrics | {accuracy, precision, recall, f1, specificity, auc_roc, log_loss}'
```

## Expected Output Format (JSON)

### PPO (per fault class + macro avg):
```json
{
  "per_class": {
    "NONE": {"accuracy": 0.95, "precision": 0.94, "recall": 0.96, "f1": 0.95, "specificity": 0.92, "auc_roc": 0.98, "log_loss": 0.12},
    "PORT_FAULT": {...},
    ...
  },
  "macro_avg": {...},
  "micro_avg": {...},
  "confusion_matrix": [[...]]
}
```

### LSTM (binary congestion detection):
```json
{
  "binary_metrics": {
    "accuracy": 0.89, "precision": 0.85, "recall": 0.82, "f1": 0.83,
    "specificity": 0.91, "auc_roc": 0.93, "log_loss": 0.28,
    "fpr": 0.05, "tpr": 0.82
  },
  "threshold_used": 0.85,
  "confusion_matrix": [[TN, FP], [FN, TP]],
  "evaluation_details": {...}
}
```

---

## Progress Summary (as of 11/12/2026)

| Phase | Status | Test Results | Key Deliverables |
|-------|--------|--------------|------------------|
| **Phase 1: PPO Classification Metrics** | ✅ **DONE** | 16/16 PASSED | `metrics_classification.py`, 16 tests, SDNEvaluator integration |
| **Phase 2: LSTM Binary Classification** | ✅ **DONE** | 18/18 PASSED | `metrics_classification.py`, 18 tests, LSTMTrainer.evaluate_classification(), CLI flags |
| **Phase 3: Unified Evaluation CLI** | ⏳ **NEXT** | - | `evaluate_all.py` |
| **Phase 4: Update Existing Scripts** | ✅ **DONE (P1+P2)** | - | Both evaluators updated |

**Full Test Suite**: 152/152 PASSED (Phase 1 + Phase 2 + existing tests)

---

## Next Steps (Phase 3)

1. Tạo `ai_engine/evaluate_all.py` với CLI thống nhất
2. Hỗ trợ batch evaluation nhiều đường WAN (mpls, 5g, inet)
3. Output JSON format chuẩn cho self-healing pipeline
4. Integrate với existing evaluation scripts
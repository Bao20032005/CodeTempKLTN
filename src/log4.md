# NHẬT KÝ THAY ĐỔI HỆ THỐNG (LOG 4)

**Thời gian cập nhật:** 11/12/2026  
**Dự án:** Hệ thống Mạng Doanh Nghiệp Tự Phục Hồi (SDN / SD-WAN Self-Healing)  
**Phạm vi:** Triển khai Giải pháp #1 (Multivariate Input) và #2 (Tăng Window Size W=12) từ [log3.md section 7.1](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/log3.md#L454-L460), train lại LSTM 3 đường WAN, **Phase 2: LSTM Binary Classification Metrics (PRE-CONGESTION Detection)**, **Phase 3: Unified Evaluation CLI**, cập nhật test.

---

## 1. Tóm Tắt Thực Hiện

Đã triển khai thành công 2 giải pháp ưu tiên cao nhất từ Root Cause Analysis của LSTM 5G MAPE > 15% **và hoàn thành Phase 2 Classification Metrics, Phase 3 Unified Evaluation CLI**:

| Giải pháp | Mô tả | Trạng thái |
|---|---|---|
| **#1 Multivariate Input** | Thêm 3 features: `jitter_ms`, `loss_pct`, `delay_ms` → input_size=4 | ✅ **HOÀN THÀNH** |
| **#2 Tăng Window Size** | W=6 → W=12 (120s history) để bắt chu kỳ tắc nghẽn 5G dài hơn | ✅ **HOÀN THÀNH** |
| **Phase 2: Binary Classification Metrics** | PRE-CONGESTION detection metrics (accuracy, precision, recall, f1, specificity, auc-roc, log_loss) | ✅ **HOÀN THÀNH** |
| **Phase 3: Unified Evaluation CLI** | Single entry point cho cả PPO và LSTM evaluation với batch support | ✅ **HOÀN THÀNH** |

Cả 2 giải pháp đã được merge vào codebase và train lại với preset `sdwan` (W=12, H=2, n_features=4).

---

## 2. Kết Quả Train Lại 3 Đường WAN (Multivariate, W=12)

**Cấu hình:** `preset=sdwan`, `W=12`, `H=2`, `MAD + KNN + Min-Max`, `60,480` mẫu/tuyến → `42,326` Train / `9,070` Val / `9,071` Test

| Tuyến | Phương pháp | Epochs | **MAPE** | RMSE (norm) | MAE | **R²** | Status |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **`mpls`** | Direct (`sdwan`) | 11 | **4.77%** ✅ | 0.0428 ✅ | 0.0198 | **0.9520** | **PASS** |
| **`5g`** | Direct (`sdwan`) | 10 | **12.96%** ✅ | 0.0729 ✅ | 0.0312 | **0.8484** | **PASS** |
| **`inet`** | Direct (`sdwan`) | 12 | **5.71%** ✅ | 0.0548 ✅ | 0.0251 | **0.9234** | **PASS** |

> **Cải thiện đột phá:** 5G từ **19.19% → 12.96% MAPE** (giảm 32%), **ĐẠT ngưỡng < 15%**!
> - Multivariate features (jitter, loss, delay) giúp model bắt được động lực học 5G biến động
> - Window size W=12 (120s) đủ lớn để capture chu kỳ tắc nghẽn 5G

**Model artifacts đã cập nhật:**
- `data/proactive/models/lstm_mpls.pt` + `scaler_mpls.pkl`
- `data/proactive/models/lstm_5g.pt` + `scaler_5g.pkl` (multivariate)
- `data/proactive/models/lstm_inet.pt` + `scaler_inet.pkl`

---

## 3. Phase 2: LSTM Binary Classification Metrics (PRE-CONGESTION Detection) ✅ HOÀN THÀNH

### 3.1. Files Created/Modified

| File | Loại | Mô tả |
|------|------|-------|
| `ai_engine/proactive/metrics_classification.py` | **NEW** (350+ lines) | Binary classification metrics module |
| `tests/test_lstm_classification_metrics.py` | **NEW** (18 tests) | Unit tests cho Phase 2 |
| `ai_engine/proactive/lstm_model.py` | **MODIFY** | Thêm `evaluate_classification()`, CLI flags |

### 3.2. Core Functions

| Hàm | Mô tả |
|-----|-------|
| `compute_binary_classification_metrics()` | 7 core metrics: accuracy, precision, recall, f1, specificity, auc-roc, log_loss + FPR/TPR @ threshold |
| `compute_confusion_matrix_binary()` | TP, FP, TN, FN chi tiết per class (NORMAL, PRE_CONGESTION) |
| `evaluate_congestion_detection()` | End-to-end evaluation: predictor + test data → metrics |
| `print_binary_classification_report_table()` | Bảng đẹp cho thesis/bao cáo |
| `save_metrics_json()` / `load_metrics_json()` | JSON serialization cho self-healing pipeline |

### 3.3. CLI Integration

```bash
# Train + evaluate classification
python -m ai_engine.proactive.lstm_model --data data/proactive/wan_5g.csv --path 5g --preset sdwan --multivariate --eval-classification --threshold 0.85

# Evaluate existing model only (output JSON cho pipeline)
python -m ai_engine.proactive.lstm_model --data data/proactive/wan_5g.csv --path 5g --preset sdwan --multivariate --eval-classification --output-json results/lstm_5g_classification.json
```

### 3.4. Output Format (JSON) cho Self-Healing Pipeline

```json
{
  "binary_metrics": {
    "accuracy": 0.89,
    "precision": 0.85,    // PPV: True alarms / Total alarms
    "recall": 0.82,       // TPR: Detected congested / Actual congested
    "f1": 0.83,
    "specificity": 0.91,  // TNR: True normal / Total normal
    "auc_roc": 0.93,
    "log_loss": 0.28,
    "fpr": 0.05,          // False alarm rate
    "tpr": 0.82
  },
  "threshold": 0.85,
  "confusion_matrix": [[TN, FP], [FN, TP]],
  "evaluation_details": {...}
}
```

> **Lưu ý:** Threshold cố định **85%** (đồng bộ với `PRE_CONGESTION_FLAG_THRESHOLD` trong `bandwidth_predictor.py`). Không sweep threshold — phục vụ operating point cố định của self-healing system.

---

## 3.5. Phase 3: Unified Evaluation CLI ✅ HOÀN THÀNH

### 3.5.1. File Created

| File | Loại | Mô tả |
|------|------|-------|
| `ai_engine/evaluate_all.py` | **NEW** (650+ lines) | Unified CLI cho PPO + LSTM evaluation |

### 3.5.2. Features

- **Single entry point**: `python -m ai_engine.evaluate_all`
- **Model selection**: `--model-type ppo/lstm/both`
- **LSTM path selection**: `--path mpls/5g/inet/all`
- **Batch evaluation**: `--path all` evaluates all 3 WAN paths and generates aggregate summary
- **Standardized JSON output**: Consistent format for both PPO and LSTM
- **Output options**: `--output` (single file), `--output-dir` (batch with timestamped files)
- **Auto-save**: Generates summary.json for LSTM batch evaluation

### 3.5.3. CLI Usage Examples

```bash
# Evaluate PPO only
python -m ai_engine.evaluate_all --model-type ppo --output results/ppo_classification.json

# Evaluate LSTM single path
python -m ai_engine.evaluate_all --model-type lstm --path mpls --output results/lstm_mpls.json

# Evaluate LSTM all paths (batch) with summary
python -m ai_engine.evaluate_all --model-type lstm --path all --output-dir results/eval_20261211

# Evaluate both models
python -m ai_engine.evaluate_all --model-type both --output-dir results/full_eval

# Custom data/model paths
python -m ai_engine.evaluate_all --model-type both \
    --ppo-data data/sdn_telemetry_dataset.csv \
    --ppo-model data/models/ppo_sdn_base_model \
    --lstm-data data/proactive \
    --lstm-model data/proactive/models \
    --output-dir results/custom_eval
```

### 3.5.4. Output Format

**PPO Output** (multi-class classification + Table 6 summary):
```json
{
  "model_type": "ppo",
  "per_class": { "NONE": {...}, "PORT_FAULT": {...}, ... },
  "macro_avg": {...},
  "weighted_avg": {...},
  "micro_avg": {...},
  "confusion_matrix": [[...]],
  "ppo_table6_summary": {
    "t_recovery_sec_mean": 12.5,
    "pl_proxy_mean_%": 2.1,
    "of_error_rate_mean": 0.15,
    "srr_%": 92.0,
    ...
  }
}
```

**LSTM Single Path Output** (binary classification):
```json
{
  "model_type": "lstm",
  "path": "mpls",
  "threshold": 0.85,
  "binary_metrics": {
    "accuracy": 0.9984,
    "precision": 0.9077,
    "recall": 0.9566,
    "f1": 0.9315,
    "specificity": 0.9989,
    "auc_roc": 0.9994,
    "log_loss": 0.8336,
    "fpr": 0.0011,
    "tpr": 0.9566
  },
  "confusion_matrix": [[TN, FP], [FN, TP]],
  "per_class": {...},
  "evaluation_details": {...}
}
```

**LSTM Batch Output** (all paths + aggregate summary):
```json
{
  "model_type": "lstm",
  "evaluation_mode": "batch_all_paths",
  "threshold": 0.85,
  "per_path_results": {
    "mpls": {...},
    "5g": {...},
    "inet": {...}
  },
  "summary": {
    "paths_evaluated": ["mpls", "5g", "inet"],
    "total_paths": 3,
    "successful_paths": 3,
    "aggregate_metrics": {
      "accuracy_mean": 0.9942,
      "accuracy_std": 0.0071,
      "precision_mean": 0.6105,
      "recall_mean": 0.4678,
      ...
    }
  }
}
```

---

## 4. Các Thay Đổi Code Chi Tiết

### 4.1. `ai_engine/proactive/lstm_model.py`
- `WINDOW_SIZE = 12` (line 42)
- `PRESET_CONFIGS["sdwan"]["n_features"] = 4` (line 55)
- `BandwidthLSTM_Torch.input_size = 4` (line 112)
- `LSTMTrainer` tự động dùng `MultiChannelPreprocessor` khi `n_features > 1` (lines 229-242)
- Thêm `train_from_csv_multivariate()`, `train_all_paths_multivariate()`, `finetune_from_csv_multivariate()` (lines 769-828)
- **Phase 2: Thêm `evaluate_classification()`, `_run_inference_single_window()`**
- **Phase 2: CLI args: `--eval-classification`, `--threshold`, `--output-json`**
- CLI args: `--multivariate`, `--features`, `--target-feature` (lines 858-860)

### 4.1b. `ai_engine/evaluate_all.py` (Phase 3 - NEW)
- Unified CLI entry point cho cả PPO và LSTM evaluation
- `--model-type ppo/lstm/both`: chọn mô hình cần evaluate
- `--path mpls/5g/inet/all`: chọn đường WAN cho LSTM (all = batch evaluation)
- `--output` / `--output-dir`: tùy chọn output file hoặc directory
- Tự động load model artifacts (PPO .zip, LSTM .pt + .pkl)
- PPO: Collect predictions qua episodes → compute multi-class classification metrics + Table 6 summary
- LSTM: Load model + scaler → evaluate_classification() → binary metrics + aggregate summary
- JSON output với standardized format cho self-healing pipeline integration

### 4.2. `ai_engine/proactive/preprocessing.py`
- `MultiChannelPreprocessor` class (lines 414-686): pipeline 4 bước per-channel (MAD → KNN → MinMax → Window)
- `load_traffic_series_multivariate()` (lines 689-760): đọc CSV 4 cột `[utilization, jitter_ms, loss_pct, delay_ms]`

### 4.3. `ai_engine/proactive/bandwidth_predictor.py`
- `window_size=12`, `n_features=4` default (lines 112-113)
- `push_telemetry_multivariate()` (lines 271-289): nhận dict 4 metrics, normalize từng feature
- `_run_inference()` reshape input `[1, 12, 4]` (line 350)
- Scaler loading: detect multivariate format (`n_features > 1` or `sklearn_scalers` list) → dùng `MultiChannelPreprocessor.from_state_dict()` (lines 225-229)

### 4.4. `controller/sdwan/probes/wan_prober.py`
- Thêm `SITE_ABBREV` và `PATH_TO_CODE` class attributes cho `PassiveMultiMetricScraper` (lines 552-553)
- `interface_name()` classmethod tạo tên interface Mininet (line 684)

### 4.5. `controller/sdwan/sdwan_controller.py`
- `_run_control_step()`: multivariate scraping với fallback sang univariate nếu metrics invalid (lines 302-365)
- Chỉ update state từ multivariate scraping khi `utilization > 0`

### 4.6. Test Updates
- `test_preprocessing_and_source.py`: dùng `preset="paper"` cho univariate tests
- `test_proactive.py`: `TestTransferLearning` dùng `preset="paper"`; `TestThreeWanModels` kỳ vọng `window_size=12`
- `test_sdwan_proactive_integration.py`: push 12 lần (W=12) thay vì 6 lần
- **Phase 2: `tests/test_lstm_classification_metrics.py` (18 tests mới)**

---

## 5. Kết Quả Kiểm Tra Xác Nhận

```powershell
# Phase 1 tests (PPO classification metrics)
python -m pytest tests/test_ppo_classification_metrics.py -v
# → 16/16 PASSED

# Phase 2 tests (LSTM binary classification metrics)
python -m pytest tests/test_lstm_classification_metrics.py -v
# → 18/18 PASSED

# Full proactive + PPO test suite (Phase 1 + 2 + existing)
python -m pytest tests/test_ppo_classification_metrics.py tests/test_lstm_classification_metrics.py tests/test_gym_env.py tests/test_reward.py tests/test_telemetry.py ai_engine/proactive/tests/ tests/test_sdwan_proactive_integration.py -v
# → 152/152 PASSED

# Proactive LSTM tests (original)
python -m pytest ai_engine/proactive/tests/ -v
# → 47/47 PASSED

# Integration tests (SD-WAN + Proactive)
python -m pytest tests/test_sdwan_proactive_integration.py -v
# → 11/11 PASSED

# PPO Reactive tests
python -m pytest tests/test_gym_env.py tests/test_reward.py tests/test_telemetry.py -v
# → 60/60 PASSED

# Phase 3 Unified Evaluation CLI verification
python -m ai_engine.evaluate_all --model-type ppo --ppo-episodes 5 --output-dir results/test
python -m ai_engine.evaluate_all --model-type lstm --path mpls --output-dir results/test
python -m ai_engine.evaluate_all --model-type lstm --path all --output-dir results/test
python -m ai_engine.evaluate_all --model-type both --ppo-episodes 5 --path all --output-dir results/test

# Tổng cộng: 152/152 PASSED
```

---

## 6. Cập Nhật Trạng Thái Hệ Thống (so với log3.md)

| Thành phần | Trước (log3.md) | Sau (log4.md) | Thay đổi |
|---|---|---|---|
| **LSTM 5G MAPE** | 19.19% ❌ | **12.96% ✅** | **ĐẠT ngưỡng** |
| **LSTM 5G RMSE** | 0.1348 ❌ | **0.0729 ✅** | **ĐẠT ngưỡng < 0.15** |
| **LSTM 5G R²** | 0.6414 | **0.8484** | Cải thiện lớn |
| **Tất cả 3 WAN** | 2/4 ĐẠT | **3/3 ĐẠT** | **HOÀN TOÀN ĐẠT** |
| **Proactive Tests** | 47 PASS | 47 PASS | Giữ nguyên |
| **Integration Tests** | 11 PASS | 11 PASS | Giữ nguyên |
| **PPO Classification Metrics** | Chưa có | **Phase 1: ✅ 16/16 tests** | NEW |
| **LSTM Binary Classification Metrics** | Chưa có | **Phase 2: ✅ 18/18 tests** | **NEW** |
| **Unified Evaluation CLI** | Chưa có | **Phase 3: ✅ Working** | **NEW** |

> **Kết luận:** Giải pháp #1 (Multivariate) + #2 (W=12) đã **giải quyết hoàn toàn** vấn đề LSTM 5G MAPE > 15%. **Phase 2 Classification Metrics hoàn thành** — **Phase 3 Unified Evaluation CLI hoàn thành**. Không cần triển khai các giải pháp sâu hơn (#3 TCN, #4 Attention, #5 Domain Adaptation) trong giai đoạn này.

---

## 7. Bước Tiếp Theo (Updated from log3.md Section 7.7)

| Priority | Task | Command / File | Owner | Deadline |
|---|---|---|---|---|---|
| **P0** | Chạy `evaluate.py` xác nhận Table 6 PPO | `python -m ai_engine.ppo_agent.evaluate ...` | Dev | Hôm nay |
| **P0** | ~~Sửa ngưỡng RMSE trong `lstm_model.py`~~ | ~~Đã sửa: `TARGET_RMSE = 0.15`~~ | Dev | ✅ **DONE** |
| **P1** | ~~Multivariate LSTM 5G~~ | ~~Đã hoàn thành~~ | Dev | ✅ **DONE** |
| **P1** | ~~Phase 3: Unified Evaluation CLI~~ | `ai_engine/evaluate_all.py` ✅ **DONE** | Dev | ✅ **DONE** |
| **P1** | Tạo `action_executor.py` cho PPO live | `ai_engine/online/action_executor.py` (mới) | Dev | Tuần này |
| **P1** | Cập nhật `check_phase9/10.py` cho 3 WAN | `tests/phase_checks/check_phase9.py`, `check_phase10.py` | Dev | Tuần này |
| **P2** | Chạy Mininet Phase 10 live test | `sudo python3 topology/enterprise_topo.py --phase 10` | Dev + VM | Tuần sau |
| **P2** | Ablation study TL script | `ai_engine/proactive/tests/test_transfer_learning.py` | Dev | Tuần sau |
| **P3** | TCN / Attention architecture cho 5G (nếu cần) | `lstm_model.py` (new class `BandwidthTCN_Torch`) | Research | 2 tuần sau |

---

## 8. Ghi Chú Kỹ Thuật

### Multivariate Feature Normalization (trong `push_telemetry_multivariate`)
```python
feature_vec = np.array([
    float(np.clip(metrics.get('utilization', 0.0), 0.0, 1.0)),  # [0, 1]
    float(metrics.get('jitter_ms', 0.0)) / 100.0,               # max 100ms
    float(metrics.get('loss_pct', 0.0)) / 10.0,                 # max 10%
    float(metrics.get('delay_ms', 0.0)) / 200.0                 # max 200ms
], dtype=np.float32)
feature_vec = np.clip(feature_vec, 0.0, 1.0)
```

### Window Size Impact
- W=6 (60s): Chỉ nhìn 6 bước lịch sử → không bắt được chu kỳ 5G > 60s
- W=12 (120s): Nhìn 12 bước → capture được congestion cycle đầy đủ

### Backward Compatibility
- Preset `"paper"` vẫn univariate (n_features=1, W=10, H=1) cho reproduction paper
- Preset `"sdwan"` giờ multivariate (n_features=4, W=12, H=2) cho production
- CLI `--multivariate` flag cho phép chọn mode tại runtime

### PRE-CONGESTION Threshold (Fixed at 85%)
- Định nghĩa trong `bandwidth_predictor.py`: `PRE_CONGESTION_FLAG_THRESHOLD = 0.85`
- Đề xuất threshold có thể config: 70% (conservative), 80% (balanced), 85% (default), 90% (aggressive)
- Phase 2 sử dụng threshold cố định 85% đồng bộ với self-healing pipeline

---

## 9. Commands để Chạy Test / Verify (Updated)

```bash
# Phase 1 tests (PPO classification metrics)
python -m pytest tests/test_ppo_classification_metrics.py -v

# Phase 2 tests (LSTM binary classification metrics)
python -m pytest tests/test_lstm_classification_metrics.py -v

# Full proactive + PPO test suite
python -m pytest tests/test_ppo_classification_metrics.py tests/test_lstm_classification_metrics.py tests/test_gym_env.py tests/test_reward.py tests/test_telemetry.py ai_engine/proactive/tests/ tests/test_sdwan_proactive_integration.py -v

# LSTM training + classification evaluation (multivariate, W=12)
python -m ai_engine.proactive.lstm_model --data data/proactive/wan_5g.csv --path 5g --preset sdwan --multivariate --eval-classification --threshold 0.85

# LSTM classification evaluation only (load existing model)
python -m ai_engine.proactive.lstm_model --data data/proactive/wan_5g.csv --path 5g --preset sdwan --multivariate --eval-classification --output-json results/lstm_5g_classification.json

# Phase 3 Unified Evaluation CLI
python -m ai_engine.evaluate_all --model-type ppo --ppo-episodes 5 --output-dir results/test
python -m ai_engine.evaluate_all --model-type lstm --path mpls --output-dir results/test
python -m ai_engine.evaluate_all --model-type lstm --path all --output-dir results/test
python -m ai_engine.evaluate_all --model-type both --ppo-episodes 5 --path all --output-dir results/test

# Check model artifacts exist
ls data/proactive/models/lstm_*.pt data/proactive/models/scaler_*.pkl
```

---

**Cập nhật:** 11/12/2026  
**Người ghi:** Claude Opus 5.5 (tự động từ kết quả train & test)
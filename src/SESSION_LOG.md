# Session Log - Self-Healing SDN/SD-WAN Project

**Date**: 2026-12-10 → 2026-12-11  
**Project**: Hệ thống Mạng Doanh Nghiệp Tự Phục Hồi (SDN/SD-WAN Self-Healing)  
**Repo**: `D:\DaiHoc\Nam4\KhoaLuanTotNghiep\src\wwsl\src`

---

## 📋 Tóm Tắt Công Việc Đã Hoàn Thành

### Phase 1: PPO Classification Metrics Module ✅ HOÀN THÀNH

#### Files Created:
1. **`ai_engine/ppo_agent/metrics_classification.py`** (400+ lines)
   - `compute_classification_metrics()` — 7 metrics per class + macro/micro/weighted avg
   - `compute_confusion_matrix_detailed()` — TP/FP/TN/FN per class  
   - `print_classification_report_table()` — Pretty table for thesis/report
   - `print_confusion_matrix_table()` — Detailed CM output
   - JSON serialization helpers (`save_metrics_json`, `load_metrics_json`)

2. **`tests/test_ppo_classification_metrics.py`** (16 unit tests)
   - Basic metrics, range validation, perfect/wrong predictions
   - Without probabilities, micro vs macro, weighted avg
   - Confusion matrix TP/FP/TN/FN, precision/recall from CM
   - Print functions, edge cases (single class, missing classes)

#### Test Results: 134/134 PASSED
| Suite | Status |
|-------|--------|
| `test_ppo_classification_metrics.py` | 16/16 ✅ |
| `test_gym_env.py` | ✅ |
| `test_reward.py` | ✅ |
| `test_telemetry.py` | ✅ |
| `ai_engine/proactive/tests/` | 47/47 ✅ |
| `test_sdwan_proactive_integration.py` | 11/11 ✅ |

> Note: 4 errors in `test_fault_scenarios.py` are pre-existing fixture issues (unrelated to Phase 1)

---

### LSTM Multivariate Training (from previous session) ✅ HOÀN THÀNH

**Giải pháp #1 & #2 từ log3.md section 7.1 đã triển khai xong:**

| Giải pháp | Mô tả | Trạng thái |
|---|---|---|
| **#1 Multivariate Input** | Thêm 3 features: `jitter_ms`, `loss_pct`, `delay_ms` → input_size=4 | ✅ |
| **#2 Tăng Window Size** | W=6 → W=12 (120s history) để bắt chu kỳ tắc nghẽn 5G | ✅ |

**Kết quả Train 3 đường WAN (preset=sdwan, W=12, H=2, n_features=4):**

| Tuyến | MAPE | RMSE | R² | Status |
|---|---:|---:|---:|---|
| **mpls** | **4.77%** | 0.0428 | **0.9520** | ✅ PASS |
| **5g** | **12.96%** | 0.0729 | **0.8484** | ✅ **PASS** (đã < 15%) |
| **inet** | **5.71%** | 0.0548 | **0.9234** | ✅ PASS |

> **Cải thiện đột phá:** 5G từ **19.19% → 12.96% MAPE** (giảm 32%), **ĐẠT ngưỡng < 15%!**

**Log file**: `log4.md` — đã cập nhật đầy đủ kết quả, code changes, test commands

---

### Phase 2: LSTM Binary Classification Metrics (PRE-CONGESTION Detection) ✅ HOÀN THÀNH

#### Files Created/Modified:
1. **`ai_engine/proactive/metrics_classification.py`** (NEW, 350+ lines)
   - `compute_binary_classification_metrics()` — 7 core metrics + FPR/TPR @ threshold
   - `compute_confusion_matrix_binary()` — TP/FP/TN/FN chi tiết
   - `evaluate_congestion_detection()` — End-to-end evaluation với predictor + test data
   - `print_binary_classification_report_table()` — Bảng đẹp cho thesis
   - JSON serialization (`save_metrics_json`, `load_metrics_json`) cho self-healing pipeline

2. **`tests/test_lstm_classification_metrics.py`** (NEW, 18 unit tests)
   - Basic metrics, range validation, perfect/wrong predictions
   - Without probabilities, threshold parameter
   - Confusion matrix binary TP/FP/TN/FN, TPR/FPR/TNR/FNR
   - Print functions, edge cases (single class, missing classes)
   - Integration test với mock predictor

3. **`ai_engine/proactive/lstm_model.py`** (MODIFY)
   - Thêm method `evaluate_classification()` cho LSTMTrainer
   - Thêm helper `_run_inference_single_window()` 
   - CLI flags: `--eval-classification`, `--threshold`, `--output-json`
   - Auto-run classification eval sau training khi flag được bật

#### Test Results: 152/152 PASSED (Full Suite)
| Suite | Status |
|-------|--------|
| `test_ppo_classification_metrics.py` | 16/16 ✅ |
| `test_lstm_classification_metrics.py` | 18/18 ✅ |
| `test_gym_env.py` | ✅ |
| `test_reward.py` | ✅ |
| `test_telemetry.py` | ✅ |
| `ai_engine/proactive/tests/` | 47/47 ✅ |
| `test_sdwan_proactive_integration.py` | 11/11 ✅ |

---

## 📁 Các File Quan Trọng Đã Thay Đổi

| File | Loại | Mô tả |
|------|------|-------|
| `ai_engine/proactive/lstm_model.py` | MODIFY | WINDOW_SIZE=12, n_features=4, MultiChannelPreprocessor, CLI multivariate args, **Phase 2: evaluate_classification(), CLI flags** |
| `ai_engine/proactive/preprocessing.py` | MODIFY | MultiChannelPreprocessor class, load_traffic_series_multivariate() |
| `ai_engine/proactive/bandwidth_predictor.py` | MODIFY | push_telemetry_multivariate(), scaler loading multivariate detection |
| `controller/sdwan/probes/wan_prober.py` | MODIFY | SITE_ABBREV, PATH_TO_CODE cho PassiveMultiMetricScraper |
| `controller/sdwan/sdwan_controller.py` | MODIFY | Fallback univariate khi multivariate metrics invalid |
| `ai_engine/ppo_agent/evaluate.py` | EXISTING | SDNEvaluator với Table 6 & Table 8 (sẵn sàng integrate Phase 1) |
| **`ai_engine/proactive/metrics_classification.py`** | **NEW** | **Binary classification metrics cho PRE-CONGESTION detection** |
| **`tests/test_lstm_classification_metrics.py`** | **NEW** | **18 unit tests cho Phase 2** |

---

## 🎯 Kế Hoạch Tiếp Theo (Phase 3-4)

Từ plan file: `C:\Users\theba\.claude\plans\ancient-prancing-yao.md`

### Phase 3: Unified Evaluation CLI
**File**: `ai_engine/evaluate_all.py` (NEW)
```bash
python -m ai_engine.evaluate_all --model-type ppo --output results/ppo_classification.json
python -m ai_engine.evaluate_all --model-type lstm --path mpls --output results/lstm_classification.json
python -m ai_engine.evaluate_all --model-type both --output-dir results/
```

### Phase 4: Update Existing Evaluation Scripts
- `ai_engine/ppo_agent/evaluate.py`: Import và call classification metrics sau Table 6/8
- `ai_engine/proactive/lstm_model.py`: Add optional classification evaluation (✅ Done in Phase 2)

---

## 🔧 Commands để Chạy Test / Verify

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
python -m ai_engine.proactive.lstm_model --data data/proactive/wan_5g.csv --path 5g --preset sdwan --multivariate --eval-classification --threshold 0.85 --output-json results/lstm_5g_classification.json

# Check model artifacts exist
ls data/proactive/models/lstm_*.pt data/proactive/models/scaler_*.pkl
```

---

## 💡 Ghi Chú Kỹ Thuật Quan Trọng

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

## 📍 Vị Trí Tiếp Theo

**Bắt đầu Phase 3**: Tạo `ai_engine/evaluate_all.py` cho Unified Evaluation CLI.

Các bước:
1. Tạo CLI thống nhất evaluate cả PPO và LSTM
2. Output JSON format chuẩn cho self-healing pipeline
3. Hỗ trợ batch evaluation nhiều đường WAN
4. Integrate với existing evaluation scripts

---

*Session log generated: 2026-12-11*  
*Next session: Continue Phase 3 implementation*

---

## 📋 CẬP NHẬT 12/12/2026 — Phase 3 HOÀN THÀNH

### Phase 3: Unified Evaluation CLI ✅ HOÀN THÀNH

#### Files Created/Modified:
1. **`ai_engine/evaluate_all.py`** (NEW, 650+ lines) — Unified CLI cho PPO + LSTM evaluation
2. **`TEST_RESULTS_AND_PHASE_EXPLANATION.md`** (NEW) — Báo cáo chi tiết test results và giải thích 3 phase

#### Features Implemented:
- **Single entry point**: `python -m ai_engine.evaluate_all`
- **Model selection**: `--model-type ppo/lstm/both`
- **LSTM path selection**: `--path mpls/5g/inet/all` (batch evaluation với `--path all`)
- **Standardized JSON output**: Format nhất quán cho cả PPO và LSTM
- **Aggregate summary**: Mean, std, min, max per metric cho LSTM batch
- **Auto-load artifacts**: PPO .zip, LSTM .pt + .pkl

#### CLI Usage Verified:
```bash
# PPO only
python -m ai_engine.evaluate_all --model-type ppo --ppo-episodes 5 --output-dir results/

# LSTM single path
python -m ai_engine.evaluate_all --model-type lstm --path mpls --output-dir results/

# LSTM all paths (batch) với aggregate summary
python -m ai_engine.evaluate_all --model-type lstm --path all --output-dir results/eval_20261211

# Both models
python -m ai_engine.evaluate_all --model-type both --ppo-episodes 5 --path all --output-dir results/full_eval
```

#### Test Results Updated:
| Phase | Status | Tests |
|-------|--------|-------|
| Phase 1: PPO Classification Metrics | ✅ DONE | 16/16 PASSED |
| Phase 2: LSTM Binary Classification | ✅ DONE | 18/18 PASSED |
| Phase 3: Unified Evaluation CLI | ✅ DONE | Manual verified |
| **Full Test Suite** | ✅ PASS | **152/152 PASSED** |

#### Documents Updated:
1. **`log4.md`** — Added Phase 3 section (3.5), updated code changes, test commands, system status table, next steps
2. **`MoTaTamThoi/Triển khai Đánh Giá Đầy Đủ 2 Mô hình PPO và LSTM.md`** — Phase 3 status → ✅ DONE, progress summary, critical files table
3. **`TEST_RESULTS_AND_PHASE_EXPLANATION.md`** (NEW) — Complete test report with all 3 phases explained

---

*Session log updated: 2026-12-12*  
*Next session: Phase 4+ - action_executor.py, Mininet Phase 10, Ablation study*
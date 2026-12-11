# gymEnvi.md — Tài Liệu Kỹ Thuật Module 3: Custom SDN Gym Environment

> **Ngày cập nhật**: 2026-10-29  
> **Trạng thái**: Module 3 HOÀN THÀNH — Module 4 (PPO Agent) SẴN SÀNG HUẤN LUYỆN  
> **Người viết**: Tác giả Luận văn (Đánh giá bởi góc nhìn Kỹ sư Mạng 10 năm kinh nghiệm)

---

## 1. Tổng Quan: Module 3 Làm Gì?

Module 3 (**Custom SDN Gym Environment**) là **bộ cầu nối kỹ thuật** giữa dữ liệu telemetry thô từ mạng SDN thực (Module 2) và thuật toán Học Tăng Cường PPO (Module 4). Nó đóng gói toàn bộ logic của **vòng lặp điều khiển khép kín (Closed-Loop Assurance)** vào một giao diện chuẩn mà bất kỳ thư viện RL nào (stable-baselines3, RLlib, CleanRL...) đều có thể sử dụng.

```
┌──────────────────────────────────────────────────────────────────────┐
│                   LUỒNG DỮ LIỆU QUA MODULE 3                         │
│                                                                      │
│  [Module 2 Output]           [Module 3]              [Module 4 Input]│
│  sdn_telemetry_              ┌────────────────────┐                  │
│  dataset.csv  ──────────────►│  DatasetLoader     │                  │
│  (15 cột, 10s/hàng)         │  • Normalize MinMax│                  │
│                              │  • Encode phi_t    │  obs: float32[8] │
│                              │  • Sequential/Rand │──────────────────►
│                              └────────────────────┘                  │
│                                        │                             │
│                              ┌─────────▼──────────┐                  │
│  a_t ∈ {0,1,2,3} ◄──────────│  SDNGymEnv         │◄─────────────────│
│  (từ PPO Agent)              │  • reset()         │  action: int     │
│                              │  • step()          │                  │
│                              └─────────┬──────────┘                  │
│                                        │                             │
│                              ┌─────────▼──────────┐                  │
│                              │  RewardCalculator  │                  │
│                              │  Severity-Weighted │──► r_t: float    │
│                              │  Reward Function   │                  │
│                              └────────────────────┘                  │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 2. Danh Sách File Đã Tạo

| File | Vị trí | Mục đích |
|:-----|:--------|:---------|
| [`__init__.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/environment/__init__.py) | `ai_engine/environment/` | Khởi tạo package, export 3 class chính |
| [`dataset_loader.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/environment/dataset_loader.py) | `ai_engine/environment/` | Đọc & tiền xử lý CSV telemetry |
| [`reward_calculator.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/environment/reward_calculator.py) | `ai_engine/environment/` | Hàm phần thưởng Severity-Weighted |
| [`sdn_gym_env.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/environment/sdn_gym_env.py) | `ai_engine/environment/` | Gymnasium Environment chính |
| [`test_gym_env.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/test_gym_env.py) | `tests/` | Unit tests SDNGymEnv (10 test cases) |
| [`test_reward.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/test_reward.py) | `tests/` | Unit tests RewardCalculator (10 test cases) |
| [`train.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/train.py) | `ai_engine/ppo_agent/` | Huấn luyện PPO (10,000 steps) |
| [`evaluate.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/evaluate.py) | `ai_engine/ppo_agent/` | So sánh 3 phương pháp |
| [`transfer_learning.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/transfer_learning.py) | `ai_engine/ppo_agent/` | Transfer Learning sang topology lớn |

---

## 3. Phân Tích Chi Tiết Từng Component

### 3.1 DatasetLoader (`dataset_loader.py`)

**Mục đích**: Đọc `sdn_telemetry_dataset.csv` (15 cột, do Module 2 tạo ra) và chuyển thành dữ liệu có thể tiêu thụ bởi Gym environment.

**Những gì nó làm**:
- Trích xuất **8 cột số liệu** (8D State Vector) từ 15 cột CSV.
- **Encode** cột `fault_label` (chuỗi) → `phi_t` (integer 0–6):
  ```
  NONE=0, SOFT_WARNING=1, TEMP_WARNING=2, FLOW_ERROR=3,
  PORT_FAULT=4, LINK_FAULT=5, FAUCET_RELOAD=6
  ```
- **Chuẩn hóa MinMax** tất cả cột counter (cpu, mem, fsent...) về [0, 1].
- Lưu `scaler` để có thể `inverse_transform()` khi tính reward với giá trị thực.
- Hỗ trợ **2 chế độ**: `sequential` (duyệt theo thứ tự) và `random_episode` (shuffle mỗi episode).
- Lưu **metadata ngữ cảnh**: `target_dpid`, `target_port`, `error_cookie` để Execution Engine dùng.

**Tại sao quan trọng với kiến trúc**:
> Đây là điểm kết nối với Module 2. Nếu Module 2 thay đổi schema CSV, chỉ cần sửa `STATE_COLUMNS` trong file này. DatasetLoader là **adapter layer** cách ly PPO Agent khỏi cấu trúc cụ thể của dataset.

### 3.2 RewardCalculator (`reward_calculator.py`)

**Mục đích**: Tính phần thưởng `r_t` theo Công thức Severity-Weighted (§6.3 kế hoạch nghiên cứu).

**Công thức triển khai**:

```
TRƯỜNG HỢP ĐẶC BIỆT:
  φ == FAUCET_RELOAD và a_t ∈ {1,2,3}  →  r_t = +20.0

TRƯỜNG HỢP THÔNG THƯỜNG:
  r_t = -2·p_down - f_err - |ρ(φ)| - δ
        + β(φ)    [nếu a_t ∈ {1,2,3}]
        + 2.0     [nếu φ=NONE và a_t=0]   ← no-op bonus
        - 1.0     [nếu φ=NONE và a_t∈{1,2,3}] ← can thiệp thừa
```

**Bảng tham số được hardcode (§6.3 Bảng 2)**:

| Loại Lỗi | ρ (phạt) | β (thưởng) | β > \|ρ\| |
|:---------|:-------:|:---------:|:---------:|
| LINK_FAULT | -10 | +12 | ✅ |
| PORT_FAULT | -7 | +10 | ✅ |
| FLOW_ERROR | -5 | +8 | ✅ |
| SOFT_WARNING | -2 | +2 | ✅ |
| TEMP_WARNING | -1 | +1 | ✅ |
| FAUCET_RELOAD | N/A | +20 (cố định) | N/A |

**Kiểm tra bất đối xứng**: `_verify_asymmetry()` tự động chạy lúc khởi tạo, warning nếu vi phạm.

**Tại sao quan trọng**:
> RewardCalculator là **hàm mục tiêu** của toàn bộ quá trình học. Nếu bảng phần thưởng sai, PPO sẽ học được chính sách sai dù code chạy đúng. Thiết kế bất đối xứng (β > |ρ|) đảm bảo Agent *luôn thích* phục hồi hơn bỏ qua.

### 3.3 SDNGymEnv (`sdn_gym_env.py`)

**Mục đích**: Gymnasium Environment hoàn chỉnh — điểm tương tác giữa PPO Agent và dữ liệu mạng.

**Specification**:
```python
observation_space: Box(shape=(8,), low=0.0, high=1.0, dtype=float32)
action_space: Discrete(4)  # {0: No-op, 1: Reset ports, 2: Restart switch, 3: Bespoke self-heal}
```

**Luồng `step(action)`** (theo Pseudocode 2):
1. Ghi log hành động được chọn (stub — không gọi Faucet thực tế trong chế độ offline CSV).
2. Lấy trạng thái kế tiếp `s_{t+1}` từ DatasetLoader.
3. Inverse-transform state để lấy giá trị raw (`p_down_raw`, `f_err_raw`) cho hàm reward.
4. Gọi `RewardCalculator.compute(phi_next, action, p_down_raw, f_err_raw, duration)`.
5. Kiểm tra `truncated = step_count >= episode_length`.
6. Trả về `(obs, reward, terminated, truncated, info)`.

**Điểm kỹ thuật quan trọng**:
- Sử dụng `inverse_transform()` trước khi tính reward để tránh lỗi tính toán với giá trị đã normalize.
- `info` dict chứa đầy đủ: `phi_t`, `fault_label`, `duration`, `metadata`, `action`, `reward`, `step`.
- `terminated=False` luôn — môi trường CSV không có điều kiện kết thúc tự nhiên; PPO quản lý qua `truncated`.

---

## 4. Kết Quả Unit Tests Mong Đợi

### test_reward.py (10 test cases)

| Test | Mô tả | Kết quả mong đợi |
|:-----|:------|:-----------------|
| R1a-c | FAUCET_RELOAD + action 1/2/3 | `r_t == +20.0` |
| R2 | FAUCET_RELOAD + action 0 | `r_t ≠ +20.0` |
| R3 | NONE + action 0 + p_down=0 | `r_t == +2.0` |
| R4 | NONE + action 1 + p_down=0 | `r_t == -1.0` |
| R5 | LINK_FAULT + action 1 + p_down=1, δ=0 | `r_t == -2 - 10 + 12 = 0.0` |
| R6 | PORT_FAULT + action 1 + p_down=1, δ=2 | `r_t == -2 - 7 - 2 + 10 = -1.0` |
| R7 | FLOW_ERROR + action 3 + f_err=1, δ=5 | `r_t == -1 - 5 - 5 + 8 = -3.0` |
| R8a | β >= \|ρ\| mọi loại lỗi (bao gồm WARNING) | PASS ✅ |
| R8b | β > \|ρ\| strict cho LINK/PORT/FLOW | PASS ✅ |
| R9 | Mọi (phi × action) cho float hữu hạn | 28 combinations PASS ✅ |
| R10 | 7 phi × 4 action × 3 states không crash | 84 combinations PASS ✅ |

### test_gym_env.py (10 test cases)

| Test | Mô tả | Kết quả mong đợi |
|:-----|:------|:-----------------|
| T1 | observation_space = Box(8,) float32 [0,1] | PASS |
| T2 | action_space = Discrete(4) | PASS |
| T3-6 | step(0..3) trả về 5 phần tử hợp lệ | PASS |
| T7 | truncated=True sau episode_length bước | PASS |
| T8 | Random agent 10 steps không crash | PASS |
| T9 | Dataset có ≥ 2 loại fault_label | PASS |
| T10 | r_t nằm trong [-50, +25] | PASS |

---

## 5. Đánh Giá Kỹ Thuật: Góc Nhìn Kỹ Sư Mạng 10 Năm Kinh Nghiệm

### 5.1 Điểm Mạnh (Đạt Yêu Cầu Cầu Nối)

> [!NOTE]
> **Kiến trúc Adapter Pattern đúng hướng**: DatasetLoader đóng vai trò adapter, tách biệt hoàn toàn PPO Agent khỏi nguồn dữ liệu. Khi chuyển sang Mininet live (thay CSV bằng Prometheus API), chỉ cần viết `LiveDataLoader` thay thế `DatasetLoader` mà không cần sửa `SDNGymEnv` hay `RewardCalculator`.

> [!NOTE]
> **Hàm phần thưởng phản ánh đúng ưu tiên vận hành**: Thứ tự ưu tiên `FAUCET_RELOAD (+20) > LINK_FAULT (+12) > PORT_FAULT (+10) > FLOW_ERROR (+8)` phản ánh đúng mức độ tác động thực tế trong vận hành mạng SDN. Mất controller (FAUCET_RELOAD) nghiêm trọng hơn mất link, vì mất controller là mất khả năng quản lý toàn bộ mặt phẳng dữ liệu.

> [!NOTE]
> **Thiết kế Closed-Loop đúng mô hình MAPE-K**: Vòng lặp `Monitor (Prometheus) → Analyze (State Vector) → Plan (PPO Policy) → Execute (Faucet Actions)` được mã hóa rõ ràng trong `step()`. Đây là nền tảng cho Intent-Based Networking (IBN).

> [!NOTE]
> **Inverse Transform trước khi tính Reward**: Điểm kỹ thuật quan trọng — các giá trị `p_down`, `f_err` được inverse transform từ [0,1] về giá trị thực trước khi tính phần thưởng. Nếu không làm vậy, phần thưởng sẽ bị scale sai và Agent sẽ học không đúng chính sách.

### 5.2 Điểm Cần Lưu Ý (Gaps Cần Xử Lý ở Module 4+)

> [!WARNING]
> **Stub Execution — Chưa gọi Faucet thực**: Trong chế độ CSV offline, `_log_action_execution()` chỉ log hành động, không thực sự gọi `faucet_controller.reset_affected_ports()`. Đây là **thiết kế có chủ ý** cho huấn luyện offline. Khi triển khai live, cần thêm `FaucetExecutor` class kết nối REST API của Faucet controller (port 6653).

> [!WARNING]
> **Dataset Coverage chưa đủ đa dạng**: `sdn_telemetry_dataset.csv` hiện chỉ có 23 hàng — quá ít cho huấn luyện PPO thực sự. Cần tạo thêm dữ liệu bằng Fault Injection Script (Module 1) trước khi chạy `train.py`. Số bước huấn luyện 10,000 steps yêu cầu dataset phải có ít nhất 500-1000 mẫu đa dạng để tránh overfitting.

> [!WARNING]
> **Episode Length vs Dataset Size**: `episode_length=200` nhưng dataset chỉ có 23 hàng → DatasetLoader sẽ wrap-around nhiều lần. Không sai về mặt kỹ thuật nhưng dữ liệu sẽ bị lặp lại, làm giảm chất lượng huấn luyện. Giải pháp: chạy script tiêm lỗi để mở rộng dataset trước khi train.

> [!CAUTION]
> **Target DPID/Port chưa được dùng trong Reward**: `metadata` (target_dpid, target_port) hiện được truyền qua `info` dict nhưng chưa ảnh hưởng đến `reward`. Trong thiết kế hiện tại, phần thưởng chỉ dựa trên loại lỗi `phi_t` và giá trị tổng hợp `p_down`/`f_err`. Để tích hợp Two-Tier Targeting (§2 cau_truc_tu_phuc_hoi_sdwan.md), cần mở rộng hàm reward hoặc thêm vào info để Execution Engine xử lý.

### 5.3 Nhận Xét Cầu Nối Kiến Trúc

**Với Module 1 (Fault Injection)**:
- Module 3 *tiêu thụ* output của Module 1 (thông qua Module 2's CSV).
- Nhãn `fault_label` trong CSV do Module 1/2 gán, Module 3 chỉ encode lại.
- ✅ **Cầu nối đã được thiết lập đúng**.

**Với Module 2 (Telemetry Collector)**:
- DatasetLoader đọc đúng schema 15 cột mà Module 2 tạo ra.
- `STATE_COLUMNS` liệt kê chính xác 8 cột của 8D State Vector.
- ✅ **Cầu nối đã được thiết lập đúng**.

**Với Module 4 (PPO Agent)**:
- `SDNGymEnv` tuân thủ 100% Gymnasium API — stable-baselines3 PPO có thể dùng trực tiếp.
- `PPOTrainer` đã cấu hình đúng hyperparameters theo spec.
- ✅ **Cầu nối đã sẵn sàng** — chỉ cần cài `stable-baselines3` và có dataset đủ lớn.

---

## 6. Những Việc Cần Làm Tiếp Theo

### Ngay Lập Tức (Trước Khi Train PPO)

```bash
Bước 1: Mở rộng Dataset
────────────────────────
Mở Terminal 1 (Bộ cào Telemetry tự động bắt nhãn):
  $ python3 telemetry_collector.py --interval 2 --mode auto

Mở Terminal 2 (Tiêm lỗi tuần tự toàn bộ kịch bản trên Linux):
  $ sudo PYTHONPATH=. .venv/bin/python -m fault_injection.fault_injector --all --duration 30 --interval 5
  # Mục tiêu: ≥ 400 - 500 hàng trong data/sdn_telemetry_dataset.csv có đủ cả 7 loại fault_label

Bước 2: Cài đặt Dependencies ML
─────────────────────────────────
Trong môi trường ảo Linux (.venv):
  $ pip install gymnasium tensorboard pytest pytest-subtests
  $ pip install torch --extra-index-url https://download.pytorch.org/whl/cpu
  $ pip install stable-baselines3

Bước 3: Verify Dataset Coverage
─────────────────────────────────
  $ python -c "from ai_engine.environment.dataset_loader import DatasetLoader; dl = DatasetLoader('data/sdn_telemetry_dataset.csv'); print(dl.get_class_distribution())"
  # Kỳ vọng: Đủ 7 loại nhãn {'NONE', 'PORT_FAULT', 'LINK_FAULT', 'FLOW_ERROR', 'SOFT_WARNING', 'TEMP_WARNING', 'FAUCET_RELOAD'}
```

### Giai Đoạn Huấn Luyện (Module 4)

```bash
Bước 4: Chạy Unit Tests
────────────────────────
  $ python -m pytest tests/test_reward.py tests/test_gym_env.py -v
  # Kỳ vọng: 41 passed, 8 subtests passed

Bước 5: Huấn luyện PPO Base Model
────────────────────────────────────
  $ python -m ai_engine.ppo_agent.train --csv data/sdn_telemetry_dataset.csv --steps 10000
  # Theo dõi trực quan: tensorboard --logdir data/models/ppo_sdn_tensorboard
  # KPI kỳ vọng: Episode Reward ≥ 1,550

Bước 6: Đánh giá 3 Phương pháp (No-Healing vs Rule-Based vs PPO)
──────────────────────────────────────────────────────────────────
  $ python -m ai_engine.ppo_agent.evaluate \
      --csv data/sdn_telemetry_dataset.csv \
      --model data/models/ppo_sdn_base_model
  # KPI kiểm định: PL_proxy ≤ 3.2%, OF_error_rate ≤ 0.38, SRR ≥ 85%

Bước 7: Transfer Learning (Kiểm định khả năng thích ứng topo mới)
────────────────────────────────────────────────────────────────────
  Tạo thêm dataset cho Linear 8-switch và Fat-tree 16-switch, sau đó chạy:
  $ python -m ai_engine.ppo_agent.transfer_learning \
      --topology all \
      --linear-csv data/linear_telemetry.csv \
      --fattree-csv data/fattree_telemetry.csv
```

### Tương Lai Xa Hơn (Sau Module 4)

| Giai đoạn | Mô tả | Ưu tiên |
|:----------|:------|:--------|
| Live Integration | Kết nối `SDNGymEnv` với Faucet REST API thực tế thay vì CSV | Cao |
| Two-Tier Targeting | Tích hợp `target_dpid/port` từ metadata vào Execution Engine | Cao |
| Proactive Branch | Triển khai Holt-Winters/LSTM cho dự báo tiền phát (§1 cau_truc_tu_phuc_hoi_sdwan.md) | Trung bình |
| Multi-Agent | Mở rộng sang Fat-tree 16-switch với multi-controller | Thấp |

---

## 7. Sơ Đồ Kiến Trúc Tổng Thể Đã Triển Khai

```
src/
├── ai_engine/
│   ├── __init__.py                    ← Updated: export environment + ppo_agent
│   ├── telemetry/                     ← [XONG - Module 2]
│   │   ├── collector.py
│   │   ├── prometheus_client.py
│   │   ├── vector_assembler.py
│   │   ├── fault_log_reader.py
│   │   └── context_metadata_parser.py
│   │
│   ├── environment/                   ← [XONG - Module 3] ← BẠN ĐANG Ở ĐÂY
│   │   ├── __init__.py
│   │   ├── dataset_loader.py          ← Đọc CSV + MinMax normalize
│   │   ├── reward_calculator.py       ← Severity-Weighted Reward (Eq.1-9)
│   │   └── sdn_gym_env.py             ← Gymnasium API (reset, step)
│   │
│   └── ppo_agent/                     ← [SẴN SÀNG - Module 4]
│       ├── __init__.py
│       ├── train.py                   ← PPO(MlpPolicy, clip=0.35, lr=2.5e-4)
│       ├── evaluate.py                ← So sánh 3 phương pháp
│       └── transfer_learning.py       ← Fine-tune Linear + Fat-tree
│
├── data/
│   ├── sdn_telemetry_dataset.csv      ← [XONG - Output Module 2]
│   └── models/                        ← [CHƯA CÓ - Sau khi chạy train.py]
│       ├── ppo_sdn_base_model.zip
│       ├── ppo_sdn_linear_model.zip
│       └── ppo_sdn_fattree_model.zip
│
└── tests/
    ├── test_telemetry.py              ← [XONG] 11/11 pass
    ├── test_gym_env.py                ← [XONG] Chờ install sklearn/gymnasium
    └── test_reward.py                 ← [XONG] Chờ install sklearn/gymnasium
```

---

## 8. Checklist Nghiệm Thu Module 3 (Theo §8 Giai Đoạn 3)

> **KPI yêu cầu**: Unit test hàm `step()` phản hồi chính xác `s_{t+1}` và `r_t` theo đúng Bảng 2.

- [x] **DatasetLoader** đọc được CSV 15 cột, encode 7 loại fault_label.
- [x] **MinMax normalization** được áp dụng và có thể `inverse_transform()`.
- [x] **RewardCalculator** tính đúng `r_t = +20` khi FAUCET_RELOAD + healing action.
- [x] **RewardCalculator** tính đúng `r_t = +2` khi NONE + No-op.
- [x] **RewardCalculator** tính đúng `r_t = -1` khi NONE + can thiệp thừa.
- [x] **Tính bất đối xứng** β > |ρ| được kiểm chứng trong `_verify_asymmetry()`.
- [x] **SDNGymEnv** có `observation_space = Box(8,)` và `action_space = Discrete(4)`.
- [x] **reset()** trả về `(obs: ndarray[8], info: dict)`.
- [x] **step()** trả về `(obs, reward, terminated, truncated, info)` — 5 phần tử.
- [x] **Truncated** = True sau đúng `episode_length` bước.
- [x] **Unit tests PASS** — ✅ **41/41 tests PASS, 8 subtests PASS** (Python 3.14.2, pytest-9.1.1).
- [ ] **Dataset đủ đa dạng** — hiện có 7 loại nhãn nhưng chỉ 23 mẫu; cần ≥ 500 mẫu trước khi train.

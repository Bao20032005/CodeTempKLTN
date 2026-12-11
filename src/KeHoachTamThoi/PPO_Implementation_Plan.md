# Kế Hoạch Cài Đặt PPO — SD-WAN Self-Healing Agent

> **Trạng thái:** Kế hoạch triển khai chi tiết, sẵn sàng để coding  
> **Tham chiếu code:** `ai_engine/` (tham khảo, không copy trực tiếp)  
> **Mục tiêu:** Xây dựng PPO agent chuyển đổi 8D State Vector → 4 hành động {0,1,2,3}

---

## 📐 Kiến Trúc Tổng Quan

```
CSV Dataset (15 cột)
        │
        ▼
┌──────────────────┐    inverse_transform()
│  DatasetLoader   │ ──────────────────────────►  raw p_down, f_err
│  (normalize=True)│
│  MinMaxScaler    │ ──────────────────────────►  s_t ∈ [0,1]^8  (normalized)
└──────────────────┘
        │ s_t (normalized)
        ▼
┌──────────────────────────────────────────┐
│  PPO Actor Network (MlpPolicy)           │
│                                          │
│  Input: s_t ∈ ℝ^8                       │
│    ↓  Dense(64, tanh)                    │
│    ↓  Dense(64, tanh)                    │
│    ↓  Dense(4, linear)  → logits z₀..z₃  │
│    ↓  Softmax(z)        → π(a|s_t)       │
│  Output: a_t ∈ {0, 1, 2, 3}             │
└──────────────────────────────────────────┘
        │ action a_t
        ▼
┌──────────────────┐
│ RewardCalculator │  phi_t, p_down_raw, f_err_raw, duration
│ (severity table) │ ──────────────────────────────────────►  r_t
└──────────────────┘
        │ r_t
        ▼
┌──────────────────────────────┐
│  PPO Update (L^CLIP)         │
│  L(θ) = L^CLIP - c₁L^VF     │
│           + c₂L^ENT          │
│  ε = 0.35, lr = 2.5e-4       │
└──────────────────────────────┘
```

---

## 🎯 Phần Quan Trọng Nhất: Chuyển Đổi 8D → 4 Quyết Định

### Bước 1 — Thu thập State Vector 8D & Đặc Tính Delta/Gauge

Vector $s_t \in \mathbb{R}^8$ được thu thập mỗi 10 giây từ Prometheus/Exporters:

| Index | Biến | Loại | Ý nghĩa / Nguồn metric | Cơ chế xử lý |
|:---:|:---|:---:|:---|:---|
| 0 | `Δccpu` | Delta | `faucet_cpu_seconds_total` | Tốc độ CPU sử dụng ($\Delta x_t = x_t - x_{t-1}$) |
| 1 | `cres_mem` | Gauge | `process_resident_memory_bytes` | Bộ nhớ thực RAM đang dùng |
| 2 | `cvirt_mem` | Gauge | `process_virtual_memory_bytes` | Bộ nhớ ảo Faucet controller |
| 3 | `Δfsent` | Delta | `of_messages_sent_total` | Tốc độ gửi bản tin OpenFlow |
| 4 | `Δferr` | Delta | `of_errors_total` | Tốc độ phát sinh lỗi OpenFlow |
| 5 | `fconn` | Gauge | `of_datapath_connected` | Số switch đang kết nối Faucet |
| 6 | `Δfdisc` | Delta | `of_datapath_disconnections_total` | Tốc độ mất kết nối datapath |
| 7 | `pdown` | Gauge | `port_status_down_total` | Tổng số ports/interfaces bị down |

> **Quy tắc trích xuất Delta/Rate để đảm bảo tính dừng (Stationarity):**
> * Counter tích lũy ($f_{\text{sent}}, f_{\text{err}}, f_{\text{disc}}, c_{\text{cpu}}$) không đưa nguyên số tuyệt đối vào scaler mà tính hiệu số: $\Delta x_t = x_t - x_{t-1}$.
> * Nếu Faucet controller bị restart làm counter bị reset về 0: $\Delta x_t = x_t$.

---

### Bước 2 — Chuẩn Hóa State Vector & Chiến Lược Triển Khai Live

```python
# 1. Quá trình Offline Training (fit và lưu scaler):
scaler = MinMaxScaler(feature_range=(0.0, 1.0))
s_t_normalized = scaler.fit_transform(raw_states)  # shape: (N, 8) → [0, 1]
joblib.dump(scaler, "models/scaler.joblib")

# 2. Quá trình Live Inference (load scaler và kẹp lề an toàn):
scaler = joblib.load("models/scaler.joblib")
raw_vector = collector.get_current_state()
# Kẹp lề [0.0, 1.0] tránh out-of-distribution khi giá trị thực vượt max tập train
s_t_normalized = np.clip(scaler.transform([raw_vector])[0], 0.0, 1.0)
```

> **Nguyên tắc vàng:** 
> * Mạng PPO **chỉ nhận** vector $s_t \in [0, 1]^8$ để inference hoặc rollout.
> * Nhưng `RewardCalculator` trong môi trường Gym **bắt buộc dùng giá trị RAW** ($p_{\text{down}}, f_{\text{err}}$ gốc từ `inverse_transform` hoặc metadata CSV) để tính phạt chính xác theo công thức $r_{\text{fault}}$.

---

### Bước 3 — MLP Policy Network: Ánh Xạ Trực Tiếp $8D \rightarrow \text{Logits}(4)$

* **Không có bộ phân loại phụ (No Auxiliary Classifier):**
  Trong quá trình hoạt động thực tế (Inference), hệ thống **hoàn toàn không cần đoán nhãn sự cố $\phi_t$**. Mạng PPO Actor Policy nhận trực tiếp vector $8D$ và ánh xạ phi tuyến thẳng sang 4 logits:
  $$h_1 = \tanh(W_1 s_t + b_1) \quad (64 \text{ units})$$
  $$h_2 = \tanh(W_2 h_1 + b_2) \quad (64 \text{ units})$$
  $$z = W_{\text{out}} h_2 + b_{\text{out}} \in \mathbb{R}^4 \quad (\text{Linear logits})$$

* **Nhãn lỗi $\phi_t$ chỉ phục vụ tính Reward khi Train:**
  Nhãn $\phi_t$ và thời gian tồn tại $\delta_t$ từ `fault_log` chỉ đưa vào môi trường Gym để tính toán tín hiệu phần thưởng $r_t$ (Eq. 4), từ đó định hình ma trận trọng số $W$ tự động nhận biết hình thái vector mà không cần can thiệp quy tắc thủ công.

---

### Bước 4 — Softmax & Lựa Chọn Hành Động

$$\pi(a_i \mid s_t) = \frac{\exp(z_i)}{\sum_{j=0}^{3} \exp(z_j)}$$

* **Khi Training:** Lấy mẫu ngẫu nhiên theo phân bố xác suất $a_t \sim \pi(\cdot \mid s_t)$ để thăm dò không gian trạng thái (Exploration).
* **Khi Inference Live:** Chọn tất định theo xác suất cực đại $a_t = \arg\max \pi(\cdot \mid s_t)$ (Exploitation).

---

### Bước 5 — Phân Tầng Macro/Micro: Ánh Xạ Quyết Định Sang Thực Thi

Hệ thống phân tách rành mạch thành 2 tầng: **High-level Decision (PPO)** và **Low-level Enforcement (Actuator)**.

| Action Index ($a_t$) | Tên Hành Động | Tín Hiệu Đặc Trưng Kích Hoạt | Cơ Chế Thực Thi Của Actuator (Faucet Control Loop) |
|:---:|:---|:---|:---|
| **0** | **No-op** | Mạng bình thường ($p_{\text{down}}=0, f_{\text{err}}=0, f_{\text{disc}}=0$) | Không làm gì, duy trì trạng thái ổn định. |
| **1** | **Reset ports** | $p_{\text{down}} > 0$ (ưu tiên cao) | Quét danh sách port có status DOWN từ Prometheus, trích xuất `(Switch_ID, Port_ID)` bị lỗi và gửi lệnh `ip link set <intf> up` / gọi Faucet port API. |
| **2** | **Restart switch** | $f_{\text{disc}} > 0$ hoặc mất kết nối DP | Tra cứu `Switch_ID` bị ngắt kết nối với Faucet, phát tín hiệu tái khởi động switch OpenFlow hoặc kích hoạt cấu hình nạp lại. |
| **3** | **Bespoke flow heal**| $f_{\text{err}} \gg 0$, packet drops | Đọc số liệu bảng luồng (Flow Table Stats) từ Faucet, định vị quy tắc flow/route gây xung đột/lỗi và push flow rule mới qua Faucet YAML/API. |

---

### Bước 6 — Nguyên Tắc Xử Lý Đa Sự Cố (Multi-Fault Priority) & Cơ Chế Reward Phạt Sai

Khi xảy ra đồng thời nhiều sự cố (ví dụ $p_{\text{down}} > 0$ và $f_{\text{err}} \gg 0$):

1. **Thứ tự ưu tiên cứu chữa tự nhiên qua Hàm Thưởng:**
   * Mức độ nghiêm trọng: $\text{FAUCET\_RELOAD} (+20) > \text{LINK\_FAULT} (\rho=-10, \beta=+12) > \text{PORT\_FAULT} (\rho=-7, \beta=+10) > \text{FLOW\_ERROR} (\rho=-5, \beta=+8)$.
   * Mức phạt hạ tầng: Phạt cổng hỏng $-2 \cdot p_{\text{down}}$ nặng gấp đôi phạt luồng lỗi $-1 \cdot f_{\text{err}}$.
   * **Hệ quả:** PPO luôn ưu tiên phục hồi tầng vật lý trước (`Action 1`), đưa $p_{\text{down}} \rightarrow 0$, sau đó mới dồn xác suất sang `Action 3` để khắc phục luồng OpenFlow.

2. **Cơ chế Phạt khi chọn sai Action:**
   * Công thức phần thưởng:
     $$r_{\text{fault}}(s_t, a_t) = -2 p_{\text{down}} - f_{\text{err}} - \rho(\phi_t) - \delta_t + \beta(\phi_t) \cdot \mathbb{I}[a_t \in \{1, 2, 3\}] + 2 \cdot \mathbb{I}[\phi_t = \emptyset, a_t = 0] - 1 \cdot \mathbb{I}[\phi_t = \emptyset, a_t \in \{1, 2, 3\}]$$
   * Nếu chọn sai (ví dụ đang bị `PORT_FAULT` nhưng chọn `Action 3`):
     - Action 3 không khắc phục được lỗi vật lý $\rightarrow$ ở bước $t+1$, $p_{\text{down}}$ vẫn còn và thời gian $\delta_{t+1}$ tăng lên.
     - Tác nhân bị dồn phạt tích lũy liên tục qua các bước tiếp theo: $-2 \cdot p_{\text{down}} - \delta_{t+k}$.
     - Lợi thế ước lượng $\hat{A}_t$ sẽ âm sâu, ép Policy Network giảm xác suất của Action 3 và đẩy mạnh xác suất của Action 1 lên $> 80\%$.

---

## 📁 Cấu Trúc File Cần Tạo/Cập Nhật

```
ai_engine/
├── __init__.py                     ✅ (đã có)
├── telemetry/
│   ├── collector.py                ✅ (đã hoàn chỉnh)
│   ├── prometheus_client.py        ✅ (đã có)
│   ├── fault_log_reader.py         ✅ (đã có)
│   ├── context_metadata_parser.py  ✅ (đã có)
│   └── vector_assembler.py         ✅ (đã có)
├── environment/
│   ├── __init__.py                 ✅ (đã có)
│   ├── dataset_loader.py           ✅ (đã hoàn chỉnh — 314 dòng)
│   ├── reward_calculator.py        ✅ (đã hoàn chỉnh — 228 dòng)
│   └── sdn_gym_env.py              ✅ (đã hoàn chỉnh — 377 dòng)
└── ppo_agent/
    ├── __init__.py                 ✅ (đã có)
    ├── train.py                    ✅ (đã có — cần review)
    ├── evaluate.py                 ✅ (đã có — cần review)
    └── transfer_learning.py        ✅ (đã có — cần review)
```

> **Kết luận:** Code tham khảo đã tương đối đầy đủ. Cần tập trung vào **kiểm tra tính đúng đắn** và **chạy thử nghiệm**.

---

## 🔍 Các Điểm Cần Kiểm Tra Kỹ

### 1. Pipeline 8D → 4 Actions (Ưu tiên cao nhất)

**File:** [`sdn_gym_env.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/environment/sdn_gym_env.py)

```python
# Vấn đề cần xác nhận trong step():
raw_next = self._loader.inverse_transform(next_obs)
p_down_raw = float(raw_next[IDX_PDOWN])   # IDX_PDOWN = 7
f_err_raw  = float(raw_next[IDX_FERR])    # IDX_FERR = 4

# ✅ Đúng: inverse_transform trước khi đưa vào RewardCalculator
# ✅ IDX_FERR=4, IDX_PDOWN=7 khớp với STATE_COLUMNS
```

**File:** [`reward_calculator.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/environment/reward_calculator.py)

```python
# Cần xác nhận công thức:
r_fault = -2.0 * p_down - f_err - abs(rho) - duration
# ✅ Khớp với: r_t = -2*p_down - f_err - ρ(φ_t) - δ_t

# Trường hợp đặc biệt FAUCET_RELOAD:
if phi_next == FAULT_LABEL_MAP["FAUCET_RELOAD"] and action in HEALING_ACTIONS:
    r_t = +20.0   # ✅ Đúng theo kế hoạch
```

### 2. Hyperparameters PPO

**File:** [`train.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/train.py)

```python
DEFAULT_HYPERPARAMS = {
    "policy": "MlpPolicy",       # ✅ MLP 8D→[64,64]→4
    "learning_rate": 2.5e-4,     # ✅ Từ kế hoạch
    "clip_range": 0.35,          # ✅ ε = 0.35 (L^CLIP)
    "n_steps": 2048,             # rollout buffer size
    "batch_size": 64,
    "n_epochs": 10,
    "gamma": 0.99,               # discount factor
    "gae_lambda": 0.95,          # GAE λ
    "ent_coef": 0.01,            # Entropy bonus L^ENT
    "vf_coef": 0.5,              # Value Function c₁
    "max_grad_norm": 0.5,
}
```

**Hàm mục tiêu PPO:**
$$L(\theta) = L^{CLIP}(\theta) - c_1 L^{VF}(\theta) + c_2 L^{ENT}(\theta)$$

### 3. Vấn đề Tiềm Ẩn — Cần Fix

#### ⚠️ Bug tiềm ẩn trong train.py (dòng 135)
```python
# Code hiện tại:
model = PPO(
    policy=self.hyperparams.pop("policy", "MlpPolicy"),  # ← POP sẽ xóa key!
    ...
)
self.hyperparams["policy"] = "MlpPolicy"  # restore thủ công

# Cải thiện:
policy = self.hyperparams.get("policy", "MlpPolicy")  # dùng get thay pop
model = PPO(policy=policy, env=env, ...)
```

#### ⚠️ Cần xác nhận observation_space bounds
```python
# sdn_gym_env.py dòng 110-115:
self.observation_space = spaces.Box(
    low=0.0,
    high=1.0,    # ← MinMax normalize [0,1]
    shape=(8,),
    dtype=np.float32,
)
# ✅ Đúng vì DatasetLoader normalize=True theo mặc định
# ⚠️ Cần đảm bảo không có NaN/Inf sau inverse_transform
```

#### ⚠️ Dataset phải đủ đa dạng
Dataset CSV cần có đủ các nhãn: NONE, PORT_FAULT, FLOW_ERROR, LINK_FAULT, FAUCET_RELOAD
Kiểm tra:
```python
dist = loader.get_class_distribution()
# Kỳ vọng: mỗi nhãn > 5% tổng số mẫu
```

---

## 📋 Kế Hoạch Triển Khai Chi Tiết (6 Giai Đoạn)

### Giai Đoạn 1: Xác Minh Dataset CSV ✅ Điều kiện tiên quyết

**Mục tiêu:** Dataset `sdn_telemetry_dataset.csv` đủ chất lượng để train PPO.

**Checklist:**
- [ ] Kiểm tra file tồn tại: `data/sdn_telemetry_dataset.csv`
- [ ] Đủ 15 cột: `[timestamp, ccpu, cres_mem, ..., data_quality]`
- [ ] Ít nhất 500 dòng với `data_quality='OK'`
- [ ] Phân bố nhãn đa dạng (NONE, PORT_FAULT, FLOW_ERROR, ...)
- [ ] Không có NaN trong 8 cột state

**Command kiểm tra:**
```bash
python -c "
import pandas as pd
df = pd.read_csv('data/sdn_telemetry_dataset.csv')
print(f'Rows: {len(df)}')
print(f'Quality OK: {(df.data_quality==\"OK\").sum()}')
print(df.fault_label.value_counts())
print(df[['ccpu','cres_mem','cvirt_mem','fsent','ferr','fconn','fdisc','pdown']].describe())
"
```

**KPI:** ≥ 500 mẫu OK, ≥ 3 loại nhãn lỗi có mặt.

---

### Giai Đoạn 2: Kiểm Thử Môi Trường Gym (Unit Test)

**Mục tiêu:** Xác nhận `SDNGymEnv.step()` trả về đúng `(s_{t+1}, r_t, terminated, truncated, info)`.

**Test cases quan trọng (8D → 4 decisions):**

```python
# Test 1: PORT_FAULT + action=1 → reward dương
# s_t với p_down=2 → nhãn PORT_FAULT
# action=1 (Reset ports) → r_t = -2*2 - 0 - 7 - 0 + 10 = -1 (tốt hơn -11)

# Test 2: NONE + action=0 → reward +2 (no-op đúng)
# s_t với p_down=0, ferr=0 → nhãn NONE
# action=0 → r_t = 0 - 0 - 0 - 0 + 2 = +2

# Test 3: NONE + action=1 → penalty -1 (can thiệp thừa)
# s_t với p_down=0 → nhãn NONE
# action=1 → r_t = 0 - 0 - 0 - 0 - 1 = -1

# Test 4: FAUCET_RELOAD + action=2 → reward +20 (đặc biệt)
# action=2 ∈ {1,2,3} → r_t = +20.0
```

**File test:** Tạo `tests/test_sdn_gym_env.py`

```python
import pytest
from ai_engine.environment.sdn_gym_env import SDNGymEnv

def test_env_step_port_fault(tmp_csv):
    env = SDNGymEnv(dataset_csv=tmp_csv, episode_length=10)
    obs, info = env.reset()
    assert obs.shape == (8,)
    assert 0 <= obs.min() <= obs.max() <= 1.0  # normalized

def test_reward_port_fault_action1():
    from ai_engine.environment.reward_calculator import RewardCalculator
    from ai_engine.environment.dataset_loader import FAULT_LABEL_MAP
    calc = RewardCalculator()
    r = calc.compute(
        phi_next=FAULT_LABEL_MAP["PORT_FAULT"],
        action=1,
        p_down=2.0,
        f_err=0.0,
        duration=0.0,
    )
    assert r == pytest.approx(-1.0)  # -4 - 0 - 7 - 0 + 10 = -1

def test_reward_none_noop():
    from ai_engine.environment.reward_calculator import RewardCalculator
    from ai_engine.environment.dataset_loader import FAULT_LABEL_MAP
    calc = RewardCalculator()
    r = calc.compute(
        phi_next=FAULT_LABEL_MAP["NONE"],
        action=0,
        p_down=0.0,
        f_err=0.0,
        duration=0.0,
    )
    assert r == pytest.approx(2.0)  # +2 healthy no-op bonus
```

**KPI:** Tất cả unit test PASS.

---

### Giai Đoạn 3: Chạy Training PPO (10,000 timesteps)

**Command:**
```bash
cd d:\DaiHoc\Nam4\KhoaLuanTotNghiep\src\wwsl\src
python -m ai_engine.ppo_agent.train \
    --csv data/sdn_telemetry_dataset.csv \
    --steps 10000 \
    --ep-len 200 \
    --seed 42 \
    --log-level INFO
```

**Hoặc dùng Python API:**
```python
from ai_engine.ppo_agent.train import PPOTrainer

trainer = PPOTrainer(
    dataset_csv="data/sdn_telemetry_dataset.csv",
    total_timesteps=10_000,
    model_save_path="data/models/ppo_sdn_base_model",
    tensorboard_log="data/models/ppo_sdn_tensorboard",
    episode_length=200,
    seed=42,
)
trainer.train()
```

**Theo dõi TensorBoard:**
```bash
tensorboard --logdir data/models/ppo_sdn_tensorboard
```

**Metrics cần theo dõi:**
| Metric TensorBoard | Kỳ vọng hội tụ |
|-------------------|----------------|
| `train/policy_gradient_loss` | Giảm dần, ổn định gần 0 |
| `train/value_loss` | Giảm dần |
| `train/entropy_loss` | Giảm chậm (không về 0 ngay) |
| `train/approx_kl` | < 0.02 ổn định |
| `rollout/ep_rew_mean` | Tăng → ≥ 1,550 |
| `rollout/ep_len_mean` | ≥ 2,200 bước |

**KPI nghiệm thu:** `ep_rew_mean ≥ 1,550`

---

### Giai Đoạn 4: Đánh Giá Model (Evaluation)

**Xây dựng evaluation script:**

```python
from stable_baselines3 import PPO
from ai_engine.environment.sdn_gym_env import SDNGymEnv
from ai_engine.environment.dataset_loader import DatasetLoader
import numpy as np

# Load model
model = PPO.load("data/models/ppo_sdn_base_model")
env = SDNGymEnv(dataset_csv="data/sdn_telemetry_dataset.csv", episode_length=200)

# Chạy 50 episodes đánh giá
n_episodes = 50
action_per_fault = {}  # {fault_label: [actions chosen]}
recovery_times = []

for ep in range(n_episodes):
    obs, info = env.reset()
    done = False
    fault_start = None
    
    while not done:
        action, _ = model.predict(obs, deterministic=True)
        obs, reward, terminated, truncated, info = env.step(action)
        done = terminated or truncated
        
        fault = info["fault_label"]
        if fault not in action_per_fault:
            action_per_fault[fault] = []
        action_per_fault[fault].append(int(action))

# Tính State-Conditional Policy Matrix
for fault, actions in action_per_fault.items():
    total = len(actions)
    dist = {a: actions.count(a)/total for a in [0,1,2,3]}
    print(f"{fault}: {dist}")
```

**KPI:** Tỷ lệ chọn đúng action cho từng loại lỗi > 85%:
- NONE → action 0 > 85%
- PORT_FAULT → action 1 (cộng dồn 1+2) > 62%
- FLOW_ERROR → action 3 > 47%
- FAUCET_RELOAD → action 2 > 61%

---

### Giai Đoạn 5: Transfer Learning (Topology Lớn Hơn)

```python
from stable_baselines3 import PPO
from ai_engine.ppo_agent.transfer_learning import TransferLearner

# Fine-tune trên Linear 8-switch topology
learner = TransferLearner(
    base_model_path="data/models/ppo_sdn_base_model",
    new_dataset_csv="data/sdn_telemetry_linear.csv",
    fine_tune_steps=5_000,
    save_path="data/models/ppo_sdn_linear_model",
)
learner.run()
```

**KPI:** Reward không giảm quá 12% (≥ 1,442)

---

### Giai Đoạn 6: Triển Khai Live (Online Inference)

**Thay `_log_action_execution()` stub bằng lệnh thực:**

```python
# sdn_gym_env.py → khi deploy live:
def _execute_action_live(self, action: int, metadata: dict) -> None:
    """Gọi Faucet Controller thực sự (chế độ live)."""
    target_dpid = metadata.get("target_dpid")
    target_port = metadata.get("target_port")
    
    if action == 1:
        # Reset ports: OpenFlow PORT_MOD OFPPC_PORT_DOWN → UP
        faucet_controller.reset_port(dpid=target_dpid, port=target_port)
    elif action == 2:
        # Restart switch: re-establish datapath handshake
        faucet_controller.restart_switch(dpid=target_dpid)
    elif action == 3:
        # Bespoke self-heal: delete bad flow rules + push fresh rules
        error_cookie = metadata.get("error_cookie")
        faucet_controller.flush_and_repush_flows(dpid=target_dpid, cookie=error_cookie)
    elif action == 0:
        pass  # No-op
```

---

## 🚨 Các Vấn Đề Cần Giải Quyết Trước Khi Code

### 1. Kiểm Tra File Dataset Hiện Tại
File `data/sdn_telemetry_dataset.csv` đã có bao nhiêu dòng? Phân bố nhãn như thế nào?

### 2. Xác Nhận Imports Hoạt Động
```bash
python -c "from ai_engine.environment.sdn_gym_env import SDNGymEnv; print('OK')"
python -c "from stable_baselines3 import PPO; print('SB3 OK')"
```

### 3. Fix Bug Tiềm Ẩn trong train.py
Dòng 135: `hyperparams.pop("policy")` nên thay bằng `hyperparams.get("policy")`

### 4. Cần Thêm: Custom MLP Architecture
Stable-baselines3 mặc định dùng `[64, 64]`, nhưng nếu muốn tùy chỉnh:
```python
from stable_baselines3.common.torch_layers import BaseFeaturesExtractor
# hoặc
policy_kwargs = dict(net_arch=[64, 64])  # explicit
model = PPO("MlpPolicy", env, policy_kwargs=policy_kwargs, ...)
```

---

## 📊 Bảng Ánh Xạ Đầy Đủ: Trạng Thái → Hành Động → Phần Thưởng

| φ_t (Fault) | s_t đặc trưng | a_t tối ưu | r_t ví dụ | Lý do |
|-------------|---------------|------------|-----------|--------|
| NONE | p_down=0, ferr=0, fdisc=0 | **0** (No-op) | +2 | Mạng ổn định, không can thiệp |
| PORT_FAULT | p_down=2 | **1** (Reset) | -4-0-7+10=-1 | Khôi phục cổng bị sập |
| FLOW_ERROR | ferr>0, p_down=0 | **3** (Self-heal) | -0-1-5+8=+2 | Xóa flow rule lỗi |
| LINK_FAULT | p_down>0, fdisc>0 | **1 hoặc 2** | -4-0-10+12=-2 | Đứt liên kết inter-switch |
| FAUCET_RELOAD | fdisc>0 | **2** (Restart) | +20 (đặc biệt) | Khôi phục controller |
| NONE + action{1,2,3} | bất kỳ | - | -1 | Phạt can thiệp thừa |

---

## 🔄 Vòng Lặp Huấn Luyện PPO (Chi Tiết)

```
Khởi tạo: θ ngẫu nhiên, buffer rỗng

LOOP mỗi iteration:
  ┌─ Thu thập rollout (2048 bước) ─────────────────────────┐
  │  for t = 0..2047:                                       │
  │    s_t ← env.observation (8D normalized)                │
  │    z = MLP(s_t)           ← 4 logits                   │
  │    π = softmax(z)         ← xác suất 4 actions         │
  │    a_t ~ π                ← sample (exploration)        │
  │    s_{t+1}, r_t = env.step(a_t)                        │
  │    Buffer: (s_t, a_t, r_t, s_{t+1}, done, log_π(a_t)) │
  └────────────────────────────────────────────────────────┘
  
  ┌─ Tính Advantage (GAE) ─────────────────────────────────┐
  │  V(s_t) = Critic(s_t)                                  │
  │  δ_t = r_t + γ·V(s_{t+1}) - V(s_t)                    │
  │  Â_t = Σ (γλ)^k · δ_{t+k}   (GAE, λ=0.95)            │
  └────────────────────────────────────────────────────────┘
  
  ┌─ Update Policy (10 epochs, mini-batch 64) ─────────────┐
  │  r_t(θ) = π_θ(a_t|s_t) / π_θ_old(a_t|s_t)            │
  │  L^CLIP = E[min(r_t·Â_t, clip(r_t,0.65,1.35)·Â_t)]   │
  │  L^VF   = E[(V_θ(s_t) - V_target)²]                   │
  │  L^ENT  = -E[Σ π_θ(a|s)·log π_θ(a|s)]                │
  │  Loss   = -L^CLIP + 0.5·L^VF - 0.01·L^ENT             │
  │  θ ← θ - lr·∇Loss   (Adam, lr=2.5e-4)                 │
  └────────────────────────────────────────────────────────┘
```

---

## ✅ Checklist Trước Khi Bắt Đầu Coding

- [ ] **Môi trường:** Python 3.8+, stable-baselines3, gymnasium, torch đã cài
- [ ] **Dataset:** `data/sdn_telemetry_dataset.csv` có ≥500 dòng OK, đa dạng nhãn
- [ ] **Import test:** Tất cả module trong `ai_engine/` import được
- [ ] **Unit test reward:** `test_reward_port_fault_action1()` PASS với r=-1
- [ ] **Fix train.py:** Dòng 135 `pop` → `get`
- [ ] **Verify inverse_transform:** `p_down_raw` và `f_err_raw` trả về đúng giá trị gốc

---

## 📝 Thứ Tự Thực Hiện

1. **[30 phút]** Kiểm tra dataset + import test + unit test reward calculator
2. **[15 phút]** Fix bug `pop` trong train.py + thêm `policy_kwargs`
3. **[1-2 giờ]** Chạy training 10,000 timesteps + monitor TensorBoard
4. **[30 phút]** Đánh giá State-Conditional Policy Matrix (50 episodes)
5. **[1 giờ]** Transfer learning trên Linear topology (5,000 steps)
6. **[Sau]** Tích hợp live với Faucet Controller (thay stub)

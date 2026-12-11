# 🗺️ ROADMAP — Hệ Thống Mạng Doanh Nghiệp Tự Phục Hồi (SD-WAN Self-Healing)

> **Cập nhật lần cuối:** 2026-12-03  
> **Tác giả:** Luận văn Tốt nghiệp — Hệ thống SDN/SD-WAN Self-Healing với PPO Agent & Pure-LSTM  
> **Tham chiếu:** [Model_Research_and_Implementation_Plan.md](./Model_Research_and_Implementation_Plan.md) · [bao_cao_co_che_tien_phat.md](./KeHoachTamThoi/bao_cao_co_che_tien_phat.md) · [log.md](./log.md) · [log2.md](./log2.md)

---

## 1. 🏢 Tổng Quan Về Doanh Nghiệp Tự Phục Hồi

> *[Mục này để trống — dành cho phần viết tổng quan học thuật trong báo cáo]*

---

## 2. 🌐 Vai Trò của SDN & SD-WAN Trong Mô Hình

### 2.1 SDN (Software-Defined Networking)

Lớp **Mặt phẳng Điều khiển (Control Plane)** do bộ điều khiển **Faucet** đảm nhiệm, kết nối các switch OpenFlow qua giao thức OpenFlow v1.3 (cổng `6653`):

| Chức năng | Chi tiết |
|:----------|:---------|
| **Tách biệt Control/Data Plane** | Faucet duy trì Global View toàn mạng, lập trình bảng luồng qua OpenFlow v1.3 |
| **Thu thập Telemetry** | Prometheus cào số liệu mỗi 10 giây từ Faucet Exporter `:9302`, Gauge `:9303`, Node Exporter `:9100` |
| **Phát hiện bất thường** | 8D State Vector $s_t = [\Delta c_{cpu},\, c_{res\_mem},\, c_{virt\_mem},\, \Delta f_{sent},\, \Delta f_{err},\, f_{conn},\, \Delta f_{disc},\, p_{down}]$ |
| **Thực thi hành động** | PPO Agent ra lệnh cho Faucet: Reset ports, Restart switch, Flow-rule update, No-op |
| **Mô phỏng** | Mininet v2.3.0 với topology Tree (3 switch / 4 host), Linear (8 switch / 16 host), Fat-tree k=4 (16 switch / 64 host) |

**Các loại lỗi SDN được xử lý:**

```
LINK_FAULT    — Đứt liên kết inter-switch (p_down ≥ 4, fdisc ↑, fsent ↑)
PORT_FAULT    — Sập cổng switch truy cập (p_down ≈ 2)
FLOW_ERROR    — Xung đột/tràn bảng luồng OpenFlow (ferr ≫ 0, cpu ↑)
FAUCET_RELOAD — Controller ngắt kết nối tạm thời (fconn → 0, fdisc ≥ 6)
```

### 2.2 SD-WAN (Software-Defined Wide Area Network)

Lớp **Mặt phẳng Dữ liệu Diện rộng** kết nối 4 site doanh nghiệp (Bảo Lộc, Nha Trang, HCM, Data Center) qua 5 đường truyền WAN có độ ưu tiên khác nhau:

| Đường truyền | Giao thức/Công nghệ | Mức ưu tiên | Trạng thái |
|:-------------|:--------------------|:-----------:|:----------:|
| MPLS | Layer 3 VPN (cost 10) | Cao nhất | Kịch bản F04 |
| Internet Broadband | BGP/OSPF | Trung bình | Kịch bản F05 |
| 5G NR | Mobile Core | Trung bình | Kịch bản F07 |
| VPN/IPSec | IKE/ESP (UDP 500, 4500) | Bảo mật | Kịch bản F08 |
| LTE | Backup cuối cùng | Thấp nhất | Kịch bản F06 |

**SD-WAN Controller** (`controller/sdwan/sdwan_controller.py`) thực hiện:
- **Path Steering** — Chuyển hướng lưu lượng thông minh theo policy khi đường truyền chính suy giảm
- **QoS Policy** — 5 lớp HTB: VoIP (30%), Database (30%), Web App (25%), Mgmt (10%), Bulk (5%)
- **OSPF Redistribution** — Quảng bá routes liên site qua WAN links `192.168.x.x/30`
- **VRRP/Keepalived** — Dự phòng tự động L3 gateway giữa DIST01 ↔ DIST02

**Vị trí SD-WAN trong kiến trúc:**

```
                    [IBN Intent: 100% Reachability]
                                ↓
              [PPO Self-Healing Agent — Decision Layer]
                                ↓
            [Faucet SDN Controller — Control Plane]
                                ↓
     [Mininet / Enterprise Topology — Data Plane + SD-WAN Overlay]
                                ↓
            [Prometheus Monitoring — Telemetry Stack]
```

---

## 3. ⚙️ Cơ Chế Tự Phục Hồi Được Sử Dụng Trong Mô Hình

Hệ thống tự phục hồi được chia làm **2 phần chính**, phối hợp trong vòng lặp điều khiển khép kín **MAPE-K** (Monitor → Analyze → Plan → Execute):

```
Monitor (Prometheus 10s scrape / Telemetry)
    → Analyze (8D State Vector + Fault Labeler | MAD + KNN + Min-Max)
    → Plan    (Proactive: Pure-LSTM + Transfer Learning  |  Reactive: PPO Agent π(a|s_t))
    → Execute (SD-WAN Steering  |  Faucet Actions: Reset/Restart/Self-Heal)
```

---

### 3.1 Cơ Chế Tiền Phát (Proactive / Predictive Self-Healing)

Xử lý **trước khi** sự cố nghẽn xảy ra — sử dụng kiến trúc **100% Pure-LSTM kết hợp Transfer Learning** (theo bài báo IEEE Access 2022, DOI: `10.1109/ACCESS.2022.3199372`) và **3 nguyên tắc phân quyền điều phối** (xem chi tiết tại [bao_cao_co_che_tien_phat.md](./KeHoachTamThoi/bao_cao_co_che_tien_phat.md)).

| Thành phần | Thuật toán / Cơ chế | Trigger / Vai trò | Hành động |
|:-----------|:--------------------|:------------------|:----------|
| **Tiền xử lý chuỗi thời gian** | MAD Outlier Filter ($n=3.0$) + KNN Imputer ($K=5$) + Min-Max Scaling (clip `[0, 1]`) | Fit riêng trên tập Train, tránh data leakage khi suy luận | Làm sạch gai nhiễu, điền khuyết và tạo cửa sổ trượt (`W=6, H=2` cho SD-WAN; `step_size=10, horizon=1` cho benchmark bài báo) |
| **Dự báo băng thông & Transfer Learning** | `EdgeLSTMModel` / `BandwidthLSTM_Torch` (2 LSTM 64 units + Dense 32 ReLU + Dense 1 Linear) | Băng thông dự báo vượt **85%** dung lượng (xóa cờ `< 70%` theo hysteresis) | Pre-train trên miền nguồn (`MPLS` / `int.csv`), fine-tune trên tuyến ít mẫu (`5G`, `LTE` / `isp.csv`) và gắn cờ `PRE-CONGESTION` |
| **Điều phối 3 nguyên tắc** | Admission Control (NT3) → Dampening Hold-down Timer (NT2) → Application-Aware Priority (NT1) | Khi tuyến chính mang cờ `PRE-CONGESTION` | Cách ly tuyến sắp nghẽn (kèm *Least Bad Fallback*), khóa `60s` Real-time / `30s` Elastic chống flapping (override khi `DOWN` hoặc `loss > 30%`), chấm điểm `LSTM_Safety_Score × Weight` |

**Trường hợp P1 — Tuyến WAN mới / ít mẫu (5G, LTE Backup):**
> Tải trọng số pre-trained từ miền nguồn (`MPLS`), đóng băng tầng LSTM 1 và tinh chỉnh nhẹ các tầng trên để dự báo chính xác ngay cả khi tuyến mới chỉ có tập mẫu nhỏ.

**Trường hợp P2 — Bùng nổ lưu lượng sao lưu đêm & Bảo vệ VoIP:**
> Khi lưu lượng dự báo trên `MPLS` sắp vượt `85%`, tuyến này bị gắn cờ `PRE-CONGESTION`: luồng `elastic` (Backup/Sync) được chủ động bẻ lái sang đường phụ (`INET`/`VPN`), giữ tài nguyên sạch cho luồng `real_time` (VoIP/Video) và khóa hold-down `30s–60s` để tránh rung lắc ping-pong.

---

### 3.2 Cơ Chế Hậu Phát — PPO RL Agent (Reactive Self-Healing)

Xử lý **sau khi** sự cố thực tế xuất hiện, sử dụng **Proximal Policy Optimization** kết hợp định vị sự cố đa tầng.

#### 3.2.1 Thuật Toán PPO

**Kiến trúc mạng:** MLP Policy `8D → Dense(64, tanh) → Dense(64, tanh) → Discrete(4)`

Vector trạng thái: $s_t = [C_{cpu},\; C_{res\_mem},\; C_{virt\_mem},\; f_{sent},\; f_{err},\; f_{conn},\; f_{disc},\; P_{down}]^T$

**Sơ đồ suy luận ra quyết định:**

```
           Vector Trạng Thái s_t (8D)
                       │
                       ▼
           ┌───────────────────────┐
           │  PPO Policy Network   │
           │  (MLP 8→64→64→4)      │
           └───┬───────┬───────┬───┘
               │       │       │       │
      ──────────       │       │        ──────────────
      │                │       │                     │
      ▼                ▼       ▼                     ▼
  P_down=0         P_down>0  f_disc>0            f_err>0
  f_err=0          f_err thấp hoặc cpu>90%       P_down=0
  f_disc=0
      │                │       │                     │
      ▼                ▼       ▼                     ▼
  a=0 No-op       a=1 Reset  a=2 Restart        a=3 Self-heal
  (+2 bonus)      Ports      Switch             Bespoke
                  (+10)      (+20)               (+8)
```

**Hyperparameters chuẩn:**

| Tham số | Giá trị | Lý do |
|:--------|:-------:|:------|
| `learning_rate` | `2.5e-4` | Adam optimizer chuẩn |
| `clip_range` ε | `0.35` | Hạn chế bước cập nhật quá lớn |
| `ent_coef` | `0.04` | Chống premature collapse (tăng từ 0.01) |
| `n_steps` | `2048` | Rollout buffer |
| `n_epochs` | `10` | Mini-batch updates mỗi iteration |
| `normalize_advantage` | `True` | Cân bằng gradient NONE vs fault steps |
| `total_timesteps` | `100,000` | 48+ policy updates → hội tụ đủ |

**Hàm phần thưởng Severity-Weighted:**

$$r_t = -2 \cdot p_{down} - f_{err} - |\rho(\phi_t)| - \delta_t + \beta(\phi_t) \cdot \mathbb{I}[a_t \in \{1,2,3\}] + 2 \cdot \mathbb{I}[\phi_t = \text{NONE}, a_t = 0] - 2.5 \cdot \mathbb{I}[\phi_t = \text{NONE}, a_t \neq 0]$$

| Nhãn lỗi $\phi_t$ | Phạt $\rho$ | Thưởng $\beta$ | Action tối ưu |
|:------------------|:-----------:|:--------------:|:-------------:|
| `FAUCET_RELOAD` | N/A | **+20** (cố định) | `a=2` Restart switch |
| `LINK_FAULT` | −10 | +12 | `a=1` hoặc `a=2` |
| `PORT_FAULT` | −7 | +10 | `a=1` Reset ports |
| `FLOW_ERROR` | −5 | +8 | `a=3` Bespoke self-heal |
| `SOFT_WARNING` | −2 | +2 | `a=0` No-op ưu tiên |
| `TEMP_WARNING` | −1 | +1 | `a=0` No-op ưu tiên |
| `NONE` | 0 | 0 | `a=0` (+2 bonus) |

> **Nguyên tắc bất đối xứng:** $\beta > |\rho|$ đảm bảo Agent luôn bị hấp dẫn hành động khôi phục hơn là bỏ qua lỗi.

#### 3.2.2 Kiến Trúc Định Vị 2 Tầng (Two-Tier Targeting)

Chuyển dịch quyết định cấp Macro thành chỉ thị cấp Micro chính xác đến đúng thiết bị/cổng:

```
  Tầng MACRO (PPO Agent)              Tầng MICRO (Context Parser)
  ─────────────────────               ──────────────────────────────
  Đọc s_t tổng hợp                    Trích xuất từ Prometheus metrics:
  → Quyết định loại action              • target_dpid  = "0x1" (switch s1)
    a_t ∈ {0, 1, 2, 3}                 • target_port  = 2
                                        • error_cookie = "0x10a" (flow lỗi)
              │                                    │
              └────────────────────────────────────┘
                                  │
                                  ▼
                     Execution Engine ghép a_t + Metadata
                                  │
                                  ▼
                     Faucet SDN Controller
                     → Lệnh OpenFlow chính xác đến đúng thiết bị
```

**Ví dụ 3 trường hợp hậu phát:**

| Tình huống | Trigger trong $s_t$ | PPO chọn | Lệnh Faucet |
|:-----------|:--------------------|:--------:|:------------|
| **R1** — Port 2 của s1 bị sập | $p_{down}=1$, metadata `{s1, port:2}` | `a=1` Reset Ports | `OFPPC_PORT_DOWN → UP` trên s1:port2 |
| **R2** — Flow rule lỗi trên s2 (cookie `0x10a`) | $f_{err}>0$, metadata `{s2, cookie:0x10a}` | `a=3` Bespoke Self-heal | `OFPFC_DELETE` rule `0x10a` + push rule mới lên s2 |
| **R3** — Switch s3 mất kết nối với Controller | $f_{disc}>0$, metadata `{s3}` | `a=2` Restart Switch | Tái handshake OpenFlow `s3` → $f_{disc}=0$ |

#### 3.2.3 Closed-Loop Transition Dynamics (Offline Gym Replay)

Môi trường Gymnasium tự mô phỏng kết quả hành động mà không cần Mininet live:

| Khi Agent chọn... | Kết quả trong Gym |
|:-----------------|:------------------|
| **Đúng action** khôi phục | `_is_healed = True`, $p_{down} \to 0$, $f_{err} \to 0$, nhãn → `NONE`, $\delta \to 0$ |
| **Sai action** hoặc No-op khi có lỗi | Lỗi tiếp tục, $\delta_{t+1} = \delta_t + 10s$, phạt tích lũy |
| **Can thiệp thừa** khi mạng bình thường | Phạt ngay `−2.5` |

---

### 3.3 Transfer Learning (Mở Rộng Quy Mô)

```python
# Phase 1: Train trên Base Topology (3 switch, 4 host)
model.learn(total_timesteps=100_000)  # → ppo_sdn_base_model.zip

# Phase 2: Fine-tune trên topology lớn hơn (không train lại từ đầu)
model_transferred = PPO.load("ppo_sdn_base_model", env=env_new)
model_transferred.learn(total_timesteps=5_000)  # Fine-tune nhẹ
```

| Topology | Quy mô | KPI Reward | Thời gian phục hồi |
|:---------|:------:|:----------:|:------------------:|
| Base Tree | 3 switch / 4 host | 1,550 (baseline) | 2.6 ± 1.1 bước (26s) |
| Linear (target) | 8 switch / 16 host | ≥ 1,442 (không giảm > 12%) | ≤ 34s |
| Fat-tree k=4 (target) | 16 switch / 64 host | ≥ 1,386 (không giảm > 12%) | ≤ 42s |

---

## 4. 📊 Tiến Độ Thực Hiện

### 4.1 Checklist — Phần Hậu Phát (Reactive PPO Agent)

| # | Hạng mục | Trạng thái |
|:-:|:---------|:----------:|
| 1 | Setup Mininet + Faucet Controller + Prometheus (4 targets UP) | ✅ Hoàn thành |
| 2 | Phân hệ tiêm lỗi tự động — 12 kịch bản (F01–F12), dry-run 100% | ✅ Hoàn thành |
| 3 | Thu thập & gắn nhãn Telemetry 8D → CSV 11 cột (10s/chu kỳ) | ✅ Hoàn thành |
| 4 | Custom Gym Environment (`SDNGymEnv`, `RewardCalculator`, `DatasetLoader`) | ✅ Hoàn thành |
| 5 | Reward Calibration — bất đối xứng β > ρ, kiểm chứng 41/41 unit tests | ✅ Hoàn thành |
| 6 | Khắc phục Mode Collapse — Action-Fault Alignment, Closed-Loop Dynamics | ✅ Hoàn thành |
| 7 | PPO Train từ CSV 100,000 timesteps → `ppo_sdn_base_model.zip` (Bảng 8: **7/7 PASS**, mô hình dùng thực tế) | ✅ Hoàn thành |
| 8 | Đánh giá Baseline (No-Healing vs Rule-Based vs PPO_FH2) | ⚠️ Một phần (`T_rec`, `SRR` đạt; `PL_proxy`, `OF_error` còn offline CSV) |
| 9 | Scalability — Transfer Learning trên Linear & Fat-tree topology | ⚠️ Đã viết `transfer_learning.py`; chưa có CSV & chưa chạy |
| 10 | Live Inference với Faucet REST API (`inference.py`, không train online) | ⚠️ Đã viết `inference.py`; thiếu `ActionExecutor` & chưa chạy live trên Mininet |

### 4.2 Checklist — Phần Tiền Phát (Proactive Self-Healing)

| # | Hạng mục | Trạng thái |
|:-:|:---------|:----------:|
| P1 | Thiết kế kiến trúc 2 nhánh MAPE-K & nâng cấp Cơ chế Tiền phát Pure-LSTM + Transfer Learning ([bao_cao_co_che_tien_phat.md](./KeHoachTamThoi/bao_cao_co_che_tien_phat.md) v6.0) | ✅ Hoàn thành |
| P2 | Xây dựng 3 kịch bản suy giảm QoS/SLA (`F07` 5G degradation, `F09` congestion, `F10` VoIP degradation; phần UDP flood ở `f09` tạm comment out khi đo) | ✅ Hoàn thành |
| P3 | Phân hệ giám sát SLA & Chuyển tuyến SD-WAN (`PathMonitor`, `PolicyEngine`, `TrafficSteerer`, REST API `:7070`; `wan_prober.py` đang tạm comment out) | ✅ Hoàn thành |
| P4 | Pipeline tiền xử lý & dataset (`MAD + KNN + Min-Max`, `int.csv`, `isp.csv`, `wan_*.csv`); thu thập băng thông live đẩy vào `ProactiveEngine` | ⚠️ Xong dữ liệu/tiền xử lý; chưa nối live |
| P5 | Cài đặt & huấn luyện Pure-LSTM + Transfer Learning (`lstm_model.py`, `bandwidth_predictor.py`, 15 thực nghiệm & `45/45` unit tests PASS) | ✅ Hoàn thành |
| P6 | Tích hợp 3 nguyên tắc phân quyền Pure-LSTM (`AdmissionControlManager`, `HoldDownTimer`, `FlowClassifier`, `ProactiveEngine`) | ✅ Hoàn thành |
| P7 | Tích hợp vòng lặp điều khiển khép kín Tiền phát vào `SDWANController` (nối `ProactiveEngine` ↔ `/api/steer` / `_control_loop()`) & kiểm thử live | 🔲 Kế hoạch tháng 12 |

### 4.3 Phân Bổ Tiến Độ Theo Module

#### A. Phân Hệ Tự Phục Hồi Hậu Phát (Reactive Self-Healing — SDN / PPO Agent)
```
Module 1 — Fault Injection Framework (12 kịch bản)          ████████████████████ 100%
Module 2 — Telemetry Collector & State Assembler (8D)       ████████████████████ 100%
Module 3 — Custom SDN Gym Environment & Closed-Loop         ████████████████████ 100%
Module 4 — PPO Train CSV (100k, Bảng 8: 7/7) & Eval Offline ██████████████████░░  90%
Module 5 — Transfer Learning (Linear & Fat-Tree)            ████░░░░░░░░░░░░░░░░  20%
Module 6 — Live Inference & Faucet REST API (inference.py)  █████░░░░░░░░░░░░░░░  25%
──────────────────────────────────────────────────────────────────────────────────────
Tiến độ Phân hệ Hậu phát (PPO):                                                 ≈ 73%
```
> *Chi tiết Module 4–6 (PPO):* Mô hình dùng cho thực tế được huấn luyện từ CSV (`ppo_sdn_base_model.zip` + `scaler.joblib`, Bảng 8 đạt `7/7 PASS`, **không dùng train online**); `evaluate.py` mới đo `PL_proxy` / `OF_error` trên CSV offline; `transfer_learning.py` đã viết nhưng chưa chạy Linear/Fat-tree; `inference.py` (suy luận deterministic mỗi 10s) đã có sẵn nhưng thiếu `ActionExecutor` và chưa chạy live với Faucet thật.

#### B. Phân Hệ Tự Phục Hồi Tiền Phát (Proactive Self-Healing — SD-WAN / Pure-LSTM + TL)
```
Module P1 — Kiến trúc Pure-LSTM + TL & Kịch bản (F07,09,10) ████████████████████ 100%
Module P2 — SD-WAN Controller & Traffic Steerer (API :7070) ████████████████████ 100%
Module P3 — Tiền xử lý MAD+KNN & Dataset (int/isp, wan_*)   ████████████████████ 100%
Module P4 — LSTM + Transfer Learning & Predictor (< 5ms)    ████████████████████ 100%
Module P5 — 3 Nguyên tắc Điều phối & ProactiveEngine        ████████████████████ 100%
Module P6 — Telemetry Bandwidth Live & Closed-Loop SD-WAN   ░░░░░░░░░░░░░░░░░░░░   0%
──────────────────────────────────────────────────────────────────────────────────────
Tiến độ Phân hệ Tiền phát (LSTM):                                               ≈ 83%
```
> *Chi tiết Module P1–P6 (LSTM):* Hoàn thành toàn bộ pipeline MAD + KNN + Min-Max, 15 thực nghiệm nguồn/transfer (`data/proactive/models/`), 3 nguyên tắc phân quyền và **45/45 unit tests PASS**; còn lại bước lấy telemetry băng thông thực tế và gắn `ProactiveEngine` vào vòng lặp điều khiển của `SDWANController`.

#### 🎯 Tiến Độ Tổng Thể Toàn Bộ Hệ Thống: **≈ 78%** *(PPO ≈ 73% · LSTM ≈ 83%)*

---

## 5. 🏆 Kết Quả Đã Đạt Được

### 5.1 Bảng 8 — State-Conditional Policy Matrix (100,000 timesteps)

> **7/7 loại sự cố PASS ✅** — Agent học đúng hành động khôi phục theo từng loại lỗi

| Trạng thái ($\phi_t$) | a=0 (No-op) | a=1 (Reset ports) | a=2 (Restart) | a=3 (Self-heal) | KPI |
|:----------------------|:-----------:|:-----------------:|:-------------:|:---------------:|:---:|
| **NONE** | **100%** | 0% | 0% | 0% | ✅ PASS (target a0 > 85%, bài báo: 91.2%) |
| **PORT_FAULT** | 0% | **100%** | 0% | 0% | ✅ PASS (target a1 > 62%, bài báo: 62.5%) |
| **FLOW_ERROR** | 0% | 0% | 0% | **100%** | ✅ PASS (target a3 > 47%, bài báo: 47.1%) |
| **LINK_FAULT** | 0% | **100%** | 0% | 0% | ✅ PASS (target a1+a2 > 75%: 100%, bài báo: 78.9%) |
| **FAUCET_RELOAD** | 0% | 0% | **100%** | 0% | ✅ PASS (target a2 > 61%, bài báo: 61.3%) |
| **SOFT_WARNING** | **100%** | 0% | 0% | 0% | ✅ PASS (target a0 > 70%, bài báo: 73.5%) |
| **TEMP_WARNING** | **100%** | 0% | 0% | 0% | ✅ PASS (target a0 > 80%, bài báo: 84.1%) |

### 5.2 Training Diagnostics (100,000 timesteps — ~159 giây)

| Metric | Iter 2 (đầu) | Iter 49 (cuối) | Trạng thái |
|:-------|:------------:|:--------------:|:----------:|
| `ep_rew_mean` | −17,900 | **−3,250** | Cải thiện 5.5× ✅ |
| `ep_len_mean` | 2,200 | 2,200 | Đạt mục tiêu ✅ |
| `entropy_loss` | −1.38 | **−0.191** | Hội tụ ổn định ✅ |
| `explained_variance` | −0.001 | **0.109** | Value network học được ✅ |
| `value_loss` | 19,100 | **502** | Giảm 38× ✅ |
| `approx_kl` | 0.0039 | **0.0017** | Ổn định < 0.02 ✅ |

### 5.3 Bảng 6 — So Sánh Baseline (Trạng thái hiện tại)

| Phương pháp | $T_{recovery}$ | $PL_{proxy}$ | $OF_{error}$ | $SRR$ |
|:------------|:--------------:|:------------:|:------------:|:-----:|
| No-Healing | Không phục hồi | 61.00% | 1.2750 | 100%\* |
| Rule-Based | 10.0s | 28.50% | 0.6600 | 100% |
| **PPO_FH2** | **10.0s** | **28.50%** | **0.6600** | **100%** |

| KPI Mục tiêu | Kết quả | Trạng thái |
|:-------------|:-------:|:----------:|
| $T_{rec} \leq 26s$ | 10.0s | ✅ Đạt |
| $PL_{proxy} \leq 3.2\%$ | 28.50% | ⚠️ Chưa đạt (do offline CSV replay) |
| $OF_{error} \leq 0.38$ | 0.66 | ⚠️ Chưa đạt (do offline CSV replay) |
| $SRR \geq 85\%$ | 100% | ✅ Đạt |

> [!NOTE]
> $PL_{proxy}$ và $OF_{error}$ chưa đạt mục tiêu do cách tính trong `evaluate.py` dựa trên CSV offline (không phản ánh hành vi mạng live như trong bài báo Makiyah et al. 2026). Cần chạy live integration với Faucet thực để có số liệu chính xác.

### 5.4 Bộ Dataset & Telemetry

| Nhãn sự cố | Số mẫu | $p_{down}$ avg | $f_{err}$ avg | $f_{conn}$ avg | Trạng thái |
|:-----------|:------:|:--------------:|:-------------:|:--------------:|:----------:|
| **`NONE`** | 1,554 | 0.00 | 0.0 | 21.0 | ✅ Chuẩn |
| **`PORT_FAULT`** | 612 | 1.77 | 0.0 | 21.0 | ✅ $p_{down} \approx 2$ |
| **`LINK_FAULT`** | 542 | 3.63 | 0.7 | 18.7 | ✅ $f_{conn} \downarrow$, $f_{disc} \uparrow$ |
| **`FLOW_ERROR`** | 619 | 0.00 | 15.0 | 21.0 | ✅ $f_{err} \gg 0$, CPU ↑ |
| **`FAUCET_RELOAD`** | 584 | 0.00 | 0.0 | 1.2 | ✅ $f_{conn} \to 0$ |
| **`SOFT_WARNING`** | 64 | 0.00 | 1.3 | 21.0 | ✅ $f_{err} \in [1,2]$ |
| **`TEMP_WARNING`** | 56 | 0.00 | 0.0 | 21.0 | ✅ Biến động nhỏ |
| **Tổng** | **4,031** | — | — | — | ✅ 7/7 nhãn đủ |

### 5.5 Kết Quả Đã Đạt Được Của Cơ Chế Tiền Phát (Proactive Self-Healing)

Module AI Tiền phát tại `ai_engine/proactive/` đã hoàn thiện toàn bộ phần thuật toán, huấn luyện và kiểm thử đơn vị; hiện chỉ còn bước nối dữ liệu băng thông live và tích hợp closed-loop vào `SDWANController`:
- ✅ **Kiến trúc & Tiền xử lý chuẩn IEEE Access (2022)**: Hoàn thiện `MADOutlierFilter` ($n=3.0$), `KNNTimeSeriesImputer` ($K=5$), `MinMaxScaler` fit riêng trên tập Train (chống data leakage, clip `[0, 1]` khi inference) và 2 preset `--preset paper` / `--preset sdwan`.
- ✅ **Hoàn tất 15 thực nghiệm Huấn luyện & Transfer Learning** (lưu trong `data/proactive/models/`, chi tiết tại [log2.md](./log2.md)):
  - *Bài báo `int ↔ isp` (`preset=paper`):* `lstm_int_source.pt` (bản lưu trên đĩa) đạt `MAPE = 3.08%`, `RMSE = 0.0387`, `R² = 0.9780` (lượt chạy trước ghi nhận ở Mục 8.3 `log2.md` đạt `1.48%`, `0.0131`, `0.9975`); Forward TL `int → isp` vượt trội Direct ở mốc `10` (`MAPE 22.85%` vs `82.27%`) và `100` cửa sổ (`MAPE 1.07%`, `RMSE 0.0596`, `R² = 0.9502` vs `11.47%`, `0.4365`).
  - *Dữ liệu mô phỏng SD-WAN 5 tuyến (`60,480` mẫu/tuyến):* `mpls_v2` (`MAPE 6.37%`, `R² = 0.8557`), `inet` (`7.57%`), `vpn` (`8.80%`); TL `mpls_v2 → 5g` (`19.28%` vs Direct `19.48%`) và `mpls_v2 → lte` (`43.72%` vs Direct `45.44%`).
- ✅ **Engine điều phối 3 nguyên tắc & Kiểm thử đơn vị**: `ProactiveEngine` tích hợp đủ `BandwidthPredictor`, `AdmissionControlManager`, `HoldDownTimer`, `FlowClassifier`; đã sửa 2 lỗi P0 (`window_size` mismatch & package exports) và đạt **45/45 unit tests PASSED** (`pytest ai_engine/proactive/tests/`).
- ✅ **Hạ tầng SD-WAN & Kịch bản QoS sẵn sàng**: `SDWANController` ([sdwan_controller.py](./controller/sdwan/sdwan_controller.py)) cung cấp REST API (`/api/status`, `/api/decisions`, `/api/steer`, `/api/steer_all`) trên cổng `:7070` cùng 3 kịch bản `F07`, `F09`, `F10`.
- 🔲 **Phần còn lại để khép kín E2E**: Đẩy chuỗi băng thông/utilization thực tế vào `ProactiveEngine.push_telemetry()` và tích hợp `ProactiveEngine` vào `_control_loop()` của `SDWANController`.

### 5.6 Thành Tựu Kỹ Thuật Nổi Bật

- ✅ **Phân hệ tiêm lỗi 12 kịch bản** (F01–F12) — dry-run 100%, 26 sự kiện log chuẩn ISO-8601
- ✅ **Pipeline Telemetry** — Direct Exporter Scraping (`port 9302/9303`) chống lỗi Prometheus offline
- ✅ **Khắc phục Mode Collapse** — từ 100% a=1 (10k steps) → 7/7 PASS chính xác (100k steps)
- ✅ **Closed-Loop Transition Dynamics** — Gym env mô phỏng kết quả action không cần Mininet live
- ✅ **Kiến trúc tự phục hồi 2 nhánh (Proactive Pure-LSTM + TL & Reactive PPO)** — tích hợp trọn vẹn vòng lặp MAPE-K
- ✅ **Unit Tests** — **60/60** (`test_gym_env + test_reward + test_telemetry`) PASS, **45/45** `ai_engine/proactive/tests/` PASS

---

## 6. 📅 Dự Kiến Thời Gian Cho Các Phần Còn Lại

### 6.1 Lộ Trình Tổng Thể

```
Tháng 11 (đã hoàn tất)        Tháng 12 (hiện tại: 03/12)
│─────────────────────────────│───────────────────────────────────────│
│  ✅ PPO Train CSV (100k)    │  • Nối telemetry live & tích hợp      │
│     (Bảng 8: 7/7 PASS)      │    ProactiveEngine ↔ SDWANController  │
│  ✅ Xây dựng Proactive      │  • Live Inference PPO (`inference.py`)│
│     Engine Pure-LSTM + TL   │    + Transfer Learning & Benchmark    │
│     (15 thực nghiệm,        │  • Kiểm thử E2E (F07, F09, F10)       │
│      45/45 unit tests PASS) │  • Hoàn thiện báo cáo & bảo vệ        │
│─────────────────────────────│───────────────────────────────────────│
               ↑                                       ↑
         Đã xong: 28/11                         Deadline: 31/12
```

### 6.2 Chi Tiết Từng Hạng Mục

#### 🔵 Phần Agent (Reactive & Proactive Engine)

| STT | Hạng mục | Thời gian ước tính | Ghi chú |
|:---:|:---------|:-----------------:|:--------|
| A1 | **Live Inference & Thực thi với Faucet thực** — dùng model CSV chạy thực tế | 2–3 ngày | Hoàn thiện `ActionExecutor` cho `inference.py` (gọi Faucet REST API), không train online |
| A2 | **Cải thiện PL_proxy & OF_error** — đo trên Mininet live thay CSV offline | 2–3 ngày | Mục tiêu: $PL_{proxy} \leq 3.2\%$, $OF_{error} \leq 0.38$ |
| A3 | **Transfer Learning (Reactive)** — fine-tune trên Linear 8-switch (5,000 steps) | 1–2 ngày | KPI: reward không giảm quá 12% (≥ 1,442) |
| A4 | **Transfer Learning (Reactive)** — fine-tune trên Fat-tree k=4 (5,000 steps) | 1–2 ngày | KPI: ≥ 1,386 |
| A5 | **Benchmark 50 kịch bản** so với No-Healing & Rule-Based trên live | 2–3 ngày | Xuất Bảng 6 & Bảng 8 chuẩn theo Makiyah et al. |
| A6 | **Xây dựng Proactive Engine (Pure-LSTM + TL + 3 nguyên tắc)** | ✅ Đã xong | Hoàn thiện `ai_engine/proactive/`, 15 thực nghiệm & `45/45` unit tests PASS (28/11) |

#### 🟢 Phần còn lại — Deadline: hết tháng 12

| STT | Hạng mục | Thời gian ước tính | Ghi chú |
|:---:|:---------|:-----------------:|:--------|
| B1 | **Viết phần Tổng quan doanh nghiệp tự phục hồi** (Mục 1) | 3–5 ngày | Intent-Based Networking, Autonomous Networks, MAPE-K |
| B2 | **Tích hợp Two-Tier Targeting** — `target_dpid/port` vào Execution Engine | 2–3 ngày | Ghép nối tự động quyết định Macro sang lệnh Micro chính xác |
| B3 | **Tích hợp Proactive Engine vào SD-WAN Controller** | 2–3 ngày | Nối `push_telemetry()` & `ProactiveEngine` vào `_control_loop()` / `/api/steer` của `sdwan_controller.py`; bổ sung `test_transfer_learning.py` ablation (TODO P1) |
| B4 | **Hoàn thiện báo cáo luận văn** — các chương còn lại | 1–2 tuần | Chương 3 (Thiết kế), Chương 4 (Thực nghiệm), Chương 5 (Kết luận) |
| B5 | **Demo & kiểm thử cuối** — chạy toàn bộ pipeline end-to-end | 3–5 ngày | Từ Mininet startup → Proactive steer (`F07/F09/F10`) / Reactive heal → Report |
| B6 | **Review & Chỉnh sửa báo cáo** | 3–5 ngày | Dự phòng & hoàn thiện hồ sơ bảo vệ |

### 6.3 Rủi Ro & Giải Pháp Dự Phòng

| Rủi ro | Khả năng | Giải pháp |
|:-------|:--------:|:----------|
| Faucet REST API không ổn định trên môi trường thử nghiệm | Trung bình | Giữ chế độ CSV offline, trình bày kết quả simulation có cơ sở lý thuyết rõ ràng |
| $PL_{proxy}$ vẫn không đạt \leq 3.2% sau live integration | Cao | Giải thích trong báo cáo: giới hạn chu kỳ Prometheus 10s vs carrier-grade < 50ms |
| Thời gian Transfer Learning kéo dài | Thấp | Dataset Fat-tree có thể tái tạo tương tự bằng `generate_standard_dataset.py` |
| Sai số MAPE trên tuyến 5G/LTE mô phỏng còn cao (`19.28%` / `43.72%`) | Trung bình | Phân tích nguyên nhân giá trị Mbps nhỏ/nhiễu cao trong báo cáo; kiểm chứng chính trên bộ `int ↔ isp` (`1.07%` tại 100 mẫu) và `mpls_v2` (`6.37%`), kết hợp Hysteresis + Hold-down Timer |

---

## 📌 File & Module Tham Chiếu

| Module | File chính | Trạng thái |
|:-------|:-----------|:----------:|
| Fault Injection | [`fault_injection/fault_injector.py`](./fault_injection/fault_injector.py) | ✅ |
| Telemetry Collector | [`ai_engine/telemetry/collector.py`](./ai_engine/telemetry/collector.py) | ✅ |
| Gym Environment | [`ai_engine/environment/sdn_gym_env.py`](./ai_engine/environment/sdn_gym_env.py) | ✅ |
| Reward Calculator | [`ai_engine/environment/reward_calculator.py`](./ai_engine/environment/reward_calculator.py) | ✅ |
| PPO Train (Reactive, CSV) | [`ai_engine/ppo_agent/train.py`](./ai_engine/ppo_agent/train.py) · [`inference.py`](./ai_engine/ppo_agent/inference.py) | ✅ Train xong (`ppo_sdn_base_model.zip`); `inference.py` chờ `ActionExecutor` |
| PPO Evaluate | [`ai_engine/ppo_agent/evaluate.py`](./ai_engine/ppo_agent/evaluate.py) | ⚠️ Cần cải thiện |
| Transfer Learning (PPO) | [`ai_engine/ppo_agent/transfer_learning.py`](./ai_engine/ppo_agent/transfer_learning.py) | 🔲 Chưa chạy |
| Proactive Engine (Pure-LSTM + TL) | [`ai_engine/proactive/proactive_engine.py`](./ai_engine/proactive/proactive_engine.py) · [`lstm_model.py`](./ai_engine/proactive/lstm_model.py) · [`preprocessing.py`](./ai_engine/proactive/preprocessing.py) · [`bandwidth_predictor.py`](./ai_engine/proactive/bandwidth_predictor.py) | ✅ Module AI xong (45/45 tests); chưa nối `SDWANController` |
| Proactive Data & Models | [`data/proactive/`](./data/proactive/) (`int.csv`, `isp.csv`, `wan_*.csv`, `models/*.pt`) | ✅ 15 thực nghiệm |
| Telemetry Exporter | [`controller/sdn/telemetry_exporter.py`](./controller/sdn/telemetry_exporter.py) | ✅ |
| SD-WAN Controller | [`controller/sdwan/sdwan_controller.py`](./controller/sdwan/sdwan_controller.py) | ✅ (chưa nối Proactive) |
| Dataset (Reactive) | [`data/sdn_telemetry_dataset.csv`](./data/sdn_telemetry_dataset.csv) | ✅ 4,031 dòng |
| PPO Model | [`data/models/ppo_sdn_base_model.zip`](./data/models/ppo_sdn_base_model.zip) | ✅ |


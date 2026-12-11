# Self-Healing Enterprise Network — Source Code

## Cấu trúc thư mục dự án

```text
d:\KLTN\src\
├── README.md
├── requirements.txt
├── topology/
│   ├── __init__.py        ← mô tả vai trò từng file sẽ viết
│   ├── sites/             ← BL, NT, HCM, DC topology
│   └── wan/               ← WAN emulation (5 path netem)
├── controller/
│   ├── sdn/               ← Ryu apps (flow, VLAN, QoS)
│   └── sdwan/             ← SD-WAN Controller tự viết (Python)
├── ai_engine/
│   ├── __init__.py        ← Pipeline: Telemetry→Detect→RCA→Decision→Execute
│   ├── telemetry/
│   ├── detection/         ← Isolation Forest
│   ├── rca/               ← Random Forest
│   ├── decision/          ← Rule-based engine
│   └── executor/          ← Gọi Ryu REST API / SD-WAN API
├── noc/                   ← NOC Dashboard — trung tâm giám sát toàn hệ thống
│   ├── backend/
│   │   ├── api/           ← REST API (network status, alerts, AI log, topology)
│   │   └── websocket/     ← Flask-SocketIO push real-time lên dashboard
│   └── frontend/
│       ├── templates/     ← HTML pages (dashboard, topology map, alert panel)
│       └── static/
│           ├── css/       ← Giao diện NOC (dark theme)
│           └── js/        ← Chart.js (metrics), vis-network (topology map)
├── traffic/               ← Traffic generator (iperf3, ping)
├── fault_injection/
│   ├── __init__.py        ← 12 scenario F01–F12 được liệt kê
│   └── scenarios/
├── evaluation/            ← Thu thập metrics, báo cáo
├── data/
│   ├── training/          ← Dataset huấn luyện ML
│   ├── models/            ← Model đã train (.pkl)
│   └── logs/
├── config/                ← YAML config (network, VLAN, AI params)
└── tests/
```


## Môi trường chạy
- Ubuntu 20.04 / 22.04
- Mininet 2.3+
- Open vSwitch 2.13+
- Python 3.9+
- Ryu SDN Framework
- Flask + Flask-SocketIO (NOC dashboard)

## Cài đặt
```bash
sudo apt install python3.10-venv 

python3 -m venv .venv

source .venv/bin/activate

pip install -r requirements.txt
```

## Thứ tự khởi động

### 1. Chạy Ryu SDN Controller
```bash
ryu-manager controller/sdn/flow_manager.py
```

### 2. Chạy SD-WAN Controller
```bash
python3 controller/sdwan/sdwan_controller.py
```

### 3. Chạy Mininet topology
```bash
# sudo python3 topology/enterprise_topo.py

# sudo -E /home/baobao/CodeTempKLTN/src/.venv/bin/python3 topology/enterprise_topo.py

sudo -E .venv/bin/python3 topology/enterprise_topo.py

```

### 4. Chạy AI Fault-Recovery Engine
```bash
python3 ai_engine/main.py
```

### 5. Chạy NOC Dashboard
```bash
python3 noc/backend/app.py
# Truy cập: http://localhost:5050
```

---

## 6. Chạy Thử Nghiệm Telemetry & Thu Thập Dataset ML

Phân hệ Telemetry thu thập 8 chỉ số trạng thái mạng ($s_t \in \mathbb{R}^8$), bóc tách nhãn sự cố ($\phi_t$) và phân tích siêu dữ liệu ngữ cảnh (Context Metadata) phục vụ giám sát thời gian thực và huấn luyện các mô hình AI/ML.

### 6.1 Khởi động Telemetry Exporters
Khởi chạy dịch vụ Exporter cung cấp metrics chuẩn Prometheus trên các cổng `:9302` (Faucet/Controller process) và `:9303` (Gauge/OVS datapath & port status):
```bash
# Chạy background trong môi trường Mininet/SDN
python3 controller/sdn/telemetry_exporter.py &
prometheus --config.file=config/prometheus.yml --web.listen-address=":9091" &
```

> **Lưu ý**: Có thể kiểm tra nhanh các endpoint bằng lệnh:
> ```bash
> curl -s http://localhost:9303/metrics | head -n 20
> curl -s http://localhost:9302/metrics | head -n 20
> ```

---

### 6.2 Chạy Telemetry Collector (Chế độ độc lập / Giám sát liên tục)
Cào dữ liệu định kỳ mỗi 2 giây hoặc 10 giây (mặc định cấu hình), tự động ghi ra `data/sdn_telemetry_dataset.csv` và `data/telemetry_log.jsonl`:
```bash
# Chế độ tự động dò tìm Exporter/Prometheus (khuyên dùng):
python3 telemetry_collector.py --cycles 10 --interval 2 --mode auto

# Hoặc chế độ đọc trực tiếp từ Exporter:
python3 telemetry_collector.py --cycles 10 --interval 2 --mode direct
```

---

### 6.3 Chạy Kiểm Thử Độ Nhạy & Khả Năng Bắt Lỗi Telemetry
Kịch bản kiểm thử toàn diện khả năng phát hiện lỗi của Telemetry khi tiêm các kịch bản thực tế (Access down, Link down, OSPF flap, Congestion...):
```bash
# Chạy với quyền sudo để cho phép tác động vào kernel netem và OVS interface
sudo python3 tests/test_fault_scenarios.py
```
Script sẽ kiểm tra:
- Độ trễ phản hồi của Telemetry ($p_{\text{down}}$, $f_{\text{conn}}$, $f_{\text{sent}}$).
- Tính chính xác của Context Metadata (`target_dpid`, `target_port`, `error_cookie`).
- Đảm bảo hệ thống tự động khôi phục mạng hoàn toàn (`recover_all`) sau khi kiểm thử.

---

### 6.4 Chạy Tự Động Cào Đủ 7/7 Nhãn Sự Cố Cho Dataset Huấn Luyện
Script tự động phối hợp giữa Phân hệ Tiêm lỗi (`fault_injector`) và Bộ thu thập Telemetry (`telemetry_collector`) để tạo ra bộ dữ liệu cân bằng hoàn hảo cả 7 nhãn:
1. `NONE` (Mạng bình thường)
2. `SOFT_WARNING` (F03 - OSPF Failure)
3. `TEMP_WARNING` (F10 - VoIP Jitter/Delay)
4. `FLOW_ERROR` (F09 - WAN Congestion)
5. `PORT_FAULT` (F01 - Access Link Down)
6. `LINK_FAULT` (F02 - Distribution Trunk Down)
7. `FAUCET_RELOAD` (F12 - Multi-Metric / Controller Flapping)

**Lệnh thực thi (Bắt buộc dùng `sudo`):**
```bash
# Thu thập 3 mẫu cho mỗi nhãn (tổng cộng 21 dòng cân bằng, chu kỳ 2s):
sudo python3 scripts/collect_dataset_all_labels.py --target-per-label 3 --mode auto

# Chế độ kiểm tra nhanh không can thiệp mạng thật (Dry-run):
python3 scripts/collect_dataset_all_labels.py --target-per-label 3 --dry-run
```

**Kiểm tra kết quả dataset thu được:**
```bash
head -n 25 data/sdn_telemetry_dataset.csv
```

---

### 6.5 Chạy Bộ Kiểm Thử Đơn Vị (Unit Tests Telemetry)
Kiểm tra tính toàn vẹn của toàn bộ phân hệ Telemetry (14 test cases: Prometheus client fallback, Parser context, Direct scraper, State Vector Assembler):
```bash
python3 tests/test_telemetry.py
```
Kết quả mong đợi: `Ran 14 tests in ... - OK`.

---

## 7. MODULE 3: CUSTOM SDN GYM ENVIRONMENT (XỬ LÝ TELEMETRY & TÍNH ĐIỂM THƯỞNG)

Phân hệ giả lập môi trường mạng SDN theo chuẩn quốc tế **Gymnasium API (`gym.Env`)**. Nhiệm vụ chính của giai đoạn này là **tiền xử lý dữ liệu Telemetry từ CSV, ánh xạ vector trạng thái 8 chiều ($s_t$) và tính toán phản hồi điểm thưởng/phạt ($r_t$)** trước khi chuyển giao cho bộ não PPO ra quyết định.

### 7.1 Cài Đặt Thư Viện Cần Thiết (Bản CPU siêu nhẹ)
Cài đặt môi trường Gym và PyTorch bản CPU trong môi trường ảo `.venv`:
```bash
# 1. Cài đặt Gymnasium, công cụ log TensorBoard và bộ test
pip install gymnasium tensorboard pytest pytest-subtests

# 2. Cài đặt PyTorch bản CPU (~180MB thay vì kéo CUDA 2.5GB)
pip install torch --extra-index-url https://download.pytorch.org/whl/cpu

# 3. Cài đặt thư viện thuật toán RL
pip install stable-baselines3
```

### 7.2 Kiểm Tra & Tiền Xử Lý Dataset Telemetry (DatasetLoader)
Đọc file `data/sdn_telemetry_dataset.csv`, tự động chuẩn hóa MinMax 8 cột về $[0, 1]$ và kiểm tra độ phủ của cả 7 loại nhãn sự cố:
```bash
python -c "from ai_engine.environment.dataset_loader import DatasetLoader; dl = DatasetLoader('data/sdn_telemetry_dataset.csv'); print(dl.get_class_distribution())"
```
- **Kết quả kỳ vọng:** Đủ 7 nhãn `{'NONE', 'PORT_FAULT', 'LINK_FAULT', 'FLOW_ERROR', 'SOFT_WARNING', 'TEMP_WARNING', 'FAUCET_RELOAD'}`.

### 7.3 Xuất Bảng Mô Phỏng Chi Tiết Thưởng / Phạt Từng Dòng (Reward Breakdown)
Để quan sát chi tiết từng dòng dữ liệu mạng nhận mức thưởng/phạt như thế nào khi chọn các hành động khác nhau:
```bash
# Xem file phân tích chi tiết thưởng phạt đã được tạo sẵn:
cat data/reward_simulation_breakdown.csv | head -n 20
```
- Phân tích chi tiết quy tắc toán học thế số cho từng trường hợp xem tại: [`KeHoachTamThoi/co_che_thuong_phat_ppo.md`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/KeHoachTamThoi/co_che_thuong_phat_ppo.md).

### 7.4 Chạy Bộ Kiểm Thử Đơn Vị Cho Môi Trường Gym (41 Tests)
Kiểm tra độ chính xác của hàm thưởng (`RewardCalculator`) và vòng đời môi trường (`SDNGymEnv`):
```bash
python -m pytest tests/test_reward.py tests/test_gym_env.py -v
```
- **Kết quả mong đợi:** `41 passed, 8 subtests passed in ~2.8s` (Đạt 100% test cases).

---

## 8. MODULE 4 (OFFLINE): HUẤN LUYỆN PPO TRÊN DATASET TELEMETRY (CSV)

Huấn luyện mô hình PPO Agent nền tảng (*Base Model*) trên môi trường mô phỏng `SDNGymEnv` sử dụng tập dữ liệu `data/sdn_telemetry_dataset.csv` (4,031 mẫu).

### 8.1 Lệnh Huấn Luyện PPO Base (100k steps)
```bash
python -m ai_engine.ppo_agent.train \
    --csv data/sdn_telemetry_dataset.csv \
    --steps 100000 \
    --ep-len 2200 \
    --ent-coef 0.04
```
- **File model sinh ra:** `data/models/ppo_sdn_base_model.zip`.
- **Hội tụ:** `ep_rew_mean` cải thiện từ `-17,900` lên `-3,250`, `explained_variance = 0.109`, `approx_kl < 0.02`.

### 8.2 Đánh Giá Bảng 8 — State-Conditional Policy (Đạt 7/7 PASS)
```bash
python -m ai_engine.ppo_agent.evaluate \
    --csv data/sdn_telemetry_dataset.csv \
    --model data/models/ppo_sdn_base_model
```

| Sự cố ($\phi_t$) | Hành động chủ đạo | Kết quả | KPI đối chiếu (Makiyah et al. 2026) |
|---|:---:|:---:|---|
| **NONE** | 100% $a=0$ (NO_OP) | ✅ PASS | Target $a_0 > 85\%$ (Bài báo: 91.2%) |
| **PORT_FAULT** | 100% $a=1$ (RESET_PORTS) | ✅ PASS | Target $a_1 > 62\%$ (Bài báo: 62.5%) |
| **FLOW_ERROR** | 100% $a=3$ (BESPOKE_HEAL) | ✅ PASS | Target $a_3 > 47\%$ (Bài báo: 47.1%) |
| **LINK_FAULT** | 100% $a=1$ (RESET_PORTS) | ✅ PASS | Target $a_1+a_2 > 75\%$ (Bài báo: 78.9%) |
| **FAUCET_RELOAD**| 100% $a=2$ (RESTART_SWITCH) | ✅ PASS | Target $a_2 > 61\%$ (Bài báo: 61.3%) |
| **SOFT_WARNING** | 100% $a=0$ (NO_OP) | ✅ PASS | Target $a_0 > 70\%$ (Bài báo: 73.5%) |
| **TEMP_WARNING** | 100% $a=0$ (NO_OP) | ✅ PASS | Target $a_0 > 80\%$ (Bài báo: 84.1%) |

---

## 9. MODULE 5: TRIỂN KHAI INFERENCE THỰC TẾ (DEPLOYMENT MODE — CSV MODEL)

> [!IMPORTANT]
> Đây là chế độ **triển khai sản xuất**. Dùng model đã train từ CSV (`ppo_sdn_base_model.zip` — đạt **7/7 PASS** Bảng 8). **Không train online, không cập nhật trọng số.**

Vòng lặp inference mỗi 10 giây:
1. Thu thập telemetry từ Gauge Exporter (`:9303`) / Faucet (`:9302`)
2. Áp dụng baseline NONE guard nếu Exporter chưa báo cáo RAM/CPU
3. Chuẩn hóa qua MinMaxScaler (đã fit từ CSV gốc)
4. `PPO.predict(obs, deterministic=True)` → $a_t \in \{0,1,2,3\}$
5. Thực thi hành động qua Faucet REST API (hoặc dry-run)
6. Ghi log quyết định ra `data/logs/inference_decisions.jsonl`

### 9.1 Bước 1 — Fit & Lưu Scaler (Chạy 1 lần trước khi deploy)

```bash
# Fit MinMaxScaler trên dataset CSV gốc → lưu data/models/scaler.joblib
python -m ai_engine.ppo_agent.inference --save-scaler \
    --csv data/sdn_telemetry_dataset.csv \
    --scaler data/models/scaler.joblib
```

### 9.2 Bước 2 — Chạy Dry-Run (Kiểm tra pipeline, không tác động mạng)

```bash
python -m ai_engine.ppo_agent.inference \
    --model data/models/ppo_sdn_base_model \
    --dry-run \
    --interval 10 \
    --max-steps 20
```
Kết quả log in ra màn hình (ví dụ):
```
  Step 0001 | 08:12:05 [DRY-RUN] | phi=NONE           | a=0(NO_OP)        | [DRY_RUN] action=0...
  Step 0002 | 08:12:15 [DRY-RUN] | phi=PORT_FAULT      | a=1(RESET_PORTS)  | [DRY_RUN] action=1...
```

### 9.3 Bước 3 — Chạy Live Inference (Tác động mạng thực sự)

```bash
# ⚠️ CẢNH BÁO: Lệnh này gọi Faucet API thực sự!
python -m ai_engine.ppo_agent.inference \
    --model  data/models/ppo_sdn_base_model \
    --no-dry-run \
    --interval 10 \
    --faucet-url http://localhost:9302 \
    --log data/logs/inference_decisions.jsonl
```

### 9.4 Ánh Xạ Hành Động (Action Mapping)

| Action | Tên | Cơ chế thực thi | Sự cố phù hợp |
|:---:|---|---|---|
| 0 | `NO_OP` | Không can thiệp | NONE, SOFT_WARNING, TEMP_WARNING |
| 1 | `RESET_PORTS` | PUT `/api/v1/set-port-status` | PORT_FAULT, LINK_FAULT |
| 2 | `RESTART_SWITCH` | PUT `/api/v1/reload` | FAUCET_RELOAD, LINK_FAULT |
| 3 | `BESPOKE_SELF_HEAL` | DELETE `/api/v1/flow-table/{dp_id}` | FLOW_ERROR |

> [!NOTE]
> File log quyết định `data/logs/inference_decisions.jsonl` ghi toàn bộ:
> `{step, timestamp, fault_label, action, action_name, raw_state, norm_state, context, exec_result}`

---

## 10. ĐÁNH GIÁ ĐỊNH LƯỢNG TOÀN DIỆN (BẢNG 6 & BẢNG 8)

Đánh giá so sánh đối chứng 3 phương pháp (*No-Healing vs Rule-Based Reactive vs PPO đề xuất*) theo chuẩn Makiyah et al. (2026):

```bash
# Dùng model CSV (ppo_sdn_base_model) — model chuẩn đạt 7/7 PASS:
python -m ai_engine.ppo_agent.evaluate \
    --model data/models/ppo_sdn_base_model \
    --csv   data/sdn_telemetry_dataset.csv
```

### 10.1 Kết Quả Nghiệm Thu Bảng 6 (Table 6)
- **Thời gian phục hồi ($T_{recovery}$)**: `10.0s` (Đạt KPI bài báo $\le 26.0s$ ✅).
- **Tỷ lệ phục hồi thành công (SRR)**: `100.0%` (Đạt KPI bài báo $\ge 85.0\%$ ✅).
- **Phần thưởng tích lũy (Episode Reward)**: `+209.0` (Vượt trội so với Rule-Based `+204.5` và No-Healing `-1830.7` ✅).

### 10.2 Kết Quả Nghiệm Thu Bảng 8 (Table 8)
- Phân bố hành động có điều kiện trạng thái đạt **7/7 PASS (100%)** trên cả 7 loại sự cố mạng.

### 10.3 Kiểm Thử Quyết Định Từng Kịch Bản (Tuần Tự & Ngẫu Nhiên)

Sử dụng tool `scripts/test_scenarios_decision_table.py` để kiểm thử khả năng phản ứng và ra quyết định của PPO đối với từng kịch bản sự cố:

```bash
# 1. Chạy tuần tự 10 kịch bản trên Dataset:
python scripts/test_scenarios_decision_table.py

# 2. Chạy NGẪU NHIÊN sự cố (PPO phải tự nhận diện trạng thái và ra quyết định đúng):
python scripts/test_scenarios_decision_table.py --random --rounds 15

# 3. Chạy NGẪU NHIÊN trực tiếp trên Mininet Live (tiêm lỗi thật, kiểm tra, tự động khôi phục):
sudo -E .venv/bin/python scripts/test_scenarios_decision_table.py --live --random --rounds 10
```

> [!NOTE]
> `action_executor.py` được sử dụng bởi **inference.py** (Mục 9) để thực thi hành động trong chế độ Deployment.
> `online_agent.py` là bản phác thảo daemon cũ và **không dùng** trong luồng chính.
> Toàn bộ quy trình huấn luyện và đánh giá chuẩn của hệ thống được vận hành tập trung qua **`train.py`**, **`SDNGymEnv`** và **`evaluate.py`** với **`ppo_sdn_base_model.zip`** (model CSV-trained).


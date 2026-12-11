# TÀI LIỆU TỔNG HỢP CƠ CHẾ PROACTIVE PURE-LSTM, CÀI ĐẶT MÔI TRƯỜNG & BẢNG PORT HỆ THỐNG

**Cập nhật:** 09/12/2026  
**Phạm vi:** Hệ thống Tự Phục Hồi Mạng Doanh Nghiệp (SDN / SD-WAN Self-Healing) — nhánh Tiền phát **100% Pure-LSTM + Transfer Learning** tích hợp **SD-WAN Controller** trên **3 đường WAN (`MPLS`, `FIVEG`, `INET`)**.

---

## 1. Tổng Quan Kiến Trúc Cơ Chế Tiền Phát (Proactive Self-Healing)

### 1.1. Quy tắc kiến trúc đã chốt
1. **Mô hình AI Tiền phát:** Dùng **100% Pure-LSTM + Transfer Learning** theo 2 công trình khoa học:
   - *Network Traffic Prediction Based on LSTM and Transfer Learning* — IEEE Access, DOI: `10.1109/ACCESS.2022.3199372` (2022): Tiền xử lý `MAD + KNN + Min-Max`, Transfer Learning đóng băng tầng cơ sở cho tuyến ít mẫu, mạng gọn nhẹ cho thiết bị biên.
   - *Predicting Bandwidth Utilization on Network Links Using Machine Learning* — `arXiv:2112.02417` (2021): Kiến trúc 2 tầng LSTM (`64 units`) dự báo utilization trước `15–20s`.
   - **KHÔNG** dùng Decision Tree và **KHÔNG** dùng Holt-Winters / QoE Regression.
2. **Chỉ sử dụng 3 đường WAN active:**
   - `MPLS` (`mpls`, `100 Mbps`, subnet `172.16.10.0/24`, delay `20ms`, cost `10`)
   - `FIVEG` (`5g`, `200 Mbps`, subnet `172.16.40.0/24`, delay `15ms`, cost `15`)
   - `INET` (`inet`, `100 Mbps`, subnet `172.16.20.0/24`, delay `40ms`, cost `30`)
   - Hai đường `VPN` và `LTE` đã loại bỏ/comment out khỏi cấu hình, topology, SD-WAN và LSTM.
3. **Đo băng thông thụ động (giữ đường WAN sạch):**
   - Thu thập qua [`PassiveBandwidthScraper`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/probes/wan_prober.py#L417-L485) đọc bộ đếm kernel `/proc/<gw.pid>/net/dev` (delta `tx_bytes + rx_bytes`), **không** bật `iperf3` thăm dò nền.
4. **Thực thi chuyển tuyến bằng Policy-Based Routing (PBR) theo DSCP → `fwmark`:**
   - [`TrafficSteerer.steer_by_dscp()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/traffic_steerer.py#L204-L270) tách luồng `real_time` (VoIP/DB) khỏi luồng `elastic`/Best-Effort (Backup/Bulk/Web) qua `iptables -t mangle` và `ip rule fwmark`.

---

## 2. Luồng Hoạt Động Từ Đầu Đến Cuối (End-to-End Pipeline)

```mermaid
flowchart TD
    A["Passive NIC Counters (/proc/pid/net/dev) hoặc POST /api/proactive/telemetry"] --> B["BandwidthPredictor (Sliding Window W=6)"]
    B --> C["Tiền xử lý MAD (n=3.0) + KNN (K=5) + Min-Max [0, 1]"]
    C --> D["BandwidthLSTM_Torch (2x64 LSTM -> Dropout 0.2 -> FC 32 ReLU -> FC 1)"]
    D --> E{"Hysteresis: pred > 85% cắm cờ | pred < 70% xóa cờ"}
    E --> F["NT3: AdmissionControlManager (Lọc đường DOWN & PRE-CONGESTION)"]
    F --> G["NT2: HoldDownTimer (60s Real-time / 30s Elastic; Override khi DOWN hoặc loss > 30%)"]
    G --> H["NT1: FlowClassifier (Score = LSTM_Safety_Score x Path_Preference_Weight)"]
    H --> I{"action == STEER?"}
    I -- Có --> J["TrafficSteerer.steer_by_dscp() -> iptables mangle + ip rule fwmark + table 101/102/103"]
    I -- Không (HOLD/LOCKED) --> K["Giữ tuyến hiện tại (cài bảng khởi tạo nếu chưa có)"]
```

### 2.1. Chi tiết pipeline tiền xử lý (`ai_engine/proactive/preprocessing.py`)
1. **`MADOutlierFilter(n_sigma=3.0)`:** Tính `median` và `MAD = median(|X - median|)` chỉ trên lát cắt tập Train; kẹp outlier ngoài `[median - 3*MAD, median + 3*MAD]`, giữ nguyên `NaN` cho bước KNN.
2. **`KNNTimeSeriesImputer(n_neighbors=5, context_radius=3)`:** Tạo ma trận ngữ cảnh `2*radius + 1 = 7` chiều, điền giá trị khuyết bằng khoảng cách nan-Euclidean có trọng số `1/d` (`sklearn.impute.KNNImputer` kèm fallback thuần NumPy).
3. **`MinMaxScaler`:** Fit **chỉ trên tập Train** (tránh data leakage). Khi suy luận realtime (`clip_bounds=True`), kẹp an toàn về `[0.0, 1.0]`.
4. **Sliding Window & 2 Preset cấu hình ([`lstm_model.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/lstm_model.py#L51-L68)):**
   - **`sdwan` (mặc định triển khai thực tế):** `window_size=6` (60s lịch sử), `horizon=2` (dự báo trước 20s), `batch_size=64`, `lr=0.001`, `max_epochs=50`, `early_stop_patience=5`.
   - **`paper` (benchmark IEEE Access 2022 `int.csv`/`isp.csv`):** `window_size=10`, `horizon=1`, `batch_size=10`, `lr=0.02`, `max_epochs=50`, `early_stop_patience=50`.

### 2.2. Kiến trúc mạng PyTorch (`BandwidthLSTM_Torch` / `EdgeLSTMModel`)
* Input shape: `[batch_size, window_size, 1]`
* `nn.LSTM(input_size=1, hidden_size=64, num_layers=2, batch_first=True, dropout=0.2)`
* Lấy hidden state timestep cuối `out[:, -1, :]` → `nn.Dropout(0.2)` → `nn.Linear(64, 32)` → `ReLU` → `nn.Linear(32, 1)`
* Tổng số tham số phân biệt: `~52,545` (~210 KB/checkpoint), độ trễ suy luận trên CPU `< 5 ms`.

### 2.3. Transfer Learning (IEEE Access 2022)
* Hàm `LSTMTrainer.finetune_from_source()` và `finetune_from_csv()`:
  * Tải trọng số từ Source Model (ví dụ `lstm_mpls.pt` hoặc `lstm_int_source.pt`).
  * Nếu `freeze_base_layer=True`: đóng băng tầng LSTM 0 (`"_l0" not in name`), chỉ fine-tune tầng LSTM 1 + FC layers với `lr=1e-4`.
  * Nếu truyền `--no-freeze`: mở khóa toàn mạng để fine-tune toàn bộ (như thực nghiệm `int ↔ isp` trong bài báo).

### 2.4. Bộ 3 nguyên tắc phân quyền (`ProactiveEngine.decide()`)
1. **NT3 — `AdmissionControlManager` ([`admission_control.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/admission_control.py)):**
   - Ngưỡng cắm cờ `PRE-CONGESTION`: `pred_util > 0.85`; ngưỡng xóa cờ (hysteresis): `pred_util < 0.70`.
   - Loại bỏ đường `status == 'down'` và đường có cờ `PRE-CONGESTION`. Nếu tất cả đường `UP` đều bị cờ → bật *Least Bad Fallback* (chọn đường ít tệ nhất).
   - Tính điểm an toàn: `0.0` nếu bị cờ, ngược lại `1.0 - pred_util`.
2. **NT2 — `HoldDownTimer` ([`dampening_manager.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/dampening_manager.py)):**
   - Khóa chống flapping sau mỗi lần chuyển tuyến: **`60s`** cho `real_time`, **`30s`** cho `elastic` / `unknown`.
   - **Emergency Override:** Mở khóa ngay lập tức nếu đường hiện tại `status == 'down'` hoặc `loss_pct > 30.0%`.
3. **NT1 — `FlowClassifier` ([`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py)):**
   - Phân loại theo thứ tự ưu tiên: `app_hint` → `protocol` → `dst_port` → `dscp` → fallback (`UDP dst_port=0` → `real_time`, còn lại `unknown`).
   - Trọng số ưu tiên tuyến (`PATH_PREFERENCE_WEIGHTS`):
     - `real_time`: `mpls=1.00`, `5g=0.90`, `inet=0.70`
     - `elastic`: `inet=1.00`, `5g=0.80`, `mpls=0.50` *(nhường MPLS cho VoIP)*
     - `unknown`: `mpls=0.85`, `5g=0.80`, `inet=0.75`
   - Điểm cuối cùng: `Score = clip(LSTM_Safety_Score × Path_Preference_Weight, 0.0, 1.0)`.

### 2.5. Tích hợp với SD-WAN Controller & Cơ chế PBR (`fwmark`)
* Trong [`sdwan_controller.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py):
  * Đồng bộ `capacity_mbps` từ [`config/wan_paths.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/wan_paths.yaml) (`mpls=100.0`, `5g=200.0`, `inet=100.0`).
  * Quản lý 2 luồng đại diện: `sdwan_voip_dc` (`real_time`, DSCP 46, khởi đầu `mpls`) và `sdwan_backup_dc` (`elastic`, DSCP 0, khởi đầu `inet`).
  * Trong mỗi chu kỳ `_run_control_step()` (`5s`): lấy `PathState` → đo passive bandwidth qua `/proc/<gw.pid>/net/dev` → `push_telemetry()` & `force_lstm_predict()` → nếu đường hiện tại `DOWN` thì ưu tiên **Reactive Failover** (`PolicyEngine`), ngược lại gọi `proactive.decide(..., path_loss=...)` và áp dụng PBR.
  * Tách pty sạch: `WanProber` và `TrafficSteerer` chạy lệnh trong namespace gateway bằng `mnexec -a <gw.pid>` trên Linux (fallback sang `gw.cmd()` có `threading.RLock()` khi test standalone).
* Cơ chế DSCP PBR trong [`traffic_steerer.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/traffic_steerer.py):
  * Linux `ip rule tos` chỉ hỗ trợ TOS 4-bit cũ (`<= 0x1e`), từ chối DSCP 6-bit (`0xb8`, `0x68`, `0x48`, `0x28`), nên controller dùng `iptables -t mangle` (`PREROUTING` + `OUTPUT`) gắn `fwmark`:
    * `real_time` (DSCP `46, 26, 18`) → `MARK 10 (0xa)` → `ip rule pref 100 fwmark 10` → bảng WAN chọn cho VoIP.
    * `elastic` (DSCP `10`) → `MARK 20 (0x14)` → `ip rule pref 120 fwmark 20` + `ip rule pref 200 to 10.100.0.0/16` (ưu tiên trước bảng `main` để tránh route OSPF `/24` đè route `/16` của SD-WAN).
    * Các bảng định tuyến riêng: `table 101` (`MPLS` → `172.16.10.4`), `table 102` (`FIVEG` → `172.16.40.4`), `table 103` (`INET` → `172.16.20.4`).

---

## 3. Danh Mục File Mã Nguồn & Kết Quả Model LSTM Hiện Tại

### 3.1. Mã nguồn & dữ liệu
| Thành phần | Đường dẫn | Vai trò |
|---|---|---|
| Tiền xử lý | [`ai_engine/proactive/preprocessing.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/preprocessing.py) | `MADOutlierFilter`, `KNNTimeSeriesImputer`, `TrafficDataPreprocessor`, `load_traffic_series()` |
| Kiến trúc & Trainer | [`ai_engine/proactive/lstm_model.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/lstm_model.py) | `BandwidthLSTM_Torch`, `EdgeLSTMModel`, `LSTMTrainer`, CLI train/TL |
| Suy luận & Cờ nghẽn | [`ai_engine/proactive/bandwidth_predictor.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/bandwidth_predictor.py) | `BandwidthPredictor`, `load_capacity_from_wan_paths()` |
| Nguyên tắc 3 | [`ai_engine/proactive/admission_control.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/admission_control.py) | `AdmissionControlManager` |
| Nguyên tắc 2 | [`ai_engine/proactive/dampening_manager.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/dampening_manager.py) | `HoldDownTimer` |
| Nguyên tắc 1 | [`ai_engine/proactive/flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py) | `FlowClassifier`, `FlowInfo` |
| Orchestrator | [`ai_engine/proactive/proactive_engine.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/proactive_engine.py) | `ProactiveEngine`, `SteeringDecision` |
| SD-WAN Closed-Loop | [`controller/sdwan/sdwan_controller.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py) | Vòng lặp điều khiển & REST API `:7070` |
| PBR & Prober | [`controller/sdwan/traffic_steerer.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/traffic_steerer.py) · [`wan_prober.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/probes/wan_prober.py) | `steer_by_dscp()`, `WanProber` (`mnexec`), `PassiveBandwidthScraper` |
| Dữ liệu mẫu & Tests | [`data/proactive/generate_sample_data.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/generate_sample_data.py) · [`tests/test_sdwan_proactive_integration.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/test_sdwan_proactive_integration.py) | Sinh CSV `60,480` mẫu/tuyến & 58 tests (`test_sdwan_proactive_integration.py` + `ai_engine/proactive/tests/`) |

### 3.2. Bộ trọng số đã huấn luyện cho 3 đường WAN (`data/proactive/models/`)
| Tuyến | Phương pháp | Epochs | MAPE | RMSE (norm) | MAE | $R^2$ | Tệp model & scaler |
|---|---|---:|---:|---:|---:|---:|---|
| **`mpls`** *(mặc định)* | Direct (`sdwan`) | 10 | **6.20%** | 0.0930 | 0.0247 | **0.8634** | [`lstm_mpls.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_mpls.pt) · [`scaler_mpls.pkl`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/scaler_mpls.pkl) |
| **`5g`** *(mặc định)* | Direct (`sdwan`) | 15 | **19.19%** | 0.1348 | 0.0411 | **0.6414** | [`lstm_5g.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_5g.pt) · [`scaler_5g.pkl`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/scaler_5g.pkl) |
| **`5g_tl`** *(tham chiếu TL)* | TL từ `lstm_mpls.pt` (`freeze=True`, `lr=1e-4`) | 20 | **19.36%** | 0.1360 | 0.0416 | **0.6349** | [`lstm_5g_tl.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_5g_tl.pt) · [`scaler_5g_tl.pkl`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/scaler_5g_tl.pkl) |
| **`inet`** *(mặc định)* | Direct (`sdwan`) | 11 | **7.39%** | 0.1063 | 0.0333 | **0.7812** | [`lstm_inet.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_inet.pt) · [`scaler_inet.pkl`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/scaler_inet.pkl) |

*(Ngoài ra còn lưu các checkpoint thực nghiệm bài báo `int ↔ isp` (`lstm_int_source.pt`, `lstm_isp_source.pt`, `lstm_isp_tl_{10,100,1000}.pt`, `lstm_int_tl_{10,100,1000}.pt`, `lstm_isp_direct_{10,100,1000}.pt`).)*

---

## 4. Hướng Dẫn Cài Đặt Môi Trường & Chạy Thử

### 4.1. Cài đặt trên máy Dev (Windows — train/test standalone, không cần Mininet)
```powershell
cd d:\DaiHoc\Nam4\KhoaLuanTotNghiep\src\wwsl\src
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```
*(Khi thiếu `flask`, `SDWANController` tự fallback sang stdlib `ThreadingHTTPServer` nên REST API và `test_client()` vẫn chạy bình thường.)*

### 4.2. Cài đặt trên VM Mininet (Ubuntu 20.04 / 22.04 / 24.04)
```bash
# 1. Cài các gói hệ thống Linux bắt buộc (kiểm tra bởi topology/enterprise_topo.py Phase 0)
sudo apt update
sudo apt install -y mininet openvswitch-switch frr keepalived dnsmasq chrony iperf3 tcpdump haproxy

# 2. Tạo virtualenv kế thừa gói `mininet` của hệ thống (--system-site-packages)
cd /home/baobao/KLTN/KLTN/src
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# 3. Kiểm tra môi trường Phase 0
sudo -E .venv/bin/python3 topology/enterprise_topo.py --phase 0
```

### 4.3. Lệnh train lại LSTM & chạy test kiểm chứng
```bash
# Sinh lại dữ liệu mẫu 3 đường WAN (nếu cần)
python3 data/proactive/generate_sample_data.py --output data/proactive --days 7 --interval 10

# Train lại đồng bộ 3 đường WAN (mpls, 5g, inet) với preset sdwan
python3 -m ai_engine.proactive.lstm_model --data data/proactive --all-paths --preset sdwan

# Fine-tune Transfer Learning (tùy chọn) từ mpls -> 5g_tl
python3 -m ai_engine.proactive.lstm_model \
  --transfer-from data/proactive/models/lstm_mpls.pt \
  --data data/proactive/wan_5g.csv --path 5g_tl --preset sdwan --epochs 20 --lr 1e-4

# Chạy toàn bộ 58 unit & integration tests (không cần Mininet)
python3 -m pytest tests/test_sdwan_proactive_integration.py ai_engine/proactive/tests/ -v --tb=short
```

### 4.4. Khởi động & vận hành trên Mininet thực
```bash
# Dọn topology/process cũ nếu từng bị ngắt ngang
sudo mn -c
sudo pkill -9 -f "zebra|ospfd|keepalived|dnsmasq|chronyd|faucet" 2>/dev/null || true

# Khởi động full enterprise topology + SD-WAN Controller (:7070) + Faucet (:6653)
sudo -E .venv/bin/python3 topology/enterprise_topo.py --phase 14
```

Kiểm tra nhanh trên terminal thứ 2:
```bash
curl -s http://127.0.0.1:7070/api/status | python3 -m json.tool
curl -s http://127.0.0.1:7070/api/proactive/status | python3 -m json.tool
```
Và trong `mininet>`:
```text
mininet> BL_GW ip rule show
mininet> BL_GW iptables -t mangle -L -v -n
mininet> BL_GW ip route get 10.100.10.11 mark 10
mininet> BL_GW ip route get 10.100.10.11
```

---

## 5. Bảng Chi Tiết Toàn Bộ Các Port & Định Danh Kênh Sử Dụng

### 5.1. Ports Control Plane, SD-WAN, SDN & Monitoring Exporters
| Port | Giao thức | Thành phần / Dịch vụ | Vai trò trong hệ thống | File tham chiếu |
|---:|:---:|---|---|---|
| **`6653`** | TCP | Faucet OpenFlow Controller | Cổng OpenFlow v1.3 kết nối các switch (`BL_SW`, `NT_CORE`, `HCM_CORE`, `NT_ACC01`, `HCM_ACC01`) | [`faucet_controller.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdn/faucet_controller.py#L13) |
| **`7070`** | TCP | SD-WAN Controller REST API | Cung cấp REST API điều phối (`/api/status`, `/api/decisions`, `/api/steer`, `/api/steer_all`, `/api/events`, `/api/history`, `/api/policy`, `/api/policy/reload`, `/api/health`, `/api/proactive/status`, `/api/proactive/telemetry`, `/api/proactive/decide`). *Lưu ý:* [`telemetry_exporter.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdn/telemetry_exporter.py#L42) cũng có server stub `:7070/metrics` khi chạy độc lập nếu cổng chưa bị chiếm. | [`sdwan_controller.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py#L64) |
| **`9091`** | TCP | Prometheus Server | Thu thập & lưu trữ time-series metrics từ các exporter (scrape mỗi `10s`) | [`telemetry_config.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/telemetry_config.yaml#L9) · [`qos.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/qos.yaml#L56) |
| **`9100`** | TCP | Node Exporter | Xuất `process_resident_memory_bytes`, `process_virtual_memory_bytes` dự phòng cho hệ thống | [`telemetry_exporter.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdn/telemetry_exporter.py#L41) · [`telemetry_config.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/telemetry_config.yaml#L14) |
| **`9302`** | TCP | Faucet REST / Prometheus Exporter | Xuất `faucet_cpu_seconds_total`, memory bytes và API điều khiển port/flow cho `FlowManager` & PPO `inference.py` | [`faucet_controller.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdn/faucet_controller.py#L14) · [`flow_manager.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdn/flow_manager.py#L9) |
| **`9303`** | TCP | Gauge OpenFlow Exporter | Xuất `of_datapath_connected`, `of_messages_sent_total`, `of_errors_total`, `of_datapath_disconnections_total`, `port_status_down_total`, `of_port_status` | [`telemetry_exporter.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdn/telemetry_exporter.py#L40) · [`telemetry_config.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/telemetry_config.yaml#L12) |
| **`5050`** | TCP | NOC Dashboard *(dự kiến)* | Giao diện giám sát NOC Web (`noc/backend/app.py`, trong tài liệu khởi động) | [`READMEe.md`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/READMEe.md#L91) |
| **`161`, `162`** | UDP | SNMP / SNMP Trap | Được khai báo mở trong rule monitoring `ACL_00_DC_MON` (`dc_mon → 10.0.0.0/8`) | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L126) |

### 5.2. Định danh PBR, Routing Tables & DSCP / `fwmark` (SD-WAN & QoS)
| Thành phần | Giá trị / ID | Ý nghĩa | File tham chiếu |
|---|---|---|---|
| **Linux Routing Tables** | `101` (`MPLS`), `102` (`FIVEG`), `103` (`INET`) | Bảng định tuyến riêng tới DC (`10.100.0.0/16` via `172.16.{10,40,20}.4`) | [`traffic_steerer.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/traffic_steerer.py#L28-L32) |
| **PBR Rule `real_time`** | `fwmark 10` (`0xa`), `pref 100` | Khớp DSCP **`46`** (`0x2e` — VoIP RTP), **`26`** (`0x1a` — VoIP SIP), **`18`** (`0x12` — Database) ở `PREROUTING` & `OUTPUT` | [`traffic_steerer.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/traffic_steerer.py#L37-L41) |
| **PBR Rule `elastic`** | `fwmark 20` (`0x14`), `pref 120` | Khớp DSCP **`10`** (`0x0a` — Web/App AF11) ở `PREROUTING` & `OUTPUT` | [`traffic_steerer.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/traffic_steerer.py#L42-L46) |
| **PBR Rule Best-Effort** | `to 10.100.0.0/16`, `pref 200` | Bắt lưu lượng không đánh dấu (DSCP `0` — Backup/Bulk/CCTV) đi theo đường `elastic`, đứng trước bảng `main` (`32766`) để không bị OSPF `/24` ghi đè | [`traffic_steerer.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/traffic_steerer.py#L247-L250) |
| **QoS DSCP Classes (`qos.yaml`)** | `46` (`voip_rtp`), `26` (`voip_sip`), `18` (`database`), `10` (`web_app`), `16` (`monitoring`), `0` (`bulk_cctv` / `default`) | Nhãn DSCP phân lớp hàng đợi HTB (`1:10` VoIP 30%, `1:20` DB 30%, `1:30` Web 25%, `1:40` Mgmt 10%, `1:50` Bulk 5%) | [`qos.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/qos.yaml#L15-L78) |

### 5.3. Ports Phân Loại Lưu Lượng trong `FlowClassifier` (Proactive LSTM)
| Nhóm luồng (`flow_type`) | Ports (`dst_port`) | Dịch vụ / Giao thức tương ứng | File tham chiếu |
|---|---|---|---|
| **`real_time`** *(Priority 1)* | **`5060`, `5061`** | SIP (VoIP signaling) | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L28-L35) |
| **`real_time`** *(Priority 1)* | **`1720`** | H.323 | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L30) |
| **`real_time`** *(Priority 1)* | **`5004`, `5005`** | RTP media (even/odd) | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L31) |
| **`real_time`** *(Priority 1)* | **`3478`, `3479`, `5349`** | STUN / TURN (WebRTC) | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L32) |
| **`real_time`** *(Priority 1)* | **`8554`**, **`1935`** | RTSP (video streaming), RTMP (live streaming) | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L33-L34) |
| **`elastic`** *(Priority 2, preemptive offload)* | **`20`, `21`** | FTP (data / control) | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L39) |
| **`elastic`** *(Priority 2)* | **`22`** | SCP / SFTP | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L40) |
| **`elastic`** *(Priority 2)* | **`139`, `445`** | SMB / CIFS (Windows file share) | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L41) |
| **`elastic`** *(Priority 2)* | **`873`**, **`2049`** | rsync, NFS | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L42-L45) |
| **`elastic`** *(Priority 2)* | **`443`**, **`8080`**, **`8443`** | HTTPS Cloud Backup / Backup APIs | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L43-L44) |
| **`elastic`** *(Priority 2)* | **`9100`** | Custom backup port trong `ELASTIC_DST_PORTS` *(lưu ý: cũng trùng port Node Exporter ở tầng monitoring)* | [`flow_classifier.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py#L46) |

### 5.4. Ports Dịch Vụ Doanh Nghiệp, Data Center, ACL & Kiểm Thử Tải
| Port | Giao thức | Dịch vụ / Ứng dụng | Host / Vùng mạng | File tham chiếu |
|---:|:---:|---|---|---|
| **`80`** | TCP | HTTP Web Server & HAProxy Frontend | `DC_WEB01` (`10.100.10.11`), `DC_WEB02` (`10.100.10.12`), VIP `10.100.10.10` (`DC_APP01`) | [`configure_haproxy.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/scripts/configure_haproxy.py#L50-L60) · [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L136) |
| **`443`** | TCP | HTTPS Web | `user` / `wifi` → `dc_web` | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L136-L154) |
| **`8080`, `8443`** | TCP | Application Server HTTP/HTTPS | `user` / `dc_web` → `dc_app` | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L145-L164) |
| **`8404`** | TCP | HAProxy Stats Dashboard | `10.100.10.10:8404/stats` trên `DC_APP01` | [`configure_haproxy.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/scripts/configure_haproxy.py#L30-L66) |
| **`3306`, `5432`, `27017`, `6379`** | TCP | MySQL, PostgreSQL, MongoDB, Redis | `dc_app → dc_db` (`10.100.30.0/24`); chặn `user → dc_db` (`ACL_14`) | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L173-L261) · [`qos.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/qos.yaml#L38) |
| **`53`** | TCP/UDP | DNS (`dnsmasq`) | `DC_DNS01` (`10.100.40.11`) | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L182) · [`services.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/services.yaml#L14) |
| **`67`, `68`** | UDP | DHCP Server & Relay | `DC_DHCP01` (`10.100.40.12`), `DC_DHCP02` (`10.100.40.13`) | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L182) · [`services.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/services.yaml#L12-L28) |
| **`123`** | UDP | NTP (`chronyd`) | `DC_MGMT01` (`10.100.60.11`) | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L182) · [`services.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/services.yaml#L15) |
| **`5060`, `5061`** | TCP/UDP | VoIP SIP Registrar / Signaling | `DC_APP01` (`10.100.20.11:5060`) | [`configure_asterisk.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/scripts/configure_asterisk.py#L35-L45) · [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L192) |
| **`10000–20000`** | UDP | VoIP RTP Media Stream | `voice → dc_app` (fallback Python Echo server bind `:10000`) | [`configure_asterisk.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/scripts/configure_asterisk.py#L61) · [`qos.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/qos.yaml#L22) · [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L201) |
| **`554`, `8554`, `1935`** | TCP/UDP | CCTV Video Streaming (RTSP / RTMP) | `cctv → dc_mon` (`ACL_09`) | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L211) |
| **`22`, `3389`, `139`, `445`** | TCP/UDP | SSH, RDP, SMB (Inter-site User Traffic) | `user ↔ user` (`ACL_15`) | [`acl_rules.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/acl_rules.yaml#L273) |
| **`5201`** | TCP/UDP | `iperf3` Server (chỉ dùng khi test tải chủ động) | Khi bật `iperf3 -s` thủ công | [`wan_prober.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/probes/wan_prober.py#L349) |

### 1. Kiến trúc luồng Live hiện tại của hệ thống
```text
Mininet (BL_GW, NT_DIST01, HCM_DIST01, DC_SP_GW)
  ├── PathMonitor (ICMP latency/loss/jitter)
  └── PassiveMultiMetricScraper (sysfs tx/rx + ping)
        │
        ▼
SDWANController (:7070) ──► ProactiveEngine
  │                           ├── BandwidthPredictor (LSTM W=12, H=2, F=4)
  │                           ├── AdmissionControlManager (NT3: cờ >85% / <70%)
  │                           ├── HoldDownTimer (NT2: khóa 60s/30s, emergency loss >30%)
  │                           └── FlowClassifier (NT1: real_time vs elastic)
  ▼
TrafficSteerer (DSCP → fwmark 10/20 + ip rule tables 101=MPLS, 102=FIVEG, 103=INET)
```

---

### 2. Tổng hợp: ĐÃ ĐỦ GÌ — ĐANG THIẾU / LỖI GÌ — CẦN GÌ

#### A. Những gì ĐÃ ĐỦ (Đã có sẵn & chạy được)
- **Kiến trúc & pipeline LSTM Multivariate:** `BandwidthLSTM_Torch` (2 lớp LSTM 64 units + Dense 32 + Dense 1, `W=12`, `H=2`, `n_features=4`: `utilization, jitter_ms, loss_pct, delay_ms`) và `MultiChannelPreprocessor` (MAD → KNN → MinMax → Window) đã hoàn chỉnh tại [lstm_model.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/lstm_model.py) và [preprocessing.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/preprocessing.py).
- **Model & Scaler cho `mpls` và `inet`:** Kiểm tra trực tiếp trên đĩa cho thấy đã lưu đúng chuẩn `window_size=12, n_features=4`:
  - [lstm_mpls.pt](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_mpls.pt): `MAPE=4.77%`, `RMSE=0.0428`, `R²=0.9520`.
  - [lstm_inet.pt](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_inet.pt): `MAPE=5.71%`, `RMSE=0.0548`, `R²=0.9234`.
- **Bộ điều phối 3 nguyên tắc:** [proactive_engine.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/proactive_engine.py), [admission_control.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/admission_control.py), [dampening_manager.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/dampening_manager.py), [flow_classifier.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/flow_classifier.py).
- **Khung tích hợp vào Controller & Topology:** [enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/topology/enterprise_topo.py#L266-L276) đã tự khởi động `SDWANController` ở `phase >= 10`; [sdwan_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py) đã có REST API `/api/proactive/{status,telemetry,decide}`; [traffic_steerer.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/traffic_steerer.py) đã có `steer_by_dscp()` dùng `fwmark` + `mnexec`.
- **Kiểm thử giả lập (Standalone):** Chạy `pytest` trên [test_sdwan_proactive_integration.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/test_sdwan_proactive_integration.py) và `ai_engine/proactive/tests/` đạt **58/58 PASSED** (trên `FakeGW`/`FakePathMonitor`).

---

#### B. Những gì ĐANG THIẾU / ĐANG LỖI (Chặn chạy live chính xác)

1. **[LỖI NGHIÊM TRỌNG] Double-normalization trong `BandwidthPredictor`:**
   - Trong [scaler_mpls.pkl](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/scaler_mpls.pkl), [scaler_5g.pkl](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/scaler_5g.pkl), [scaler_inet.pkl](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/scaler_inet.pkl), `MultiChannelPreprocessor` được fit trên **giá trị thô** (ví dụ `mpls`: `min=[0.236, 0.5, 0.0, 7.005]`, `max=[0.976, 18.508, 0.757, 95.517]`).
   - Nhưng [`push_telemetry_multivariate()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/bandwidth_predictor.py#L280-L299) lại chia `jitter_ms / 100.0`, `loss_pct / 10.0`, `delay_ms / 200.0`, sau đó [`_run_inference()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/bandwidth_predictor.py#L361-L366) gọi tiếp `scaler.transform(window_2d, clip_bounds=True)`. Kết quả là 3 kênh `jitter/loss/delay` bị kéo xuống dưới `min` của scaler và bị kẹp về `0.0` khi suy luận live.

2. **[LỖI MODEL 5G] Checkpoint `lstm_5g.pt` & `scaler_5g.pkl` trên đĩa chưa đạt chuẩn live:**
   - Kiểm tra thực tế [lstm_5g.pt](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_5g.pt) cho thấy checkpoint hiện tại có **`R² = -1.6377`**, `RMSE = 0.1476`, `MAPE = 10.87%` (khác với số ghi trong `log4.md`).
   - Quan trọng hơn: `scaler_5g.pkl` có `max[0] = 0.397915` (~39.8% utilization) do MAD kẹp ngưỡng trên tập train, trong khi [wan_5g.csv](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/wan_5g.csv) đạt tới `0.7324`. Với `clip_bounds=True`, mọi mức tải 5G từ `40%–100%` đều bị kẹp thành `1.0` (~39.8%) → model khó dự báo vượt `PRE_CONGESTION_FLAG_THRESHOLD = 0.85` khi nghẽn thật.

3. **[LỖI LOGIC] 5 lỗi trong `SDWANController` & `BandwidthPredictor` khi chạy live:**
   - **Crash ở chế độ standalone (`mininet_gws=None`):** Biến `multivariate_telemetry` chỉ được gán trong nhánh `if self.mininet_gws:` tại [sdwan_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py#L307-L362), nên chạy `SDWANController` không có Mininet sẽ bị `UnboundLocalError`.
   - **Bỏ qua telemetry khi tải = 0 & thiếu site NT/HCM:** Điều kiện [`if metrics.get('utilization', 0) > 0:`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py#L339) bỏ sót mẫu lúc mạng rảnh; đồng thời `PassiveMultiMetricScraper` chỉ đọc trên `probe_site` (`BL`), không cộng gộp tải từ `NT` và `HCM` như `PassiveBandwidthScraper.sample_gws()`.
   - **Lệch thang thời gian (Timebase mismatch):** Controller chạy `_control_loop` mỗi `5.0s` và gọi [`force_lstm_predict()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py#L375) mỗi 5s (trong khi `_lstm_loop` cũng chạy mỗi 10s), nhưng model LSTM được train ở độ phân giải **`10s/bước`** (`W=12` = 120s, `H=2` = 20s).
   - **Ping trùng lặp & thiếu lock:** `PassiveMultiMetricScraper.scrape()` chạy `ping` đồng bộ cho 3 đường trong `_control_loop` (trùng với `PathMonitor`), và fallback `host.cmd()` trong [wan_prober.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/probes/wan_prober.py#L611) không giữ `probe_lock` (`_gw_locks`).
   - **Warmup giả bằng số 0:** [`_init_path()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/bandwidth_predictor.py#L246-L250) điền sẵn 12 vector `0.0` vào `deque`, khiến 11 bước đầu tiên sau khi khởi động chạy suy luận trên chuỗi độn số 0 thay vì đợi đủ dữ liệu thật.

4. **[THIẾU CẤU HÌNH HẠ TẦNG MININET LIVE]:**
   - **WAN rate/delay/loss chưa bật:** [`_apply_netem()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/topology/wan/wan_topo.py#L204-L208) đang bị comment out, nên các đường WAN chưa bị giới hạn `100/200/100 Mbps` khi test nghẽn thực.
   - **QoS DSCP chưa tự bật & xung đột `iptables`:** `enterprise_topo.py` chưa gọi `configure_all_qos()` ([configure_qos.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/scripts/configure_qos.py#L40-L41)). Đặc biệt `_apply_dscp_marking()` có lệnh `iptables -t mangle -F OUTPUT`, nếu chạy sau `SDWANController.start()` sẽ xóa mất rule `fwmark` ở chain `OUTPUT` của `TrafficSteerer`.
   - **Phase checks lạc hậu:** [check_phase9.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/phase_checks/check_phase9.py#L54) và [check_phase10.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/phase_checks/check_phase10.py#L62) vẫn kiểm tra 5 đường WAN (`VPN`, `LTE`), chưa cập nhật về 3 đường (`MPLS`, `FIVEG`, `INET`).

5. **[THIẾU OBSERVABILITY & DASHBOARD LIVE]:**
   - `dashboard/` ([App.tsx](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/dashboard/src/App.tsx#L105-L123), [WanMonitorPanel.tsx](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/dashboard/src/components/WanMonitorPanel.tsx)) đang giả lập số liệu bằng `Math.random()`, chưa gọi REST API `:7070` của `SDWANController`; `noc/backend/` hiện chưa có code bridge.
   - Chưa có logger đối chiếu `predicted_util(t)` với `actual_util(t + 20s)` khi chạy live trên Mininet. *(Ngoài ra, nếu chạy song song nhánh Reactive PPO tại [inference.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/inference.py), repo hiện vẫn thiếu `ai_engine/online/action_executor.py` theo ghi nhận trong [nextSession.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/nextSession.md#L40)).*

---

#### C. Những gì CẦN CÓ để triển khai Live
- **Hệ điều hành & dịch vụ mạng:** Ubuntu Linux VM (hoặc môi trường Linux có `sudo`, kernel hỗ trợ OVS, `8021q`, `tc netem`, `iptables`, network namespaces) cùng các gói hệ thống trong [requirements.txt](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/requirements.txt#L5-L6): `mininet`, `openvswitch-switch`, `frr`, `keepalived`, `dnsmasq`, `chrony`, `iperf3`, `tcpdump`.
- **Thư viện Python:** `torch` (CPU), `numpy`, `pandas`, `scikit-learn`, `joblib`, `pyyaml`, `flask`, `requests`, `pytest`.
- **Cấu hình & Artifacts đồng bộ:** [wan_paths.yaml](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/wan_paths.yaml), [qos.yaml](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/qos.yaml), và 3 cặp `(lstm_{mpls,5g,inet}.pt, scaler_{mpls,5g,inet}.pkl)` đã kiểm tra `R² > 0.70` và dải `utilization` phủ tới vùng nghẽn `> 0.85`.

---

### 3. Plan triển khai LSTM vào mô hình Live (5 Giai đoạn)

#### Giai đoạn 1: Vá lỗi Pipeline Inference & Retrain `5g` (Trên máy Dev)
1. **Sửa `push_telemetry_multivariate()`** trong [bandwidth_predictor.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/bandwidth_predictor.py#L280-L299): bỏ chia tay `/100.0`, `/10.0`, `/200.0`, đẩy trực tiếp vector thô `[utilization, jitter_ms, loss_pct, delay_ms]` để `MultiChannelPreprocessor.transform()` chuẩn hóa nhất quán với lúc train.
2. **Sửa cơ chế Warmup Window** trong `BandwidthPredictor._init_path()`: khởi tạo `deque(maxlen=self.window_size)` rỗng (hoặc đánh dấu đủ `window_size` mẫu thật mới chạy LSTM, trước đó trả fallback trung bình các mẫu hiện có).
3. **Xử lý & train lại `lstm_5g.pt` + `scaler_5g.pkl`:**
   - Kiểm tra nguyên nhân `R² = -1.6377` và `max[0] = 0.3979` (do MAD kẹp mất vùng tải cao của `5g`).
   - Điều chỉnh `mad_n` (hoặc giữ nguyên dải `utilization` `[0, 1]` cho cột 0, hoặc bổ sung dữ liệu nghẽn `5g` 50–95%) để `scaler_5g.pkl` phủ được ngưỡng `> 0.85` và `lstm_5g.pt` đạt `MAPE < 15%`, `RMSE < 0.15`, `R² > 0.70`.
4. **Cập nhật unit test:** bổ sung test kiểm chứng `push_telemetry_multivariate()` không bị double-scale và test cảnh báo `PRE-CONGESTION` trên cả 3 model thật `mpls`, `5g`, `inet`.

#### Giai đoạn 2: Chuẩn hóa vòng lặp Live trong `SDWANController`
1. Khởi tạo `multivariate_telemetry = {}` trước `if self.mininet_gws:` trong `_run_control_step()` để hết lỗi `UnboundLocalError` khi chạy standalone.
2. **Đồng bộ chu kỳ lấy mẫu về 10s** (`control_interval = 10.0` hoặc chỉ đẩy telemetry + predict vào `ProactiveEngine` mỗi `10s`) và bỏ gọi trùng giữa `_lstm_loop` với `force_lstm_predict()`.
3. **Sửa logic scrape telemetry:**
   - Tính `utilization` bằng tổng lưu lượng 3 site (`BL`, `NT`, `HCM`) qua `/proc/<pid>/net/dev` (zero-pty), vẫn đẩy mẫu khi `utilization == 0.0` miễn path `UP`.
   - Tái sử dụng `latency_ms`, `jitter_ms`, `loss_pct` từ `PathMonitor` hoặc truyền `host_lock` vào `PassiveMultiMetricScraper` để tránh xung đột `pty`.
4. Thêm log JSONL (ví dụ `data/logs/lstm_live_predictions.jsonl`) ghi `(timestamp, path, actual_util, pred_util_t+20s, pre_congestion_flag, action)` để đánh giá live.

#### Giai đoạn 3: Chuẩn bị Mininet Topology, QoS & Phase Checks (Trên Linux VM)
1. Bật lại `_apply_netem()` trong [wan_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/topology/wan/wan_topo.py#L204-L208) nếu chạy test nghẽn băng thông thực (để `MPLS=100M`, `FIVEG=200M`, `INET=100M` đúng với `capacity_mbps`).
2. Xử lý thứ tự `configure_all_qos()`: tích hợp tùy chọn `--enable-qos` vào `enterprise_topo.py` **trước** `SDWANController.start()`, hoặc sửa `scripts/configure_qos.py` không flush `OUTPUT` để tránh xóa rule `fwmark` của `TrafficSteerer`.
3. Cập nhật `check_phase9.py` và `check_phase10.py` về đúng 3 đường (`MPLS`, `FIVEG`, `INET`) và chạy xác nhận xanh trên Linux VM.

#### Giai đoạn 4: Kiểm thử End-to-End trên Mininet Live
1. Chạy `sudo python3 topology/enterprise_topo.py --phase 14` (hoặc `--phase 10`), kiểm tra `GET http://127.0.0.1:7070/api/proactive/status` xác nhận `mock_mode: false`, cả 3 model load `W=12, F=4`.
2. **Kịch bản 1 (Warmup & Steady-state):** Đợi 12 chu kỳ (120s) để window đầy dữ liệu thật; kiểm tra VoIP (`DSCP 46`) đi `MPLS` (`table 101`), Elastic/BE đi `INET` (`table 103`).
3. **Kịch bản 2 (Tắc nghẽn thật bằng `iperf3` hoặc bơm tải >85%):** Tạo tải `> 85 Mbps` trên `MPLS` → kiểm tra LSTM dự báo `pred_util > 0.85`, cắm cờ `PRE-CONGESTION`, `SDWANController` phát `PROACTIVE_STEER` chuyển VoIP sang `FIVEG` (`table 102`) và giữ Hold-down 60s.
4. **Kịch bản 3 (Failover & Emergency):** `BL_GW ip link set blgw_mpls_g down` và tiêm `loss > 30%` bằng `tc netem` → kiểm tra mở khóa Hold-down tức thì và chuyển đường.

#### Giai đoạn 5: Kết nối Dashboard & Vận hành song song PPO (Tùy chọn hoàn thiện)
1. Nối `dashboard/` với REST API `:7070` (bật CORS trên `SDWANController` hoặc thêm adapter ở `noc/backend/`) để thay dữ liệu giả lập bằng metric live, cập nhật giao diện về 3 đường WAN + biểu đồ `actual vs predicted` của LSTM.
2. Nếu chạy song song Reactive PPO (`ai_engine/ppo_agent/inference.py`), bổ sung `ai_engine/online/action_executor.py` để PPO chỉ xử lý lỗi OpenFlow L2/switch (Faucet `:9302/:9303`) còn LSTM xử lý điều hướng L3 WAN (`SDWANController :7070`), tránh giẫm chân lên nhau.

---

Nếu bạn muốn, tôi có thể bắt đầu ngay từ **Giai đoạn 1 & Giai đoạn 2** (sửa `bandwidth_predictor.py`, `sdwan_controller.py`, `wan_prober.py`, kiểm tra & train lại `lstm_5g.pt`, và chạy lại bộ test).
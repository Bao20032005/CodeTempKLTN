# HƯỚNG DẪN BÀN GIAO CHO SESSION TIẾP THEO (NEXT SESSION)

**Cập nhật:** 05/12/2026  
**Tài liệu liên quan:** [`log3.md`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/log3.md) (chi tiết thay đổi gần nhất) · [`roadmap.md`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/roadmap.md) (tiến độ tổng thể) · [`KeHoachTamThoi/bao_cao_co_che_tien_phat.md`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/KeHoachTamThoi/bao_cao_co_che_tien_phat.md) (v6.0)

---

## 1. Quy Tắc Kiến Trúc Đã Chốt (Bắt Buộc Nắm Trước Khi Code)

1. **Cơ chế Tiền phát (Proactive Self-Healing):**
   - Dùng **100% Pure-LSTM + Transfer Learning** (*IEEE Access 2022*, DOI: `10.1109/ACCESS.2022.3199372`) kết hợp **3 nguyên tắc phân quyền**: `AdmissionControlManager` (NT3) → `HoldDownTimer` (NT2) → `FlowClassifier` (NT1).
   - **KHÔNG** dùng Decision Tree và **KHÔNG** dùng Holt-Winters / QoE Regression.

2. **Cơ chế Hậu phát (Reactive Self-Healing — PPO):**
   - Mô hình dùng thực tế được **train hoàn toàn từ CSV** (`data/sdn_telemetry_dataset.csv`, 100k steps → [`data/models/ppo_sdn_base_model.zip`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/models/ppo_sdn_base_model.zip) + [`data/models/scaler.joblib`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/models/scaler.joblib), Bảng 8: **7/7 PASS**).
   - **KHÔNG có train online cho PPO.** Chạy thực tế bằng suy luận deterministic qua [`ai_engine/ppo_agent/inference.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/inference.py).

3. **Chỉ sử dụng 3 đường WAN:**
   - Kích hoạt đúng 3 đường: **`MPLS`** (`mpls`, `100 Mbps`), **`FIVEG`** (`5g`, `200 Mbps`), **`INET`** (`inet`, `100 Mbps`).
   - Hai đường **`VPN`** (`vpn`) và **`LTE`** (`lte`) đã loại bỏ/comment out; bộ model LSTM mặc định tại `data/proactive/models/` gồm [`lstm_mpls.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_mpls.pt) (`6.20%` MAPE), [`lstm_5g.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_5g.pt) (`19.19%`), [`lstm_inet.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_inet.pt) (`7.39%`) + bản TL [`lstm_5g_tl.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_5g_tl.pt) (`19.36%`).

4. **Phương án Steer đã chốt:**
   - Dùng **Policy-Based Routing (PBR) theo DSCP** (`steering_mode='pbr'` mặc định trong `SDWANController`): `TrafficSteerer.steer_by_dscp()` dùng các bảng riêng `101=MPLS`, `102=FIVEG`, `103=INET` và `ip rule tos` (`0xb8` VoIP RTP, `0x68` SIP, `0x48` DB, `0x28` Web) + cập nhật bảng `main` cho Best-Effort (`elastic`).

5. **Giữ đường truyền WAN sạch khi đo:**
   - Đọc băng thông thụ động qua [`PassiveBandwidthScraper`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/probes/wan_prober.py#L377-L435) (`tx_bytes`/`rx_bytes` trên sysfs), không bật `iperf3` thăm dò nền.

---

## 2. Trạng Thái Hiện Tại Tóm Tắt

- **Phân hệ Tiền phát (Pure-LSTM + TL + SD-WAN Closed-Loop):**
  - Đã train lại LSTM chỉ với 3 đường WAN (`mpls`, `5g`, `inet`) bằng pipeline MAD + KNN + Min-Max (`preset=sdwan`, `W=6`, `H=2`).
  - Đã tích hợp `ProactiveEngine` vào [`controller/sdwan/sdwan_controller.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py), đồng bộ `capacity_mbps` từ [`config/wan_paths.yaml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/wan_paths.yaml), bổ sung REST API `/api/proactive/*` (có fallback stdlib khi thiếu Flask), DSCP PBR và `PassiveBandwidthScraper`.
  - Kiểm chứng standalone: **56/56 PASSED** ([`tests/test_sdwan_proactive_integration.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/test_sdwan_proactive_integration.py) + `ai_engine/proactive/tests/`, chạy với `PYTHONUTF8=0`).
  - **Còn lại:** Kiểm thử live trên Mininet Ubuntu/Linux & cập nhật `check_phase9.py` / `check_phase10.py` về 3 đường WAN; bổ sung `test_transfer_learning.py` ablation (TODO P1).

- **Phân hệ Hậu phát (PPO — Reactive): `≈ 73%`**
  - Model CSV 100k (`ppo_sdn_base_model.zip`, Bảng 8: 7/7 PASS) và **60/60 unit tests** đã xong.
  - **Còn lại:** Khôi phục `ActionExecutor` cho [`ai_engine/ppo_agent/inference.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/inference.py) (`ai_engine/online/action_executor.py` hiện chưa có), chạy live với Faucet và chạy Transfer Learning Linear / Fat-tree ([`ai_engine/ppo_agent/transfer_learning.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/transfer_learning.py)).

---

## 3. Hướng Dẫn Chạy Tích Hợp Trên Mininet Thực (Linux / Ubuntu VM)

> **Lưu ý trước khi chạy Mininet:**
> - [`topology/wan/wan_topo.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/topology/wan/wan_topo.py#L204-L208) hiện đang comment `_apply_netem(...)` để giữ đường truyền sạch khi đo; nếu muốn kiểm thử delay/loss/rate mô phỏng của `MPLS/FIVEG/INET` hãy mở lại 2 dòng đó.
> - [`topology/enterprise_topo.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/topology/enterprise_topo.py#L245-L248) tự động khởi động `SDWANController(gw_nodes, probe_interval=10.0, api_port=7070)` ở `phase >= 10` (mặc định đã bật `enable_proactive=True`, `steering_mode='pbr'`), nhưng **chưa tự gọi** [`configure_all_qos()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/scripts/configure_qos.py#L196) để gán `iptables -t mangle` DSCP marking cho traffic thật.

### Bước 1 — Kiểm tra môi trường & chạy unit tests trên máy Linux
```bash
cd /path/to/wwsl/src
python3 -m pytest tests/test_sdwan_proactive_integration.py ai_engine/proactive/tests/ -v
```
Đảm bảo có các gói `pyyaml`, `numpy`, `torch`, `scikit-learn`, `flask` (nếu chưa có `flask`, controller vẫn tự fallback sang `ThreadingHTTPServer`).

### Bước 2 — Khởi động Mininet Enterprise Topology + SD-WAN Controller + Faucet
```bash
# Chạy đến Phase 10 (chỉ SD-WAN + WAN 3 đường, chưa cần Faucet) hoặc Phase 14 (đầy đủ cả Faucet SDN):
sudo python3 topology/enterprise_topo.py --phase 14
```
Sau khi vào dấu nhắc `mininet>`, mở thêm terminal thứ 2 trên host Linux để theo dõi REST API (`:7070`):
```bash
# Kiểm tra trạng thái 3 đường WAN (MPLS, FIVEG, INET):
curl -s http://127.0.0.1:7070/api/status | python3 -m json.tool

# Kiểm tra trạng thái ProactiveEngine (LSTM predictions, PRE-CONGESTION flags, PBR paths):
curl -s http://127.0.0.1:7070/api/proactive/status | python3 -m json.tool
```

### Bước 3 — Kích hoạt DSCP marking (tùy chọn, hoặc dùng gói đánh dấu TOS trực tiếp) & kiểm tra bảng PBR trên GW
Trong `mininet>` CLI, kiểm tra `ip rule` và bảng định tuyến riêng (`101=MPLS`, `102=FIVEG`, `103=INET`) trên `BL_GW`:
```text
mininet> BL_GW ip rule show
mininet> BL_GW ip route show table 101
mininet> BL_GW ip route show table 102
mininet> BL_GW ip route show table 103
mininet> BL_GW ip route show
```
Nếu chưa chạy `configure_all_qos()`, bạn vẫn có thể test phân tách luồng DSCP PBR trực tiếp từ `BL_GW` (hoặc host tại Bảo Lộc tới `DC_SRV01` `10.100.10.11`):
- Luồng **VoIP (`DSCP 46` → `fwmark 10`, `pref 100`)** phải đi theo đường ưu tiên (`table 101` MPLS hoặc `table 102` FIVEG):
  ```text
  mininet> BL_GW ip route get 10.100.10.11 mark 10
  mininet> BL_GW iptables -t mangle -L -v -n
  ```
- Luồng **Best-Effort / Elastic (`pref 200`)** phải đi theo đường elastic (`table 103` INET hoặc `table 102` FIVEG):
  ```text
  mininet> BL_GW ip route get 10.100.10.11
  ```

### Bước 4 — Kiểm chứng 3 kịch bản trên Mininet live
1. **Kịch bản Tiền phát (Proactive Pre-Congestion → Tách luồng DSCP PBR):**
   - Cách A (bơm telemetry trực tiếp qua REST API để kích hoạt `PRE-CONGESTION` trên `MPLS` sạch, không gây nhiễu tải nền):
     ```bash
     for i in $(seq 1 6); do
       curl -s -X POST http://127.0.0.1:7070/api/proactive/telemetry \
         -H "Content-Type: application/json" \
         -d '{"telemetry": {"MPLS": 94.0, "FIVEG": 35.0, "INET": 20.0}, "predict": true}'
       echo ""
     done
     ```
     Chờ `control_interval` (`5s`) rồi kiểm tra `curl -s http://127.0.0.1:7070/api/events?limit=10` và `BL_GW ip route get 10.100.10.11 tos 0xb8`: VoIP (`tos 0xb8`) sẽ tự bẻ sang `FIVEG` (`table 102`, `via 172.16.40.4`), trong khi Backup/BE giữ ở `INET`.
   - Cách B (tạo tải thật bằng `iperf3` giữa client tại BL/NT và server tại DC): `PassiveBandwidthScraper` sẽ đo delta `tx_bytes`/`rx_bytes` trên `blgw_mpls_g`/`ntd1_mpls_g`/`hcmd_mpls_g` mỗi chu kỳ `5s` và tự đẩy vào LSTM.
2. **Kịch bản Reactive Failover (Đứt hẳn đường `MPLS`):**
   ```text
   mininet> BL_GW ip link set blgw_mpls_g down
   ```
   Kiểm tra `/api/events` phải ghi nhận `FAILOVER` và `BL_GW ip route get 10.100.10.11 tos 0xb8` chuyển sang `FIVEG` ngay lập tức; sau đó bật lại:
   ```text
   mininet> BL_GW ip link set blgw_mpls_g up
   ```
3. **Kịch bản Emergency Override (`loss > 30%`):**
   Tiêm mất gói `40%` lên đường đang dùng bằng `tc netem` hoặc qua `/api/proactive/decide` với `"path_loss": {"FIVEG": 45.0}` để xác nhận mở khóa Hold-down tức thì.

---

## 4. Checklist Việc Còn Lại Cho Session Tiếp Theo

1. **Cập nhật & chạy phase checks 3 đường WAN trên Mininet:**
   - Sửa [`tests/phase_checks/check_phase9.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/phase_checks/check_phase9.py) và [`tests/phase_checks/check_phase10.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/tests/phase_checks/check_phase10.py) từ 5 đường (`VPN`, `LTE`) về đúng 3 đường (`MPLS`, `FIVEG`, `INET`), rồi chạy kiểm chứng thực trên Mininet.
   - Bổ sung gọi `configure_all_qos()` (hoặc tùy chọn `--enable-qos`) trong `enterprise_topo.py` nếu muốn `iptables` tự đánh dấu DSCP cho các flow thực tế (`F07`, `F09`, `F10`).
2. **Hoàn thiện kiểm thử ablation Transfer Learning (TODO P1):**
   - Tạo `ai_engine/proactive/tests/test_transfer_learning.py` kiểm chứng ablation 10/100/1000 mẫu (`int → isp` và `mpls → 5g`).
3. **Hoàn thiện Phần Hậu phát (Reactive PPO Live — không train online):**
   - Tạo `ai_engine/online/action_executor.py` (`ActionExecutor` gọi Faucet REST API) cho [`ai_engine/ppo_agent/inference.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/inference.py#L260).
   - Chạy đánh giá live trên Mininet + Faucet (`T_rec`, `PL_proxy`, `OF_error`, `SRR`) và chạy [`ai_engine/ppo_agent/transfer_learning.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/ppo_agent/transfer_learning.py) trên Linear (8 switch) và Fat-tree k=4 (16 switch).
4. **Đồng bộ lại tiến độ thực tế vào [`roadmap.md`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/roadmap.md)** (đặc biệt Mục P6/P7 Tiền phát đã hoàn thành phần code/standalone test) sau khi chạy pass trên Mininet.

---

## 5. Prompt Gợi Ý Để Dán Vào Session / Tài Khoản Antigravity Mới

```text
Đọc `nextSession.md`, `log3.md`, `roadmap.md`, `topology/enterprise_topo.py` và `controller/sdwan/sdwan_controller.py`.
Hệ thống hiện đã chốt dùng 3 đường WAN (MPLS, FIVEG/5G, INET), Proactive dùng 100% Pure-LSTM + Transfer Learning (đã tích hợp Closed-Loop DSCP PBR + /api/proactive/* vào SDWANController, 56/56 tests PASS), PPO dùng model train từ CSV (không train online).
Hãy thực hiện các bước tiếp theo:
1. Cập nhật `tests/phase_checks/check_phase9.py` và `check_phase10.py` từ 5 đường về 3 đường WAN (`MPLS`, `FIVEG`, `INET`), kiểm tra tích hợp `configure_all_qos()` để DSCP PBR hoạt động với lưu lượng thực trên Mininet.
2. Tạo `ai_engine/proactive/tests/test_transfer_learning.py` (ablation 10/100/1000 mẫu).
3. Khôi phục `ai_engine/online/action_executor.py` cho `ai_engine/ppo_agent/inference.py` (chạy deterministic với Faucet REST API, không train online) và viết test kiểm chứng standalone.
```

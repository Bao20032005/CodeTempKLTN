# Kế Hoạch Triển Khai & Kiểm Thử Live Topology: PPO + Pure-LSTM Self-Healing (Phase 14)

## 1. Mục Tiêu & Kiến Trúc Vận Hành Song Song

Kế hoạch này nhằm kiểm chứng khả năng **tự phục hồi (self-healing) đúng thực tế** khi cả hai phân hệ AI chạy **song song trên cùng một phiên Mininet Phase 14** (`topology/enterprise_topo.py --phase=14 --daemon`): hệ thống đang truyền tải lưu lượng thật bình thường thì bất ngờ phát sinh sự cố hạ tầng (không tiêm giả lập qua REST API), tự phát hiện, định vị chính xác đối tượng lỗi và tự khôi phục.

```
                   ┌───────────────────────────────────────────────────────┐
                   │      Mininet Enterprise Topology (Phase 14 Live)      │
                   │  4 Sites (BL, NT, HCM, DC) + 3 WAN (MPLS, 5G, INET)   │
                   │  Traffic thật: VoIP (DSCP 46) + TCP/UDP iperf3 nền    │
                   └──────────────┬────────────────────────┬───────────────┘
                                  │                        │
        ┌─────────────────────────▼──────────┐   ┌─────────▼───────────────────────────┐
        │   TẦNG SD-WAN (Proactive - LSTM)   │   │   TẦNG SDN/OVS (Reactive - PPO)     │
        │ controller/sdwan/sdwan_controller  │   │ controller/sdn/telemetry_exporter   │
        │ • PassiveMultiMetricScraper (10s)  │   │ • :9302 (CPU/RAM) & :9303 (OVS/OF)  │
        │ • PathMonitor (ICMP probe)         │   │ • SDNInference (ai_engine/ppo_agent)│
        │ • Pure-LSTM (W=12, t+20s)          │   │   - Macro: PPO (8D → a_t ∈ {0..3})  │
        │ • NT3 Admission → NT2 Hold-down    │   │   - Micro: ContextMetadataParser    │
        │   → NT1 FlowClassifier             │   │     + ActionExecutor (dp/port/cookie│
        │ • TrafficSteerer (DSCP PBR 101-103)│   │ • Self-heal: ip link / ovs-ofctl/vs │
        └────────────────────────────────────┘   └─────────────────────────────────────┘
```

---

## 2. Các Hạng Mục Mã Nguồn Cần Hoàn Thiện Trước Khi Chạy Live

Qua kiểm tra mã nguồn hiện tại, có **4 lỗ hổng kỹ thuật** cần xử lý để chạy được kịch bản thực tế hoàn chỉnh:

### 2.1. Tạo `ActionExecutor` cho Inference (`ai_engine/ppo_agent/action_executor.py`)
- **Hiện trạng:** [inference.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/ppo_agent/inference.py#L260) đang `from ai_engine.online.action_executor import ActionExecutor`, nhưng `ai_engine/online/` không tồn tại (do đã bỏ hướng train online).
- **Giải pháp:** Tạo mới `ai_engine/ppo_agent/action_executor.py` (thuần inference, không liên quan online training) và cập nhật import trong `inference.py`:
  - **`a = 0 (NO_OP)`**: Không can thiệp hệ thống.
  - **`a = 1 (RESET_PORTS)`**: Đọc `target_dpid` và `target_port` từ `ContextMetadata` (tầng Micro). Thực thi khôi phục giao diện thực tế (`ip link set <sw>-eth<port> up` / `ovs-ofctl -O OpenFlow13 mod-port <sw> <port> up` / `ovs-vsctl set interface ... admin_state=up`). Có fallback quét `/sys/class/net/*-eth*` để tìm cổng đang `DOWN` nếu context thiếu thông tin.
  - **`a = 2 (RESTART_SWITCH)`**: Đọc `disconnected_dpids` / `target_dpid` từ `ContextMetadata`. Kiểm tra và tái lập OVS bridge (`protocols=OpenFlow13`, `fail-mode=standalone`), kiểm tra dịch vụ exporter `:9302/:9303`, và dọn trạng thái reset/disconnect nếu kênh điều khiển đã hồi phục.
  - **`a = 3 (BESPOKE_SELF_HEAL)`**: Đọc `target_dpid` và `error_cookie` từ `ContextMetadata`. Thực thi `ovs-ofctl -O OpenFlow13 del-flows <sw> "cookie=<cookie>/-1"`; nếu không có cookie cụ thể thì quét `ovs-ofctl -O OpenFlow13 dump-flows <sw>` tìm và xóa các flow bất thường (`priority=65535` drop hoặc `output:99999`), đồng thời giải phóng trạng thái lỗi OpenFlow trên switch.
  - **An toàn vận hành:** Giữ cờ `dry_run` để test trước, có **cooldown/anti-repeat guard** ngắn giữa các lần thực thi cùng một lỗi và ghi log chi tiết lệnh shell đã chạy + kết quả xác minh sau sửa.
  - **Nguyên tắc trung thực:** `ActionExecutor` **chỉ** dùng `ContextMetadata` trích xuất từ telemetry (`:9303` / OVS / `/sys/class/net`) — **tuyệt đối không** đọc `fault_log` để gian lận định vị lỗi.

### 2.2. Bổ Sung Nhãn Per-Datapath & Cookie Trong `telemetry_exporter.py`
- **Hiện trạng:** Trong [telemetry_exporter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/telemetry_exporter.py):
  - Metric `of_errors_total` (dòng 323) hiện xuất dạng tổng vô hướng, chưa có `dp_name` và `cookie` → `ContextMetadataParser` chỉ ra `ERR_<val>`, chưa định vị được chính xác switch và cookie flow lỗi.
  - Khi có switch mất kết nối (`/tmp/sdn_disconnections` hoặc OVS bridge offline), `dp_details` (`faucet_dp_status`) ở dòng 243–244 luôn gán `1` cho mọi switch, chưa lật về `0` cho switch bị cô lập.
  - `SWITCHES_DEFAULT` vẫn còn `WAN_LTE` (đã loại bỏ theo kiến trúc 3 đường WAN).
- **Giải pháp:**
  - Cập nhật `get_ovs_metrics()` quét thực tế `ovs-ofctl -O OpenFlow13 dump-flows <sw>` (hoặc nhận biết flow lỗi `drop` priority cao / `output:99999` kèm `cookie`) để xuất thêm dòng có nhãn `of_errors_total{dp_name="<sw>",cookie="<cookie>"}` bên cạnh tổng `of_errors_total`.
  - Cập nhật `dp_details` phản ánh đúng trạng thái `0` cho các switch đang mất kết nối (`faucet_dp_status{dp_name="<sw>"} 0`) để `ContextMetadataParser` trích xuất chính xác `disconnected_dpids`.
  - Đồng bộ danh sách switch theo đúng 3 đường WAN (`WAN_MPLS`, `WAN_FIVEG`, `WAN_INET`) và các switch Phase 14.

### 2.3. Kích Hoạt QoS DSCP Marking Cho Traffic Thật
- **Hiện trạng:** [enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/enterprise_topo.py) chưa tự động gọi `configure_all_qos()` ([configure_qos.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/scripts/configure_qos.py)). Nếu gửi traffic `iperf3` bình thường mà không gắn TOS hoặc bật `iptables -t mangle`, `TrafficSteerer.steer_by_dscp()` (`ip rule tos 0xb8`) sẽ không phân tách được luồng VoIP và Best-Effort trên dataplane.
- **Giải pháp:** Trong luồng khởi chạy live test (hoặc hook tùy chọn ở Phase 14), bật DSCP marking trên 4 gateway (`BL_GW`, `NT_DIST01`, `HCM_DIST01`, `DC_SP_GW`) **và** cấu hình luồng VoIP gửi với `-S 0xb8` (DSCP 46 / EF) để đảm bảo PBR tách luồng thực tế 100%.

### 2.4. Cập Nhật Runner Điều Phối (`tests/run_live_test.py` & Suite Mới)
- **Hiện trạng:** [run_live_test.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/run_live_test.py) đang khởi chạy `--phase=10` (thiếu Phase 14 exporters `:9302/:9303`) và chạy [live_test_lstm.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/live_test_lstm.py) (chỉ test LSTM và giả lập bằng API).
- **Giải pháp:** Xây dựng suite kiểm thử mới `tests/live_test_e2e_self_healing.py` và hỗ trợ chạy qua `tests/run_live_test.py --mode e2e` với `--phase=14 --daemon`.

---

## 3. Kịch Bản Kiểm Thử Thực Tế ("Bình Thường → Đột Ngột Lỗi → Self-Healing")

### Tổng thời lượng dự kiến: ~10–12 phút cho 1 phiên chạy toàn diện

| Giai đoạn | Thời gian (ước tính) | Trạng thái mạng & Tác nhân | Hành vi kỳ vọng & Tiêu chí kiểm chứng |
| :--- | :---: | :--- | :--- |
| **Giai đoạn 0: Khởi tạo & Hội tụ** | `0s – 45s` | Cleanup (`mn -c`, veth, OVS) → Start `enterprise_topo.py --phase=14 --daemon` → Đợi OSPF hội tụ & kiểm tra `:7070`, `:9302`, `:9303` → Bật DSCP marking. | 3 WAN path (`MPLS`, `FIVEG`, `INET`) đều `UP`; exporter trả về đầy đủ metrics OVS. |
| **Giai đoạn 1: Hoạt động Bình thường & Warm-up LSTM** | `45s – 185s` *(~140s)* | • **VoIP thật:** `BL_ADM01 → DC_SRV01` (`iperf3 -u -b 2M -S 0xb8 -p 5060` + `ping` nền đo RTT/loss mỗi 1s).<br>• **Elastic TCP nền:** `BL_USER01 → DC_WEB01` (`iperf3` TCP ~15–25 Mbps).<br>• **PPO Agent (`--no-dry-run`)** chạy liên tục chu kỳ 10s.<br>• **LSTM (`W=12`, 10s/bước)** tích lũy đủ 12 mẫu thực tế. | • PPO xuất liên tục `a=0 (NO_OP)` (`>= 95%`, không chữa nhầm).<br>• VoIP đi đường `MPLS` (`RTT ~40ms <= 50ms`, `loss < 1%`).<br>• Elastic đi đường `INET`. |
| **Giai đoạn 2: Nghẽn WAN Bất Ngờ (LSTM Proactive Steer)** | `~185s – 275s` *(có jitter ngẫu nhiên ±10s)* | Tiêm tải thật + nghẽn trên `WAN_MPLS` (tăng tải `iperf3` đa luồng đẩy utilization `MPLS` > 85% kèm `tc netem` tăng delay/jitter dần). **Không** gọi API `/api/proactive/telemetry`. | • `PassiveMultiMetricScraper` ghi nhận utilization tăng thật.<br>• LSTM dự đoán vượt ngưỡng và bật `PRE-CONGESTION` trên `MPLS`.<br>• `SDWANController` chủ động steer VoIP `MPLS → FIVEG` (PBR table `102`), giữ VoIP ổn định; Hold-down 60s khóa chống flapping. |
| **Giai đoạn 3: Đứt / Suy hao Nặng WAN Đang Dùng (Reactive + Emergency Override)** | `~275s – 345s` *(trong hoặc ngay sau Hold-down)* | Đang chạy ổn trên `FIVEG` thì bất ngờ gây `loss 45%` qua `tc netem` trên `WAN_FIVEG` (hoặc `ip link set blgw_5g_g down`). Sau 30s thì khôi phục `MPLS` và `FIVEG`. | • `PathMonitor` phát hiện `loss > 30%` / `DOWN`.<br>• Emergency Override mở khóa Hold-down ngay lập tức và bẻ VoIP sang đường thay thế khả dụng (`INET` hoặc `MPLS`). |
| **Giai đoạn 4: Sự Cố Cổng Switch (`PORT_FAULT` → PPO `RESET_PORTS`)** | `~360s – 420s` | Trong lúc traffic qua `BL_SW` / `NT_CORE` chạy bình thường, bất ngờ hạ 1 cổng truy cập/trung chuyển thật bằng `ip link set <sw>-eth<p> down`. | • `:9303` ghi nhận `pdown >= 1` và `of_port_status{dp_name,port}=0`.<br>• PPO đổi từ `NO_OP` sang `a=1 (RESET_PORTS)` trong 1–2 chu kỳ (10–20s).<br>• `ActionExecutor` bật đúng cổng đó lên → traffic thông lại, `pdown=0`, PPO về `NO_OP`. |
| **Giai đoạn 5: Xung Đột Bảng Luồng (`FLOW_ERROR` → PPO `BESPOKE_SELF_HEAL`)** | `~440s – 510s` | Tiêm flow rule độc hại bằng `ovs-ofctl -O OpenFlow13 add-flow` (`priority=65535,actions=drop` + `output:99999`, `cookie=0xdeadbeef`) trên `NT_CORE` hoặc `BL_SW`. | • Traffic qua switch bị gián đoạn, `ferr` & `ccpu` tăng.<br>• PPO chọn `a=3 (BESPOKE_SELF_HEAL)`.<br>• `ActionExecutor` tìm đúng `dp_name` + `cookie=0xdeadbeef` và chạy `del-flows` → thông tuyến trở lại, PPO về `NO_OP`. |
| **Giai đoạn 6: Mất Kết Nối Datapath (`FAUCET_RELOAD` → PPO `RESTART_SWITCH`)** | `~530s – 600s` | Ngắt kênh điều khiển / kích hoạt `FaucetReloadScenario` trên switch mục tiêu. | • `fconn` giảm, `fdisc` tăng, `faucet_dp_status == 0`.<br>• PPO chọn `a=2 (RESTART_SWITCH)` → `ActionExecutor` khôi phục đúng switch trong `disconnected_dpids` → `fconn` hồi phục, PPO về `NO_OP`. |
| **Giai đoạn 7: Sự Cố Kép Đồng Thời (WAN + SDN Concurrent)** | `~620s – 700s` | Gây đồng thời nghẽn/down trên `MPLS` **và** tiêm `FLOW_ERROR` trên `BL_SW` cùng một thời điểm. | • Kiểm chứng cả 2 vòng lặp tự phục hồi (LSTM SD-WAN & PPO SDN) xử lý song song không deadlock, không đụng độ lệnh routing/OVS, đưa mạng về SLA bình thường. |

> **Lưu ý về tính khách quan:** Bộ điều phối tiêm lỗi chỉ ghi mốc thời gian sự cố thực tế vào `fault_log` (hoặc file ground-truth riêng của test runner) **để tính toán MTTD/MTTR và độ chính xác sau khi chạy xong**, hoàn toàn tách biệt với luồng suy luận và thực thi của PPO & LSTM.

---

## 4. Chỉ Số Đánh Giá & Báo Cáo Đầu Ra

Sau khi kết thúc phiên chạy, test runner tự động tổng hợp các log (`lstm_live_predictions.jsonl`, `inference_decisions.jsonl`, SD-WAN `/api/events`, ground-truth fault timestamps, ping/iperf3 dataplane logs) thành báo cáo đánh giá gồm:

1. **Tầng Control & AI (Detection & Decision):**
   - **MTTD (Mean Time To Detect):** Khoảng thời gian từ lúc tiêm lỗi đến lúc PPO ra `a_t != 0` hoặc LSTM/PathMonitor phát hiện cảnh báo.
   - **MTTR (Mean Time To Recover):** Khoảng thời gian từ lúc tiêm lỗi đến lúc metric/dataplane trở lại bình thường (`pdown=0`, flow hết drop, VoIP quay lại SLA).
   - **Steady-state False Positive Rate:** Tỷ lệ bước nhảy sai (`a_t != 0` hoặc steer thừa) trong các giai đoạn hoạt động bình thường.
   - **Localization & Action Accuracy:** Tỷ lệ PPO chọn đúng loại action và `ActionExecutor` đánh trúng đúng `(dp_name, port, cookie)`.
2. **Tầng Data Plane (Trải nghiệm dịch vụ thực):**
   - Biểu đồ/bảng so sánh **VoIP RTT (ms), Jitter (ms), Packet Loss (%)** và **TCP Throughput (Mbps)** qua 3 trạng thái: *Trước lỗi → Khi đang lỗi → Sau Self-Healing*.

---

## 5. Thứ Tự Triển Khai Tiếp Theo (Nếu Bạn Đồng Ý Kế Hoạch)

1. **Bước 1:** Tạo `ai_engine/ppo_agent/action_executor.py` và sửa import trong `ai_engine/ppo_agent/inference.py` (kèm unit tests cho `ActionExecutor`).
2. **Bước 2:** Cập nhật `controller/sdn/telemetry_exporter.py` để xuất đúng nhãn `dp_name`, `cookie` cho `of_errors_total` và trạng thái `0` cho `faucet_dp_status` khi disconnect, đồng bộ 3 đường WAN.
3. **Bước 3:** Tạo bộ kiểm thử live toàn diện `tests/live_test_e2e_self_healing.py` và tích hợp chế độ chạy Phase 14 vào `tests/run_live_test.py` (hỗ trợ cả `--dry-run` để kiểm tra an toàn trước và `--live` để tự sửa thật).
4. **Bước 4:** Chạy kiểm chứng unit tests/dry-run trên Windows trước, sau đó bàn giao lệnh chạy trọn gói trên Ubuntu VM (Mininet live) để thu thập kết quả và phân tích log.

# SESSION LOG — KLTN Self-Healing SDN/SD-WAN

## Session 2026-12-18 (00:15 – 00:40 +07:00)

### 1. Mục tiêu phiên làm việc
- Lập kế hoạch và triển khai bộ kiểm thử chạy **song song PPO (Reactive SDN)** và **Pure-LSTM (Proactive SD-WAN)** trên **Mininet Live Topology Phase 14**, mô phỏng kịch bản thực tế: *hệ thống đang truyền tải lưu lượng thật bình thường → đột nhiên phát sinh sự cố hạ tầng → tự phát hiện, định vị và tự phục hồi (self-healing)*.
- Ghi nhận thay đổi vào [log6.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/log6.md) và lưu nhật ký phiên tại [SESSION_LOG.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/SESSION_LOG.md).

---

### 2. Các quyết định kiến trúc đã thống nhất với người dùng
1. **Không sử dụng hướng `/online` (train online):** Chức năng thực thi hành động suy luận của PPO là thuần inference + 2-tier localization, đặt tại `ai_engine/ppo_agent/action_executor.py` thay cho module `ai_engine/online/action_executor` đã bị bỏ.
2. **Chạy song song trên Phase 14:** `SDWANController` (Pure-LSTM + 3 nguyên tắc + DSCP PBR cho 3 đường WAN `MPLS`, `FIVEG`, `INET`) và `SDNInference` (PPO Agent + `ActionExecutor` cho switch/port/flow OVS) chạy đồng thời trên cùng topology.
3. **Lưu lượng & tiêm lỗi thực tế:** Sử dụng traffic nền thật (`iperf3` VoIP DSCP 46 + Elastic TCP + `ping` probe) và tiêm lỗi trực tiếp vào hạ tầng (`tc netem`, `ip link set down`, `ovs-ofctl -O OpenFlow13 add-flow`, datapath disconnect flags), không dùng API giả lập để kích hoạt LSTM.
4. **Định vị 2 tầng (2-Tier Localization):**
   - **Tầng Macro (PPO):** Vector trạng thái 8D `s_t` → hành động `a_t ∈ {0, 1, 2, 3}`.
   - **Tầng Micro (`ContextMetadataParser` + `ActionExecutor`):** Trích xuất `target_dpid`, `target_port`, `error_cookie`, `disconnected_dpids` từ telemetry `:9303`/OVS/`/sys/class/net` để sửa đúng thiết bị/cổng/flow mà không dựa vào `fault_log`.

---

### 3. Công việc đã hoàn thành

| Bước | Nội dung | Kết quả |
|---|---|---|
| **Lập kế hoạch** | Phân tích codebase, xác nhận yêu cầu và xuất artifact kế hoạch | Đã duyệt [live_ppo_lstm_test_plan.md](file:///C:/Users/theba/.gemini/antigravity/brain/6de44af9-5edf-4ee2-b7b3-75f73e8d37b7/live_ppo_lstm_test_plan.md) |
| **1. ActionExecutor & Inference** | Tạo [ai_engine/ppo_agent/action_executor.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/ppo_agent/action_executor.py) và cập nhật [ai_engine/ppo_agent/inference.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/ppo_agent/inference.py) | ✅ Xong |
| **2. Telemetry Context Labels** | Cập nhật [controller/sdn/telemetry_exporter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/telemetry_exporter.py), [ai_engine/telemetry/collector.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/telemetry/collector.py), [ai_engine/telemetry/context_metadata_parser.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/telemetry/context_metadata_parser.py) | ✅ Xong |
| **3. Live E2E Suite & Runner** | Tạo [tests/live_test_e2e_self_healing.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/live_test_e2e_self_healing.py) (Stages `S0`–`S7`) và nâng cấp [tests/run_live_test.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/run_live_test.py) (`--mode e2e \| lstm`) | ✅ Xong |
| **4. Unit Tests & Verification** | Tạo [tests/test_ppo_action_executor_and_context.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/test_ppo_action_executor_and_context.py); chạy `fast_check.py --dry-run` và `pytest` | ✅ `82/82 PASSED`, `125` `.py` / `7/7` YAML OK |
| **5. Tài liệu hóa** | Ghi nhật ký thay đổi và nhật ký phiên | Đã tạo [log6.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/log6.md) và cập nhật [SESSION_LOG.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/SESSION_LOG.md) |

---

### 4. Kiểm chứng đã chạy trong phiên
- `tests/fast_check.py --dry-run`: **PASS** (`125` file `.py` với `0` lỗi cú pháp, `7/7` file YAML hợp lệ).
- `pytest tests/test_ppo_action_executor_and_context.py tests/test_telemetry.py tests/test_sdwan_proactive_integration.py ai_engine/proactive/tests/ -v -p no:capture`: **82/82 PASSED** (`17.45s`).
- `tests/live_test_e2e_self_healing.py --help` & `tests/run_live_test.py --help`: exit code `0`.

---

### 5. Việc cần làm ở phiên tiếp theo (trên Ubuntu VM)
1. Đồng bộ mã nguồn sang máy ảo Ubuntu có Mininet + OVS + FRR + `iperf3`.
2. Chạy kiểm tra an toàn với PPO `--dry-run`:
   ```bash
   sudo -E .venv/bin/python3 tests/run_live_test.py --mode e2e --dry-run --warmup 130
   ```
3. Chạy kiểm thử tự phục hồi thực tế `--live`:
   ```bash
   sudo -E .venv/bin/python3 tests/run_live_test.py --mode e2e --live --warmup 130
   ```
4. Đối chiếu kết quả từ `data/logs/e2e_self_healing_report.json`, `data/logs/e2e_ppo_decisions.jsonl`, và `data/logs/lstm_live_predictions.jsonl` (kiểm tra MTTD, MTTR, steady-state `NO_OP` rate, và VoIP RTT/loss).

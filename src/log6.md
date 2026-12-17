# NHẬT KÝ THAY ĐỔI HỆ THỐNG (LOG 6)

**Thời gian cập nhật:** 18/12/2026  
**Dự án:** Hệ thống Mạng Doanh Nghiệp Tự Phục Hồi (SDN / SD-WAN Self-Healing)  
**Phạm vi:** Hoàn thiện kiến trúc kiểm thử End-to-End chạy song song **PPO (Reactive SDN Self-Healing, 2-Tier Localization)** và **Pure-LSTM (Proactive SD-WAN)** trên **Mininet Live Topology Phase 14** với lưu lượng nền thực tế và tiêm lỗi hạ tầng đột ngột.

---

## 1. Tóm Tắt Thực Hiện & Các Vấn Đề Đã Khắc Phục

| Hạng mục | Vấn đề trước đó | Giải pháp đã triển khai | Trạng thái |
|---|---|---|---|
| **PPO ActionExecutor** | [inference.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/ppo_agent/inference.py) import `ai_engine.online.action_executor` nhưng thư mục `ai_engine/online/` không tồn tại (đã bỏ hướng train online) | Tạo [action_executor.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/ppo_agent/action_executor.py) thuần suy luận theo định vị 2 tầng (Macro `a_t` + Micro `ContextMetadata`) và nối lại import trong `inference.py` | ✅ **HOÀN THÀNH** |
| **Per-Datapath Context Labels** | [telemetry_exporter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/telemetry_exporter.py) xuất `of_errors_total` dạng tổng (thiếu `dp_name`, `cookie`), chưa lật `faucet_dp_status` về `0` khi disconnect, còn `WAN_LTE` | Bổ sung `_scan_ovs_flow_errors()` quét OVS OpenFlow13 để xuất `of_errors_total{dp_name,cookie}`, lật `faucet_dp_status=0` khi disconnect/down, bỏ `WAN_LTE` khỏi `SWITCHES_DEFAULT`, và cập nhật parser trong [collector.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/telemetry/collector.py) + [context_metadata_parser.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/telemetry/context_metadata_parser.py) | ✅ **HOÀN THÀNH** |
| **Live E2E Test Suite (Phase 14)** | [run_live_test.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/run_live_test.py) chỉ chạy `--phase=10` và [live_test_lstm.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/live_test_lstm.py) chủ yếu bơm telemetry qua REST API | Tạo [live_test_e2e_self_healing.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/live_test_e2e_self_healing.py) (7 giai đoạn với traffic thật `iperf3`/ping DSCP 46 + tiêm lỗi hạ tầng thật có jitter) và nâng cấp `run_live_test.py` hỗ trợ `--mode e2e` (Phase 14) | ✅ **HOÀN THÀNH** |
| **Kiểm thử đơn vị mới** | Chưa có test cho `ActionExecutor` và parsing `of_errors_total{dp_name,cookie}` | Tạo [test_ppo_action_executor_and_context.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/test_ppo_action_executor_and_context.py) (10 test cases) | ✅ **HOÀN THÀNH** |

---

## 2. Chi Tiết Các File Đã Tạo Mới & Chỉnh Sửa

| File | Loại | Chi tiết thay đổi |
|---|---|---|
| [ai_engine/ppo_agent/action_executor.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/ppo_agent/action_executor.py) | Tạo mới | Triển khai `ActionExecutor` + `ActionResult`: xử lý `NO_OP` (`0`), `RESET_PORTS` (`1`: `ip link set ... up`, `ovs-vsctl`, `ovs-ofctl -O OpenFlow13 mod-port`, kèm quét `/sys/class/net/*-eth*`), `RESTART_SWITCH` (`2`: tái lập bridge `OpenFlow13`/`standalone` & kiểm tra exporter), `BESPOKE_SELF_HEAL` (`3`: `ovs-ofctl -O OpenFlow13 del-flows` theo `cookie` hoặc flow bất thường). Hỗ trợ `dry_run`, `cooldown_sec` và **không** dùng `fault_label` (`phi_t`) để định vị lỗi. |
| [ai_engine/ppo_agent/inference.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/ppo_agent/inference.py#L257-L347) | Chỉnh sửa | Đổi import sang `ai_engine.ppo_agent.action_executor.ActionExecutor` và bổ sung `disconnected_dpids` vào `context` trong `collect_state()`. |
| [controller/sdn/telemetry_exporter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/telemetry_exporter.py) | Chỉnh sửa | Thay `WAN_LTE` bằng `WAN_FIVEG` và danh sách switch Phase 14 trong `SWITCHES_DEFAULT`; thêm `_scan_ovs_flow_errors()` quét flow `priority=65535`/`actions=drop`/`output:99999`/`0xdeadbeef`; xuất `of_errors_total{dp_name,cookie}` trong `GaugeMetricsHandler`; cập nhật `faucet_dp_status` về `0` khi có switch disconnect hoặc bridge down. |
| [ai_engine/telemetry/collector.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/telemetry/collector.py#L180-L191) | Chỉnh sửa | Bổ sung nhánh parse `of_errors_total{dp_name="...",cookie="..."}` trong `query_direct_exporters()` để điền `ctx.target_dpid` và `ctx.error_cookie`. |
| [ai_engine/telemetry/context_metadata_parser.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/ai_engine/telemetry/context_metadata_parser.py#L77-L87) | Chỉnh sửa | Trích xuất thêm `dp_name` từ dòng `of_errors_total{...}` trong `parse_from_text()`. |
| [tests/live_test_e2e_self_healing.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/live_test_e2e_self_healing.py) | Tạo mới | Bộ kiểm thử 7 giai đoạn (`S0`–`S7`) chạy song song `SDWANController` (:7070) + `SDNInference` (:9302/:9303) với `MnExecHelper` (tìm PID node trong `/proc`), `BackgroundTrafficManager` (`iperf3` VoIP TOS `0xb8` + Elastic TCP + `ping` 1s giữa `BL_ADM01`/`BL_ACC01` và `DC_WEB01`/`DC_WEB02`), tiêm lỗi hạ tầng có jitter ngẫu nhiên và xuất `data/logs/e2e_self_healing_report.json`. |
| [tests/run_live_test.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/run_live_test.py) | Chỉnh sửa | Hỗ trợ `--mode e2e` (Phase 14, chờ thêm `:9302` & `:9303`) / `--mode lstm` (Phase 10 legacy), thêm `--dry-run`, `--live`, `--warmup`, và dọn cờ `/tmp/sdn_*` trong `aggressive_cleanup()`. |
| [tests/test_ppo_action_executor_and_context.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/test_ppo_action_executor_and_context.py) | Tạo mới | 10 unit tests cho `ActionExecutor`, `ContextMetadataParser`, `TelemetryCollector.query_direct_exporters()`, `SDNInference.setup_executor()`, và `TelemetryDataProvider`. |

---

## 3. Kiểm Chứng Kỹ Thuật Đã Thực Hiện (Trên Windows)

1. **Kiểm tra phân tích độ nhạy mô hình PPO (`data/models/ppo_sdn_base_model.zip` + `data/models/scaler.joblib`):**
   - Trạng thái bình thường (`ferr=0, pdown=0, fdisc=0`) → `action=0 (NO_OP)`.
   - `pdown >= 1` → `action=1 (RESET_PORTS)`.
   - `ferr >= 12` (hoặc `ferr >= 5` khi `ccpu >= 17, fsent >= 3200`) → `action=3 (BESPOKE_SELF_HEAL)`.
   - `fdisc >= 6` (kèm sụt `fconn`) → `action=2 (RESTART_SWITCH)`.
2. **Kiểm tra tĩnh & cú pháp (`tests/fast_check.py --dry-run`):**
   - **PASS** (`DRY-RUN SUCCESS`): kiểm tra `125` file `.py` (`0` lỗi), `7/7` file YAML hợp lệ (`Mininet` bỏ qua import trên Windows như dự kiến).
3. **Unit tests (`pytest`):**
   - Lệnh: `pytest tests/test_ppo_action_executor_and_context.py tests/test_telemetry.py tests/test_sdwan_proactive_integration.py ai_engine/proactive/tests/ -v -p no:capture`
   - Kết quả: **82/82 PASSED** (`17.45s`).
4. **Kiểm tra CLI:**
   - `tests/live_test_e2e_self_healing.py --help` và `tests/run_live_test.py --help`: exit code `0`.

---

## 4. Hướng Dẫn Chạy Live Trên Ubuntu VM (Mininet Phase 14)

```bash
# 1. Chạy thử toàn bộ pipeline Phase 14 với PPO ở chế độ dry-run trước:
sudo -E .venv/bin/python3 tests/run_live_test.py --mode e2e --dry-run --warmup 130

# 2. Chạy thật toàn bộ (PPO tự sửa thực tế trên OVS/Linux + LSTM steer PBR trên SD-WAN):
sudo -E .venv/bin/python3 tests/run_live_test.py --mode e2e --live --warmup 130
```

Các log sinh ra sau phiên chạy:
- `data/logs/e2e_self_healing_report.json` (tổng hợp MTTD, MTTR, action localization, VoIP RTT/loss theo từng stage)
- `data/logs/e2e_ppo_decisions.jsonl` (quyết định từng chu kỳ 10s của PPO)
- `data/logs/lstm_live_predictions.jsonl` (dự đoán từng chu kỳ 10s của Pure-LSTM)

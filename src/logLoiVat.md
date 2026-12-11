# Log Sửa Lỗi Vặt — Phase 14 (Faucet SDN Controller & OpenFlow 1.3)

**Ngày cập nhật:** 2026-12-12  
**Phạm vi:** Chuẩn hóa toàn bộ Phase 14 về OpenFlow 1.3 (`protocols=OpenFlow13`), khắc phục lỗi khởi động/kiểm tra Faucet SDN Controller và đồng bộ cấu hình `config/faucet.yaml` với topology Mininet.

---

## 1. Kết Quả Kiểm Tra & Nguyên Nhân Gốc Rễ

1. **Missing Faucet Controller Daemon & Xử Lý Fallback Lỗi:**
   - [topology/enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/enterprise_topo.py) (`check_environment()`) trước đây không kiểm tra binary `faucet`.
   - [controller/sdn/faucet_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/faucet_controller.py) không kiểm tra xem cổng OpenFlow `6653` có thực sự lắng nghe hay không trước khi chạy `ovs-vsctl set-controller <sw> tcp:127.0.0.1:6653`. Khi thiếu `faucet`, nhánh fallback gọi `telemetry_exporter.py` (chỉ mở HTTP metrics `:9302/:9303/:9100/:7070`, không mở cổng `6653`), đồng thời file còn thiếu `import sys` nên dòng `subprocess.Popen([sys.executable, exporter_script])` bị lỗi `NameError`.
   - *(Lưu ý kỹ thuật)*: Các switch trong `topology/sites/` đều được khởi tạo với `failMode='standalone'` nên khi thiếu controller, OVS fallback về chế độ standalone L2 thay vì drop như `secure` mode, nhưng control plane của Faucet hoàn toàn không hoạt động.
2. **Sai Lệch Cấu Hình `config/faucet.yaml` So Với Mininet:**
   - Cả 5 switch (`BL_SW`, `NT_CORE`, `HCM_CORE`, `NT_ACC01`, `HCM_ACC01`) đều bị lệch `dp_id`, số lượng/thứ tự cổng và danh sách VLAN so với `topology/sites/` và `config/vlan.yaml`.
3. **Không Khớp Phiên Bản OpenFlow (`OpenFlow13` vs `OpenFlow10` mặc định):**
   - Switch OVS được cấu hình `protocols=OpenFlow13`. Nếu chạy `ovs-ofctl` không kèm `-O OpenFlow13` (như trong `_get_root_priority()` ở `tests/phase_checks/check_phase3.py` hoặc lệnh `ovs-ofctl dump-flows <sw>` trên CLI) sẽ gặp lỗi `version negotiation failed`.

---

## 2. Các File Đã Chỉnh Sửa

| File | Thay đổi chính |
| :--- | :--- |
| [controller/sdn/faucet_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/faucet_controller.py) | Thêm `import sys`, `import socket`; bổ sung `find_faucet_executable()` (tìm cả trong `PATH` và cùng thư mục `sys.executable`) và `is_controller_listening()` kiểm tra TCP `:6653`; `start()` trả về `bool` và chờ socket `:6653` thực sự sẵn sàng; `connect_ovs_switches()` luôn ép `protocols=OpenFlow13` và chỉ gán `set-controller` khi `:6653` đang lắng nghe (hoặc raise `RuntimeError` nếu `require_controller=True`). |
| [controller/sdn/openflow_agent.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/openflow_agent.py) | `start_sdn_services()` hỗ trợ `require_controller` và trả về `bool` (`started and connected`). |
| [topology/enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/enterprise_topo.py) | Thêm `import shutil`; `check_environment()` cảnh báo nếu chưa cài `faucet`; Phase 14 kiểm tra giá trị trả về của `start_sdn_services()` để in trạng thái thành công/thất bại chính xác. |
| [config/faucet.yaml](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/config/faucet.yaml) | Đồng bộ `dp_id` (`BL_SW=0x1`, `NT_CORE=0x2`, `HCM_CORE=0x3`, `NT_ACC01=0x100`, `HCM_ACC01=0x200`), bổ sung đủ VLAN (`vlan99`, `vlan199`, `vlan280..vlan299`), và cập nhật đúng số thứ tự port `1..N` khớp với `topology/sites/` và `config/vlan.yaml`. |
| [tests/phase_checks/check_phase3.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/phase_checks/check_phase3.py) | Thêm `-O OpenFlow13` vào lệnh `ovs-ofctl show` trong `_get_root_priority()`. |
| [tests/phase_checks/check_phase14.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/phase_checks/check_phase14.py) | Kiểm tra khớp `dp_id` giữa `faucet.yaml` và Mininet; kiểm tra `:6653` đang LISTEN, `is_connected=true` trên cả 5 switch, `protocols=OpenFlow13`, và xác nhận `ovs-ofctl -O OpenFlow13 dump-flows <sw>` có flow table hoạt động; dùng `build_network(phase=14)` trong `main()`. |

---

## 3. Kiểm Chứng Đã Thực Hiện (Trên Windows Sandbox)

* `python tests/fast_check.py --dry-run`: **PASS** — biên dịch `116` file `.py` (`0` lỗi), kiểm tra hợp lệ toàn bộ 7 file YAML (bao gồm `config/faucet.yaml`).
* Kiểm thử unit (mock `subprocess` & socket cho `OpenFlowAgent` / `FaucetController` và đối chiếu `config/faucet.yaml` với DPID/port): **PASS (`VERIFICATION_PASSED`)**.

---

## 4. Việc Cần Chạy Trên Ubuntu VM (Mininet Live)

1. Đảm bảo đã cài `faucet` trong virtualenv của Linux VM:
   ```bash
   source .venv/bin/activate
   pip install "faucet>=1.10.0"
   which faucet
   ```
2. Chạy kiểm tra Phase 14 thực tế với Mininet + OVS:
   ```bash
   sudo -E .venv/bin/python3 tests/phase_checks/check_phase14.py
   ```
3. Kiểm tra flow table thủ công luôn dùng cờ `-O OpenFlow13`:
   ```bash
   sudo ovs-ofctl -O OpenFlow13 dump-flows BL_SW
   ```

---

## 5. Cập Nhật — Loại Bỏ Hoàn Toàn Thư Viện `faucet` Bên Ngoài (2026-12-12)

Theo kiến trúc thực tế của dự án, phân hệ SDN Controller sử dụng trực tiếp [telemetry_exporter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/telemetry_exporter.py) (`:9302`, `:9303`, `:9100`) kết hợp OVS `OpenFlow13` (`standalone`), **không** dùng thư viện PyPI `faucet` bên ngoài.

### Các thay đổi bổ sung:
* [requirements.txt](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/requirements.txt): Xóa `faucet>=1.10.0; sys_platform == "linux"`.
* [controller/sdn/faucet_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/faucet_controller.py): Xóa logic tìm và chạy binary `faucet` trên `:6653`. `FaucetController.start()` khởi động trực tiếp `telemetry_exporter.py` (tái sử dụng nếu `:9302` & `:9303` đã chạy) và ghi log ra file tạm `sdn_exporter.log` để tránh nghẽn pipe; `connect_ovs_switches()` đặt `protocols=OpenFlow13` + `fail-mode=standalone` và xóa controller ngoài (`del-controller`) để đảm bảo lưu lượng L2/L3 không bị drop.
* [controller/sdn/openflow_agent.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/openflow_agent.py): Đơn giản hóa `start_sdn_services()` gọi trực tiếp `start()` và `connect_ovs_switches()`.
* [topology/enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/enterprise_topo.py): Xóa kiểm tra binary `faucet` trong `check_environment()` và cập nhật log Phase 14 theo SDN Telemetry Exporters (`:9302`, `:9303`) + OpenFlow13.
* [fault_injection/scenarios/faucet_reload.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/fault_injection/scenarios/faucet_reload.py): Xóa lệnh `pkill -HUP faucet` và khởi động lại binary `faucet` trong `inject()`/`recover()`, chỉ điều khiển qua cờ `/tmp/sdn_disconnections` và `/tmp/sdn_controller_reset`.
* [tests/phase_checks/check_phase14.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/tests/phase_checks/check_phase14.py): Kiểm tra `config/faucet.yaml` khớp DPID, kiểm tra HTTP 200 `/metrics` trên `:9302` và `:9303`, kiểm tra 5 switch dùng `protocols=OpenFlow13`, `fail_mode=standalone`, và đọc flow thành công bằng `ovs-ofctl -O OpenFlow13 dump-flows`.

### Kiểm chứng sau cập nhật:
* `pip show faucet`: Không cài đặt trên môi trường Python hiện tại.
* `tests/fast_check.py --dry-run`: **PASS** (`116` file `.py`, `7` file YAML hợp lệ).
* `pytest tests/test_telemetry.py -v`: **14/14 PASSED**.
* Kiểm thử unit `OpenFlowAgent` + `FaucetController` + `TelemetryDataProvider` (mock `subprocess` cho `ovs-vsctl` & exporter readiness): **PASS (`SDN_CONTROLLER_VERIFICATION_PASSED`)**.
* Lưu ý trên Ubuntu VM: nếu trước đó bạn đã lỡ cài `faucet` vào `.venv`, hãy gỡ bằng `pip uninstall -y faucet` rồi chạy `sudo -E .venv/bin/python3 tests/phase_checks/check_phase14.py`.


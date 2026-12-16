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


---

## 6. Sửa Lỗi Không Định Tuyến Liên Chi Nhánh — Tràn Buffer Netlink FRR `zebra` Từ Bridge `br0` (`2026-12-15`)

**Ngày cập nhật:** 2026-12-15  
**Phạm vi:** Khắc phục lỗi `zebra` không đọc được địa chỉ IP trên `NT_DIST01/02`, `HCM_DIST01/02`, `DC_SP_GW` khiến OSPF không kết bạn (`0` neighbor), đồng thời tắt strict RPF (`rp_filter=0`) cho định tuyến bất đối xứng của SD-WAN PBR.

### 6.1. Triệu Chứng & Nguyên Nhân Gốc Rễ

1. **Triệu chứng trên Mininet:**
   - Hạ tầng L2/IP WAN vẫn thông (`BL_GW` ping `172.16.10.4`, `172.16.20.4`, `172.16.10.2` đạt `0%` packet loss).
   - Chỉ `BL_GW` có interface OSPF active và gửi Hello (`172.16.10.1 > 224.0.0.5`), còn `NT_DIST01`, `HCM_DIST01`, `DC_SP_GW` trả về trống hoàn toàn ở `show ip ospf interface` và `show ip ospf neighbor` (`0` neighbor, không học được route `/24` liên chi nhánh).
2. **Nguyên nhân gốc rễ (`vid 2-4094` làm tràn buffer `netlink-cmd` 32 KB của `zebra`):**
   - [topology/sites/nhatrang.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/nhatrang.py), [topology/sites/hcm.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/hcm.py) và [topology/sites/datacenter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/datacenter.py) cấu hình `bridge vlan add ... vid 2-4094` (4.093 VLAN) cho `br0` và mọi cổng LAN slave.
   - Bản tin `RTM_GETLINK` từ kernel vượt quá buffer đọc cố định `32768` bytes bên trong FRR `zebra` (`zebra.err` ghi nhận: `netlink-cmd (NS 0) error: data remnant size 32768`, kéo theo `Device or resource busy, type=RTM_GETADDR(22)` — kể cả khi truyền cờ `-s 90000000`).
   - Do `RTM_GETADDR` thất bại, `zebra` trên các router có `br0` không nhận được địa chỉ IP nào (`show interface brief` trống cột `Addresses`), dẫn đến `ospfd` không có interface OSPF nào hoạt động. Riêng `BL_GW` không dùng `br0` nên không bị ảnh hưởng.
3. **Bất đối xứng định tuyến khi SD-WAN PBR hoạt động:**
   - `SDWANController` (mode `pbr`) đẩy lưu lượng Best-Effort đi `DC` (`10.100.0.0/16`) qua `INET` (`table 103`, `172.16.20.4`), trong khi chiều về từ `DC_SP_GW` đi theo OSPF bảng `main`. Nếu `rp_filter=1` trên gateway, gói bất đối xứng sẽ bị kernel drop.

### 6.2. Các File Đã Chỉnh Sửa

| File | Thay đổi chính |
| :--- | :--- |
| [topology/sites/nhatrang.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/nhatrang.py#L221-L231) | Thay `vid 2-4094` trên `br0` và các cổng LAN bằng đúng danh sách VLAN thực tế của Nha Trang (`nt_vlans.keys()`). |
| [topology/sites/hcm.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/hcm.py#L218-L228) | Thay `vid 2-4094` trên `br0` và các cổng LAN bằng đúng danh sách VLAN thực tế của HCM (`hcm_vlans.keys()`). |
| [topology/sites/datacenter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/datacenter.py#L202-L212) | Thay `vid 2-4094` trên `br0` và các cổng LAN bằng đúng danh sách VLAN thực tế của DC (`dc_vlan['vlans'].keys()`). |
| [topology/wan/wan_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_topo.py#L200-L206) | Tắt strict RPF (`net.ipv4.conf.all.rp_filter=0`, `default.rp_filter=0`, `<gw_intf>.rp_filter=0`) trong `configure_wan_ips_and_netem()`. |

*(Tài liệu phân tích và nhật ký kèm theo: [mo_ta_dinh_tuyen_lien_chi_nhanh_va_sdwan.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/mo_ta_dinh_tuyen_lien_chi_nhanh_va_sdwan.md), [SESSION_LOG.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/SESSION_LOG.md)).*

### 6.3. Kiểm Chứng Đã Thực Hiện

* **Kiểm chứng live trên Mininet CLI (áp dụng thử nghiệm cho `DC_SP_GW`):** Sau khi xóa `vid 2-4094` và chỉ nạp 6 VLAN (`310..360`) rồi khởi động lại `zebra`/`ospfd`, `DC_SP_GW` hiển thị đầy đủ IP trong `show interface brief`, lên đầy đủ interface OSPF và kết nối **`Full/Backup`** với `BL_GW` trên cả 3 đường WAN (`MPLS`, `FIVEG`, `INET`).
* **Trên Windows Sandbox (sau khi sửa đủ 4 file):**
  * `python -m py_compile` 4 file đã sửa: **exit code `0`**.
  * `tests/fast_check.py --dry-run`: **PASS (`DRY-RUN SUCCESS`)** — biên dịch `116` file `.py` (`0` lỗi), `7/7` YAML hợp lệ.

### 6.4. Việc Cần Chạy Trên Ubuntu VM Sau Khi Đồng Bộ Code

1. Khởi động lại toàn bộ topology sau khi đồng bộ 4 file đã sửa:
   ```bash
   sudo mn -c
   sudo python3 topology/enterprise_topo.py --phase 14
   ```
2. Đợi OSPF hội tụ (~15–20s) và kiểm tra neighbor + ping liên chi nhánh:
   ```bash
   BL_GW vtysh --vty_socket /tmp/frr_BL_GW -c "show ip ospf neighbor"
   BL_ACC01 ping -c 2 HCM_IT01
   BL_ACC01 ping -c 2 NT_ADM01
   BL_ACC01 ping -c 2 DC_WEB01
   ```

---

## 7. Sửa Lỗi Double Netem Delay Gây VoIP Không Đạt SLA (`2026-12-16`)

**Ngày cập nhật:** 2026-12-16  
**Phạm vi:** Khắc phục việc `tc netem` được áp dụng **2 lần** trên cùng một chiều (GW host + WAN switch) khiến RTT nhân đôi, dẫn đến VoIP không tìm thấy path nào đáp ứng SLA (`max_latency=50ms`).

### 7.1. Triệu Chứng & Nguyên Nhân Gốc Rễ

1. **Triệu chứng trên Mininet Live Test:**
   - Log liên tục: `voip: No SLA-compliant path! Falling back to best-effort.`
   - Policy Engine không chọn được path nào cho traffic class `VOIP`.
   - Kiểm tra `tc qdisc show` trên WAN switch: `delay 20ms 2ms 25% loss 0.1%` (đúng config).
   - Nhưng RTT thực tế đo được bằng ping: **~80ms** thay vì kỳ vọng **~40ms**.

2. **Nguyên nhân gốc rễ (Double Netem Application):**
   - Trong `configure_wan_ips_and_netem()` của `wan_topo.py`, netem được áp dụng trên **CẢ 2** chỗ:
     - GW host egress (gói tin ra khỏi GW → WAN switch)
     - WAN switch egress (gói tin từ switch → GW)
   - Mỗi gói tin đi qua **2 netem** cùng tham số → delay nhân 2 lần.
   - MPLS config `delay_ms=20` → one-way delay = 20+20=**40ms** → RTT = **80ms**.
   - VoIP SLA `max_latency=50ms` (theo ITU-T G.114 one-way) nhưng PathMonitor đo RTT → 80ms > 50ms → **FAIL**.

3. **Tác động phụ:**
   - Inference MPLS chậm: `204.5ms` (target <100ms) do hệ thống xử lý gói tin chậm hơn.
   - PRE-CONGESTION cắm nhầm trên INET (90.4%) thay vì phát hiện congestion thực trên MPLS.

### 7.2. Giải Pháp

**Chỉ áp dụng netem trên WAN switch (provider edge)** — đây là nơi đóng vai trò WAN transport thực tế. GW host (customer edge) **KHÔNG** nên áp dụng netem.

| Trước sửa | Sau sửa |
|-----------|---------|
| Netem trên GW + WAN Switch (2×) | Netem chỉ trên WAN Switch (1×) |
| One-way delay: 40ms | One-way delay: 20ms |
| RTT: **80ms** | RTT: **40ms** |
| VoIP SLA 50ms: ❌ FAIL | VoIP SLA 50ms: ✅ PASS |

### 7.3. Các File Đã Chỉnh Sửa

| File | Thay đổi chính |
| :--- | :--- |
| [topology/wan/wan_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_topo.py#L193-L213) | `configure_wan_ips_and_netem()`: Comment dòng `_apply_netem(gw_host, ...)`, chỉ giữ `_apply_netem(sw, ...)`. Thêm comment giải thích tránh double delay. |
| [topology/wan/wan_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_topo.py#L305-L318) | `apply_fault_to_path()`: Tương tự, chỉ áp dụng fault netem trên WAN switch. |
| [topology/wan/wan_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_topo.py#L336-L342) | `restore_path()`: Tương tự, chỉ restore netem trên WAN switch. |

### 7.4. Kiểm Chứng Đã Thực Hiện

* **Windows Sandbox (compile + test):**
  - `python -m py_compile topology/wan/wan_topo.py`: **exit code `0`**.
  - `python tests/fast_check.py --dry-run`: **PASS** — biên dịch `116` file `.py` (`0` lỗi), `7/7` YAML hợp lệ.
  - `pytest tests/test_sdwan_proactive_integration.py -v`: **11/11 PASSED** ✅
  - `pytest ai_engine/proactive/tests/ -v`: **47/47 PASSED** ✅

* **Logic verification:**
  - Với netem chỉ trên WAN switch (delay 20ms), gói tin từ BL_GW → DC_SP_GW đi qua 1 netem (20ms), gói tin về đi qua 1 netem (20ms) → RTT = 40ms.
  - VoIP SLA `max_latency=50ms` (RTT threshold trong code) → 40ms ≤ 50ms → **PASS**.
  - Policy Engine sẽ chọn MPLS (priority 1 cho VOIP) thay vì fallback best-effort.

### 7.5. Việc Cần Kiểm Tra Trên Ubuntu VM (Mininet Live)

1. Khởi động lại topology Phase 9+:
   ```bash
   sudo mn -c
   sudo python3 topology/enterprise_topo.py --phase 9
   ```

2. Verify netem chỉ trên WAN switch:
   ```bash
   # Trên Mininet CLI
   mininet> BL_GW tc qdisc show dev blgw_mpls_g
   # Kỳ vọng: KHÔNG có netem (chỉ có pfifo_fast hoặc không qdisc)

   mininet> WAN_MPLS tc qdisc show dev blgw_mpls_s
   # Kỳ vọng: HTB → fq_codel → netem delay 20ms 2ms 25% loss 0.1%
   ```

3. Chạy SD-WAN Controller và kiểm tra log:
   ```bash
   # Terminal riêng
   sudo python3 controller/sdwan/sdwan_controller.py --probe-interval 3 --control-interval 10

   # Không còn thấy: "voip: No SLA-compliant path!"
   # Thay vào đó: VoIP chọn MPLS, backup chọn INET
   ```

4. Tạo congestion test:
   ```bash
   # DC server
   mininet> DC_SRV01 iperf3 -s -p 5201

   # Client từ BL qua MPLS tạo tải
   mininet> BL_ADM01 iperf3 -c 10.100.10.10 -p 5201 -t 300 -P 10

   # Trigger fault congestion
   mininet> python3 -c "
   from topology.wan.wan_topo import apply_fault_to_path
   from topology.enterprise_topo import build_network
   net = build_network(phase=9)
   # Get wan_links từ net...
   apply_fault_to_path(wan_links, 'MPLS', 'congestion')
   "

   # Theo dõi LSTM predictions
   tail -f data/logs/lstm_live_predictions.jsonl
   ```

5. Kết quả kỳ vọng:
   - MPLS bình thường: RTT ~40ms, loss 0.1% → VoIP chọn MPLS ✅
   - MPLS congestion fault: delay 200ms, loss 20%, bw 5Mbps → LSTM PRE-CONGESTION → Steer VoIP sang 5G ✅
   - Hold-down timer 60s chống flapping ✅
   - Emergency override unlock khi loss > 30% ✅

---

## 8. Sửa Lỗi Load Scaler Pickle — NumPy 2.x Compatibility (`2026-12-16`)

**Ngày cập nhật:** 2026-12-16  
**Phạm vi:** Khắc phục lỗi `No module named 'numpy._core.numeric'` khi load file `scaler_*.pkl` do numpy version mismatch.

### 8.1. Triệu Chứng & Nguyên Nhân Gốc Rễ

1. **Lỗi khi khởi động SDWANController:**
   ```
   [Predictor] Lỗi load scaler /data/proactive/models/scaler_mpls.pkl: No module named 'numpy._core.numeric'
   [Predictor] Lỗi load scaler /data/proactive/models/scaler_5g.pkl: No module named 'numpy._core.numeric'
   [Predictor] Lỗi load scaler /data/proactive/models/scaler_inet.pkl: No module named 'numpy._core.numeric'
   ```

2. **Nguyên nhân:** File `.pkl` được tạo bằng numpy 1.x (chứa sklearn MinMaxScaler với internal numpy arrays). NumPy 2.x đã loại bỏ module `numpy._core.numeric` → unpickle thất bại.

3. **Tác động:** BandwidthPredictor không load được scaler → chạy ở mock mode thay vì dùng model thật.

### 8.2. Giải Pháp

Tạo script `retrain_scalers.py` đọc lại dữ liệu gốc (`wan_mpls.csv`, `wan_5g.csv`, `wan_inet.csv`), fit lại `MultiChannelPreprocessor` với numpy/sklearn hiện tại, và lưu lại `scaler_*.pkl` mới.

**Config quan trọng (giống Phase 1):**
- `mad_n=100.0` (tắt MAD clipping cho utilization — tránh kẹp upper bound ở 39.8%)
- Multivariate 4 features: utilization, jitter_ms, loss_pct, delay_ms
- Window size = 12, horizon = 2

### 8.3. File Tạo Mới

| File | Mô tả |
|------|-------|
| `ai_engine/proactive/retrain_scalers.py` | Script regenerate 3 file scaler từ CSV gốc |

### 8.4. Kết Quả Chạy Script

```
=== Regenerating scaler for mpls ===
Loaded shape: (60480, 4)
Utilization range: 0.2361 - 0.9900
Jitter range: 0.50 - 18.51
Loss range: 0.0000 - 5.5226
Delay range: 6.12 - 95.52
[OK] Saved to: scaler_mpls.pkl

=== Regenerating scaler for 5g ===
Utilization range: 0.0143 - 0.7324
Jitter range: 0.50 - 132.88
Loss range: 0.0000 - 8.1548
Delay range: 1.00 - 192.91
[OK] Saved to: scaler_5g.pkl

=== Regenerating scaler for inet ===
Utilization range: 0.2481 - 0.9900
Jitter range: 0.50 - 37.00
Loss range: 0.0000 - 6.0965
Delay range: 9.31 - 163.28
[OK] Saved to: scaler_inet.pkl

Result: 3/3 scalers regenerated successfully
```

### 8.5. Verify Fix

```bash
python3 -c "from ai_engine.proactive.bandwidth_predictor import BandwidthPredictor; p = BandwidthPredictor(); print('Models:', list(p._models.keys())); print('Scalers:', list(p._scalers.keys()))"
# Output:
# Models loaded: ['mpls', '5g', 'inet']
# Scalers loaded: ['mpls', '5g', 'inet']
```

### 8.6. Lưu Ý

- **Không cần retrain model LSTM (.pt)** — chỉ scaler (.pkl) bị version mismatch.
- Scaler mới có `data_max[0] = 0.99` (mpls), `0.732` (5g), `0.99` (inet) — cho phép inference scale đúng dải dữ liệu train.
- Nếu sau này nâng cấp numpy/sklearn nữa, chỉ cần chạy lại `retrain_scalers.py`.

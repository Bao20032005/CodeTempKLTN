# Mô Tả Chi Tiết Cơ Chế Định Tuyến Liên Chi Nhánh, Hạ Tầng WAN & SD-WAN

Tài liệu này mô tả chính xác theo mã nguồn hiện tại toàn bộ đường đi của gói tin liên chi nhánh, cách cấu hình **L2/VLAN**, **Linux Bridge**, **FRR OSPF**, **VRRP**, **WAN Transport**, và **SD-WAN Controller (PBR)** — dùng để đối chiếu với phiên bản code cũ nhằm tìm nguyên nhân lỗi không định tuyến liên chi nhánh được.

---

## 1. Tổng Quan Kiến Trúc & Quy Hoạch IP 4 Site

Hệ thống gồm 4 site kết nối qua hạ tầng WAN, khởi tạo từ [enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/enterprise_topo.py):

| Site | Mã | Dải IP LAN | Gateway / Router L3 | Kiến trúc nội bộ | File định nghĩa |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Bảo Lộc** | `BL` | `10.10.0.0/16` | `BL_GW` (Mininet Host) | Flat: 1 OVS (`BL_SW`, `stp=False`) | [baoloc.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/baoloc.py) |
| **Nha Trang** | `NT` | `10.20.0.0/16` | `NT_DIST01` (Master), `NT_DIST02` (Backup) | 3-Tier: `NT_CORE` + 2 DIST + 6 ACC (`stp=True`) | [nhatrang.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/nhatrang.py) |
| **Hồ Chí Minh** | `HCM` | `10.30.0.0/16` | `HCM_DIST01` (Master), `HCM_DIST02` (Backup) | 3-Tier: `HCM_CORE` + 2 DIST + 6 ACC (`stp=True`) | [hcm.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/hcm.py) |
| **Data Center** | `DC` | `10.100.0.0/16` | `DC_SP_GW` (Mininet Host) | Spine-Leaf: 2 SPINE + 4 LEAF (`stp=True`) | [datacenter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/datacenter.py) |

Các VLAN và subnet chi tiết nằm trong [config/vlan.yaml](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/config/vlan.yaml). Mỗi end host được gán `defaultRoute` trỏ về Gateway `.1` của VLAN mình (VD: `BL_ADM01` là `10.10.10.11/24 via 10.10.10.1`).

---

## 2. Cấu Hình L2, Bridge & Gateway Bên Trong Từng Site

Đây là tầng thường gây đứt kết nối trước khi gói tin kịp ra WAN.

### 2.1. OVS Switch & Chế độ OpenFlow
* Tất cả OVS switch được khởi tạo với `failMode='standalone'` và `Mininet(..., controller=None)` (trong `_build_network()` của [enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/enterprise_topo.py)).
* Ở Phase 14, [faucet_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdn/faucet_controller.py) (`connect_ovs_switches()`) chạy trên `BL_SW`, `NT_CORE`, `HCM_CORE`, `NT_ACC01`, `HCM_ACC01`:
  * Xóa controller ngoài (`ovs-vsctl del-controller <sw>`).
  * Ép `fail-mode=standalone` và `protocols=OpenFlow13`.
  * **Lưu ý:** Không trỏ về controller cổng `:6653` bên ngoài nên OVS luôn tự học MAC L2 bình thường, tránh drop ARP/ICMP khi thiếu daemon Faucet.
* Cổng nối host là **access port** (`tag=<vlan_id>` hoặc `vlan_mode=access tag=<vlan_id>`). Cổng nối switch-switch và switch-router là **trunk port** (`clear port <p> tag` hoặc `vlan_mode=trunk`).

### 2.2. Router L3 (Mininet Host) & Linux Bridge `br0`
* **Bảo Lộc (`BL_GW`):**
  * Chỉ có 1 uplink xuống `BL_SW` (`BL_GW-eth0`), không dùng `br0`.
  * Tạo VLAN sub-interface trực tiếp: `BL_GW-eth0.<vlan>` (VD: `BL_GW-eth0.10` = `10.10.10.1/24`), bật `net.ipv4.ip_forward=1`.
* **Nha Trang (`NT_DIST01/02`), HCM (`HCM_DIST01/02`), DC (`DC_SP_GW`):**
  * Các router này có nhiều cổng LAN nối với nhiều switch (`CORE` + `ACC01..06` hoặc `SPINE01/02`).
  * Chúng gom toàn bộ cổng LAN (loại trừ `lo`, `_w`, và các cổng WAN `ntd1_*`, `hcmd_*`, `dcgw_*`) vào một **Linux Bridge `br0` có bật VLAN filtering**:
    ```bash
    ip link add name br0 type bridge
    ip link set dev br0 type bridge vlan_filtering 1   # HCM bật thêm stp_state 1 forward_delay 200
    bridge vlan add dev br0 vid 2-4094 self
    # Với từng cổng LAN:
    ip link set <lan_intf> master br0
    bridge vlan add dev <lan_intf> vid 2-4094
    ```
  * Sau đó tạo sub-interface `br0.<vlan>` trên `br0` và bật `sysctl -w net.ipv4.ip_forward=1`.
* **VRRP (Phase 5):**
  * Trên `NT_DIST01` và `HCM_DIST01`, ngoài IP riêng `.2` (VD: `10.20.10.2/24`), code **gán sẵn VIP `.1`** lên `br0.<vlan>` ngay trong bước cấu hình interface (`_configure_dist_interfaces()`), sau đó chạy `keepalived` ([generate_keepalived_conf.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/scripts/generate_keepalived_conf.py)) bind trên `br0.<vlan>` (Master priority 110, Backup `.3` priority 100).

---

## 3. Hạ Tầng Kết Nối WAN Liên Chi Nhánh

Được điều phối bởi [wan_links.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_links.py) và [wan_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_topo.py) cùng cấu hình [config/wan_paths.yaml](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/config/wan_paths.yaml).

### 3.1. Hai chế độ theo `phase`
1. **Phase 1–8 (`_connect_direct_links`):** Nối điểm-điểm trực tiếp (`192.168.10.0/30` BL–HCM, `192.168.20.0/30` NT–HCM, `192.168.30.0/30` HCM–DC). Ở chế độ này, lưu lượng từ BL/NT/DC đi chéo nhau phải **quá cảnh qua `HCM_DIST01`**.
2. **Phase 9+ (`_connect_wan_5path` — mặc định khi chạy Phase 14):**
   * Tạo các OVS WAN Switch (`failMode='standalone'`, `stp=False`).
   * Hiện tại chỉ kích hoạt **3 đường WAN** (`DISABLED_WAN_PATHS = {'VPN', 'LTE'}` trong `wan_topo.py` và đã comment `VPN`, `LTE` trong `wan_paths.yaml`).
   * **Cả 4 Gateway chính (`BL_GW`, `NT_DIST01`, `HCM_DIST01`, `DC_SP_GW`) đều cắm trực tiếp vào cả 3 WAN Switch** (`WAN_MPLS`, `WAN_FIVEG`, `WAN_INET`) $\Rightarrow$ ở Phase 9+, các site nằm chung L2 domain trên từng WAN switch (full-mesh trên mỗi subnet `/24` WAN), **không bắt buộc đi vòng qua HCM**.
   * Lưu ý: `NT_DIST02` và `HCM_DIST02` **không** có cổng nối trực tiếp ra WAN switch.

### 3.2. Bảng địa chỉ IP & tên Interface WAN thực tế (Phase 9+)

| Path | WAN Switch | Subnet (`/24`) | Bandwidth / Delay / OSPF Cost | `BL_GW` (`.1`) | `NT_DIST01` (`.2`) | `HCM_DIST01` (`.3`) | `DC_SP_GW` (`.4`) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **MPLS** | `WAN_MPLS` | `172.16.10.0/24` | 100 Mbps / 20ms / cost 10 | `blgw_mpls_g` (`172.16.10.1`) | `ntd1_mpls_g` (`172.16.10.2`) | `hcmd_mpls_g` (`172.16.10.3`) | `dcgw_mpls_g` (`172.16.10.4`) |
| **FIVEG** | `WAN_FIVEG` | `172.16.40.0/24` | 200 Mbps / 15ms / cost 15 | `blgw_5g_g` (`172.16.40.1`) | `ntd1_5g_g` (`172.16.40.2`) | `hcmd_5g_g` (`172.16.40.3`) | `dcgw_5g_g` (`172.16.40.4`) |
| **INET** | `WAN_INET` | `172.16.20.0/24` | 100 Mbps / 40ms / cost 30 | `blgw_inet_g` (`172.16.20.1`) | `ntd1_inet_g` (`172.16.20.2`) | `hcmd_inet_g` (`172.16.20.3`) | `dcgw_inet_g` (`172.16.20.4`) |

*(Ghi chú: trong `wan_topo.py` dòng 205–208, việc gọi `_apply_netem()` mặc định lúc khởi tạo đang được comment out để giữ đường truyền sạch khi đo; `apply_fault_to_path()` mới bơm netem/link down).*

---

## 4. Cấu Hình Định Tuyến (FRR OSPF + Static Route Ban Đầu)

### 4.1. Kiến trúc chạy FRR theo từng Mininet Host Namespace
Do tất cả Mininet host chia sẻ chung filesystem `/etc/frr` và `/var/run/frr`, code hiện tại **không** dùng `service frr start`, mà khởi động daemon `zebra` và `ospfd` riêng cho từng router với thư mục socket/PID cô lập tại `/tmp/frr_<HOSTNAME>` (trong `start_frr_baoloc`, `start_frr_nhatrang`, `start_frr_hcm`, `start_frr_datacenter`):
* Tắt `service integrated-vtysh-config` trong `/etc/frr/frr.conf`.
* Khởi chạy `/usr/lib/frr/zebra` và `/usr/lib/frr/ospfd` với `-i .../pid`, `-z .../zserv.api`, `--vty_socket /tmp/frr_<HOSTNAME>`.
* *(Lưu ý)*: File [config/ospf.yaml](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/config/ospf.yaml) chỉ mang tính tài liệu tham khảo (khớp Phase 1–8); **runtime thực tế đọc từ cấu hình sinh động trong các hàm `start_frr_*()` và `_configure_ospf_wan_routes()`**.

### 4.2. Cấu hình `ospfd.conf` trên các Router
Mỗi router chạy OSPF Area 0:
* **Router-ID:**
  * `BL_GW`: `10.10.99.1`
  * `NT_DIST01`: `10.20.10.2` | `NT_DIST02`: `10.20.10.3`
  * `HCM_DIST01`: `10.30.10.2` | `HCM_DIST02`: `10.30.10.3`
  * `DC_SP_GW`: `10.100.99.1`
* **Quảng bá mạng (`network ... area 0`):**
  * Mạng LAN của site: `10.10.0.0/16`, `10.20.0.0/16`, `10.30.0.0/16`, `10.100.0.0/16`.
  * Mạng WAN dải lớn: `172.16.0.0/12 area 0` (và các link P2P `192.168.10/20/30.0/30` cho Phase 1–8).
  * Ngoài ra ở Phase 9+, `_configure_ospf_wan_routes()` trong [wan_links.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_links.py#L168-L187) chạy thêm `vtysh` (lưu ý: lệnh này không truyền `--vty_socket` nếu vtysh dùng socket mặc định, nhưng `network 172.16.0.0/12 area 0` đã có sẵn trong `ospfd.conf`).
* **Kiểm soát Neighbor (`passive-interface`) & Phân phối subnet (`redistribute connected`):**
  * `passive-interface default`: Chặn gửi OSPF Hello vào toàn bộ sub-interface VLAN nội bộ (`br0.*`, `BL_GW-eth0.*`).
  * `no passive-interface <wan_intf>`: Chỉ mở OSPF Hello trên các cổng WAN (`blgw_*`, `ntd1_*`, `hcmd_*`, `dcgw_*`).
  * `redistribute connected`: Bắt buộc phải có để quảng bá chính xác từng subnet VLAN `/24` connected từ router này sang các router site khác.

### 4.3. Static Default WAN Route (Phase 9)
Ngay sau khi bật OSPF, `_configure_default_wan_routes()` trong [wan_links.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_links.py#L190-L208) cài sẵn route tĩnh hướng về DC qua MPLS trên `BL_GW`, `NT_DIST01`, `HCM_DIST01`:
```bash
ip route replace 10.100.0.0/16 via 172.16.10.4
```
Sau đó, khi Phase 10 khởi động, **SD-WAN Controller** sẽ tiếp quản và điều hướng lưu lượng đi DC bằng Policy-Based Routing (PBR).

---

## 5. Phần Được Cấu Hình Ở SD-WAN (`controller/sdwan/`)

Khởi tạo ở Phase 10 trong [enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/enterprise_topo.py#L266-L276):
```python
gw_nodes = {
    'BL':  topo.bl_nodes['gw'],
    'NT':  topo.nt_nodes['dist']['NT_DIST01'],
    'HCM': topo.hcm_nodes['dist']['HCM_DIST01'],
    'DC':  topo.dc_nodes['gw'],
}
topo.sdwan = SDWANController(gw_nodes, probe_interval=10.0, api_port=7070)
```
Mặc định `SDWANController` chạy với `steering_mode='pbr'` và `enable_proactive=True`.

### 5.1. Giám sát & Đo chất lượng WAN (`PathMonitor` & `WanProber`)
* [sdwan_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdwan/sdwan_controller.py) truyền `probe_host` = `BL_GW` (nếu có `'BL'`) và `source_intfs` = `{'MPLS': 'blgw_mpls_g', 'FIVEG': 'blgw_5g_g', 'INET': 'blgw_inet_g'}` vào [path_monitor.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdwan/path_monitor.py) và [wan_prober.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdwan/probes/wan_prober.py).
* `WanProber` thực thi `mnexec -a <pid_BL_GW> ping -c 2 -W 1 -I <src_intf> <target_ip>` để probe 3 IP của `DC_SP_GW`:
  * `MPLS`: `172.16.10.4`
  * `FIVEG`: `172.16.40.4`
  * `INET`: `172.16.20.4`
* Kết quả tạo `PathState` (`UP` / `DEGRADED` nếu loss > 5% / `DOWN` nếu loss >= 100%).

### 5.2. Ra quyết định chọn đường (`PolicyEngine` + `ProactiveEngine`)
1. **Reactive (`PolicyEngine`):** Đọc SLA theo `TrafficClass` trong [traffic_class.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdwan/models/traffic_class.py):
   * `VOIP` / `DATABASE`: ưu tiên `['MPLS', 'FIVEG', 'INET']`
   * `WEB`: `['MPLS', 'INET', 'FIVEG']`
   * `CCTV` / `BULK` / `BACKUP`: `['INET', 'FIVEG', 'MPLS']`
2. **Proactive (`ProactiveEngine` — Pure-LSTM):** Quản lý 2 luồng đại diện (`self.managed_flows` trong `sdwan_controller.py`):
   * `real_time` (`sdwan_voip_dc`, `dst_port=5060`, `UDP`, `dscp=46`, ban đầu `mpls`).
   * `elastic` (`sdwan_backup_dc`, `dst_port=22`, `TCP`, `dscp=0`, ban đầu `inet`).
   * Mỗi chu kỳ `control_interval` (`5.0s`), nếu path hiện tại `DOWN` → Reactive Failover ngay lập tức (cũng chạy tức thì qua `_on_path_state_change()` → `_immediate_failover()`). Nếu `UP` → `ProactiveEngine.decide()` đánh giá theo 3 nguyên tắc: Admission Control (LSTM pre-congestion) → HoldDownTimer (60s real_time / 30s elastic, override nếu loss > 30%) → FlowClassifier (`PATH_PREFERENCE_WEIGHTS`).

### 5.3. Thực thi chuyển tuyến trên Linux Kernel (`TrafficSteerer`)
Tại [traffic_steerer.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdwan/traffic_steerer.py), cơ chế PBR mặc định (`steer_by_dscp`) hoạt động trên 3 Gateway nguồn (`BL`, `NT`, `HCM`) cho đích **`to_site='DC'` (`10.100.0.0/16`)**:

1. **Tạo 3 bảng định tuyến độc lập (`PATH_ROUTING_TABLES`):**
   * Table `101` (`MPLS`): `ip route replace 10.100.0.0/16 via 172.16.10.4 table 101`
   * Table `102` (`FIVEG`): `ip route replace 10.100.0.0/16 via 172.16.40.4 table 102`
   * Table `103` (`INET`): `ip route replace 10.100.0.0/16 via 172.16.20.4 table 103`

2. **Ánh xạ DSCP → `fwmark` bằng `iptables -t mangle` (`_ensure_dscp_fwmark_rules()`):**
   Cài trên cả chain `PREROUTING` (gói từ host LAN đi qua GW) và `OUTPUT` (gói sinh từ chính GW):
   * `real_time` → `fwmark 10` (`0xa`): cho DSCP `46` (VoIP RTP), `26` (SIP), `18` (DB).
   * `elastic` → `fwmark 20` (`0x14`): cho DSCP `10` (Web/App).
   * *(Lý do dùng `iptables` + `fwmark` thay vì `ip rule tos`: Linux `ip rule tos` chỉ hỗ trợ legacy 4-bit TOS `<= 0x1e`, từ chối DSCP 6-bit như `0xb8`, `0x68`, `0x48`, `0x28`).*

3. **Thứ tự `ip rule` trên mỗi Gateway nguồn (`BL_GW`, `NT_DIST01`, `HCM_DIST01`):**

| Priority (`pref`) | Điều kiện khớp | Bảng tra cứu (`table`) | Mục đích |
| :--- | :--- | :--- | :--- |
| `0` | `from all` | `local` | Giao diện local của router |
| `100` | `fwmark 10` (`0xa`) | `101` / `102` / `103` (path của `real_time`) | Tách luồng VoIP/SIP/DB đi theo đường tối ưu cho `real_time` |
| `120` | `fwmark 20` (`0x14`) | `101` / `102` / `103` (path của `elastic`) | Tách luồng Web/AF11 đi theo đường offload `elastic` |
| `200` | `to 10.100.0.0/16` | `101` / `102` / `103` (path của `elastic`) | Bắt toàn bộ Best-Effort (`DSCP 0`) đi DC **trước khi chạm bảng `main`** |
| `32766` | `from all` | `main` | Chứa route `connected`, route `/24` học qua OSPF, và fallback `10.100.0.0/16` |

> **Điểm cực kỳ quan trọng về thiết kế PBR & OSPF:**
> * OSPF đưa các route `/24` cụ thể (VD: `10.100.10.0/24`, `10.100.40.0/24`) vào bảng `main`.
> * Nếu SD-WAN chỉ sửa route `10.100.0.0/16` trong bảng `main`, theo nguyên tắc **Longest Prefix Match**, `/24` của OSPF trong `main` sẽ **luôn thắng** `/16` của SD-WAN!
> * Nhờ `ip rule` ở `pref 100`, `120`, `200` đứng **trước** `pref 32766 (main)`, Linux chuyển sang tra bảng `101`/`102`/`103` (nơi chỉ có route `/16` của SD-WAN), nên ép được lưu lượng đi DC theo đúng đường WAN mong muốn.

> **Giới hạn phạm vi hiện tại của SD-WAN Controller:**
> * Trong `_apply_steering()` và `_ensure_initial_steering()` ([sdwan_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdwan/sdwan_controller.py#L269-L301)), SD-WAN **chỉ cài route/rule cho chiều `BL / NT / HCM → DC` (`to_site='DC'`)**.
> * Chiều phản hồi **`DC → BL / NT / HCM`** và lưu lượng **giữa các chi nhánh (`BL ↔ NT ↔ HCM`)** không có route trong bảng `101/102/103` và không khớp `to 10.100.0.0/16`, nên **rơi xuống bảng `main` (`pref 32766`) và đi hoàn toàn theo định tuyến OSPF**.

---

## 6. Hành Trình Gói Tin End-to-End (Packet Walkthrough)

### 6.1. Trường hợp 1: Chi nhánh → Data Center (VD: `BL_ADM01 10.10.10.11` → `DC_WEB01 10.100.10.11`)

```
[BL_ADM01] ──(Untagged, VLAN 10)──▶ [BL_SW (access port)]
                                          │ (802.1Q tag=10, trunk)
                                          ▼
                                    [BL_GW: BL_GW-eth0.10 (10.10.10.1)]
                                          │
                                          ▼ (ip_forward=1)
                              [iptables mangle PREROUTING]
                                ├─ DSCP 46/26/18 ──▶ fwmark 10 (pref 100)
                                ├─ DSCP 10       ──▶ fwmark 20 (pref 120)
                                └─ DSCP 0 (BE)   ──▶ không mark (pref 200: to 10.100.0.0/16)
                                          │
                                          ▼ [ip rule → table 101 / 102 / 103]
                              Route: 10.100.0.0/16 via 172.16.{10|40|20}.4
                                          │
                                          ▼ (Egress blgw_{mpls|5g|inet}_g)
                                   [WAN_{MPLS|FIVEG|INET}] (OVS L2 standalone)
                                          │
                                          ▼ (Ingress dcgw_{mpls|5g|inet}_g: 172.16.x.4)
                                      [DC_SP_GW]
                                          │
                                          ▼ (Bảng main: connected 10.100.10.0/24 dev br0.310)
                            [br0 (vlan_filtering=1)] ──(trunk vid 310)──▶ [DC_SPINE01/02] ──▶ [DC_LEAF01] ──▶ [DC_WEB01]
```

**Chiều phản hồi (`DC_WEB01` → `BL_ADM01`):**
1. `DC_WEB01` gửi tới default gateway `10.100.10.1` (`br0.310` trên `DC_SP_GW`).
2. `DC_SP_GW` tra `ip rule`: không có rule SD-WAN cho `10.10.0.0/16` → tra bảng `main` → dùng route OSPF `10.10.10.0/24 via 172.16.x.1 dev dcgw_<path>_g`.
3. Gói tin qua WAN switch tới `BL_GW` → `BL_GW-eth0.10` → `BL_SW` → `BL_ADM01`.
*(Vì chiều đi và chiều về có thể qua 2 WAN switch khác nhau nếu SD-WAN steer sang `FIVEG`/`INET` trong khi OSPF chọn `MPLS`, định tuyến là bất đối xứng — nhưng do Phase 7 `configure_all_acl` đang bị comment và các GW không bật stateful conntrack DROP, gói tin vẫn thông suốt).*

### 6.2. Trường hợp 2: Chi nhánh ↔ Chi nhánh (VD: `NT_ADM01 10.20.10.11` ↔ `HCM_ADM01 10.30.10.11`)

1. **Nội site nguồn (`NT`):**
   * `NT_ADM01` (`10.20.10.11`) gửi gói tới VIP `10.20.10.1` (VRRP Master trên `NT_DIST01`).
   * Khung Ethernet qua `NT_ACC01` (access VLAN 110 → trunk lên `NT_DIST01`, hoặc qua `NT_CORE` nếu nhánh backup).
   * Trên `NT_DIST01`, khung có tag `110` đi qua bridge `br0` (`vlan_filtering 1`, `vid 2-4094 self`) vào giao diện L3 `br0.110`.
2. **Định tuyến tại `NT_DIST01`:**
   * Đích `10.30.10.11` không khớp `to 10.100.0.0/16` (`pref 200`). Nếu gói lỡ mang `fwmark 10` hoặc `20`, khi tra bảng `101/102/103` sẽ **miss** (vì bảng này chỉ chứa `10.100.0.0/16`), kernel tự động đi tiếp xuống `pref 32766 (main)`.
   * Trong bảng `main`, **OSPF** đã học `10.30.10.0/24` qua `ntd1_<path>_g` (`via 172.16.x.3`, `HCM_DIST01`).
   * Trong Phase 9+, gói đi thẳng qua `WAN_MPLS` (hoặc path có OSPF metric thấp nhất) tới `hcmd_mpls_g` (`172.16.10.3`) của `HCM_DIST01`. (Ở Phase 1–8, đi qua link `192.168.20.0/30`).
3. **Nội site đích (`HCM`):**
   * `HCM_DIST01` nhận ở `hcmd_mpls_g`, tra bảng `main` thấy `10.30.10.0/24` là connected trên `br0.210`.
   * Gói gắn tag VLAN `210` đi qua `br0` → `HCM_ACC01` (untag port) → `HCM_ADM01`.
4. **Chiều về:** Đi đối xứng ngược lại theo route OSPF `10.20.10.0/24 via 172.16.x.2` trên `HCM_DIST01`.

---

## 7. Checklist So Sánh Với Code Cũ Để Tìm Lỗi Không Định Tuyến Liên Chi Nhánh Được

Khi đối chiếu code cũ với tài liệu trên, hãy kiểm tra lần lượt theo đúng thứ tự từ dưới lên trên (L2 → Bridge → Kernel → OSPF → SD-WAN):

### Nhóm 1: Lỗi FRR / OSPF (Nguyên nhân phổ biến nhất làm mất route liên site)
1. **Xung đột socket / PID của FRR:**
   * *Code cũ hay sai:* Gọi `service frr start` hoặc không truyền `--vty_socket /tmp/frr_<HNAME>`, `-z .../zserv.api`, `-i .../*.pid`, hoặc không tắt `integrated-vtysh-config` trong `/etc/frr/frr.conf`.
   * *Hậu quả:* Chỉ 1 router chạy được FRR hoặc `ospfd` không nói chuyện được với `zebra` $\Rightarrow$ `ip route show` không có route OSPF.
2. **Thiếu `network` WAN trong `ospfd.conf`:**
   * *Code cũ hay sai:* Chỉ khai báo `network 10.x.0.0/16 area 0`, quên `network 192.168.x.0/30 area 0` (Phase 1–8) hoặc `network 172.16.0.0/12 area 0` (Phase 9+).
   * *Hậu quả:* OSPF không gửi Hello ra WAN $\Rightarrow$ `show ip ospf neighbor` trống, không có adjacency `Full`.
3. **Lọc tên interface WAN sai trong `no passive-interface`:**
   * *Code cũ hay sai:* Chỉ tìm interface chứa `_w` trong khi Phase 9+ đặt tên `blgw_*`, `ntd1_*`, `hcmd_*`, `dcgw_*`, hoặc đặt `passive-interface default` mà không mở `no passive-interface` cho tất cả các cổng WAN (đặc biệt `HCM_DIST01` có nhiều cổng WAN).
4. **Thiếu `redistribute connected`:**
   * *Code cũ hay sai:* Không có `redistribute connected` hoặc thiếu mask khớp các VLAN `/24`.

### Nhóm 2: Lỗi Linux Bridge / VLAN / Mininet Host trên Router
5. **Quên bật `vlan_filtering 1` hoặc `vid 2-4094 self` trên `br0`:**
   * *Code cũ hay sai:* Tạo Linux bridge `br0` trên `NT_DIST01/02`, `HCM_DIST01/02`, `DC_SP_GW` nhưng không bật `vlan_filtering 1` hoặc thiếu `bridge vlan add dev br0 vid 2-4094 self`.
   * *Hậu quả:* Khung 802.1Q từ switch lên không vào được `br0.<vlan>`, host không ping được ngay cả Default Gateway `.1`.
6. **Gom nhầm interface WAN vào `br0`:**
   * *Code cũ hay sai:* Trong `lan_intfs = [...]`, chỉ lọc `_w` mà quên loại trừ `ntd1_*`, `hcmd_*`, `dcgw_*`.
   * *Hậu quả:* Cổng WAN bị biến thành slave port của `br0` L2 thay vì L3 interface độc lập, làm hỏng IP WAN và OSPF.
7. **DIST router bị tạo thành `OVSSwitch` thay vì `net.addHost` hoặc lệch dấu `-` / `_`:**
   * *Code cũ hay sai:* `HCM-DIST01` vs `HCM_DIST01` làm không tìm thấy node hoặc lệch tên interface khi tạo VLAN sub-interface / keepalived (`br0.<vlan>` vs `eth0.<vlan>`).
8. **Quên bật `net.ipv4.ip_forward=1`** trên `BL_GW`, `NT_DIST01/02`, `HCM_DIST01/02`, `DC_SP_GW`.
9. **OVS Controller / STP chặn gói:**
   * *Code cũ hay sai:* `Mininet(..., controller=OVSController)` khi không có controller thực chạy trên `:6653`, hoặc OVS ở `failMode='secure'` thay vì `standalone`, hoặc thiếu `stp_state 1` trên `br0` của NT/HCM gây broadcast storm.

### Nhóm 3: Lỗi ở SD-WAN & Policy Routing
10. **`ip rule tos` bị Linux từ chối im lặng (`2>/dev/null`):**
    * *Code cũ hay sai:* Dùng `ip rule add tos 0xb8 ...` cho DSCP 6-bit. Kernel Linux chỉ chấp nhận legacy TOS 4-bit (`<= 0x1e`), lệnh lỗi nhưng bị nuốt bởi `2>/dev/null` nên rule PBR không hề tồn tại. Code mới đã đổi sang `iptables -t mangle -m dscp --dscp <val> -j MARK --set-mark <mark>` + `ip rule add fwmark <mark>`.
11. **Route `/16` trong bảng `main` bị route `/24` của OSPF đè (Longest Prefix Match):**
    * *Code cũ hay sai:* `steer_traffic()` chỉ chạy `ip route replace 10.100.0.0/16 via ...` trong bảng `main`, trong khi OSPF đã cài `10.100.10.0/24`, `10.100.20.0/24`,... vào bảng `main`. Mọi gói đi DC vẫn bám theo `/24` của OSPF, SD-WAN steer không có tác dụng. Code mới khắc phục bằng `ip rule` (`pref 100/120/200`) trỏ vào bảng `101/102/103` trước `main`.
12. **PathMonitor probe sai namespace:**
    * *Code cũ hay sai:* Chạy `ping` từ root namespace (máy host Ubuntu) thay vì trong namespace của `BL_GW` (`mnexec -a <pid> ping ... -I blgw_*_g`). Kết quả là toàn bộ WAN path bị báo `DOWN`, controller liên tục failover hoặc xóa/đổi route sai.
13. **Lưu ý thêm khi đối chiếu code hiện tại:**
    * `SDWANController` hiện chỉ steer chiều `BL/NT/HCM → DC`; nếu bạn test từ `DC → BL` hoặc `BL ↔ NT` mà thấy không đi theo SD-WAN thì đó là do thiết kế hiện tại đang để OSPF lo các chiều đó.
    * Trong [wan_prober.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdwan/probes/wan_prober.py#L552-L562), `PassiveMultiMetricScraper.interface_name()` đang ghép prefix thành `bl_mpl_g` (khác với tên thực `blgw_mpls_g` trong `wan_topo.py` và `PassiveBandwidthScraper.interface_name()`), nên nếu kiểm tra telemetry đa biến trên GW thật cần lưu ý điểm lệch tên interface này.
    * Trong [enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/enterprise_topo.py#L235-L246), Phase 7 (`configure_all_acl`) hiện đang được comment out.

---

## 8. Bộ Lệnh Kiểm Tra Nhanh Trên Mininet Để Bắt Bệnh

Khi chạy mạng trên Linux VM (`sudo python3 topology/enterprise_topo.py --phase 14`), dùng các lệnh sau trong Mininet CLI để soi từng lớp:

```bash
# 1. Kiểm tra L2 & Bridge trên Gateway (NT/HCM/DC)
NT_DIST01 sysctl net.ipv4.ip_forward
NT_DIST01 bridge vlan show
NT_DIST01 ip -br addr show

# 2. Kiểm tra OSPF Neighbor & Route học được (phải truyền --vty_socket đúng router)
BL_GW vtysh --vty_socket /tmp/frr_BL_GW -c "show ip ospf neighbor"
BL_GW vtysh --vty_socket /tmp/frr_BL_GW -c "show ip ospf route"
NT_DIST01 vtysh --vty_socket /tmp/frr_NT_DIST01 -c "show ip ospf neighbor"

# 3. Kiểm tra bảng định tuyến kernel & SD-WAN PBR (fwmark + table 101/102/103)
BL_GW ip route show
BL_GW ip rule show
BL_GW ip route show table 101
BL_GW ip route show table 102
BL_GW ip route show table 103
BL_GW iptables -t mangle -L -v -n

# 4. Kiểm tra đường đi thực tế (cùng đích DC với mark khác nhau vs đích chi nhánh khác)
BL_GW ip route get 10.100.10.11                  # Best-Effort -> table của elastic (pref 200)
BL_GW ip route get 10.100.10.11 mark 10          # Real-time (DSCP 46/26/18) -> table của real_time (pref 100)
BL_GW ip route get 10.20.10.11                   # Sang NT -> rơi xuống main (OSPF /24)

# 5. Kiểm tra OVS switch (đảm bảo không bị controller drop & đang standalone)
sh ovs-vsctl show
sh ovs-ofctl -O OpenFlow13 dump-flows BL_SW
```

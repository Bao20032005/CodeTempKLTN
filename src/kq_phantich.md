

Qua đối chiếu mã nguồn topo hiện tại trong workspace (đang ping liên chi nhánh đúng) với tài liệu mô tả topo bị lỗi tại [mo_ta_dinh_tuyen_lien_chi_nhanh_va_sdwan.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/mo_ta_dinh_tuyen_lien_chi_nhanh_va_sdwan.md), có một số khác biệt kiến trúc rất rõ ràng ở **tầng SD-WAN/PBR, tầng WAN và tầng OVS/SDN**.

---

### 1. Bảng So Sánh Trực Tiếp Hai Topo

| Thành phần | Topo hiện tại (Ping đúng) | Topo trong tài liệu (Không ping được) |
| :--- | :--- | :--- |
| **WAN Paths đang bật** | `MPLS` (`172.16.10.0/24`) và `LTE` (`172.16.30.0/24`) trong [wan_paths.yaml](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/config/wan_paths.yaml#L15-L76) | `MPLS` (`172.16.10.0/24`), `FIVEG` (`172.16.40.0/24`), `INET` (`172.16.20.0/24`); tắt `VPN`, `LTE` |
| **WanProber (Namespace)** | Chạy `ping` trực tiếp ở **root namespace** ([wan_prober.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/controller/sdwan/probes/wan_prober.py#L299-L300)), không có `mnexec` $\rightarrow$ mọi path luôn báo `DOWN` | Dùng `mnexec -a <pid_BL_GW> ping ... -I <src_intf>` từ namespace của `BL_GW` $\rightarrow$ các path lên `UP` |
| **SD-WAN Traffic Steering** | [sdwan_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/controller/sdwan/sdwan_controller.py#L166-L173) nhận `primary_path = None` nên **không gọi `steer_traffic()`**; nếu có gọi thì chỉ sửa route trong `main` ([traffic_steerer.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/controller/sdwan/traffic_steerer.py#L89-L95)) | Kích hoạt **ProactiveEngine** (`real_time` $\rightarrow$ `mpls`, `elastic` $\rightarrow$ `inet`) và **PBR** (`iptables -t mangle` + `ip rule` `pref 100/120/200` + bảng `101/102/103`) |
| **Định tuyến thực tế** | Thuần **FRR OSPF** (bảng `main`) + static route `10.100.0.0/16 via 172.16.10.4` $\rightarrow$ đi/về **đối xứng qua MPLS** | Chiều đi `DC` bị PBR đẩy qua `INET`/`FIVEG`, chiều về `DC` và liên chi nhánh chạy OSPF qua `MPLS` $\rightarrow$ **bất đối xứng** |
| **Phase 14 (Faucet/OVS)** | [faucet_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/controller/sdn/faucet_controller.py#L79-L95) vẫn gọi `set-controller tcp:127.0.0.1:6653` (OVS rơi về `standalone` nếu không có Faucet; [faucet.yaml](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/config/faucet.yaml#L86-L185) đang lệch `dp_id` với site) | Xóa controller (`del-controller`), ép `fail-mode=standalone` và `protocols=OpenFlow13` |
| **OSPF (`wan_links.py`)** | Giống nhau: `_configure_ospf_wan_routes()` gọi `vtysh` thiếu `--vty_socket` ([wan_links.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/topology/wan/wan_links.py#L180-L185)), nhưng `ospfd.conf` trong `start_frr_*()` đã có sẵn `network 172.16.0.0/12 area 0` | Cùng hành vi trong tài liệu |

---

### 2. Lỗi Không Ping Liên Chi Nhánh Được Có Thể Xuất Phát Từ Đâu?

#### Nguyên nhân #1 (Khả năng cao nhất): `SDWANController` + PBR chỉ thực sự chạy ở bản lỗi
Ở topo hiện tại, do `WanProber` ping từ root namespace bị `DOWN` nên **SD-WAN Controller gần như "ngồi im"**, mọi gói tin đều đi đối xứng qua OSPF (`MPLS`). Ngược lại, ở bản mô tả, `WanProber` đã chạy đúng trong namespace `BL_GW`, kéo theo cơ chế PBR + `ProactiveEngine` hoạt động và gây ra các điểm gãy sau:

1. **Bất đối xứng định tuyến + `rp_filter=1` của Linux Kernel (rất dễ làm gãy ping `Chi nhánh → DC`):**
   * Trong mô tả (mục 5.2 & 5.3), `ProactiveEngine` đặt luồng `elastic` (`dscp=0`) mặc định trên `INET` (`172.16.20.4`), và `ip rule pref 200 (to 10.100.0.0/16)` đẩy **toàn bộ gói `ping` Best-Effort đi `DC` sang `WAN_INET` (`table 103`)**.
   * Trong khi đó, chiều phản hồi từ `DC_SP_GW` về chi nhánh lại đi theo bảng `main` của OSPF qua **`WAN_MPLS`** (cost `10` < `FIVEG` cost `15` < `INET` cost `30`).
   * Cả hai bản **đều chưa tắt `rp_filter`** (`net.ipv4.conf.all.rp_filter=0`). Trên Ubuntu mặc định `rp_filter=1` (strict mode): khi `DC_SP_GW` nhận gói từ `dcgw_inet_g` nhưng route trả về IP nguồn chi nhánh lại trỏ ra `dcgw_mpls_g`, **kernel Linux sẽ âm thầm DROP gói tin ngay tại `DC_SP_GW`**.
2. **Lỗi rule PBR (`ip rule` / `table 101-103`) làm hỏng cả đường `Chi nhánh ↔ Chi nhánh`:**
   * Nếu trong code của bản lỗi, `table 101/102/103` cài `default via 172.16.x.4` thay vì `10.100.0.0/16 via 172.16.x.4`, hoặc `ip rule pref 200` bị viết nhầm điều kiện (VD: `from all` hoặc `to 10.0.0.0/8`), thì lưu lượng `BL ↔ NT ↔ HCM` cũng bị bẻ về `DC_SP_GW` và chết.
   * Hoặc `ip rule` vẫn trỏ sang `table 101/102/103` khi bảng đó chưa có route / đang trỏ vào đường bị disable (`LTE`/`VPN`).
3. **`WanProber` chỉ probe từ `BL_GW` nhưng steer cho cả `NT` và `HCM`:**
   * `BL_GW` probe thấy `INET` hoặc `FIVEG` `UP` nên ép `NT_DIST01` (`ntd1_inet_g`) và `HCM_DIST01` (`hcmd_inet_g`) đi theo path đó; nếu interface `ntd1_*` hoặc `hcmd_*` trên path đó chưa up / sai IP / sai tên, traffic từ `NT`/`HCM` sẽ mất kết nối dù `BL` bình thường.

#### Nguyên nhân #2: Lỗi FRR / OSPF làm mất route `/24` liên chi nhánh
* Trong [wan_links.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/topology/wan/wan_links.py#L180-L185), lệnh `vtysh -c ...` không truyền `--vty_socket /tmp/frr_<HOSTNAME>` nên **không có tác dụng**. Nếu ở bản lỗi `ospfd.conf` (do `start_frr_*()` sinh ra) thiếu `network 172.16.0.0/12 area 0`, hoặc lọc `wan_intfs` cho `no passive-interface` bị lệch tên interface (tương tự lỗi ghép prefix `bl_mpl_g` vs `blgw_mpls_g` được ghi nhận ở `wan_prober.py` trong tài liệu), thì OSPF sẽ không lập được neighbor `Full` trên WAN.
* Ngoài ra, nếu `zebra` và `ospfd` không nói chuyện được qua `/tmp/frr_<HNAME>/zserv.api`, `show ip ospf neighbor` vẫn có thể `Full` nhưng kernel routing table (`ip route show`) không nhận được route `/24` từ các site khác.

#### Nguyên nhân #3: VRRP / `DIST02` chiếm VIP `.1` hoặc `br0` trên `NT_DIST` / `HCM_DIST` / `DC_SP_GW`
* Ở cả hai topo, `NT_DIST02` và `HCM_DIST02` **không có cổng WAN** và `br0.*` bị `passive-interface default` trong OSPF (nên `DIST02` không tạo OSPF adjacency với `DIST01`). Nếu VRRP bị lỗi khiến VIP `.1` chuyển sang `DIST02` (hoặc ARP của host học MAC của `DIST02`), mọi gói tin liên chi nhánh từ host gửi tới `.1` sẽ rơi vào `DIST02` và không có đường ra WAN.
* Ở tầng Linux Bridge `br0`, cần đối chiếu xem bản lỗi có gom nhầm cổng WAN (`ntd1_*`, `hcmd_*`, `dcgw_*`) vào `br0`, thiếu `vlan_filtering 1` / `bridge vlan add dev br0 vid 2-4094 self`, hoặc bị loop L2 do tắt `stp_state 1` trên `NT_DIST01/02`. (Ở bản hiện tại, [hcm.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/topology/sites/hcm.py#L220) bật `stp_state 1 forward_delay 200` còn [nhatrang.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/topology/sites/nhatrang.py#L223) và [datacenter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/topology/sites/datacenter.py#L204) không bật `stp_state 1`).

#### Nguyên nhân #4: Phase 7 ACL hoặc Phase 14 OpenFlow (nếu môi trường chạy khác mô tả)
* Nếu ở bản lỗi Phase 7 (`configure_all_acl`) **chưa bị comment** (như ở [enterprise_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/KLTN/src/topology/enterprise_topo.py#L207-L218) hiện tại), hoặc có tiến trình Faucet thật đang lắng nghe cổng `:6653` với file `faucet.yaml` bị lệch `dp_id` / thiếu VLAN (`295/296/297`), gói tin sẽ bị chặn ngay ở OVS hoặc `iptables FORWARD`.

---

### 3. Lệnh Kiểm Tra Nhanh Để Khoanh Vùng Đúng Lỗi Trên Bản Không Ping Được

Chạy trên Mininet CLI của topo đang lỗi theo thứ tự:

```bash
# 1. Kiểm tra rp_filter (nếu = 1 thì ping bất đối xứng sang DC qua INET/5G sẽ bị kernel drop)
DC_SP_GW sysctl -a 2>/dev/null | grep rp_filter
BL_GW sysctl -a 2>/dev/null | grep rp_filter

# 2. Kiểm tra PBR & route thực tế cho cả 2 chiều (chi nhánh->DC và chi nhánh<->chi nhánh)
BL_GW ip rule show
BL_GW ip route show table 101
BL_GW ip route show table 102
BL_GW ip route show table 103
BL_GW ip route get 10.100.10.11
BL_GW ip route get 10.20.10.11

# 3. Kiểm tra OSPF neighbor & route trong bảng main
BL_GW vtysh --vty_socket /tmp/frr_BL_GW -c "show ip ospf neighbor"
BL_GW ip route show | grep 10.20
DC_SP_GW ip route show | grep 10.10

# 4. Kiểm tra VRRP VIP .1 có nằm đúng trên DIST01 (không bị trôi sang DIST02) và br0 không chứa cổng WAN
NT_DIST01 ip -br addr show | grep -E "ntd1|br0\.110"
NT_DIST02 ip -br addr show | grep "br0\.110"
```

Nếu `BL_GW` ping được `NT_ADM01` (`10.20.10.11`) nhưng **chỉ chết khi ping sang `DC` (`10.100.10.11`)**, thủ phạm gần như chắc chắn là **`rp_filter=1` khi PBR đẩy sang `INET`/`FIVEG` + OSPF trả về qua `MPLS`**, hoặc lỗi trong `table 101/102/103` / `ip rule`. Còn nếu **chết cả ping `BL ↔ NT ↔ HCM`**, hãy soi ngay OSPF (`show ip ospf neighbor` + `ip route show`), `br0` (có nuốt nhầm cổng WAN không), và `ip rule` xem có bị hút nhầm sang bảng SD-WAN không.
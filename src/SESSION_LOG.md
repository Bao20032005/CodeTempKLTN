# SESSION LOG — Đã Tìm Ra & Sửa Lỗi Định Tuyến Liên Chi Nhánh (2026-12-15)

**Trạng thái:** Đã xác minh nguyên nhân gốc rễ trên Mininet VM và áp dụng bản sửa vào mã nguồn; sẵn sàng đồng bộ lên Ubuntu VM để test lại toàn mạng.

---

## 1. Nguyên Nhân Gốc Rễ Đã Xác Định & Kiểm Chứng Trên Mininet

1. **Lỗi chính làm mất hoàn toàn OSPF giữa 4 site (`vid 2-4094` tràn buffer `netlink-cmd` 32 KB của `zebra`):**
   - Trong [nhatrang.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/nhatrang.py), [hcm.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/hcm.py) và [datacenter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/datacenter.py), cấu hình Linux bridge `br0` đã nạp toàn bộ dải 4.093 VLAN (`vid 2-4094`) cho `br0` và toàn bộ các cổng LAN slave.
   - Bản tin `RTM_GETLINK` trả về từ kernel vượt quá buffer đọc `32768` bytes bên trong FRR `zebra` (`netlink-cmd (NS 0) error: data remnant size 32768`), dẫn tới `RTM_GETADDR(22)` lỗi `Device or resource busy`.
   - Kết quả: `zebra` trên `NT_DIST01/02`, `HCM_DIST01/02`, `DC_SP_GW` không đọc được bất kỳ địa chỉ IP nào (`show interface brief` trống cột `Addresses`), khiến `ospfd` thấy 0 interface và không gửi gói OSPF Hello nào. Riêng `BL_GW` không dùng `br0` nên vẫn chạy bình thường.
   - **Đã kiểm chứng live trên Mininet CLI:** Khi xóa `vid 2-4094` trên `DC_SP_GW` chỉ giữ 6 VLAN thực tế (`310..360`) rồi khởi động lại `zebra` + `ospfd`, `DC_SP_GW` lập tức nhận đủ IP và lên trạng thái `Full` với `BL_GW` trên cả 3 đường WAN (`MPLS`, `FIVEG`, `INET`).
   - Lý do `BL_ACC01 ping HCM_IT01` trong phiên test tạm vẫn `Destination Net Unreachable` là vì mới gỡ `vid 2-4094` thử nghiệm trên `DC_SP_GW`, chưa gỡ trên `HCM_DIST01/02` và `NT_DIST01/02`.

2. **Lỗi tiềm ẩn đi kèm cho chiều `Chi nhánh ↔ DC` (`rp_filter` với định tuyến bất đối xứng):**
   - Khi `SDWANController` chạy chế độ PBR, lưu lượng Best-Effort đi `DC` (`10.100.0.0/16`, `dscp=0`) bị đẩy qua `INET` (`table 103`, `172.16.20.4`), trong khi chiều về từ `DC_SP_GW` dùng bảng `main` của OSPF. Nếu `rp_filter=1` trên gateway, gói bất đối xứng sẽ bị kernel drop.

---

## 2. Các File Đã Sửa Trong Workspace

| File | Thay đổi |
| :--- | :--- |
| [topology/sites/nhatrang.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/nhatrang.py#L221-L231) | Thay `vid 2-4094` trên `br0` và các cổng LAN bằng đúng danh sách VLAN thực tế của Nha Trang (`nt_vlans.keys()`). |
| [topology/sites/hcm.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/hcm.py#L218-L228) | Thay `vid 2-4094` trên `br0` và các cổng LAN bằng đúng danh sách VLAN thực tế của HCM (`hcm_vlans.keys()`). |
| [topology/sites/datacenter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/sites/datacenter.py#L202-L212) | Thay `vid 2-4094` trên `br0` và các cổng LAN bằng đúng danh sách VLAN thực tế của DC (`dc_vlan['vlans'].keys()`). |
| [topology/wan/wan_topo.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/topology/wan/wan_topo.py#L200-L206) | Bổ sung `sysctl -w net.ipv4.conf.all.rp_filter=0`, `default.rp_filter=0` và `<gw_intf>.rp_filter=0` trên các Gateway khi cấu hình IP WAN. |

---

## 3. Việc Cần Chạy Trên Ubuntu VM Sau Khi Đồng Bộ Code

1. Chạy lại toàn bộ topology:
   ```bash
   sudo python3 topology/enterprise_topo.py --phase 14
   ```
2. Trong Mininet CLI, xác nhận OSPF `Full` trên cả 4 site và ping liên chi nhánh:
   ```bash
   BL_GW vtysh --vty_socket /tmp/frr_BL_GW -c "show ip ospf neighbor"
   HCM_DIST01 vtysh --vty_socket /tmp/frr_HCM_DIST01 -c "show ip ospf neighbor"
   NT_DIST01 vtysh --vty_socket /tmp/frr_NT_DIST01 -c "show ip ospf neighbor"

   BL_ADM01 ping -c 2 HCM_IT01
   BL_ADM01 ping -c 2 NT_ADM01
   BL_ADM01 ping -c 2 DC_WEB01
   NT_ADM01 ping -c 2 DC_APP01
   ```
3. *(Lưu ý nếu gặp lỗi phụ ở SD-WAN control loop)*: Nếu vẫn thấy log `[sdwan] ERROR: Control loop error:` khi chạy, kiểm tra thêm bug đặt tên interface `bl_mpl_g` trong `PassiveMultiMetricScraper.interface_name()` tại [controller/sdwan/probes/wan_prober.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/CodeTempKLTN/src/controller/sdwan/probes/wan_prober.py#L552-L562) và exception trong `_run_control_step()`.

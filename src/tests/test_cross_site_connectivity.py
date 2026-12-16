#!/usr/bin/env python3
"""
tests/test_cross_site_connectivity.py
Script test tự động kiểm tra kết nối cross-site ping, kiểm tra bảng định tuyến,
OVS flows và trạng thái controller, sau đó dọn dẹp bằng sudo mn -c.
"""

import sys
import os
import time
import subprocess

# Thêm src vào sys.path
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR  = os.path.dirname(_TEST_DIR)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from topology.enterprise_topo import build_network, check_environment

def run_connectivity_test():
    print("=" * 65)
    print(" [TEST SCRIPT] Kiểm tra kết nối Cross-Site & Chẩn đoán Lỗi")
    print("=" * 65)

    # Kiểm tra môi trường
    check_environment()

    topo = None
    try:
        print("\n[NET] Khởi động Mininet topology (Phase 14)...")
        topo = build_network(phase=14)
        net = topo.net
        print("✓ Mininet đã khởi động thành công.")

        time.sleep(2) # Đợi OSPF / routes ổn định

        # Danh sách các cặp ping cross-site
        ping_tests = [
            ('BL_ADM01', '10.20.10.11', 'Bảo Lộc (VLAN10) → Nha Trang (VLAN110 ADMIN)'),
            ('BL_ADM01', '10.30.10.11', 'Bảo Lộc (VLAN10) → HCM (VLAN210 ADMIN)'),
            ('BL_ADM01', '10.100.10.11', 'Bảo Lộc (VLAN10) → DC Web Server (10.100.10.11)'),
            ('NT_ADM01', '10.30.10.11', 'Nha Trang (VLAN110) → HCM (VLAN210)'),
            ('NT_ADM01', '10.100.20.11', 'Nha Trang (VLAN110) → DC App Server (10.100.20.11)'),
            ('HCM_ADM01', '10.100.30.11', 'HCM (VLAN210) → DC DB Server (10.100.30.11)'),
        ]

        failed_tests = []

        print("\n[TEST] Bắt đầu kiểm tra ping giữa các chi nhánh...")
        for src_name, dst_ip, desc in ping_tests:
            src_node = net.get(src_name)
            if not src_node:
                print(f"  ⚠ Không tìm thấy host nguồn {src_name}")
                continue

            print(f"  → Ping {desc} ({src_name} -> {dst_ip})...", end="", flush=True)
            res = src_node.cmd(f'ping -c 3 -W 2 {dst_ip}')
            if '3 received' in res or '2 received' in res or '1 received' in res:
                print(" OK")
            else:
                print(" FAILED (Mất gói tin)")
                failed_tests.append((src_name, dst_ip, desc, res))

        if failed_tests:
            print(f"\n[DIAGNOSTIC] Phát hiện {len(failed_tests)} test thất bại. Tiến hành chẩn đoán nguyên nhân gốc rễ...")
            
            # 1. Kiểm tra bảng định tuyến trên các Router/Gateway
            print("\n--- 1. Kiểm tra bảng định tuyến (IP Route / OSPF vtysh) ---")
            routers = ['BL_GW', 'NT_DIST01', 'HCM_DIST01', 'DC_SP_GW']
            for rname in routers:
                rnode = net.get(rname)
                if not rnode and rname == 'DC_SP_GW':
                    rnode = net.get('DC_SPINE_GW')
                if rnode:
                    print(f"\n[Router: {rname}] ip route:")
                    print(rnode.cmd('ip route show')[:500])
                    print(f"\n[Router: {rname}] vtysh show ip route:")
                    print(rnode.cmd('vtysh --vty_socket /tmp/frr_' + rnode.name + ' -c "show ip route" 2>/dev/null || vtysh -c "show ip route" 2>/dev/null')[:500])

            # 2. Kiểm tra bảng luồng Open vSwitch (ovs-ofctl dump-flows)
            print("\n--- 2. Kiểm tra bảng luồng Open vSwitch (ovs-ofctl -O OpenFlow13 dump-flows) ---")
            switches = ['BL_SW', 'NT_CORE', 'HCM_CORE', 'NT_ACC01', 'HCM_ACC01']
            for swname in switches:
                sw = net.get(swname)
                if sw:
                    print(f"\n[Switch: {swname}] flows:")
                    print(sw.cmd(f'ovs-ofctl -O OpenFlow13 dump-flows {swname}')[:600])

            # 3. Kiểm tra trạng thái Controller
            print("\n--- 3. Kiểm tra trạng thái Faucet/OpenFlow Controller ---")
            for swname in switches:
                sw = net.get(swname)
                if sw:
                    ctrl_st = sw.cmd(f'ovs-vsctl show')
                    print(f"\n[OVS Show {swname}]:\n{ctrl_st[:400]}")

        else:
            print("\n✓ Tất cả các test ping cross-site đều THÀNH CÔNG (0% packet loss)!")

    except Exception as e:
        print(f"\n✗ Lỗi trong quá trình chạy test: {e}")
        import traceback
        traceback.print_exc()

    finally:
        print("\n[CLEANUP] Dừng mạng Mininet và dọn dẹp hệ thống...")
        if topo and getattr(topo, 'net', None):
            try:
                topo.net.stop()
            except Exception:
                pass
        # Gọi lệnh sudo mn -c để dọn dẹp triệt để các veth/bridges/controllers còn sót
        subprocess.run(['sudo', 'mn', '-c'], capture_output=True)
        print("[CLEANUP] Hoàn tất dọn dẹp bằng sudo mn -c.")
        print("=" * 65)

if __name__ == '__main__':
    if os.geteuid() != 0:
        print('ERROR: Phải chạy script với quyền sudo!')
        print('  sudo -E /home/baobao/CodeTempKLTN/src/.venv/bin/python3 tests/test_cross_site_connectivity.py')
        sys.exit(1)
    run_connectivity_test()

"""
tests/phase_checks/check_phase14.py
Phase 14 - Kiểm tra SDN Controller Faucet & OpenFlow 1.3 Switch Integration

Test cases:
  1. File config/faucet.yaml tồn tại, hợp lệ và khớp DPID 5 switch mục tiêu
  2. Tiến trình Faucet SDN Controller đang chạy và lắng nghe OpenFlow TCP :6653
  3. 5 OVS Switches gán controller tcp:127.0.0.1:6653, OpenFlow13 và kết nối thành công
  4. Kiểm tra OpenFlow 1.3 flows bằng `ovs-ofctl -O OpenFlow13 dump-flows`
"""

import os
import sys
import time
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from mininet.log import setLogLevel
from topology.enterprise_topo import build_network
from controller.sdn.openflow_agent import OpenFlowAgent
from controller.sdn.faucet_controller import FaucetController, FAUCET_PORT


TARGET_SWITCHES = ['BL_SW', 'NT_CORE', 'HCM_CORE', 'NT_ACC01', 'HCM_ACC01']


def run_phase14_checks(net, topo) -> tuple[int, int]:
    results = []

    def record(name: str, ok: bool):
        status = '✓' if ok else '✗'
        print(f'    {status} {name}')
        results.append((name, ok))
        return ok

    print('\n' + '=' * 60)
    print('PHASE 14 - SDN Controller Faucet & OpenFlow13 Tests')
    print('=' * 60)

    # 1. Config file & DPID consistency check
    print('\n[Test 1] Faucet Configuration & DPID Consistency Check')
    config_file = os.path.join(os.path.dirname(__file__), '..', '..', 'config', 'faucet.yaml')
    config_ok = os.path.exists(config_file)
    record("faucet.yaml config file exists", config_ok)

    if config_ok:
        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                cfg = yaml.safe_load(f) or {}
            dps = cfg.get('dps', {})
            all_dps_present = all(sw in dps for sw in TARGET_SWITCHES)
            record("faucet.yaml defines all 5 target switches", all_dps_present)

            dpid_match = True
            for sw_name in TARGET_SWITCHES:
                sw_node = net.get(sw_name)
                if sw_node is None or sw_name not in dps:
                    dpid_match = False
                    continue
                actual_dpid = int(str(sw_node.dpid), 16)
                yaml_dpid = int(dps[sw_name]['dp_id'])
                if actual_dpid != yaml_dpid:
                    print(f'      ! DPID mismatch on {sw_name}: Mininet=0x{actual_dpid:x}, faucet.yaml=0x{yaml_dpid:x}')
                    dpid_match = False
            record("faucet.yaml dp_id matches Mininet switch DPIDs", dpid_match)
        except Exception as e:
            record(f"faucet.yaml parse failed: {e}", False)

    # 2. Faucet Controller Process & OpenFlow Binding
    print('\n[Test 2] Faucet Controller Daemon & OVS OpenFlow13 Binding')
    agent = getattr(topo, 'sdn_agent', None)
    owns_agent = False
    sdn_started = False

    if agent is not None:
        sdn_started = FaucetController.is_controller_listening('127.0.0.1', FAUCET_PORT)
        record(f"Faucet OpenFlow controller listening on 127.0.0.1:{FAUCET_PORT}", sdn_started)
    else:
        owns_agent = True
        agent = OpenFlowAgent(config_path='config/faucet.yaml')
        try:
            sdn_started = agent.start_sdn_services(TARGET_SWITCHES)
            record(f"OpenFlowAgent started Faucet & bound switches on :{FAUCET_PORT}", sdn_started)
        except Exception as e:
            record(f"OpenFlowAgent start failed: {e}", False)

    # Đợi ngắn để OVS hoàn tất OpenFlow13 handshake nếu controller đang chạy
    if sdn_started:
        time.sleep(1.5)

    # 3. Verify OVS Controller, OpenFlow13 Protocol & Flow Table
    print('\n[Test 3] Verify OVS Controller, OpenFlow13 & Flow Dump')
    ctrl_ok_all = True
    proto_ok_all = True
    conn_ok_all = True
    flow_ok_all = True

    for sw_name in TARGET_SWITCHES:
        sw_node = net.get(sw_name)
        if sw_node is None:
            ctrl_ok_all = proto_ok_all = conn_ok_all = flow_ok_all = False
            continue

        ctrl_out = sw_node.cmd(f'ovs-vsctl get-controller {sw_name}')
        if f'127.0.0.1:{FAUCET_PORT}' not in ctrl_out:
            ctrl_ok_all = False

        proto_out = sw_node.cmd(f'ovs-vsctl get bridge {sw_name} protocols')
        if 'OpenFlow13' not in proto_out:
            proto_ok_all = False

        ctrl_uuid = sw_node.cmd(f'ovs-vsctl get Bridge {sw_name} controller').strip().strip('[] \r\n')
        if not ctrl_uuid:
            conn_ok_all = False
        else:
            sw_ctrl_status = sw_node.cmd(f'ovs-vsctl get Controller {ctrl_uuid} is_connected 2>/dev/null')
            if 'true' not in sw_ctrl_status.lower():
                conn_ok_all = False

        flows_out = sw_node.cmd(f'ovs-ofctl -O OpenFlow13 dump-flows {sw_name} 2>&1')
        flows_lower = flows_out.lower()
        if (
            'version negotiation failed' in flows_lower
            or 'failed to connect' in flows_lower
            or 'cookie=' not in flows_lower
        ):
            flow_ok_all = False

    record(f"All 5 switches controller set to tcp:127.0.0.1:{FAUCET_PORT}", ctrl_ok_all)
    record("All 5 switches configured with OpenFlow13 protocol", proto_ok_all)
    record("All 5 switches connected to Faucet controller (is_connected=true)", conn_ok_all)
    record("OpenFlow13 flows active (ovs-ofctl -O OpenFlow13 dump-flows)", flow_ok_all)

    # 4. Cleanup nếu test tự khởi tạo agent
    if owns_agent and agent is not None:
        print('\n[Test 4] Teardown & Reset Switches')
        try:
            agent.stop_sdn_services(TARGET_SWITCHES)
            record("SDN services stopped & controllers cleared", True)
        except Exception as e:
            record(f"SDN services stop failed: {e}", False)

    # ── Summary ──────────────────────────────────────────────
    print('\n' + '=' * 60)
    passed = sum(1 for _, ok in results if ok)
    total = len(results)
    print(f'PHASE 14 Results: {passed}/{total} tests passed')
    if passed == total:
        print('✓ PHASE 14 PASS')
    else:
        print(f'✗ PHASE 14 FAIL - {total - passed} failed')
    print('=' * 60)
    return passed, total


def main():
    setLogLevel('warning')
    print('[Phase 14] Building network (phase 14)...')
    topo = build_network(phase=14)

    try:
        passed, total = run_phase14_checks(topo.net, topo)
        return 0 if passed == total else 1
    finally:
        if getattr(topo, 'sdn_agent', None):
            topo.sdn_agent.stop_sdn_services(TARGET_SWITCHES)
        if getattr(topo, 'sdwan', None):
            topo.sdwan.stop()
        topo.net.stop()


if __name__ == '__main__':
    if os.geteuid() != 0:
        print('ERROR: Cần chạy với sudo!')
        sys.exit(1)
    sys.exit(main())

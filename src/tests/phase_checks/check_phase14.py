"""
tests/phase_checks/check_phase14.py
Phase 14 - Kiểm tra SDN Controller Exporters (:9302, :9303) & OVS OpenFlow 1.3 Integration

Test cases:
  1. File config/faucet.yaml tồn tại, hợp lệ và khớp DPID 5 switch mục tiêu
  2. SDN Telemetry Exporters chạy và phục vụ HTTP /metrics trên :9302 và :9303
  3. 5 OVS Switches cấu hình OpenFlow13 & fail_mode=standalone (không kẹt controller ngoài)
  4. Kiểm tra OpenFlow 1.3 flows bằng `ovs-ofctl -O OpenFlow13 dump-flows`
"""

import os
import sys
import urllib.request
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from mininet.log import setLogLevel
from topology.enterprise_topo import build_network
from controller.sdn.openflow_agent import OpenFlowAgent
from controller.sdn.faucet_controller import FAUCET_API_PORT, GAUGE_API_PORT


TARGET_SWITCHES = ['BL_SW', 'NT_CORE', 'HCM_CORE', 'NT_ACC01', 'HCM_ACC01']


def _check_metrics_endpoint(port: int) -> bool:
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/metrics', timeout=2) as resp:
            return resp.status == 200 and len(resp.read()) > 0
    except Exception:
        return False


def run_phase14_checks(net, topo) -> tuple[int, int]:
    results = []

    def record(name: str, ok: bool):
        status = '✓' if ok else '✗'
        print(f'    {status} {name}')
        results.append((name, ok))
        return ok

    print('\n' + '=' * 60)
    print('PHASE 14 - SDN Controller Exporters & OpenFlow13 Tests')
    print('=' * 60)

    # 1. Config file & DPID consistency check
    print('\n[Test 1] Topology & DPID Configuration Check')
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

    # 2. SDN Telemetry Exporters (:9302, :9303)
    print('\n[Test 2] SDN Telemetry Exporters & OpenFlow13 Switch Setup')
    agent = getattr(topo, 'sdn_agent', None)
    owns_agent = False

    if agent is None:
        owns_agent = True
        agent = OpenFlowAgent(config_path='config/faucet.yaml')
        try:
            sdn_started = agent.start_sdn_services(TARGET_SWITCHES)
            record("OpenFlowAgent started SDN exporters & configured OpenFlow13", sdn_started)
        except Exception as e:
            record(f"OpenFlowAgent start failed: {e}", False)
    else:
        record("OpenFlowAgent initialized in topology", True)

    exp_9302_ok = _check_metrics_endpoint(FAUCET_API_PORT)
    exp_9303_ok = _check_metrics_endpoint(GAUGE_API_PORT)
    record(f"Faucet Exporter serving /metrics on :{FAUCET_API_PORT}", exp_9302_ok)
    record(f"Gauge Exporter serving /metrics on :{GAUGE_API_PORT}", exp_9303_ok)

    # 3. Verify OVS OpenFlow13 Protocol, Standalone Mode & Flow Dump
    print('\n[Test 3] Verify OVS OpenFlow13 Protocol & Flow Table')
    proto_ok_all = True
    mode_ok_all = True
    flow_ok_all = True

    for sw_name in TARGET_SWITCHES:
        sw_node = net.get(sw_name)
        if sw_node is None:
            proto_ok_all = mode_ok_all = flow_ok_all = False
            continue

        proto_out = sw_node.cmd(f'ovs-vsctl get bridge {sw_name} protocols')
        if 'OpenFlow13' not in proto_out:
            proto_ok_all = False

        mode_out = sw_node.cmd(f'ovs-vsctl get-fail-mode {sw_name}')
        if 'standalone' not in mode_out.lower():
            mode_ok_all = False

        flows_out = sw_node.cmd(f'ovs-ofctl -O OpenFlow13 dump-flows {sw_name} 2>&1')
        flows_lower = flows_out.lower()
        if (
            'version negotiation failed' in flows_lower
            or 'failed to connect' in flows_lower
            or 'cookie=' not in flows_lower
        ):
            flow_ok_all = False

    record("All 5 switches configured with OpenFlow13 protocol", proto_ok_all)
    record("All 5 switches in standalone fail-mode (L2/L3 forwarding intact)", mode_ok_all)
    record("OpenFlow13 flows readable via ovs-ofctl -O OpenFlow13 dump-flows", flow_ok_all)

    # 4. Cleanup nếu test tự khởi tạo agent
    if owns_agent and agent is not None:
        print('\n[Test 4] Teardown SDN Services')
        try:
            agent.stop_sdn_services(TARGET_SWITCHES)
            record("SDN services stopped cleanly", True)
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

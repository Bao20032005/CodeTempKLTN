#!/usr/bin/env python3
"""
Mininet-side Verification Script
=================================
Chạy TRONG Mininet CLI (sau khi topology up) để verify netem, tạo fault, test steering.

Usage trong Mininet CLI:
    mininet> python3 tests/mininet_verify.py

Hoặc từ host:
    sudo python3 tests/mininet_verify.py
"""

import sys
import os
import time
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

def run_cmd(host, cmd):
    """Run command on Mininet host"""
    return host.cmd(cmd)

def verify_netem(net):
    """Verify netem only on WAN switches, not on GW hosts"""
    print("\n=== NETEM VERIFICATION ===")

    # Check WAN switches (should have HTB → fq_codel → netem)
    for name, sw in net.switches:
        if name.startswith("WAN_"):
            intfs = [i for i in sw.intfList() if i.name != 'lo']
            for intf in intfs:
                out = sw.cmd(f'tc qdisc show dev {intf.name}')
                print(f"{name} {intf.name}:")
                for line in out.strip().split('\n'):
                    print(f"  {line}")
                # Verify hierarchy
                if 'htb' in out and 'fq_codel' in out and 'netem' in out:
                    print(f"  ✅ Correct hierarchy: HTB → fq_codel → netem")
                elif 'netem' in out:
                    print(f"  ⚠️  Has netem but missing HTB/fq_codel")

    # Check GW hosts (should NOT have netem)
    for name, host in net.hosts:
        if name in ('BL_GW', 'NT_DIST01', 'HCM_DIST01', 'DC_SP_GW'):
            for intf in host.intfList():
                if intf.name != 'lo' and '_g' in intf.name:  # GW side interfaces
                    out = host.cmd(f'tc qdisc show dev {intf.name}')
                    if 'netem' in out:
                        print(f"  ❌ {name} {intf.name} HAS netem (should not!)")
                        for line in out.strip().split('\n'):
                            print(f"    {line}")
                    else:
                        print(f"  ✅ {name} {intf.name}: No netem (correct)")

def verify_ping_rtt(net):
    """Verify ping RTT ~40ms for MPLS"""
    print("\n=== PING RTT VERIFICATION ===")

    bl_gw = net.get('BL_GW')
    dc_gw = net.get('DC_SP_GW')

    # MPLS: 172.16.10.1 -> 172.16.10.4
    print("MPLS (172.16.10.1 -> 172.16.10.4):")
    out = bl_gw.cmd('ping -c 5 -I blgw_mpls_g 172.16.10.4')
    print(out)
    # Parse RTT
    for line in out.split('\n'):
        if 'rtt min/avg/max/mdev' in line:
            avg = line.split('=')[1].split('/')[1]
            print(f"  Average RTT: {avg} ms (expected ~40ms)")

    # 5G
    print("\n5G (172.16.40.1 -> 172.16.40.4):")
    out = bl_gw.cmd('ping -c 5 -I blgw_5g_g 172.16.40.4')
    print(out)

    # INET
    print("\nINET (172.16.20.1 -> 172.16.20.4):")
    out = bl_gw.cmd('ping -c 5 -I blgw_inet_g 172.16.20.4')
    print(out)

def verify_ospf(net):
    """Verify OSPF neighbors"""
    print("\n=== OSPF VERIFICATION ===")

    for name in ('BL_GW', 'NT_DIST01', 'HCM_DIST01', 'DC_SP_GW'):
        host = net.get(name)
        sock = f"/tmp/frr_{name}"
        out = host.cmd(f'vtysh --vty_socket {sock} -c "show ip ospf neighbor"')
        print(f"{name}:")
        print(out)

def apply_congestion_fault(net):
    """Apply congestion fault to MPLS"""
    print("\n=== APPLYING CONGESTION FAULT TO MPLS ===")

    from topology.wan.wan_topo import apply_fault_to_path, _load_wan_config

    # Reconstruct wan_links from net
    # This is simplified - in real test, pass wan_links from enterprise_topo.py
    print("Note: Need wan_links from enterprise_topo.py to apply fault")
    print("Manual alternative:")

    # Manual: apply to all MPLS interfaces
    for name in ('BL_GW', 'NT_DIST01', 'HCM_DIST01', 'DC_SP_GW'):
        host = net.get(name)
        # Find MPLS interface
        for intf in host.intfList():
            if 'mpls' in intf.name:
                print(f"  Applying congestion to {name} {intf.name}")
                host.cmd(f'tc qdisc del dev {intf.name} root 2>/dev/null')
                host.cmd('tc qdisc add dev {intf.name} root handle 1: htb default 10')
                host.cmd('tc class add dev {intf.name} parent 1: classid 1:1 htb rate 5mbit ceil 5mbit')
                host.cmd('tc class add dev {intf.name} parent 1:1 classid 1:10 htb rate 5mbit ceil 5mbit')
                host.cmd('tc qdisc add dev {intf.name} parent 1:10 handle 10: fq_codel')
                host.cmd('tc qdisc add dev {intf.name} parent 10: handle 100: netem delay 200ms 50ms 25% loss 20%')

def restore_mpls(net):
    """Restore MPLS to normal"""
    print("\n=== RESTORING MPLS TO NORMAL ===")

    for name in ('BL_GW', 'NT_DIST01', 'HCM_DIST01', 'DC_SP_GW'):
        host = net.get(name)
        for intf in host.intfList():
            if 'mpls' in intf.name:
                print(f"  Restoring {name} {intf.name}")
                host.cmd(f'tc qdisc del dev {intf.name} root 2>/dev/null')
                host.cmd('tc qdisc add dev {intf.name} root handle 1: htb default 10')
                host.cmd('tc class add dev {intf.name} parent 1: classid 1:1 htb rate 100mbit ceil 100mbit')
                host.cmd('tc class add dev {intf.name} parent 1:1 classid 1:10 htb rate 100mbit ceil 100mbit')
                host.cmd('tc qdisc add dev {intf.name} parent 1:10 handle 10: fq_codel')
                host.cmd('tc qdisc add dev {intf.name} parent 10: handle 100: netem delay 20ms 2ms 25% loss 0.1%')

def monitor_lstm_log():
    """Tail the JSONL log"""
    log_file = Path("data/logs/lstm_live_predictions.jsonl")
    if log_file.exists():
        print("\n=== LSTM PREDICTIONS (last 10) ===")
        lines = log_file.read_text().strip().split('\n')
        for line in lines[-10:]:
            try:
                entry = json.loads(line)
                print(f"  {entry['path']}: actual={entry['actual_utilization']:.1%} pred={entry['predicted_utilization_t+20s']:.1%} flag={entry['pre_congestion_flag']}")
            except:
                pass
    else:
        print("Log file not found yet")

def test_iperf_congestion(net):
    """Run iperf3 to create real congestion"""
    print("\n=== IPERF3 CONGESTION TEST ===")

    dc_srv = net.get('DC_SRV01')
    bl_adm = net.get('BL_ADM01')

    # Start iperf3 server on DC
    print("Starting iperf3 server on DC_SRV01:5201...")
    dc_srv.cmd('iperf3 -s -p 5201 -D')

    time.sleep(2)

    # Run iperf3 client from BL via MPLS (10 parallel streams for 60s)
    print("Running iperf3 client from BL_ADM01 via MPLS (10 streams, 60s)...")
    # Bind to MPLS interface
    out = bl_adm.cmd('iperf3 -c 10.100.10.10 -p 5201 -t 60 -P 10 -B 172.16.10.1')
    print(out)

    # Stop server
    dc_srv.cmd('pkill -f "iperf3 -s"')


# If run directly in Mininet CLI
if __name__ == '__main__':
    # This won't work directly - need to be called from enterprise_topo.py context
    print("This script should be imported and called from Mininet CLI context")
    print("Example:")
    print("  mininet> from tests.mininet_verify import *")
    print("  mininet> verify_netem(net)")
    print("  mininet> verify_ping_rtt(net)")
    print("  mininet> verify_ospf(net)")
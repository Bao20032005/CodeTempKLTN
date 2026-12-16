#!/usr/bin/env python3
"""
Live Test Runner - Orchestrates full end-to-end test
=====================================================
Chạy script này để tự động:
  1. Aggressive cleanup (mn -c + kill processes + delete veth)
  2. Start Mininet + SDWAN Controller together (Phase 10 --no-cli)
  3. Wait for OSPF convergence + Controller ready
  4. Run comprehensive tests
  5. Cleanup

Usage:
    sudo -E /home/baobao/CodeTempKLTN/src/.venv/bin/python3 tests/run_live_test.py

Requires: sudo, Mininet, OVS, FRR, iperf3, venv with numpy/torch/sklearn
"""

import sys
import os
import time
import subprocess
import threading
import signal
from pathlib import Path

# Use the current Python executable (should be from venv)
PYTHON = sys.executable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class LiveTestRunner:
    def __init__(self):
        self.topo_proc = None
        self.running = False

    def aggressive_cleanup(self):
        """Aggressive cleanup before starting"""
        print("Aggressive cleanup...")
        subprocess.run(["sudo", "mn", "-c"], capture_output=True, timeout=30)
        subprocess.run(["sudo", "pkill", "-9", "-f", "mininet"], capture_output=True)
        subprocess.run(["sudo", "pkill", "-9", "-f", "ovs-vswitchd"], capture_output=True)
        subprocess.run(["sudo", "pkill", "-9", "-f", "ovsdb-server"], capture_output=True)
        subprocess.run(["sudo", "pkill", "-9", "-f", "ryu-manager"], capture_output=True)
        subprocess.run(["sudo", "pkill", "-9", "-f", "faucet"], capture_output=True)
        subprocess.run(["sudo", "pkill", "-9", "-f", "telemetry_exporter"], capture_output=True)
        subprocess.run(["sudo", "pkill", "-9", "-f", "sdwan_controller"], capture_output=True)
        # Clean OVS bridges
        for br in ["br0", "WAN_MPLS", "WAN_FIVEG", "WAN_INET", "WAN_VPN", "WAN_LTE"]:
            subprocess.run(["sudo", "ovs-vsctl", "--if-exists", "del-br", br], capture_output=True)
        # Delete stale veth interfaces
        result = subprocess.run(["sudo", "ip", "-o", "link", "show", "type", "veth"], capture_output=True, text=True)
        for line in result.stdout.split('\n'):
            if 'veth' in line or 'blgw' in line or 'ntd1' in line or 'hcmd' in line or 'dcgw' in line:
                parts = line.split(':')
                if len(parts) >= 2:
                    iface = parts[1].strip().split('@')[0]
                    subprocess.run(["sudo", "ip", "link", "del", iface], capture_output=True)
        time.sleep(2)

    def start_topology_phase10(self):
        """Start Mininet + SDWAN Controller together using Phase 10"""
        print(f"\n{'='*60}")
        print("Starting Mininet Phase 10 (with SDWAN Controller)...")
        print(f"{'='*60}")

        self.aggressive_cleanup()

        # Start enterprise_topo.py with --phase 10 --no-cli
        # This starts Mininet AND SDWANController together with mininet_gws
        self.topo_proc = subprocess.Popen(
            ["sudo", "-E", PYTHON, "topology/enterprise_topo.py",
             "--phase=10", "--no-cli"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )

        # Wait for "SD-WAN Controller active" and Mininet ready
        print("Waiting for Mininet + Controller to start...")
        topo_ready = False
        controller_ready = False
        start_time = time.time()

        for line in self.topo_proc.stdout:
            print(f"  [Topo] {line.strip()}")
            if "mininet>" in line or "CLI ready" in line:
                print("✅ Mininet CLI ready")
                topo_ready = True
            if "SD-WAN Controller active" in line or "REST API started" in line:
                print("✅ SDWAN Controller active")
                controller_ready = True
            if "Error creating interface pair" in line or "RTNETLINK answers: File exists" in line:
                print("❌ Interface conflict detected!")
            if topo_ready and controller_ready:
                break
            if time.time() - start_time > 120:
                print("❌ Startup timeout (120s)")
                break

        if not (topo_ready and controller_ready):
            print("❌ Topology or Controller failed to start")
            if self.topo_proc:
                self.topo_proc.terminate()
            raise RuntimeError("Topology/Controller startup failed")

        # Wait for OSPF convergence
        print("Waiting for OSPF convergence (30s)...")
        time.sleep(30)

        # Verify controller API
        self._wait_for_api()

    def _wait_for_api(self, timeout=30):
        """Wait for REST API to be ready"""
        import requests
        start = time.time()
        while time.time() - start < timeout:
            try:
                r = requests.get("http://localhost:7070/api/health", timeout=2)
                if r.status_code == 200:
                    health = r.json()
                    print(f"✅ API healthy: {health.get('paths_up')} paths up, proactive={health.get('proactive_enabled')}")
                    return True
            except:
                pass
            time.sleep(1)
        raise RuntimeError("Controller API not ready")

    def run_tests(self):
        """Run comprehensive test suite"""
        print(f"\n{'='*60}")
        print("Running Live LSTM Tests...")
        print(f"{'='*60}")

        result = subprocess.run(
            ["sudo", "-E", PYTHON, "tests/live_test_lstm.py"],
            capture_output=True,
            text=True,
            timeout=300
        )

        print(result.stdout)
        if result.stderr:
            print(f"STDERR: {result.stderr}")

        return result.returncode == 0

    def cleanup(self):
        """Clean up processes"""
        print("\nCleaning up...")
        if self.topo_proc:
            self.topo_proc.terminate()
            try:
                self.topo_proc.wait(timeout=10)
            except:
                self.topo_proc.kill()
        self.aggressive_cleanup()
        print("✅ Cleanup done")

    def run(self):
        """Run full test suite"""
        self.running = True
        try:
            self.start_topology_phase10()
            success = self.run_tests()
            return success
        except KeyboardInterrupt:
            print("\nInterrupted by user")
            return False
        except Exception as e:
            print(f"Error: {e}")
            import traceback
            traceback.print_exc()
            return False
        finally:
            self.cleanup()


def main():
    print("LIVE LSTM SD-WAN END-TO-END TEST RUNNER")
    print("=" * 60)
    print("This will:")
    print("  1. Aggressive cleanup (mn -c + kill + delete veth)")
    print("  2. Start Mininet Phase 10 (Mininet + SDWAN Controller)")
    print("  3. Wait for OSPF convergence + Controller ready")
    print("  4. Run comprehensive tests")
    print("  5. Cleanup")
    print()

    # Check sudo
    if os.geteuid() != 0:
        print("❌ This script requires sudo. Run with:")
        print(f"   sudo -E {PYTHON} tests/run_live_test.py")
        return 1

    # Check Mininet
    if not Path("/usr/bin/mn").exists() and not Path("/usr/local/bin/mn").exists():
        print("❌ Mininet not found. Install with: sudo apt install mininet")
        return 1

    runner = LiveTestRunner()
    success = runner.run()

    if success:
        print(f"\n{'='*60}")
        print("🎉 ALL TESTS PASSED!")
        print(f"{'='*60}")
        return 0
    else:
        print(f"\n{'='*60}")
        print("❌ SOME TESTS FAILED")
        print(f"{'='*60}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
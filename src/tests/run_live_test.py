#!/usr/bin/env python3
"""
Live Test Runner - Orchestrates full end-to-end test
=====================================================
Chạy script này để tự động:
  1. Start Mininet topology (Phase 9)
  2. Wait for OSPF convergence
  3. Start SDWAN Controller
  4. Run comprehensive tests
  5. Generate report

Usage:
    sudo python3 tests/run_live_test.py

Requires: sudo, Mininet, OVS, FRR, iperf3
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
        self.mininet_proc = None
        self.controller_proc = None
        self.running = False

    def start_mininet(self, phase=9):
        """Start Mininet topology in background"""
        print(f"\n{'='*60}")
        print(f"Starting Mininet Phase {phase}...")
        print(f"{'='*60}")

        # Clean previous - use sudo without -E for mn -c (doesn't need venv)
        subprocess.run(["sudo", "mn", "-c"], capture_output=True)

        # Start topology with SAME python executable (venv)
        self.mininet_proc = subprocess.Popen(
            ["sudo", "-E", PYTHON, "topology/enterprise_topo.py", f"--phase={phase}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )

        # Wait for "mininet>" prompt
        print("Waiting for Mininet to start...")
        for line in self.mininet_proc.stdout:
            print(f"  [Mininet] {line.strip()}")
            if "mininet>" in line or "CLI ready" in line:
                print("✅ Mininet CLI ready")
                break

        # Wait for OSPF convergence
        print("Waiting for OSPF convergence (20s)...")
        time.sleep(20)

    def start_controller(self):
        """Start SDWAN Controller"""
        print(f"\n{'='*60}")
        print("Starting SDWAN Controller...")
        print(f"{'='*60}")

        self.controller_proc = subprocess.Popen(
            ["sudo", "-E", PYTHON, "controller/sdwan/sdwan_controller.py",
             "--probe-interval", "3", "--control-interval", "10"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )

        # Wait for controller ready
        for line in self.controller_proc.stdout:
            print(f"  [Controller] {line.strip()}")
            if "REST API started" in line:
                print("✅ Controller REST API ready")
                break

        time.sleep(5)  # Let first probes complete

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

        if self.controller_proc:
            self.controller_proc.terminate()
            try:
                self.controller_proc.wait(timeout=5)
            except:
                self.controller_proc.kill()

        if self.mininet_proc:
            self.mininet_proc.terminate()
            try:
                self.mininet_proc.wait(timeout=5)
            except:
                self.mininet_proc.kill()

        subprocess.run(["sudo", "mn", "-c"], capture_output=True)
        print("✅ Cleanup done")

    def run(self, phase=9):
        """Run full test suite"""
        self.running = True
        try:
            self.start_mininet(phase)
            self.start_controller()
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
    print("  1. Clean Mininet (sudo mn -c)")
    print("  2. Start topology Phase 9")
    print("  3. Wait for OSPF convergence")
    print("  4. Start SDWAN Controller")
    print("  5. Run comprehensive tests")
    print("  6. Cleanup")
    print()

    # Check sudo
    if os.geteuid() != 0:
        print("❌ This script requires sudo. Run with: sudo python3 tests/run_live_test.py")
        return 1

    # Check Mininet
    if not Path("/usr/bin/mn").exists() and not Path("/usr/local/bin/mn").exists():
        print("❌ Mininet not found. Install with: sudo apt install mininet")
        return 1

    runner = LiveTestRunner()
    success = runner.run(phase=9)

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

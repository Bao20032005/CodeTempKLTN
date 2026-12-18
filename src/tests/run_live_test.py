#!/usr/bin/env python3
"""
Live Test Runner - Orchestrates full end-to-end test
=====================================================
Chạy script này để tự động:
  1. Aggressive cleanup (mn -c + kill processes + delete veth)
  2. Start Mininet + SDWAN Controller together (Phase 10 --daemon)
  3. Wait for OSPF convergence + Controller ready
  4. Run comprehensive tests
  5. Cleanup

Usage:
    sudo -E /home/baobao/CodeTempKLTN/src/.venv/bin/python3 tests/run_live_test.py

Requires: sudo, Mininet, OVS, FRR, iperf3, venv with numpy/torch/sklearn
"""

import argparse
import re
import sys
import os
import time
import subprocess
import threading
import signal
import json
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field
from typing import List, Dict, Any

# Use the current Python executable (should be from venv)
PYTHON = sys.executable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# =============================================================================
# UI / Presentation Helpers
# =============================================================================

class Colors:
    """ANSI color codes"""
    RESET = '\033[0m'
    BOLD = '\033[1m'
    DIM = '\033[2m'

    # Foreground
    RED = '\033[91m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    MAGENTA = '\033[95m'
    CYAN = '\033[96m'
    WHITE = '\033[97m'

    # Background
    BG_RED = '\033[101m'
    BG_GREEN = '\033[102m'
    BG_YELLOW = '\033[103m'
    BG_BLUE = '\033[104m'

class Icons:
    """Unicode icons for pretty output"""
    CHECK = '✅'
    CROSS = '❌'
    WARNING = '⚠️'
    INFO = 'ℹ️'
    ROCKET = '🚀'
    GEAR = '⚙️'
    CHART = '📊'
    LOGS = '📝'
    NETWORK = '🌐'
    BRAIN = '🧠'
    TIMER = '⏱️'
    SHIELD = '🛡️'
    LIGHTNING = '⚡'
    TARGET = '🎯'
    CLEAN = '🧹'
    WAIT = '⏳'
    PASS = '✅ PASS'
    FAIL = '❌ FAIL'
    SKIP = '⏭️ SKIP'

def print_banner(title: str, color=Colors.CYAN, width=70):
    """Print a styled banner"""
    print(f"\n{color}{Colors.BOLD}{'═' * width}{Colors.RESET}")
    print(f"{color}{Colors.BOLD}  {title.center(width - 4)}{Colors.RESET}")
    print(f"{color}{Colors.BOLD}{'═' * width}{Colors.RESET}\n")

def print_section(title: str, icon: str = ''):
    """Print a section header"""
    print(f"\n{Colors.BOLD}{Colors.BLUE}{icon}  {title}{Colors.RESET}")
    print(f"{Colors.BLUE}{'─' * (len(title) + 4)}{Colors.RESET}")

def print_step(num: int, total: int, title: str):
    """Print a test step header"""
    print(f"\n{Colors.BOLD}{Colors.MAGENTA}▶  Step {num}/{total}: {title}{Colors.RESET}")

def print_ok(msg: str):
    print(f"  {Colors.GREEN}{Icons.CHECK} {msg}{Colors.RESET}")

def print_fail(msg: str):
    print(f"  {Colors.RED}{Icons.CROSS} {msg}{Colors.RESET}")

def print_warn(msg: str):
    print(f"  {Colors.YELLOW}{Icons.WARNING} {msg}{Colors.RESET}")

def print_info(msg: str):
    print(f"  {Colors.CYAN}{Icons.INFO} {msg}{Colors.RESET}")

def print_dim(msg: str):
    print(f"  {Colors.DIM}{msg}{Colors.RESET}")

def print_kv(key: str, value: str, indent=2):
    """Print key-value pair nicely"""
    print(f"  {' ' * indent}{Colors.BOLD}{key}:{Colors.RESET} {value}")

def print_progress_bar(current: int, total: int, prefix='', width=40):
    """Print a progress bar"""
    pct = current / total if total > 0 else 0
    filled = int(width * pct)
    bar = '█' * filled + '░' * (width - filled)
    print(f"\r  {prefix} [{Colors.CYAN}{bar}{Colors.RESET}] {pct*100:.0f}%", end='', flush=True)
    if current == total:
        print()

class TestResult:
    """Container for test result with metadata"""
    def __init__(self, name: str, passed: bool, details: str = '', duration: float = 0.0):
        self.name = name
        self.passed = passed
        self.details = details
        self.duration = duration
        self.timestamp = datetime.now().isoformat()

    def to_dict(self):
        return {
            'name': self.name,
            'passed': self.passed,
            'details': self.details,
            'duration': round(self.duration, 2),
            'timestamp': self.timestamp
        }


# =============================================================================
# Live Test Runner
# =============================================================================

class LiveTestRunner:
    def __init__(self, mode: str = "e2e", dry_run: bool = False, warmup_sec: float = 130.0):
        self.mode = mode
        self.dry_run = dry_run
        self.warmup_sec = warmup_sec
        self.phase = 14 if mode == "e2e" else 10
        self.topo_proc = None
        self._topo_drain_thread = None
        self.running = False
        self.results: List[TestResult] = []
        self.start_time = None
        self.log_file = Path("data/logs/lstm_live_predictions.jsonl")

    def aggressive_cleanup(self):
        """Aggressive cleanup before starting"""
        print_section("Aggressive Cleanup", Icons.CLEAN)

        cleanup_tasks = [
            ("mn -c", ["mn", "-c"]),
            ("pkill mininet", ["pkill", "-9", "-f", "mininet"]),
            ("pkill ovs-vswitchd", ["pkill", "-9", "-f", "ovs-vswitchd"]),
            ("pkill ovsdb-server", ["pkill", "-9", "-f", "ovsdb-server"]),
            ("pkill ryu-manager", ["pkill", "-9", "-f", "ryu-manager"]),
            ("pkill faucet", ["pkill", "-9", "-f", "faucet"]),
            ("pkill telemetry_exporter", ["pkill", "-9", "-f", "telemetry_exporter"]),
            ("pkill sdwan_controller", ["pkill", "-9", "-f", "sdwan_controller"]),
        ]

        for name, cmd in cleanup_tasks:
            try:
                subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
                print_ok(f"{name}")
            except Exception:
                print_dim(f"{name} (skipped)")

        # Clean OVS bridges
        for br in ["br0", "WAN_MPLS", "WAN_FIVEG", "WAN_INET", "WAN_VPN", "WAN_LTE"]:
            subprocess.run(["ovs-vsctl", "--if-exists", "del-br", br], stdin=subprocess.DEVNULL, capture_output=True)
        print_ok("OVS bridges cleaned")

        # Delete stale veth interfaces
        result = subprocess.run(["ip", "-o", "link", "show", "type", "veth"],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True)
        deleted = 0
        for line in result.stdout.split('\n'):
            if any(x in line for x in ['veth', 'blgw', 'ntd1', 'hcmd', 'dcgw']):
                parts = line.split(':')
                if len(parts) >= 2:
                    iface = parts[1].strip().split('@')[0]
                    subprocess.run(["ip", "link", "del", iface], stdin=subprocess.DEVNULL, capture_output=True)
                    deleted += 1
        print_ok(f"Stale veth interfaces removed: {deleted}")

        subprocess.run(
            [
                "rm", "-f",
                "/tmp/sdn_flow_errors", "/tmp/sdn_cpu_boost", "/tmp/sdn_fsent_boost",
                "/tmp/sdn_disconnections", "/tmp/sdn_controller_reset", "/tmp/sdn_extra_ports_down",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
        time.sleep(2)

    def _drain_topo_stdout(self):
        """Đọc liên tục stdout của topo_proc để tránh đầy pipe 64KB làm treo SDWANController/Flask."""
        log_path = Path("data/logs/topo_daemon.log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(log_path, "w", encoding="utf-8") as lf:
                if self.topo_proc and self.topo_proc.stdout:
                    for line in self.topo_proc.stdout:
                        lf.write(line)
                        lf.flush()
        except Exception:
            pass

    def start_topology(self, phase: int = 14):
        """Start Mininet + SDWAN Controller (+ Phase 14 SDN Exporters) together."""
        print_banner(f"STARTING MININET PHASE {phase} + CONTROLLERS", Colors.BLUE)

        self.aggressive_cleanup()

        print_info(f"Launching enterprise_topo.py --phase={phase} --no-cli --daemon")
        self.topo_proc = subprocess.Popen(
            [PYTHON, "-u", "topology/enterprise_topo.py",
             f"--phase={phase}", "--no-cli", "--daemon"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )

        # Wait for controller + (optional) Phase 14 SDN Exporters
        print_section("Waiting for Controller", Icons.WAIT)
        controller_ready = False
        sdn_ready = (phase < 14)
        start_time = time.time()
        topo_lines = []

        for line in self.topo_proc.stdout:
            clean_line = line.strip()
            topo_lines.append(clean_line)

            # Show important lines only
            if any(kw in clean_line for kw in [
                'PHASE', 'NET', 'WAN', 'SD-WAN', 'OSPF', 'VRRP',
                'HAProxy', 'Controller', 'API', 'Error', 'RTNETLINK', 'SDN'
            ]):
                print_dim(f"[Topo] {clean_line}")

            if "SD-WAN Controller active" in clean_line or "REST API started" in clean_line:
                print_ok("SDWAN Controller active (API: http://localhost:7070)")
                controller_ready = True
            if "SDN Controller & Telemetry Exporters active" in clean_line or "DAEMON" in clean_line:
                print_ok("Phase 14 SDN Telemetry Exporters active (:9302, :9303)")
                sdn_ready = True
            if "Error creating interface pair" in clean_line or "RTNETLINK answers: File exists" in clean_line:
                print_warn("Interface conflict detected!")
            if controller_ready and sdn_ready:
                break
            if time.time() - start_time > 210:
                print_fail("Startup timeout (210s)")
                break

        if not controller_ready:
            print_fail("Controller failed to start")
            if self.topo_proc:
                self.topo_proc.terminate()
            raise RuntimeError("Controller startup failed")

        # Giữ drain stdout nền để pipe của enterprise_topo.py không bị đầy 64KB
        self._topo_drain_thread = threading.Thread(
            target=self._drain_topo_stdout,
            name="topo-stdout-drain",
            daemon=True,
        )
        self._topo_drain_thread.start()
        self._restore_tty()

        # Wait for OSPF convergence
        print_section("OSPF Convergence", Icons.TIMER)
        for i in range(30, 0, -5):
            print_progress_bar(30 - i, 30, f"Waiting {i}s ")
            time.sleep(5)
        print_progress_bar(30, 30, "Waiting 0s ")
        print_ok("OSPF convergence complete")

        # Verify controller API & Phase 14 exporters
        self._wait_for_api()
        if phase >= 14:
            self._wait_for_exporters()

    def start_topology_phase10(self):
        """Backward-compatible wrapper cho Phase 10."""
        self.start_topology(phase=10)

    def _wait_for_exporters(self, timeout=30):
        """Wait for Phase 14 Faucet (:9302) and Gauge (:9303) exporters."""
        import requests
        print_section("SDN Exporters Health Check", Icons.NETWORK)
        start = time.time()
        while time.time() - start < timeout:
            try:
                r1 = requests.get("http://localhost:9302/metrics", timeout=2)
                r2 = requests.get("http://localhost:9303/metrics", timeout=2)
                if r1.status_code == 200 and r2.status_code == 200:
                    print_ok("Exporters healthy: :9302 (Faucet) & :9303 (Gauge)")
                    return True
            except Exception:
                pass
            time.sleep(1)
        raise RuntimeError("SDN Telemetry Exporters (:9302/:9303) not ready")

    def _wait_for_api(self, timeout=30):
        """Wait for REST API to be ready"""
        import requests
        print_section("API Health Check", Icons.NETWORK)
        start = time.time()
        last_err = None
        while time.time() - start < timeout:
            if self.topo_proc and self.topo_proc.poll() is not None:
                raise RuntimeError(
                    f"Topology daemon exited prematurely (rc={self.topo_proc.returncode}). "
                    f"Check data/logs/topo_daemon.log"
                )
            try:
                r = requests.get("http://localhost:7070/api/health", timeout=2)
                if r.status_code == 200:
                    health = r.json()
                    print_ok(f"API healthy: {health.get('paths_up')} paths up, proactive={health.get('proactive_enabled')}")
                    return True
                last_err = f"HTTP {r.status_code}: {r.text[:120]}"
            except Exception as e:
                last_err = str(e)
            time.sleep(1)
        raise RuntimeError(f"Controller API not ready ({last_err})")

    @staticmethod
    def _restore_tty():
        """Khôi phục chế độ xuống dòng bình thường cho TTY nếu Mininet/subshell làm lệch."""
        if sys.platform != "win32" and Path("/dev/tty").exists():
            subprocess.run(
                ["stty", "-F", "/dev/tty", "opost", "onlcr", "echo"],
                stdin=subprocess.DEVNULL,
                check=False,
                stderr=subprocess.DEVNULL,
            )

    def run_tests(self):
        """Run comprehensive test suite with live streaming output."""
        self._restore_tty()
        if self.mode == "e2e":
            print_banner("RUNNING LIVE E2E SELF-HEALING TESTS (PPO + LSTM)", Colors.MAGENTA)
            cmd = [
                PYTHON, "-u", "tests/live_test_e2e_self_healing.py",
                "--dry-run" if self.dry_run else "--live",
                "--warmup", str(self.warmup_sec),
            ]
            timeout_sec = max(600, int(self.warmup_sec) + 750)
        else:
            print_banner("RUNNING LIVE LSTM TESTS", Colors.MAGENTA)
            cmd = [PYTHON, "-u", "tests/live_test_lstm.py"]
            timeout_sec = 300

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )

        output_lines: List[str] = []
        timed_out = False

        def _kill_on_timeout():
            nonlocal timed_out
            timed_out = True
            print_fail(f"Test suite timed out after {timeout_sec}s — terminating...")
            try:
                proc.terminate()
                time.sleep(2)
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass

        timer = threading.Timer(timeout_sec, _kill_on_timeout)
        timer.daemon = True
        timer.start()

        try:
            if proc.stdout:
                for line in proc.stdout:
                    output_lines.append(line)
                    print(line, end="", flush=True)
        finally:
            timer.cancel()

        returncode = proc.wait()
        self._restore_tty()
        full_output = "".join(output_lines)

        # Parse test output for results
        self._parse_test_output(full_output)

        return (returncode == 0) and (not timed_out)

    def _parse_test_output(self, output: str):
        """Parse test output to extract results"""
        lines = output.split('\n')
        in_summary = False
        for line in lines:
            if 'TEST SUMMARY' in line:
                in_summary = True
                continue
            if in_summary and 'Overall:' in line:
                m = re.search(r'Overall:\s*(\d+)/(\d+)', line)
                if m:
                    passed, total = int(m.group(1)), int(m.group(2))
                    self.results.append(TestResult(
                        name="OVERALL",
                        passed=(passed == total),
                        details=f"{passed}/{total} tests passed",
                    ))
                break
            if in_summary and ('PASS' in line or 'FAIL' in line):
                # Extract test name
                parts = line.split()
                if len(parts) >= 2:
                    status = parts[0]
                    name = ' '.join(parts[1:])
                    self.results.append(TestResult(
                        name=name,
                        passed=(status == 'PASS'),
                    ))

    def _print_formatted_output(self, stdout: str, stderr: str):
        """Print formatted test output"""
        print(f"\n{Colors.BOLD}{Colors.CYAN}{'='*70}{Colors.RESET}")
        print(f"{Colors.BOLD}{Colors.CYAN}  TEST OUTPUT{Colors.RESET}")
        print(f"{Colors.BOLD}{Colors.CYAN}{'='*70}{Colors.RESET}")

        # Filter and format key lines
        for line in stdout.split('\n'):
            if any(kw in line for kw in ['STEP', 'PASS', 'FAIL', '✅', '❌', '⚠️', 'ℹ️', '▶']):
                if 'PASS' in line and 'FAIL' not in line:
                    print(f"  {Colors.GREEN}{line}{Colors.RESET}")
                elif 'FAIL' in line:
                    print(f"  {Colors.RED}{line}{Colors.RESET}")
                elif '⚠️' in line or 'WARNING' in line.upper():
                    print(f"  {Colors.YELLOW}{line}{Colors.RESET}")
                elif '▶' in line or 'STEP' in line:
                    print(f"  {Colors.BOLD}{Colors.MAGENTA}{line}{Colors.RESET}")
                else:
                    print(f"  {line}")

        if stderr:
            print(f"\n  {Colors.RED}STDERR:{Colors.RESET}")
            for line in stderr.split('\n')[-30:]:
                if line.strip():
                    print(f"  {Colors.RED}{line}{Colors.RESET}")

    def cleanup(self):
        """Clean up processes"""
        print_section("Cleanup", Icons.CLEAN)
        if self.topo_proc:
            print_info("Sending SIGINT to topology process...")
            self.topo_proc.send_signal(signal.SIGINT)
            try:
                self.topo_proc.wait(timeout=15)
                print_ok("Topology process terminated gracefully")
            except:
                self.topo_proc.kill()
                print_warn("Topology process killed")
        self.aggressive_cleanup()
        self._restore_tty()
        print_ok("Cleanup complete")

    def get_summary(self) -> Dict[str, Any]:
        """Get test run summary"""
        elapsed = time.time() - self.start_time if self.start_time else 0
        passed = sum(1 for r in self.results if r.passed)
        total = len([r for r in self.results if r.name != 'OVERALL'])

        return {
            'timestamp': datetime.now().isoformat(),
            'elapsed_seconds': round(elapsed, 1),
            'total_tests': total,
            'passed': passed,
            'failed': total - passed,
            'success_rate': round(passed / total * 100, 1) if total > 0 else 0,
            'results': [r.to_dict() for r in self.results],
        }

    def run(self):
        """Run full test suite"""
        self.start_time = time.time()
        self.running = True
        try:
            self.start_topology(phase=self.phase)
            success = self.run_tests()
            return success
        except KeyboardInterrupt:
            print(f"\n{Colors.YELLOW}{Icons.WARNING} Interrupted by user{Colors.RESET}")
            return False
        except Exception as e:
            print(f"\n{Colors.RED}{Icons.CROSS} Error: {e}{Colors.RESET}")
            import traceback
            traceback.print_exc()
            return False
        finally:
            self.cleanup()


def _parse_args():
    parser = argparse.ArgumentParser(description="Live SD-WAN & PPO Self-Healing Test Runner")
    parser.add_argument(
        "--mode",
        choices=["e2e", "lstm"],
        default="e2e",
        help="e2e = Phase 14 PPO + LSTM thực chiến (mặc định); lstm = Phase 10 LSTM legacy",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Chạy ActionExecutor của PPO ở chế độ dry-run (chỉ áp dụng cho mode=e2e)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Chạy ActionExecutor của PPO ở chế độ live thực thi thật (mặc định cho mode=e2e)",
    )
    parser.add_argument(
        "--warmup",
        type=float,
        default=130.0,
        help="Thời gian warm-up LSTM ở Stage 1 cho mode=e2e (giây)",
    )
    return parser.parse_args()


def main():
    args = _parse_args()
    dry_run = True if args.dry_run and not args.live else False
    phase = 14 if args.mode == "e2e" else 10

    print_banner(f"LIVE {'PPO + LSTM E2E' if args.mode == 'e2e' else 'LSTM'} TEST RUNNER", Colors.CYAN, 80)

    print(f"{Colors.BOLD}This will run the complete test pipeline:{Colors.RESET}")
    steps = [
        (Icons.CLEAN, "Aggressive cleanup (mn -c + kill + delete veth + /tmp flags)"),
        (Icons.ROCKET, f"Start Mininet Phase {phase} (Mininet + SDWAN Controller{' + SDN Exporters' if phase >= 14 else ''})"),
        (Icons.TIMER, "Wait for OSPF convergence + API/Exporters ready"),
        (Icons.BRAIN, "Run 7-stage PPO + LSTM live self-healing suite" if args.mode == "e2e" else "Run 8 LSTM/SD-WAN tests"),
        (Icons.CLEAN, "Cleanup"),
    ]
    for i, (icon, desc) in enumerate(steps, 1):
        print(f"  {Colors.BOLD}{i}.{Colors.RESET} {icon}  {desc}")
    print()

    # Check sudo
    if os.geteuid() != 0:
        print_fail(f"This script requires sudo. Run with:")
        print_info(f"sudo -E {PYTHON} tests/run_live_test.py --mode {args.mode}")
        return 1

    # Check Mininet
    if not Path("/usr/bin/mn").exists() and not Path("/usr/local/bin/mn").exists():
        print_fail("Mininet not found. Install with: sudo apt install mininet")
        return 1

    runner = LiveTestRunner(mode=args.mode, dry_run=dry_run, warmup_sec=args.warmup)
    success = runner.run()

    # Print final summary
    summary = runner.get_summary()
    print_banner("FINAL SUMMARY", Colors.GREEN if success else Colors.RED, 80)

    print_kv("Timestamp", summary['timestamp'])
    print_kv("Duration", f"{summary['elapsed_seconds']}s")
    print_kv("Tests Run", str(summary['total_tests']))
    print_kv("Passed", f"{Colors.GREEN}{summary['passed']}{Colors.RESET}")
    print_kv("Failed", f"{Colors.RED}{summary['failed']}{Colors.RESET}")
    print_kv("Success Rate", f"{Colors.BOLD}{summary['success_rate']}%{Colors.RESET}")

    print(f"\n{Colors.BOLD}Test Details:{Colors.RESET}")
    for r in summary['results']:
        if r['name'] == 'OVERALL':
            continue
        status = f"{Colors.GREEN}{Icons.PASS}{Colors.RESET}" if r['passed'] else f"{Colors.RED}{Icons.FAIL}{Colors.RESET}"
        print(f"  {status}  {r['name']}")
        if r['details']:
            print(f"      {Colors.DIM}{r['details']}{Colors.RESET}")

    if success:
        print(f"\n{Colors.BG_GREEN}{Colors.BOLD}{Colors.WHITE} 🎉 ALL TESTS PASSED! {Colors.RESET}")
        return 0
    else:
        print(f"\n{Colors.BG_RED}{Colors.BOLD}{Colors.WHITE} ❌ SOME TESTS FAILED {Colors.RESET}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
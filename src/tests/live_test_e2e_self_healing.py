#!/usr/bin/env python3
"""
tests/live_test_e2e_self_healing.py
===================================
Kiểm thử End-to-End thực tế cho cơ chế tự phục hồi song song:
  - Tầng SD-WAN (Proactive): Pure-LSTM + 3 nguyên tắc + DSCP PBR (:7070)
  - Tầng SDN/OVS (Reactive): PPO Agent (Macro) + ContextMetadataParser + ActionExecutor (Micro)

Luồng chạy sát thực tế ("Đang hoạt động bình thường → Bất ngờ lỗi → Tự phục hồi"):
  Stage 0: Kiểm tra sức khỏe Phase 14 (SD-WAN :7070, Exporters :9302/:9303, OVS bridges)
  Stage 1: Vận hành bình thường + Traffic nền thật (VoIP DSCP 46 + Elastic TCP) + LSTM warm-up
  Stage 2: Nghẽn WAN MPLS đột ngột (tải thật iperf3 + tc netem) -> LSTM Proactive Steer MPLS->FIVEG
  Stage 3: Suy hao nặng WAN đang dùng (tc netem loss 45% / link down) -> Reactive + Emergency Override
  Stage 4: Sự cố cổng Switch bất ngờ (ip link down cổng OVS) -> PPO RESET_PORTS (a=1)
  Stage 5: Lỗi bảng luồng OpenFlow bất ngờ (ovs-ofctl add-flow drop/bad-out) -> PPO BESPOKE_SELF_HEAL (a=3)
  Stage 6: Mất kết nối Datapath bất ngờ (FAUCET_RELOAD) -> PPO RESTART_SWITCH (a=2)
  Stage 7: Sự cố kép đồng thời (WAN degradation + SDN FLOW_ERROR) -> Cả 2 phân hệ tự chữa song song

Chạy độc lập (sau khi đã bật Phase 14):
  sudo -E .venv/bin/python3 tests/live_test_e2e_self_healing.py --live

Hoặc chạy trọn gói tự động qua runner:
  sudo -E .venv/bin/python3 tests/run_live_test.py --mode e2e --live
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
import yaml

SRC_ROOT = Path(__file__).resolve().parents[1]
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass

from ai_engine.ppo_agent.inference import ACTION_NAMES, SDNInference

API_BASE = "http://localhost:7070"
FAUCET_URL = "http://localhost:9302"
GAUGE_URL = "http://localhost:9303"

DC_WEB01_IP = "10.100.10.11"
DC_WEB02_IP = "10.100.10.12"
DC_MPLS_IP = "172.16.10.4"
DC_FIVEG_IP = "172.16.40.4"


# =============================================================================
# Data Models
# =============================================================================


@dataclass
class StageResult:
    stage: str
    name: str
    passed: bool
    t_inject: Optional[float] = None
    t_detect: Optional[float] = None
    t_recover: Optional[float] = None
    mttd_sec: Optional[float] = None
    mttr_sec: Optional[float] = None
    expected_action: str = ""
    observed_actions: List[str] = field(default_factory=list)
    target_localized: str = ""
    voip_rtt_before_ms: Optional[float] = None
    voip_rtt_during_ms: Optional[float] = None
    voip_rtt_after_ms: Optional[float] = None
    voip_loss_before_pct: Optional[float] = None
    voip_loss_during_pct: Optional[float] = None
    voip_loss_after_pct: Optional[float] = None
    details: str = ""


# =============================================================================
# Mininet Namespace & System Execution Helper
# =============================================================================


class MnExecHelper:
    """Tìm PID của node Mininet trong /proc và thực thi lệnh trực tiếp trong namespace."""

    def __init__(self, wan_cfg_path: Path = SRC_ROOT / "config" / "wan_paths.yaml") -> None:
        self._pid_cache: Dict[str, int] = {}
        self._wan_cfg = self._load_wan_cfg(wan_cfg_path)

    @staticmethod
    def _load_wan_cfg(path: Path) -> dict:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        return {}

    def find_node_pid(self, node_name: str) -> Optional[int]:
        """Quét /proc/*/cmdline tìm tiến trình `mininet:<node_name>`."""
        cached = self._pid_cache.get(node_name)
        if cached and Path(f"/proc/{cached}").exists():
            return cached

        proc_dir = Path("/proc")
        if proc_dir.exists():
            marker = f"mininet:{node_name}"
            for entry in proc_dir.iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    cmdline = (entry / "cmdline").read_bytes().decode("utf-8", errors="ignore")
                    tokens = [t for t in cmdline.split("\x00") if t]
                    if any(t == marker or t.endswith(f":{node_name}") for t in tokens):
                        pid = int(entry.name)
                        self._pid_cache[node_name] = pid
                        return pid
                except Exception:
                    continue
        return None

    def run_root(self, cmd: str, timeout: int = 10) -> Tuple[int, str, str]:
        """Chạy lệnh trên root host namespace."""
        try:
            res = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
            return res.returncode, res.stdout.strip(), res.stderr.strip()
        except subprocess.TimeoutExpired:
            return 124, "", f"timeout: {cmd}"

    def run_in_node(self, node_name: str, cmd: str, timeout: int = 10) -> Tuple[int, str, str]:
        """Chạy lệnh bên trong network namespace của node Mininet."""
        pid = self.find_node_pid(node_name)
        if pid is None:
            return 1, "", f"Mininet node PID not found for {node_name}"
        full_cmd = f"mnexec -a {pid} bash -lc {json.dumps(cmd)}"
        return self.run_root(full_cmd, timeout=timeout)

    def popen_in_node(self, node_name: str, cmd: str) -> Optional[subprocess.Popen]:
        """Khởi chạy tiến trình nền bên trong namespace của node Mininet."""
        pid = self.find_node_pid(node_name)
        if pid is None:
            return None
        return subprocess.Popen(
            ["mnexec", "-a", str(pid), "bash", "-lc", cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

    def apply_wan_netem(
        self,
        sw_intf: str,
        delay_ms: float,
        jitter_ms: float,
        loss_pct: float,
        bw_mbps: float,
        corr_pct: float = 25.0,
    ) -> bool:
        """Áp dụng tc HTB + netem trực tiếp lên interface phía WAN switch (tránh double delay)."""
        cmds = [
            f"tc qdisc del dev {sw_intf} root 2>/dev/null || true",
            f"tc qdisc add dev {sw_intf} root handle 1: htb default 10",
            f"tc class add dev {sw_intf} parent 1: classid 1:1 htb rate {bw_mbps}mbit ceil {bw_mbps}mbit",
            f"tc class add dev {sw_intf} parent 1:1 classid 1:10 htb rate {bw_mbps}mbit ceil {bw_mbps}mbit",
            (
                f"tc qdisc add dev {sw_intf} parent 1:10 handle 10: "
                f"netem delay {delay_ms}ms {jitter_ms}ms {corr_pct}% loss {loss_pct}%"
            ),
        ]
        rc, _, _ = self.run_root(" && ".join(cmds))
        return rc == 0

    def restore_wan_netem(self, path_name: str) -> None:
        """Khôi phục cấu hình netem chuẩn từ config/wan_paths.yaml cho đường WAN."""
        profile = (self._wan_cfg.get("paths") or {}).get(path_name, {})
        if not profile:
            return
        intf_map = {
            "MPLS": ["blgw_mpls_s", "ntd1_mpls_s", "hcmd_mpls_s", "dcgw_mpls_s"],
            "FIVEG": ["blgw_5g_s", "ntd1_5g_s", "hcmd_5g_s", "dcgw_5g_s"],
            "INET": ["blgw_inet_s", "ntd1_inet_s", "hcmd_inet_s", "dcgw_inet_s"],
        }
        gw_intf_map = {
            "MPLS": ("BL_GW", "blgw_mpls_g"),
            "FIVEG": ("BL_GW", "blgw_5g_g"),
            "INET": ("BL_GW", "blgw_inet_g"),
        }
        if path_name in gw_intf_map:
            gw_node, gw_intf = gw_intf_map[path_name]
            self.run_in_node(gw_node, f"ip link set dev {gw_intf} up 2>/dev/null || true")

        for sw_intf in intf_map.get(path_name, []):
            if Path(f"/sys/class/net/{sw_intf}").exists():
                self.run_root(f"ip link set dev {sw_intf} up 2>/dev/null || true")
                self.apply_wan_netem(
                    sw_intf=sw_intf,
                    delay_ms=profile.get("delay_ms", 20),
                    jitter_ms=profile.get("jitter_ms", 2),
                    loss_pct=profile.get("loss_pct", 0.1),
                    bw_mbps=profile.get("bandwidth_mbps", 100),
                    corr_pct=profile.get("correlation_pct", 25),
                )


# =============================================================================
# Real Background Traffic & Continuous QoS Probe
# =============================================================================


class BackgroundTrafficManager:
    """Quản lý traffic nền thực tế (VoIP DSCP 46 + Elastic TCP) và đo RTT/Loss liên tục."""

    def __init__(self, mn: MnExecHelper) -> None:
        self.mn = mn
        self._procs: List[subprocess.Popen] = []
        self._probe_proc: Optional[subprocess.Popen] = None
        self._probe_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        # (timestamp, rtt_ms or None if lost)
        self.samples: List[Tuple[float, Optional[float]]] = []
        self._last_seq: Optional[int] = None

    def setup_dscp_pbr_marking(self) -> None:
        """Đảm bảo DSCP marking (VoIP UDP/5060 & 10000-20000 -> EF 46) hoạt động trên GW."""
        for gw in ("BL_GW", "NT_DIST01", "HCM_DIST01", "DC_SP_GW"):
            if self.mn.find_node_pid(gw) is None:
                continue
            cmds = (
                "iptables -t mangle -D FORWARD -p udp --dport 5060 -j DSCP --set-dscp 46 2>/dev/null || true; "
                "iptables -t mangle -A FORWARD -p udp --dport 5060 -j DSCP --set-dscp 46; "
                "iptables -t mangle -D FORWARD -p udp --dport 10000:20000 -j DSCP --set-dscp 46 2>/dev/null || true; "
                "iptables -t mangle -A FORWARD -p udp --dport 10000:20000 -j DSCP --set-dscp 46"
            )
            self.mn.run_in_node(gw, cmds)

    def start(self) -> bool:
        """Khởi động iperf3 servers tại DC và traffic nền + probe từ BL."""
        if self.mn.find_node_pid("DC_WEB01") is None or self.mn.find_node_pid("BL_ADM01") is None:
            return False

        self.setup_dscp_pbr_marking()

        # 1. Start iperf3 servers trên DC_WEB01 (VoIP/Elastic) và DC_WEB02 (Burst)
        # Chuyển hướng >/dev/null 2>&1 để daemon không giữ pipe stdout/stderr làm subprocess.run bị timeout
        self.mn.run_in_node("DC_WEB01", "pkill -9 iperf3 2>/dev/null || true")
        self.mn.run_in_node("DC_WEB01", "iperf3 -s -p 5060 -D >/dev/null 2>&1 && iperf3 -s -p 5201 -D >/dev/null 2>&1")
        if self.mn.find_node_pid("DC_WEB02") is not None:
            self.mn.run_in_node("DC_WEB02", "pkill -9 iperf3 2>/dev/null || true")
            self.mn.run_in_node("DC_WEB02", "iperf3 -s -p 5202 -D >/dev/null 2>&1")

        # 2. Steady VoIP stream (DSCP 46 / TOS 0xb8, 2 Mbps) từ BL_ADM01 -> DC_WEB01
        voip_proc = self.mn.popen_in_node(
            "BL_ADM01",
            f"iperf3 -c {DC_WEB01_IP} -p 5060 -u -b 2M -S 0xb8 -t 1200 >/dev/null 2>&1",
        )
        if voip_proc:
            self._procs.append(voip_proc)

        # 3. Steady Elastic TCP stream (10 Mbps) từ BL_ACC01 -> DC_WEB01
        elastic_host = "BL_ACC01" if self.mn.find_node_pid("BL_ACC01") else "BL_ADM02"
        elastic_proc = self.mn.popen_in_node(
            elastic_host,
            f"iperf3 -c {DC_WEB01_IP} -p 5201 -b 10M -t 1200 >/dev/null 2>&1",
        )
        if elastic_proc:
            self._procs.append(elastic_proc)

        # 4. Continuous VoIP QoS ping probe (TOS 0xb8, interval 1s)
        self._stop_event.clear()
        self._probe_proc = self.mn.popen_in_node(
            "BL_ADM01",
            f"stdbuf -oL ping -i 1 -O -Q 0xb8 {DC_WEB01_IP}",
        )
        if self._probe_proc:
            self._probe_thread = threading.Thread(
                target=self._read_ping_loop,
                name="voip-probe-reader",
                daemon=True,
            )
            self._probe_thread.start()

        return True

    def _read_ping_loop(self) -> None:
        if not self._probe_proc or not self._probe_proc.stdout:
            return
        for raw_line in self._probe_proc.stdout:
            if self._stop_event.is_set():
                break
            line = raw_line.strip()
            now = time.time()
            m_ok = re.search(r"icmp_seq=(\d+).*time=([0-9.]+)\s*ms", line)
            if m_ok:
                seq = int(m_ok.group(1))
                rtt = float(m_ok.group(2))
                with self._lock:
                    if self._last_seq is not None and seq > self._last_seq + 1:
                        for _ in range(seq - self._last_seq - 1):
                            self.samples.append((now, None))
                    self._last_seq = seq
                    self.samples.append((now, rtt))
            elif "no answer yet" in line.lower() or "unreachable" in line.lower():
                with self._lock:
                    self.samples.append((now, None))

    def get_window_stats(self, t_start: float, t_end: float) -> Tuple[Optional[float], Optional[float]]:
        """Trả về (avg_rtt_ms, loss_pct) trong khoảng [t_start, t_end]."""
        with self._lock:
            window = [rtt for ts, rtt in self.samples if t_start <= ts <= t_end]
        if not window:
            return None, None
        valid = [r for r in window if r is not None]
        loss_pct = (len(window) - len(valid)) / len(window) * 100.0
        avg_rtt = (sum(valid) / len(valid)) if valid else None
        return (round(avg_rtt, 2) if avg_rtt is not None else None), round(loss_pct, 2)

    def start_mpls_congestion_burst(self, duration_sec: int = 90) -> Optional[subprocess.Popen]:
        """Phát luồng tải lớn qua MPLS (TOS 0xb8) để đẩy utilization MPLS > 85% một cách tự nhiên."""
        burst_host = "BL_ADM02" if self.mn.find_node_pid("BL_ADM02") else "BL_ADM01"
        target_ip = DC_WEB02_IP if self.mn.find_node_pid("DC_WEB02") else DC_WEB01_IP
        port = 5202 if target_ip == DC_WEB02_IP else 5060
        proc = self.mn.popen_in_node(
            burst_host,
            f"iperf3 -c {target_ip} -p {port} -u -b 92M -S 0xb8 -t {duration_sec} >/dev/null 2>&1",
        )
        if proc:
            self._procs.append(proc)
        return proc

    def stop(self) -> None:
        self._stop_event.set()
        for p in [self._probe_proc, *self._procs]:
            if p and p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=2)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
        for host in ("BL_ADM01", "BL_ADM02", "BL_ACC01", "DC_WEB01", "DC_WEB02"):
            if self.mn.find_node_pid(host) is not None:
                self.mn.run_in_node(host, "pkill -9 iperf3 2>/dev/null || true; pkill -9 ping 2>/dev/null || true")


# =============================================================================
# Background PPO Live Inference Runner
# =============================================================================


class LivePPOAgentRunner:
    """Chạy SDNInference ở luồng nền và lưu lịch sử quyết định để đánh giá MTTD/MTTR."""

    def __init__(
        self,
        dry_run: bool = False,
        interval_sec: float = 10.0,
        log_path: Path = SRC_ROOT / "data" / "logs" / "e2e_ppo_decisions.jsonl",
    ) -> None:
        self.dry_run = dry_run
        self.interval_sec = interval_sec
        self.log_path = log_path
        self.agent = SDNInference(
            dry_run=dry_run,
            interval_sec=interval_sec,
            faucet_api_url=FAUCET_URL,
            log_path=log_path,
        )
        self.records: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._running = False

    def start(self) -> None:
        if self.log_path.exists():
            self.log_path.unlink()
        self.agent.load_model()
        self.agent.load_scaler()
        self.agent.setup_collector()
        self.agent.setup_executor()
        self.agent.setup_log()

        try:
            self.agent._collector.query_direct_exporters()
        except Exception:
            pass

        self._running = True
        self._thread = threading.Thread(target=self._loop, name="ppo-live-agent", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        step = 0
        while self._running:
            time.sleep(self.interval_sec)
            if not self._running:
                break
            step += 1
            try:
                raw_vec, fault_label, context = self.agent.collect_state()
                s_norm = self.agent.preprocess(raw_vec)
                action = self.agent.predict(s_norm)
                exec_res = self.agent._executor.execute(action=action, phi_t=fault_label, context=context)
                self.agent._log_decision(
                    step=step,
                    raw_vec=raw_vec,
                    s_norm=s_norm,
                    fault_label=fault_label,
                    action=action,
                    context=context,
                    exec_result_str=str(exec_res),
                )
                rec = {
                    "step": step,
                    "ts": time.time(),
                    "action": action,
                    "action_name": ACTION_NAMES.get(action, str(action)),
                    "context": context,
                    "exec_result": {
                        "success": exec_res.success,
                        "target_dpid": exec_res.target_dpid,
                        "target_port": exec_res.target_port,
                        "error_cookie": exec_res.error_cookie,
                        "detail": exec_res.detail,
                        "verified": exec_res.verified,
                    },
                    "raw_state": raw_vec.tolist(),
                }
                with self._lock:
                    self.records.append(rec)
            except Exception as exc:
                print(f"  [PPO-Runner] Step {step} error: {exc}")

    def get_records_since(self, t_start: float) -> List[Dict[str, Any]]:
        with self._lock:
            return [r for r in self.records if r["ts"] >= t_start]

    def stop(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=self.interval_sec + 2)


# =============================================================================
# E2E Self-Healing Test Suite
# =============================================================================


class E2ESelfHealingSuite:
    """Điều phối 7 giai đoạn kiểm thử thực tế PPO + Pure-LSTM."""

    def __init__(
        self,
        dry_run: bool = False,
        warmup_sec: float = 130.0,
        ppo_interval: float = 10.0,
        jitter_max_sec: float = 6.0,
        report_path: Path = SRC_ROOT / "data" / "logs" / "e2e_self_healing_report.json",
    ) -> None:
        self.dry_run = dry_run
        self.warmup_sec = warmup_sec
        self.ppo_interval = ppo_interval
        self.jitter_max_sec = jitter_max_sec
        self.report_path = report_path

        self.mn = MnExecHelper()
        self.traffic = BackgroundTrafficManager(self.mn)
        self.ppo = LivePPOAgentRunner(dry_run=dry_run, interval_sec=ppo_interval)
        self.results: List[StageResult] = []
        self._fault_cleanup_ifaces: List[str] = []
        self._fault_cleanup_switches: List[str] = []

    @staticmethod
    def _api_get(endpoint: str) -> Optional[dict]:
        try:
            r = requests.get(f"{API_BASE}{endpoint}", timeout=5)
            r.raise_for_status()
            return r.json()
        except Exception:
            return None

    @staticmethod
    def _fetch_gauge_metrics() -> Dict[str, float]:
        out: Dict[str, float] = {}
        try:
            r = requests.get(f"{GAUGE_URL}/metrics", timeout=3)
            if r.status_code == 200:
                for line in r.text.splitlines():
                    if not line or line.startswith("#") or "{" in line:
                        continue
                    parts = line.split()
                    if len(parts) >= 2:
                        out[parts[0]] = float(parts[1])
        except Exception:
            pass
        return out

    def _random_jitter(self, label: str) -> None:
        if self.jitter_max_sec <= 0:
            return
        delay = random.uniform(1.5, self.jitter_max_sec)
        print(f"  ⏳ Jitter tự nhiên trước {label}: {delay:.1f}s...")
        time.sleep(delay)

    def _select_test_switch_port(self) -> Tuple[str, int, str]:
        """Chọn 1 interface cổng access/switch thực tế (tránh interface WAN)."""
        net_dir = Path("/sys/class/net")
        if net_dir.exists():
            for p in sorted(net_dir.iterdir(), key=lambda x: x.name):
                name = p.name
                if "-eth" not in name:
                    continue
                if any(k in name for k in ("_mpls_", "_5g_", "_inet_")):
                    continue
                # Ưu tiên NT_ACC01 hoặc BL_SW
                if name.startswith(("NT_ACC01-eth", "BL_SW-eth")):
                    sw, pstr = name.split("-eth", 1)
                    digits = "".join(ch for ch in pstr if ch.isdigit())
                    if digits:
                        return sw, int(digits), name
            for p in sorted(net_dir.iterdir(), key=lambda x: x.name):
                if "-eth" in p.name:
                    sw, pstr = p.name.split("-eth", 1)
                    digits = "".join(ch for ch in pstr if ch.isdigit())
                    if digits:
                        return sw, int(digits), p.name
        return "NT_ACC01", 1, "NT_ACC01-eth1"

    def _wait_ppo_action(
        self,
        t_since: float,
        expected_action: int,
        timeout_sec: float = 45.0,
    ) -> Tuple[Optional[dict], List[str]]:
        """Chờ PPO Agent phát hiện và xuất hành động kỳ vọng."""
        deadline = time.time() + timeout_sec
        seen: List[str] = []
        while time.time() < deadline:
            recs = self.ppo.get_records_since(t_since)
            seen = [r["action_name"] for r in recs]
            for r in recs:
                if r["action"] == expected_action:
                    return r, seen
            time.sleep(1.5)
        return None, seen

    def _wait_ppo_return_noop(self, t_since: float, timeout_sec: float = 35.0) -> bool:
        """Xác nhận sau khi tự phục hồi PPO quay lại NO_OP."""
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            recs = self.ppo.get_records_since(t_since)
            if recs and recs[-1]["action"] == 0:
                return True
            time.sleep(1.5)
        return False

    # -------------------------------------------------------------------------
    # Stages 0 - 7
    # -------------------------------------------------------------------------

    def stage_0_health_check(self) -> StageResult:
        print("\n[STAGE 0] Kiểm tra Phase 14 (SD-WAN :7070, Exporters :9302/:9303)")
        health = self._api_get("/api/health")
        faucet_ok = False
        gauge_ok = False
        try:
            faucet_ok = requests.get(f"{FAUCET_URL}/metrics", timeout=3).status_code == 200
            gauge_ok = requests.get(f"{GAUGE_URL}/metrics", timeout=3).status_code == 200
        except Exception:
            pass

        status = self._api_get("/api/status") or {}
        up_paths = [k for k, v in status.items() if v.get("status") == "UP"]
        ok = bool(health and faucet_ok and gauge_ok and len(up_paths) >= 3)
        details = f"paths_up={up_paths}, faucet_9302={faucet_ok}, gauge_9303={gauge_ok}"
        print(f"  -> {details}")
        return StageResult(stage="S0", name="Phase 14 Health Check", passed=ok, details=details)

    def stage_1_baseline_steady_state(self) -> StageResult:
        print(f"\n[STAGE 1] Hoạt động bình thường & LSTM Warm-up ({self.warmup_sec:.0f}s)")
        t_start = time.time()
        time.sleep(self.warmup_sec)
        t_end = time.time()

        recs = self.ppo.get_records_since(t_start)
        noop_count = sum(1 for r in recs if r["action"] == 0)
        noop_rate = (noop_count / len(recs) * 100.0) if recs else 0.0
        rtt, loss = self.traffic.get_window_stats(t_start, t_end)

        proactive = self._api_get("/api/proactive/status") or {}
        voip_path = (proactive.get("managed_flows") or {}).get("real_time", {}).get("current_path", "")
        passed = (len(recs) >= 3 and noop_rate >= 85.0 and voip_path == "mpls")
        details = (
            f"ppo_steps={len(recs)}, noop_rate={noop_rate:.1f}%, "
            f"voip_path={voip_path}, voip_rtt={rtt}ms, voip_loss={loss}%"
        )
        print(f"  -> {details}")
        return StageResult(
            stage="S1",
            name="Steady-State Baseline & LSTM Warm-up",
            passed=passed,
            expected_action="NO_OP",
            observed_actions=[r["action_name"] for r in recs],
            voip_rtt_before_ms=rtt,
            voip_loss_before_pct=loss,
            details=details,
        )

    def stage_2_wan_congestion_proactive(self) -> StageResult:
        print("\n[STAGE 2] Nghẽn WAN MPLS đột ngột -> LSTM Proactive Steer")
        t_before_start = time.time() - 15.0
        rtt_before, loss_before = self.traffic.get_window_stats(t_before_start, time.time())

        self._random_jitter("WAN MPLS congestion")
        t_inject = time.time()

        # Tạo tải thật trên MPLS + bóp nhẹ/tăng delay qua netem trên WAN_MPLS
        burst_proc = self.traffic.start_mpls_congestion_burst(duration_sec=75)
        self.mn.apply_wan_netem("blgw_mpls_s", delay_ms=140, jitter_ms=35, loss_pct=8.0, bw_mbps=95)

        t_detect = None
        t_recover = None
        new_path = ""
        deadline = time.time() + 65.0
        while time.time() < deadline:
            proactive = self._api_get("/api/proactive/status") or {}
            flags = (proactive.get("proactive") or {}).get("admission_flags", {})
            cur_path = (proactive.get("managed_flows") or {}).get("real_time", {}).get("current_path", "")
            if flags.get("mpls") and t_detect is None:
                t_detect = time.time()
            if cur_path and cur_path != "mpls":
                new_path = cur_path
                t_recover = time.time()
                if t_detect is None:
                    t_detect = t_recover
                break
            time.sleep(2.0)

        if burst_proc and burst_proc.poll() is None:
            burst_proc.terminate()

        time.sleep(10.0)
        rtt_during, loss_during = self.traffic.get_window_stats(t_inject, t_recover or time.time())
        rtt_after, loss_after = self.traffic.get_window_stats((t_recover or time.time()), time.time())

        mttd = round(t_detect - t_inject, 2) if t_detect else None
        mttr = round(t_recover - t_inject, 2) if t_recover else None
        passed = bool(new_path in ("5g", "inet"))
        details = f"steered=mpls->{new_path or 'NONE'}, mttd={mttd}s, mttr={mttr}s"
        print(f"  -> {details}")
        return StageResult(
            stage="S2",
            name="Sudden WAN Congestion (LSTM Proactive Steer)",
            passed=passed,
            t_inject=t_inject,
            t_detect=t_detect,
            t_recover=t_recover,
            mttd_sec=mttd,
            mttr_sec=mttr,
            expected_action="PROACTIVE_STEER",
            observed_actions=[f"STEER->{new_path}"] if new_path else ["HOLD"],
            voip_rtt_before_ms=rtt_before,
            voip_rtt_during_ms=rtt_during,
            voip_rtt_after_ms=rtt_after,
            voip_loss_before_pct=loss_before,
            voip_loss_during_pct=loss_during,
            voip_loss_after_pct=loss_after,
            details=details,
        )

    def stage_3_wan_emergency_failover(self) -> StageResult:
        print("\n[STAGE 3] Suy hao nặng WAN đang dùng -> Emergency Override & Failover")
        proactive = self._api_get("/api/proactive/status") or {}
        cur_path = (proactive.get("managed_flows") or {}).get("real_time", {}).get("current_path", "5g")
        rtt_before, loss_before = self.traffic.get_window_stats(time.time() - 10.0, time.time())

        # Khôi phục MPLS trước để luôn có đường thay thế tốt, sau đó đánh sập/suy hao đường đang dùng
        self.mn.restore_wan_netem("MPLS")
        time.sleep(5.0)
        self._random_jitter(f"WAN {cur_path} failure")
        t_inject = time.time()

        intf_map = {"mpls": "blgw_mpls_s", "5g": "blgw_5g_s", "inet": "blgw_inet_s"}
        target_sw_intf = intf_map.get(cur_path, "blgw_5g_s")
        self.mn.apply_wan_netem(target_sw_intf, delay_ms=250, jitter_ms=60, loss_pct=45.0, bw_mbps=5)

        t_recover = None
        switched_to = ""
        deadline = time.time() + 55.0
        while time.time() < deadline:
            p2 = self._api_get("/api/proactive/status") or {}
            new_p = (p2.get("managed_flows") or {}).get("real_time", {}).get("current_path", "")
            if new_p and new_p != cur_path:
                switched_to = new_p
                t_recover = time.time()
                break
            time.sleep(2.0)

        # Khôi phục lại tất cả WAN sau khi đo xong
        self.mn.restore_wan_netem("FIVEG")
        self.mn.restore_wan_netem("MPLS")
        self.mn.restore_wan_netem("INET")
        time.sleep(8.0)

        rtt_after, loss_after = self.traffic.get_window_stats(t_recover or time.time(), time.time())
        mttr = round(t_recover - t_inject, 2) if t_recover else None
        passed = bool(switched_to and switched_to != cur_path)
        details = f"failover={cur_path}->{switched_to or 'NONE'}, mttr={mttr}s"
        print(f"  -> {details}")
        return StageResult(
            stage="S3",
            name="Sudden Active WAN Degradation (Emergency Override)",
            passed=passed,
            t_inject=t_inject,
            t_detect=t_recover,
            t_recover=t_recover,
            mttd_sec=mttr,
            mttr_sec=mttr,
            expected_action="FAILOVER_OR_EMERGENCY_STEER",
            observed_actions=[f"STEER->{switched_to}"] if switched_to else ["HOLD"],
            voip_rtt_before_ms=rtt_before,
            voip_rtt_after_ms=rtt_after,
            voip_loss_before_pct=loss_before,
            voip_loss_after_pct=loss_after,
            details=details,
        )

    def stage_4_ppo_port_fault(self) -> StageResult:
        print("\n[STAGE 4] Sự cố cổng Switch bất ngờ (PORT_FAULT) -> PPO RESET_PORTS")
        sw, port_num, iface = self._select_test_switch_port()
        self._fault_cleanup_ifaces.append(iface)

        rtt_before, loss_before = self.traffic.get_window_stats(time.time() - 12.0, time.time())
        self._random_jitter(f"PORT_FAULT on {iface}")
        t_inject = time.time()
        self.mn.run_root(f"ip link set dev {iface} down")

        rec, seen = self._wait_ppo_action(t_inject, expected_action=1, timeout_sec=45.0)
        t_detect = rec["ts"] if rec else None

        t_recover = None
        if rec is not None and not self.dry_run:
            deadline = time.time() + 25.0
            while time.time() < deadline:
                g = self._fetch_gauge_metrics()
                if g.get("port_status_down_total", 1.0) == 0.0:
                    t_recover = time.time()
                    break
                time.sleep(1.5)
        elif self.dry_run:
            self.mn.run_root(f"ip link set dev {iface} up")
            t_recover = time.time()

        returned_noop = self._wait_ppo_return_noop(t_recover or time.time(), timeout_sec=30.0)
        rtt_after, loss_after = self.traffic.get_window_stats(t_recover or time.time(), time.time())

        mttd = round(t_detect - t_inject, 2) if t_detect else None
        mttr = round(t_recover - t_inject, 2) if t_recover else None
        exec_res = (rec or {}).get("exec_result") or {}
        localized = f"{exec_res.get('target_dpid', '')}-eth{exec_res.get('target_port', -1)}"
        passed = bool(rec is not None and t_recover is not None and returned_noop)
        details = f"iface={iface}, localized={localized}, mttd={mttd}s, mttr={mttr}s, return_noop={returned_noop}"
        print(f"  -> {details}")
        return StageResult(
            stage="S4",
            name="Sudden Switch PORT_FAULT (PPO RESET_PORTS)",
            passed=passed,
            t_inject=t_inject,
            t_detect=t_detect,
            t_recover=t_recover,
            mttd_sec=mttd,
            mttr_sec=mttr,
            expected_action="RESET_PORTS",
            observed_actions=seen,
            target_localized=localized,
            voip_rtt_before_ms=rtt_before,
            voip_rtt_after_ms=rtt_after,
            voip_loss_before_pct=loss_before,
            voip_loss_after_pct=loss_after,
            details=details,
        )

    def stage_5_ppo_flow_error(self) -> StageResult:
        print("\n[STAGE 5] Lỗi bảng luồng OpenFlow (FLOW_ERROR) -> PPO BESPOKE_SELF_HEAL")
        sw = "NT_CORE" if Path("/sys/class/net/NT_CORE").exists() else "BL_SW"
        self._fault_cleanup_switches.append(sw)
        cookie_hex = "0xdeadbeef"

        self._random_jitter(f"FLOW_ERROR on {sw}")
        t_inject = time.time()
        self.mn.run_root(
            f'ovs-ofctl -O OpenFlow13 add-flow {sw} "cookie={cookie_hex},table=0,priority=65535,actions=drop"'
        )
        self.mn.run_root(
            f'ovs-ofctl -O OpenFlow13 add-flow {sw} "cookie={cookie_hex},table=0,priority=65534,ip,nw_dst=10.0.0.0/8,actions=output:99999"'
        )

        rec, seen = self._wait_ppo_action(t_inject, expected_action=3, timeout_sec=45.0)
        t_detect = rec["ts"] if rec else None

        t_recover = None
        if rec is not None and not self.dry_run:
            deadline = time.time() + 25.0
            while time.time() < deadline:
                _, dump_out, _ = self.mn.run_root(f"ovs-ofctl -O OpenFlow13 dump-flows {sw}")
                if cookie_hex not in dump_out.lower():
                    t_recover = time.time()
                    break
                time.sleep(1.5)
        elif self.dry_run:
            self.mn.run_root(f'ovs-ofctl -O OpenFlow13 del-flows {sw} "cookie={cookie_hex}/-1"')
            t_recover = time.time()

        returned_noop = self._wait_ppo_return_noop(t_recover or time.time(), timeout_sec=30.0)
        mttd = round(t_detect - t_inject, 2) if t_detect else None
        mttr = round(t_recover - t_inject, 2) if t_recover else None
        exec_res = (rec or {}).get("exec_result") or {}
        localized = f"{exec_res.get('target_dpid', '')}:{exec_res.get('error_cookie', '')}"
        passed = bool(rec is not None and t_recover is not None and returned_noop)
        details = f"switch={sw}, localized={localized}, mttd={mttd}s, mttr={mttr}s, return_noop={returned_noop}"
        print(f"  -> {details}")
        return StageResult(
            stage="S5",
            name="Sudden OpenFlow FLOW_ERROR (PPO BESPOKE_SELF_HEAL)",
            passed=passed,
            t_inject=t_inject,
            t_detect=t_detect,
            t_recover=t_recover,
            mttd_sec=mttd,
            mttr_sec=mttr,
            expected_action="BESPOKE_SELF_HEAL",
            observed_actions=seen,
            target_localized=localized,
            details=details,
        )

    def stage_6_ppo_datapath_disconnect(self) -> StageResult:
        print("\n[STAGE 6] Mất kết nối Datapath (FAUCET_RELOAD) -> PPO RESTART_SWITCH")
        self._random_jitter("FAUCET_RELOAD / datapath disconnect")
        t_inject = time.time()
        self.mn.run_root("echo 18 > /tmp/sdn_disconnections && echo 1 > /tmp/sdn_controller_reset")

        rec, seen = self._wait_ppo_action(t_inject, expected_action=2, timeout_sec=45.0)
        t_detect = rec["ts"] if rec else None

        t_recover = None
        if rec is not None and not self.dry_run:
            deadline = time.time() + 25.0
            while time.time() < deadline:
                if not Path("/tmp/sdn_disconnections").exists() and not Path("/tmp/sdn_controller_reset").exists():
                    t_recover = time.time()
                    break
                time.sleep(1.5)
        elif self.dry_run:
            self.mn.run_root("rm -f /tmp/sdn_disconnections /tmp/sdn_controller_reset")
            t_recover = time.time()

        returned_noop = self._wait_ppo_return_noop(t_recover or time.time(), timeout_sec=30.0)
        mttd = round(t_detect - t_inject, 2) if t_detect else None
        mttr = round(t_recover - t_inject, 2) if t_recover else None
        exec_res = (rec or {}).get("exec_result") or {}
        localized = str(exec_res.get("target_dpid", ""))
        passed = bool(rec is not None and t_recover is not None and returned_noop)
        details = f"localized={localized}, mttd={mttd}s, mttr={mttr}s, return_noop={returned_noop}"
        print(f"  -> {details}")
        return StageResult(
            stage="S6",
            name="Sudden Datapath Disconnect (PPO RESTART_SWITCH)",
            passed=passed,
            t_inject=t_inject,
            t_detect=t_detect,
            t_recover=t_recover,
            mttd_sec=mttd,
            mttr_sec=mttr,
            expected_action="RESTART_SWITCH",
            observed_actions=seen,
            target_localized=localized,
            details=details,
        )

    def stage_7_concurrent_wan_and_sdn(self) -> StageResult:
        print("\n[STAGE 7] Sự cố kép đồng thời (WAN degradation + SDN FLOW_ERROR)")
        sw = "BL_SW" if Path("/sys/class/net/BL_SW").exists() else "NT_CORE"
        cookie_hex = "0xdeadbeef"
        proactive = self._api_get("/api/proactive/status") or {}
        cur_path = (proactive.get("managed_flows") or {}).get("real_time", {}).get("current_path", "mpls")
        target_sw_intf = {"mpls": "blgw_mpls_s", "5g": "blgw_5g_s", "inet": "blgw_inet_s"}.get(cur_path, "blgw_mpls_s")

        self._random_jitter("Concurrent WAN + SDN Faults")
        t_inject = time.time()

        # Tiêm đồng thời 2 lỗi ở 2 tầng khác nhau
        self.mn.apply_wan_netem(target_sw_intf, delay_ms=220, jitter_ms=50, loss_pct=40.0, bw_mbps=5)
        self.mn.run_root(
            f'ovs-ofctl -O OpenFlow13 add-flow {sw} "cookie={cookie_hex},table=0,priority=65535,actions=drop"'
        )

        rec, seen = self._wait_ppo_action(t_inject, expected_action=3, timeout_sec=45.0)
        sdwan_switched = False
        deadline = time.time() + 45.0
        while time.time() < deadline:
            p2 = self._api_get("/api/proactive/status") or {}
            new_p = (p2.get("managed_flows") or {}).get("real_time", {}).get("current_path", "")
            if new_p and new_p != cur_path:
                sdwan_switched = True
                break
            time.sleep(2.0)

        t_recover = time.time()
        self.mn.restore_wan_netem("MPLS")
        self.mn.restore_wan_netem("FIVEG")
        self.mn.restore_wan_netem("INET")
        if self.dry_run:
            self.mn.run_root(f'ovs-ofctl -O OpenFlow13 del-flows {sw} "cookie={cookie_hex}/-1"')

        ppo_ok = rec is not None
        passed = ppo_ok and sdwan_switched
        mttr = round(t_recover - t_inject, 2)
        details = f"ppo_healed={ppo_ok}, sdwan_steered={sdwan_switched}, elapsed={mttr}s"
        print(f"  -> {details}")
        return StageResult(
            stage="S7",
            name="Concurrent WAN + SDN Self-Healing",
            passed=passed,
            t_inject=t_inject,
            t_detect=(rec["ts"] if rec else None),
            t_recover=t_recover,
            mttr_sec=mttr,
            expected_action="BESPOKE_SELF_HEAL + WAN_STEER",
            observed_actions=seen,
            details=details,
        )

    def _emergency_cleanup(self) -> None:
        self.traffic.stop()
        self.ppo.stop()
        self.mn.run_root(
            "rm -f /tmp/sdn_flow_errors /tmp/sdn_cpu_boost /tmp/sdn_fsent_boost "
            "/tmp/sdn_disconnections /tmp/sdn_controller_reset /tmp/sdn_extra_ports_down"
        )
        for iface in self._fault_cleanup_ifaces:
            self.mn.run_root(f"ip link set dev {iface} up 2>/dev/null || true")
        for sw in self._fault_cleanup_switches:
            self.mn.run_root(f'ovs-ofctl -O OpenFlow13 del-flows {sw} "cookie=0xdeadbeef/-1" 2>/dev/null || true')
        for p in ("MPLS", "FIVEG", "INET"):
            self.mn.restore_wan_netem(p)

    def save_report(self) -> Dict[str, Any]:
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        passed = sum(1 for r in self.results if r.passed)
        report = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "mode": "dry-run" if self.dry_run else "live",
            "total_stages": len(self.results),
            "passed": passed,
            "failed": len(self.results) - passed,
            "stages": [asdict(r) for r in self.results],
        }
        self.report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report

    def run(self) -> bool:
        print("=" * 72)
        print("  LIVE E2E SELF-HEALING SUITE: PPO + PURE-LSTM (PHASE 14)")
        print(f"  Mode: {'DRY-RUN' if self.dry_run else 'LIVE (REAL SELF-HEALING)'} | Warmup: {self.warmup_sec}s")
        print("=" * 72)

        try:
            s0 = self.stage_0_health_check()
            self.results.append(s0)
            if not s0.passed:
                print("❌ Phase 14 chưa sẵn sàng — dừng suite.")
                return False

            if not self.traffic.start():
                print("❌ Không tìm thấy node Mininet (DC_WEB01 / BL_ADM01). Hãy chạy topology Phase 14 trước.")
                return False

            self.ppo.start()

            for fn in (
                self.stage_1_baseline_steady_state,
                self.stage_2_wan_congestion_proactive,
                self.stage_3_wan_emergency_failover,
                self.stage_4_ppo_port_fault,
                self.stage_5_ppo_flow_error,
                self.stage_6_ppo_datapath_disconnect,
                self.stage_7_concurrent_wan_and_sdn,
            ):
                self.results.append(fn())
                time.sleep(5.0)

            report = self.save_report()
            print("\n" + "=" * 72)
            print("  TEST SUMMARY (E2E SELF-HEALING)")
            print("=" * 72)
            for r in self.results:
                tag = "PASS" if r.passed else "FAIL"
                print(f"  {tag}  [{r.stage}] {r.name} | {r.details}")
            print(f"\n  Overall: {report['passed']}/{report['total_stages']} stages passed")
            print(f"  Report : {self.report_path}")
            return report["passed"] == report["total_stages"]
        finally:
            self._emergency_cleanup()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="E2E Live Self-Healing Test Suite (PPO + LSTM)")
    parser.add_argument("--dry-run", action="store_true", help="Chạy PPO ActionExecutor ở chế độ dry-run")
    parser.add_argument("--live", action="store_true", help="Chạy PPO ActionExecutor ở chế độ live thực thi thật")
    parser.add_argument("--warmup", type=float, default=130.0, help="Thời gian warm-up LSTM ở Stage 1 (giây)")
    parser.add_argument("--interval", type=float, default=10.0, help="Chu kỳ inference PPO (giây)")
    parser.add_argument("--jitter", type=float, default=6.0, help="Jitter ngẫu nhiên tối đa trước khi tiêm lỗi (giây)")
    parser.add_argument(
        "--report",
        type=Path,
        default=SRC_ROOT / "data" / "logs" / "e2e_self_healing_report.json",
        help="Đường dẫn lưu báo cáo JSON",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    dry = True if args.dry_run and not args.live else False
    suite = E2ESelfHealingSuite(
        dry_run=dry,
        warmup_sec=args.warmup,
        ppo_interval=args.interval,
        jitter_max_sec=args.jitter,
        report_path=args.report,
    )
    ok = suite.run()
    sys.exit(0 if ok else 1)

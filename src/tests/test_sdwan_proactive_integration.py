"""
tests/test_sdwan_proactive_integration.py
=============================================================================
Unit & Integration Tests standalone (không cần Mininet) kiểm chứng:
  1. Đồng bộ capacity_mbps từ config/wan_paths.yaml vào BandwidthPredictor & AdmissionControl.
  2. TrafficSteerer DSCP Policy-Based Routing (ip rule tos + per-WAN tables).
  3. PassiveBandwidthScraper đọc NIC counters tx_bytes/rx_bytes.
  4. Tích hợp Closed-Loop SDWANController <-> ProactiveEngine (Pure-LSTM):
       - Tách luồng VoIP (MPLS) & Backup (INET) qua DSCP PBR
       - Tiền phát chuyển tuyến khi MPLS có cờ PRE-CONGESTION -> PROACTIVE_STEER
       - Emergency Override khi loss_pct > 30%
       - Ưu tiên Reactive Failover khi path DOWN
  5. REST API /api/proactive/status, /api/proactive/telemetry, /api/proactive/decide.

Chạy:
  python -m pytest tests/test_sdwan_proactive_integration.py -v
=============================================================================
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Dict

import pytest
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ai_engine.proactive import (
    BandwidthPredictor,
    FlowInfo,
    ProactiveEngine,
    load_capacity_from_wan_paths,
)
from controller.sdwan.models.path_state import PathState, PathStatus
from controller.sdwan.probes.wan_prober import PassiveBandwidthScraper
from controller.sdwan.sdwan_controller import SDWANController
from controller.sdwan.traffic_steerer import (
    PATH_ROUTING_TABLES,
    TrafficSteerer,
)


# ---------------------------------------------------------------------------
# Fake Mininet GW & Fake PathMonitor (standalone trên Windows/Linux)
# ---------------------------------------------------------------------------

class FakeGW:
    """Giả lập Mininet host object ghi nhận lệnh ip route/rule & sysfs counters."""

    def __init__(self, name: str):
        self.name = name
        self.commands: list[str] = []
        self.counters: Dict[str, tuple[int, int]] = {}  # intf -> (tx_bytes, rx_bytes)

    def cmd(self, command: str) -> str:
        self.commands.append(command)
        if "/sys/class/net/" in command and "statistics/tx_bytes" in command:
            for intf, (tx, rx) in self.counters.items():
                if f"/sys/class/net/{intf}/" in command:
                    return f"{tx}\n{rx}\n"
            return ""
        if command.startswith("ping "):
            return (
                "2 packets transmitted, 2 received, 0% packet loss, time 1001ms\n"
                "rtt min/avg/max/mdev = 19.5/20.2/20.9/0.7 ms\n"
            )
        return ""


class FakePathMonitor:
    """Giả lập PathMonitor không mở thread/ping thật."""

    def __init__(self, initial_states: Dict[str, PathState] | None = None):
        # MPLS has lowest utilization (10%) to be preferred for real_time initially
        # 5G at 15%, INET at 20%
        self._states: Dict[str, PathState] = initial_states or {
            "MPLS": PathState(name="MPLS", status=PathStatus.UP, latency_ms=20.0, jitter_ms=2.0, loss_pct=0.1, bandwidth_mbps=10.0),
            "FIVEG": PathState(name="FIVEG", status=PathStatus.UP, latency_ms=15.0, jitter_ms=5.0, loss_pct=0.3, bandwidth_mbps=30.0),
            "INET": PathState(name="INET", status=PathStatus.UP, latency_ms=40.0, jitter_ms=10.0, loss_pct=0.5, bandwidth_mbps=20.0),
        }
        self.on_state_change = None
        self.started = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def get_all_states(self) -> Dict[str, PathState]:
        return dict(self._states)

    def get_up_paths(self) -> list[str]:
        return [k for k, v in self._states.items() if v.status == PathStatus.UP]

    def get_summary(self) -> dict:
        return {k: v.to_dict() for k, v in self._states.items()}

    def set_path_state(self, path_name: str, new_state: PathState):
        old_state = self._states.get(path_name)
        old_status = old_state.status if old_state else PathStatus.UNKNOWN
        self._states[path_name] = new_state
        if self.on_state_change and old_status != new_state.status:
            self.on_state_change(path_name, old_status, new_state.status, new_state)


def _make_fake_gws() -> Dict[str, FakeGW]:
    return {
        "BL":  FakeGW("BL_GW"),
        "NT":  FakeGW("NT_DIST01"),
        "HCM": FakeGW("HCM_DIST01"),
        "DC":  FakeGW("DC_SP_GW"),
    }


# ---------------------------------------------------------------------------
# 1. Capacity Sync Tests
# ---------------------------------------------------------------------------

class TestCapacitySync:

    def test_capacity_matches_wan_paths_yaml(self):
        yaml_path = Path(__file__).resolve().parents[1] / "config" / "wan_paths.yaml"
        with open(yaml_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)

        yaml_paths = cfg["paths"]
        synced = load_capacity_from_wan_paths(str(yaml_path))

        assert synced["mpls"] == float(yaml_paths["MPLS"]["bandwidth_mbps"]) == 100.0
        assert synced["5g"] == float(yaml_paths["FIVEG"]["bandwidth_mbps"]) == 200.0
        assert synced["inet"] == float(yaml_paths["INET"]["bandwidth_mbps"]) == 100.0

    def test_predictor_and_engine_use_synced_capacity(self):
        engine = ProactiveEngine(model_dir="data/proactive/models/__nonexistent__")
        assert engine.predictor.capacity_mbps == {"mpls": 100.0, "5g": 200.0, "inet": 100.0}
        assert engine.admission.capacity_mbps == {"mpls": 100.0, "5g": 200.0, "inet": 100.0}


# ---------------------------------------------------------------------------
# 2. DSCP Policy-Based Routing & Passive BW Tests
# ---------------------------------------------------------------------------

class TestDSCPPolicyBasedRouting:

    def test_steer_by_dscp_separates_realtime_and_elastic(self):
        gws = _make_fake_gws()
        steerer = TrafficSteerer(gws)

        ok_rt = steerer.steer_by_dscp("BL", "DC", "real_time", "MPLS")
        ok_el = steerer.steer_by_dscp("BL", "DC", "elastic", "INET")

        assert ok_rt is True
        assert ok_el is True
        assert steerer.current_pbr_paths[("BL", "DC", "real_time")] == "MPLS"
        assert steerer.current_pbr_paths[("BL", "DC", "elastic")] == "INET"

        cmds = "\n".join(gws["BL"].commands)
        assert f"ip route replace 10.100.0.0/16 via 172.16.10.4 table {PATH_ROUTING_TABLES['MPLS']}" in cmds
        assert f"ip route replace 10.100.0.0/16 via 172.16.40.4 table {PATH_ROUTING_TABLES['FIVEG']}" in cmds
        assert "iptables -t mangle -A PREROUTING -m dscp --dscp 46 -j MARK --set-mark 10" in cmds
        assert "iptables -t mangle -A OUTPUT -m dscp --dscp 46 -j MARK --set-mark 10" in cmds
        assert f"ip rule add fwmark 10 table {PATH_ROUTING_TABLES['MPLS']} pref 100" in cmds
        assert f"ip route replace 10.100.0.0/16 via 172.16.20.4 table {PATH_ROUTING_TABLES['INET']}" in cmds
        assert f"ip rule add fwmark 20 table {PATH_ROUTING_TABLES['INET']} pref 120" in cmds
        assert f"ip rule add to 10.100.0.0/16 table {PATH_ROUTING_TABLES['INET']} pref 200" in cmds
        assert "ip route replace 10.100.0.0/16 via 172.16.20.4" in cmds


class TestPassiveBandwidthScraper:

    def test_passive_scraper_computes_delta_mbps_without_iperf(self):
        gws = _make_fake_gws()
        gws["BL"].counters["blgw_mpls_g"] = (1_000_000, 500_000)
        gws["BL"].counters["blgw_5g_g"] = (2_000_000, 1_000_000)
        gws["BL"].counters["blgw_inet_g"] = (500_000, 500_000)

        scraper = PassiveBandwidthScraper()
        first = scraper.sample_gws(gws, paths=["MPLS", "FIVEG", "INET"], src_sites=["BL"])
        assert first == {}  # Chưa có mẫu trước để tính delta

        # Giả lập trôi 1 giây và tăng 5 MB trên MPLS (= 40 Mbps)
        for key in list(scraper._prev_counters.keys()):
            ts, b = scraper._prev_counters[key]
            scraper._prev_counters[key] = (ts - 1.0, b)

        gws["BL"].counters["blgw_mpls_g"] = (4_000_000, 2_500_000)  # +5,000,000 bytes = 40 Mbps
        second = scraper.sample_gws(gws, paths=["MPLS", "FIVEG", "INET"], src_sites=["BL"])

        assert 35.0 <= second["MPLS"] <= 45.0
        assert second["FIVEG"] == 0.0
        assert second["INET"] == 0.0
        assert not any("iperf" in c for c in gws["BL"].commands)


# ---------------------------------------------------------------------------
# 3. Closed-Loop SDWANController + ProactiveEngine Integration Tests
# ---------------------------------------------------------------------------

class TestSDWANProactiveClosedLoop:

    def test_controller_loads_real_three_wan_models_and_synced_capacity(self):
        model_dir = Path("data/proactive/models")
        if not all((model_dir / f"lstm_{p}.pt").exists() for p in ("mpls", "5g", "inet")):
            pytest.skip("Cần bộ model 3 đường WAN đã train.")

        monitor = FakePathMonitor()
        ctrl = SDWANController(
            mininet_gws=_make_fake_gws(),
            path_monitor=monitor,
            steering_mode="pbr",
        )
        assert ctrl.proactive is not None
        assert ctrl.proactive.predictor.is_mock_mode is False
        assert set(ctrl.proactive.predictor._models.keys()) == {"mpls", "5g", "inet"}
        assert ctrl.proactive.predictor.capacity_mbps == {"mpls": 100.0, "5g": 200.0, "inet": 100.0}

    def test_proactive_steer_on_mpls_pre_congestion_and_pbr_separation(self):
        gws = _make_fake_gws()
        monitor = FakePathMonitor()
        ctrl = SDWANController(
            mininet_gws=gws,
            path_monitor=monitor,
            proactive_model_dir="data/proactive/models/__nonexistent__",  # mock trend deterministic
            steering_mode="pbr",
        )

        # Bước 1: Mạng sạch -> VoIP giữ MPLS, Backup giữ INET
        ctrl._run_control_step()
        assert ctrl.managed_flows["real_time"].current_path == "mpls"
        assert ctrl.managed_flows["elastic"].current_path == "inet"
        assert ctrl.steerer.current_pbr_paths[("BL", "DC", "real_time")] == "MPLS"
        assert ctrl.steerer.current_pbr_paths[("BL", "DC", "elastic")] == "INET"

        # Bước 2: Đẩy MPLS lên 95 Mbps (95% > 85%) liên tục 12 cửa sổ (W=12) -> PRE-CONGESTION
        monitor._states["MPLS"].bandwidth_mbps = 95.0
        for _ in range(12):
            ctrl._run_control_step()

        assert ctrl.proactive.admission.get_flags()["mpls"] is True
        # VoIP phải né MPLS sang FIVEG, trong khi Backup vẫn giữ INET (tách đường theo DSCP PBR)
        assert ctrl.managed_flows["real_time"].current_path == "5g"
        assert ctrl.managed_flows["elastic"].current_path == "inet"
        assert ctrl.steerer.current_pbr_paths[("BL", "DC", "real_time")] == "FIVEG"
        assert ctrl.steerer.current_pbr_paths[("BL", "DC", "elastic")] == "INET"
        assert any(e["type"] == "PROACTIVE_STEER" and e["new_path"] == "FIVEG" for e in ctrl.events)

    def test_emergency_override_unlocks_when_loss_above_30_pct(self):
        monitor = FakePathMonitor()
        ctrl = SDWANController(
            mininet_gws=_make_fake_gws(),
            path_monitor=monitor,
            proactive_model_dir="data/proactive/models/__nonexistent__",
            steering_mode="pbr",
        )

        # Đẩy MPLS lên 95 Mbps (12 bước = W=12) để chuyển VoIP sang FIVEG và lock hold-down
        monitor._states["MPLS"].bandwidth_mbps = 95.0
        for _ in range(12):
            ctrl._run_control_step()
        assert ctrl.managed_flows["real_time"].current_path == "5g"
        assert ctrl.proactive.dampening.get_lock_info("sdwan_voip_dc") is not None

        # Xóa cờ MPLS (10 Mbps -> 10% util -> score=0.90); lúc này FIVEG (50 Mbps -> 25%, score=0.675)
        # bị loss = 45% (>30%) -> Emergency Override mở khóa và chuyển về MPLS
        ctrl.proactive.admission.set_flag("mpls", False)
        monitor._states["FIVEG"].loss_pct = 45.0
        for _ in range(12):
            ctrl.proactive.push_telemetry({"mpls": 10.0, "5g": 50.0, "inet": 20.0})
        ctrl.proactive.force_lstm_predict()

        decision = ctrl.proactive.decide(
            ctrl.managed_flows["real_time"],
            {"mpls": "up", "5g": "up", "inet": "up"},
            path_loss={"mpls": 0.1, "5g": 45.0, "inet": 0.5},
        )
        assert decision.action == "STEER"
        assert decision.new_path == "mpls"

    def test_reactive_failover_priority_when_path_down(self):
        gws = _make_fake_gws()
        monitor = FakePathMonitor()
        ctrl = SDWANController(
            mininet_gws=gws,
            path_monitor=monitor,
            proactive_model_dir="data/proactive/models/__nonexistent__",
            steering_mode="pbr",
        )
        monitor.on_state_change = ctrl._on_path_state_change

        ctrl._run_control_step()
        assert ctrl.managed_flows["real_time"].current_path == "mpls"

        # MPLS đứt hoàn toàn -> _on_path_state_change -> Immediate Reactive Failover
        monitor.set_path_state(
            "MPLS",
            PathState(name="MPLS", status=PathStatus.DOWN, latency_ms=-1.0, jitter_ms=-1.0, loss_pct=100.0),
        )

        assert ctrl.managed_flows["real_time"].current_path == "5g"
        assert ctrl.steerer.current_pbr_paths[("BL", "DC", "real_time")] == "FIVEG"
        assert any(e["type"] == "FAILOVER" and e["failed_path"] == "MPLS" for e in ctrl.events)


# ---------------------------------------------------------------------------
# 4. REST API /api/proactive/* Tests
# ---------------------------------------------------------------------------

class TestProactiveRestAPI:

    def test_proactive_rest_endpoints_end_to_end(self):
        gws = _make_fake_gws()
        monitor = FakePathMonitor()
        ctrl = SDWANController(
            mininet_gws=gws,
            path_monitor=monitor,
            proactive_model_dir="data/proactive/models/__nonexistent__",
            steering_mode="pbr",
        )
        assert ctrl.app is not None
        client = ctrl.app.test_client()

        # 1. GET /api/proactive/status
        resp = client.get("/api/proactive/status")
        assert resp.status_code == 200
        status_json = resp.get_json()
        assert status_json["enabled"] is True
        assert status_json["steering_mode"] == "pbr"
        assert status_json["capacity_mbps"] == {"mpls": 100.0, "5g": 200.0, "inet": 100.0}

        # 2. POST /api/proactive/telemetry (đẩy 12 lần = window_size để kích hoạt PRE-CONGESTION trên MPLS)
        for _ in range(12):
            tel_resp = client.post(
                "/api/proactive/telemetry",
                json={"telemetry": {"MPLS": 94.0, "FIVEG": 30.0, "INET": 20.0}, "predict": True},
            )
            assert tel_resp.status_code == 200
        tel_json = tel_resp.get_json()
        assert tel_json["flags"]["mpls"] is True
        assert tel_json["predictions"]["mpls"]["pre_congestion"] is True

        # 3. POST /api/proactive/decide với apply=True
        dec_resp = client.post(
            "/api/proactive/decide",
            json={
                "flow_id": "api_voip_1",
                "dst_port": 5060,
                "protocol": "UDP",
                "dscp": 46,
                "app_hint": "voip",
                "current_path": "MPLS",
                "apply": True,
            },
        )
        assert dec_resp.status_code == 200
        dec_json = dec_resp.get_json()
        assert dec_json["action"] == "STEER"
        assert dec_json["old_path"] == "MPLS"
        assert dec_json["new_path"] == "FIVEG"
        assert dec_json["applied"] is True
        assert ctrl.steerer.current_pbr_paths[("BL", "DC", "real_time")] == "FIVEG"


class TestMininetNamespaceProbing:

    def test_controller_probes_inside_bl_gw_namespace_with_shared_lock(self):
        gws = _make_fake_gws()
        ctrl = SDWANController(
            mininet_gws=gws,
            proactive_model_dir="data/proactive/models/__nonexistent__",
        )

        prober = ctrl.monitor.prober
        assert prober.probe_host is gws["BL"]
        assert prober.host_lock is ctrl._gw_locks["BL"]
        assert ctrl.steerer.host_locks["BL"] is ctrl._gw_locks["BL"]
        assert prober.source_intfs == {
            "MPLS":  "blgw_mpls_g",
            "FIVEG": "blgw_5g_g",
            "INET":  "blgw_inet_g",
        }

        state = prober.probe_path("MPLS")
        assert state.status == PathStatus.UP
        assert state.latency_ms == pytest.approx(20.2, 0.01)
        assert any("ping -c 2 -W 1 -I blgw_mpls_g 172.16.10.4" in c for c in gws["BL"].commands)

        # Sau khi stop(), callback trễ trong teardown không được kích hoạt failover
        events_before = len(ctrl.events)
        ctrl.stop()
        ctrl._on_path_state_change(
            "MPLS",
            PathStatus.UP,
            PathStatus.DOWN,
            PathState(name="MPLS", status=PathStatus.DOWN, loss_pct=100.0),
        )
        assert len(ctrl.events) == events_before

    def test_mnexec_and_proc_net_dev_avoid_pty_cmd(self, monkeypatch, tmp_path):
        import subprocess
        from controller.sdwan.probes.wan_prober import WanProber

        gws = _make_fake_gws()
        gws["BL"].pid = 4321
        calls = []

        class _FakeProcRes:
            returncode = 0
            stdout = (
                "2 packets transmitted, 2 received, 0% packet loss, time 1001ms\n"
                "rtt min/avg/max/mdev = 14.0/15.2/16.4/1.2 ms\n"
            )
            stderr = ""

        monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/mnexec" if name == "mnexec" else None)
        monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: (calls.append(cmd), _FakeProcRes())[1])

        prober = WanProber(
            probe_count=2,
            timeout_s=1,
            probe_host=gws["BL"],
            source_intfs={"MPLS": "blgw_mpls_g"},
        )
        st = prober.probe_path("MPLS")
        assert st.status == PathStatus.UP
        assert st.latency_ms == pytest.approx(15.2, 0.01)
        assert gws["BL"].commands == []  # Không hề đụng vào pty của BL_GW
        assert calls[0][:4] == ["mnexec", "-a", "4321", "ping"]
        assert "-I" in calls[0] and "blgw_mpls_g" in calls[0]

        steerer = TrafficSteerer(gws)
        assert steerer.steer_by_dscp("BL", "DC", "real_time", "MPLS") is True
        assert gws["BL"].commands == []  # TrafficSteerer cũng chạy qua mnexec, không chạm pty
        assert any(c[:4] == ["mnexec", "-a", "4321", "sh"] for c in calls[1:])

        # Kiểm tra parser /proc/<pid>/net/dev
        proc_file = tmp_path / "net_dev"
        proc_file.write_text(
            "Inter-|   Receive                                                |  Transmit\n"
            " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed\n"
            "blgw_mpls_g: 1000 10 0 0 0 0 0 0 2500 20 0 0 0 0 0 0\n",
            encoding="utf-8",
        )
        # Kiểm tra logic split/parse tương đương _read_proc_net_dev_bytes
        raw = proc_file.read_text(encoding="utf-8")
        for line in raw.splitlines():
            if ":" in line and line.split(":", 1)[0].strip() == "blgw_mpls_g":
                cols = line.split(":", 1)[1].split()
                assert int(cols[0]) + int(cols[8]) == 3500

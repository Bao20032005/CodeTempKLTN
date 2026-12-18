"""
tests/test_ppo_action_executor_and_context.py
=============================================
Unit tests cho ActionExecutor (2-Tier Micro Localization),
ContextMetadataParser, TelemetryCollector per-datapath labels,
và tích hợp SDNInference.setup_executor().
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SRC_ROOT = Path(__file__).resolve().parents[1]
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ai_engine.ppo_agent.action_executor import ActionExecutor
from ai_engine.ppo_agent.inference import SDNInference
from ai_engine.telemetry.collector import TelemetryCollector
from ai_engine.telemetry.context_metadata_parser import ContextMetadataParser
from controller.sdn.telemetry_exporter import TelemetryDataProvider


class TestActionExecutor(unittest.TestCase):
    """Kiểm thử ActionExecutor theo định vị 2 tầng (Macro a_t + Micro ContextMetadata)."""

    def test_noop_does_not_execute_commands(self):
        ran = []
        executor = ActionExecutor(dry_run=False, command_runner=lambda c: (ran.append(c) or (0, "", "")))
        res = executor.execute(action=0, phi_t="NONE", context={})
        self.assertTrue(res.success)
        self.assertEqual(res.action_name, "NO_OP")
        self.assertEqual(ran, [])

    def test_reset_ports_uses_context_and_discovers_down_sysfs_ports(self):
        with tempfile.TemporaryDirectory() as tmp:
            sys_net = Path(tmp)
            # Tạo 1 port down khác trong sysfs giả lập để kiểm tra fallback discovery
            extra_port = sys_net / "BL_SW-eth3"
            extra_port.mkdir()
            (extra_port / "flags").write_text("0x1002\n", encoding="utf-8")  # bit 0 = 0 -> DOWN

            cmds = []

            def runner(cmd: str):
                cmds.append(cmd)
                # Sau khi ip link set BL_SW-eth3 up chạy, giả lập kernel cập nhật flags -> UP
                if "ip link set dev BL_SW-eth3 up" in cmd:
                    (extra_port / "flags").write_text("0x1003\n", encoding="utf-8")
                return 0, "", ""

            executor = ActionExecutor(
                dry_run=False,
                cooldown_sec=0.0,
                command_runner=runner,
                sys_net_dir=sys_net,
            )
            res = executor.execute(
                action=1,
                phi_t="NONE",  # Cố tình truyền phi_t=NONE để chứng minh không phụ thuộc fault_log
                context={"target_dpid": "NT_ACC01", "target_port": 2},
            )
            self.assertTrue(res.success)
            self.assertEqual(res.action_name, "RESET_PORTS")
            self.assertTrue(any("ip link set dev NT_ACC01-eth2 up" in c for c in cmds))
            self.assertTrue(any("ovs-ofctl -O OpenFlow13 mod-port NT_ACC01 2 up" in c for c in cmds))
            self.assertTrue(any("ip link set dev BL_SW-eth3 up" in c for c in cmds))

    def test_restart_switch_targets_disconnected_dpids(self):
        cmds = []

        def runner(cmd: str):
            cmds.append(cmd)
            return 0, "", ""

        executor = ActionExecutor(dry_run=False, cooldown_sec=0.0, command_runner=runner)
        with patch.object(ActionExecutor, "_check_exporter_alive", return_value=True):
            res = executor.execute(
                action=2,
                phi_t="NONE",
                context={"target_dpid": "NT_CORE", "disconnected_dpids": ["NT_CORE", "BL_SW"]},
            )
        self.assertTrue(res.success)
        self.assertTrue(res.verified)
        self.assertTrue(any("ovs-vsctl set bridge NT_CORE protocols=OpenFlow13 fail-mode=standalone" in c for c in cmds))
        self.assertTrue(any("ovs-vsctl set bridge BL_SW protocols=OpenFlow13 fail-mode=standalone" in c for c in cmds))

    def test_bespoke_self_heal_flushes_cookie_and_anomalous_flows(self):
        cmds = []

        def runner(cmd: str):
            cmds.append(cmd)
            if "dump-flows NT_CORE" in cmd:
                return (
                    0,
                    " cookie=0xdeadbeef, duration=2.1s, table=0, priority=65535, actions=drop\n"
                    " cookie=0xcafebabe, duration=2.0s, table=0, priority=65534, ip, actions=output:99999\n",
                    "",
                )
            return 0, "", ""

        executor = ActionExecutor(dry_run=False, cooldown_sec=0.0, command_runner=runner)
        res = executor.execute(
            action=3,
            phi_t="NONE",
            context={"target_dpid": "NT_CORE", "error_cookie": "0xdeadbeef"},
        )
        self.assertTrue(res.success)
        self.assertTrue(any('del-flows NT_CORE "cookie=0xdeadbeef/-1"' in c for c in cmds))
        self.assertTrue(any('del-flows NT_CORE "cookie=0xcafebabe/-1"' in c for c in cmds))

    def test_dry_run_never_invokes_command_runner(self):
        cmds = []
        executor = ActionExecutor(dry_run=True, cooldown_sec=0.0, command_runner=lambda c: (cmds.append(c) or (0, "", "")))
        res = executor.execute(action=3, context={"target_dpid": "BL_SW", "error_cookie": "0xdeadbeef"})
        self.assertTrue(res.success)
        self.assertTrue(res.dry_run)
        self.assertEqual(cmds, [])
        self.assertGreater(len(res.commands), 0)

    def test_cooldown_blocks_immediate_duplicate_action(self):
        cmds = []
        executor = ActionExecutor(dry_run=False, cooldown_sec=30.0, command_runner=lambda c: (cmds.append(c) or (0, "", "")))
        r1 = executor.execute(action=1, context={"target_dpid": "BL_SW", "target_port": 1})
        r2 = executor.execute(action=1, context={"target_dpid": "BL_SW", "target_port": 1})
        self.assertTrue(r1.success)
        self.assertIn("Cooldown", r2.detail)
        first_cmd_count = len(cmds)
        self.assertGreater(first_cmd_count, 0)
        self.assertEqual(len(cmds), first_cmd_count)


class TestContextParsingAndInferenceWiring(unittest.TestCase):
    """Kiểm thử ContextMetadataParser, TelemetryCollector và SDNInference.setup_executor()."""

    def test_context_parser_extracts_dp_and_cookie_from_of_errors_total(self):
        text = (
            "of_datapath_connected 5\n"
            "of_errors_total 15\n"
            'of_errors_total{dp_name="NT_CORE",cookie="0xdeadbeef"} 15\n'
            'of_port_status{dp_name="BL_SW",port="2"} 0\n'
            'faucet_dp_status{dp_name="HCM_CORE"} 0\n'
        )
        meta = ContextMetadataParser().parse_from_text(text)
        self.assertEqual(meta.target_dpid, "NT_CORE")
        self.assertEqual(meta.target_port, 2)
        self.assertEqual(meta.error_cookie, "0xdeadbeef")
        self.assertEqual(meta.disconnected_dpids, ["HCM_CORE"])

    def test_collector_query_direct_exporters_parses_labeled_of_errors(self):
        gauge_text = (
            "of_datapath_connected 5\n"
            "port_status_down_total 0\n"
            "of_messages_sent_total 1200\n"
            "of_errors_total 15\n"
            'of_errors_total{dp_name="NT_CORE",cookie="0xdeadbeef"} 15\n'
            "of_datapath_disconnections_total 0\n"
        )
        faucet_text = (
            "faucet_cpu_seconds_total 8.5\n"
            "process_resident_memory_bytes 66000000\n"
            "process_virtual_memory_bytes 79000000\n"
        )

        class _Resp:
            def __init__(self, body: str):
                self._body = body.encode("utf-8")

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=2):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "9303" in url:
                return _Resp(gauge_text)
            return _Resp(faucet_text)

        collector = TelemetryCollector(config_path_or_dict={"output": {}})
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            ok, data, ctx = collector.query_direct_exporters()

        self.assertTrue(ok)
        self.assertEqual(data["ferr"], 15.0)
        self.assertEqual(ctx.target_dpid, "NT_CORE")
        self.assertEqual(ctx.error_cookie, "0xdeadbeef")

    def test_inference_setup_executor_succeeds(self):
        inf = SDNInference(dry_run=True)
        inf.setup_executor()
        self.assertIsNotNone(inf._executor)
        self.assertTrue(inf._executor.dry_run)

    def test_inference_compat_load_model_and_scaler_fallback(self):
        import numpy as np
        from stable_baselines3 import PPO

        inf_orig = SDNInference(dry_run=True)
        inf_orig.load_model()
        inf_orig.load_scaler()

        inf_compat = SDNInference(dry_run=True)
        with patch.object(PPO, "load", side_effect=ModuleNotFoundError("No module named 'numpy._core'")):
            inf_compat.load_model()

        with patch("joblib.load", side_effect=ModuleNotFoundError("No module named 'numpy._core'")):
            inf_compat.load_scaler()

        sample = np.array([8.2, 66e6, 79e6, 1100.0, 0.0, 21.0, 0.0, 1.0], dtype=np.float32)
        s1 = inf_orig.preprocess(sample)
        s2 = inf_compat.preprocess(sample)
        self.assertTrue(np.allclose(s1, s2))
        self.assertEqual(inf_orig.predict(s1), inf_compat.predict(s2))

    def test_telemetry_data_provider_has_no_wan_lte(self):
        provider = TelemetryDataProvider()
        self.assertNotIn("WAN_LTE", provider.switches)
        self.assertIn("WAN_FIVEG", provider.switches)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""
controller/sdwan/sdwan_controller.py
Phase 10 - SD-WAN Controller chính

Orchestrate PathMonitor + PolicyEngine + TrafficSteerer.
Cung cấp REST API (Flask) để AI Engine và NOC Dashboard tương tác.

Cách chạy:
  # Chạy độc lập (sau khi Mininet đã start):
  python3 src/controller/sdwan/sdwan_controller.py

  # Hoặc tích hợp vào enterprise_topo.py phase 10:
  from controller.sdwan.sdwan_controller import SDWANController
  sdwan = SDWANController(mininet_gws={...})
  sdwan.start()
"""

import threading
import time
import logging
import json
import os
import sys
from typing import Optional, Dict, List, Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from controller.sdwan.path_monitor    import PathMonitor
from controller.sdwan.policy_engine   import PolicyEngine
from controller.sdwan.traffic_steerer import (
    TrafficSteerer,
    normalize_path_name,
    to_proactive_path_name,
)
from controller.sdwan.probes.wan_prober import PassiveBandwidthScraper, PassiveMultiMetricScraper
from controller.sdwan.models.path_state  import PathStatus
from controller.sdwan.models.traffic_class import TrafficClass
from ai_engine.proactive import ProactiveEngine, FlowInfo, load_capacity_from_wan_paths

# PPO Inference integration
try:
    from ai_engine.ppo_agent.inference import SDNInference
    HAS_PPO_INFERENCE = True
except ImportError:
    HAS_PPO_INFERENCE = False
    SDNInference = None

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

try:
    from flask import Flask, jsonify, request
    HAS_FLASK = True
except ImportError:
    HAS_FLASK = False

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(name)s] %(levelname)s: %(message)s'
)
logger = logging.getLogger('sdwan')


class SDWANController:
    """
    SD-WAN Controller chính.
    Tích hợp PathMonitor + PolicyEngine + TrafficSteerer.
    Cung cấp REST API tại cổng api_port.
    """

    def __init__(self,
                 mininet_gws: dict = None,
                 probe_interval: float = 3.0,
                 control_interval: float = 10.0,  # Phase 2: sync with LSTM 10s/step
                 api_port: int = 7070,
                 enable_proactive: bool = True,
                 proactive_model_dir: Optional[str] = None,
                 steering_mode: str = 'pbr',
                 path_monitor: Optional[PathMonitor] = None,
                 # PPO Self-Healing (Reactive) integration
                 enable_ppo: bool = False,
                 ppo_model_path: Optional[str] = None,
                 ppo_scaler_path: Optional[str] = None,
                 ppo_dry_run: bool = True,
                 ppo_faucet_url: Optional[str] = None,
                 ppo_config_path: str = "config/telemetry_config.yaml",
                 ppo_interval_sec: float = 10.0,
                 ppo_log_path: Optional[str] = None):
        """
        mininet_gws: {site_code: mininet_host}
          VD: {'BL': bl_gw, 'NT': nt_dist01, 'HCM': hcm_dist01, 'DC': dc_sp_gw}
          Nếu None → dùng standalone mode (chỉ monitor, không steer).

        probe_interval:      Giây giữa mỗi lần probe paths.
        control_interval:    Giây giữa mỗi lần control loop evaluate + steer.
        api_port:            REST API port.
        enable_proactive:    Bật cơ chế tiền phát Pure-LSTM + 3 nguyên tắc.
        proactive_model_dir: Thư mục chứa lstm_{mpls,5g,inet}.pt & scaler_*.pkl.
        steering_mode:       'pbr' (Policy-Based Routing theo DSCP) hoặc 'primary'.
        path_monitor:        PathMonitor inject tùy chọn (hữu ích cho test standalone).

        # PPO Self-Healing (Reactive) integration
        enable_ppo:          Bật PPO inference loop cho self-healing SDN.
        ppo_model_path:      Đường dẫn PPO model .zip (không cần đuôi .zip).
                             Mặc định: data/models/ppo_sdn_base_model
        ppo_scaler_path:     Đường dẫn MinMaxScaler .joblib.
                             Mặc định: data/models/scaler.joblib
        ppo_dry_run:         True = dry-run (chỉ log, không tác động Faucet). Mặc định: True.
        ppo_faucet_url:      Faucet REST API URL. Mặc định: http://localhost:9302
        ppo_config_path:     Config telemetry YAML cho TelemetryCollector.
        ppo_interval_sec:    Chu kỳ PPO inference (giây). Mặc định: 10.0 (sync với control_interval).
        ppo_log_path:        File log quyết định PPO JSONL. Mặc định: data/logs/ppo_inference_decisions.jsonl
        """
        self.mininet_gws      = mininet_gws
        self.probe_interval   = probe_interval
        self.control_interval = control_interval
        self.api_port         = api_port
        self.steering_mode    = steering_mode if steering_mode in ('pbr', 'primary') else 'pbr'

        # PPO Self-Healing configuration
        self.ppo_enabled         = enable_ppo
        self.ppo_model_path      = ppo_model_path or "data/models/ppo_sdn_base_model"
        self.ppo_scaler_path     = ppo_scaler_path or "data/models/scaler.joblib"
        self.ppo_dry_run         = ppo_dry_run
        self.ppo_faucet_url      = ppo_faucet_url or "http://localhost:9302"
        self.ppo_config_path     = ppo_config_path
        self.ppo_interval_sec    = ppo_interval_sec
        self.ppo_log_path        = ppo_log_path or "data/logs/ppo_inference_decisions.jsonl"
        self.ppo_inference: Optional[SDNInference] = None
        self._ppo_thread: Optional[threading.Thread] = None

        # Components
        self._gw_locks = {
            site: threading.RLock() for site in (mininet_gws or {})
        }
        probe_host = None
        probe_lock = None
        source_intfs = None
        if mininet_gws:
            probe_site = 'BL' if 'BL' in mininet_gws else next(iter(mininet_gws))
            probe_host = mininet_gws.get(probe_site)
            probe_lock = self._gw_locks.get(probe_site)
            source_intfs = {
                p: PassiveBandwidthScraper.interface_name(probe_site, p)
                for p in ('MPLS', 'FIVEG', 'INET')
                if PassiveBandwidthScraper.interface_name(probe_site, p)
            }
        self.monitor    = path_monitor or PathMonitor(
            probe_interval=probe_interval,
            probe_count=2,
            probe_host=probe_host,
            source_intfs=source_intfs,
            host_lock=probe_lock,
        )
        self.policy     = PolicyEngine()
        self.steerer    = TrafficSteerer(mininet_gws or {}, host_locks=self._gw_locks) if mininet_gws else None

        # Phase 1: Multivariate scraper (utilization, jitter, loss, delay)
        self.multi_metric_scraper = PassiveMultiMetricScraper()
        # Legacy univariate scraper kept for backward compat
        self.bw_scraper = PassiveBandwidthScraper()

        # Proactive Engine (Pure-LSTM + 3 nguyên tắc phân quyền)
        # Phase 1: window_size=12, multivariate n_features=4
        default_model_dir = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', 'data', 'proactive', 'models')
        )
        self.capacity_mbps = load_capacity_from_wan_paths()
        self.proactive: Optional[ProactiveEngine] = (
            ProactiveEngine(
                model_dir=proactive_model_dir or default_model_dir,
                window_size=12,  # Phase 1: W=12
                capacity_mbps=self.capacity_mbps,
                lstm_interval=control_interval,  # Phase 2: sync with control loop (10s)
            )
            if enable_proactive else None
        )
        self.managed_flows: Dict[str, FlowInfo] = {
            'real_time': FlowInfo(
                flow_id='sdwan_voip_dc',
                dst_port=5060,
                protocol='UDP',
                dscp=46,
                app_hint='voip',
                current_path='mpls',
            ),
            'elastic': FlowInfo(
                flow_id='sdwan_backup_dc',
                dst_port=22,
                protocol='TCP',
                dscp=0,
                app_hint='backup',
                current_path='inet',
            ),
        }

        # State
        self._running          = False
        self._stopping         = False
        self._control_thread   = None
        self._api_thread       = None
        self.events: list[dict] = []   # Log path switch events
        self.last_decisions: dict = {}  # Quyết định cuối cùng
        self.last_proactive_decisions: Dict[str, dict] = {}

        # REST API app (Flask hoặc fallback stdlib ThreadingHTTPServer)
        if HAS_FLASK:
            self.app = Flask(__name__)
            self._setup_routes()
        else:
            self.app = _FallbackRESTApp(self._dispatch_api)

        # Register state change callback
        self.monitor.on_state_change = self._on_path_state_change

    # ─────────────────────────────────────────
    # Lifecycle
    # ─────────────────────────────────────────

    def start(self):
        """Khởi động controller: monitor + control loop + REST API."""
        logger.info('Starting SD-WAN Controller...')

        # 1. Bắt đầu probe loop
        self.monitor.start()
        logger.info(f'PathMonitor started (probe_interval={self.probe_interval}s)')

        # 2. Bắt đầu Proactive LSTM engine (nếu bật)
        if self.proactive:
            self.proactive.start()
            logger.info(
                f'ProactiveEngine started (mock_mode={self.proactive.predictor.is_mock_mode}, '
                f'steering_mode={self.steering_mode})'
            )

        # 3. Bắt đầu PPO Inference loop (nếu bật)
        if self.ppo_enabled:
            self.start_ppo_inference()

        # 4. Bắt đầu control loop
        self._stopping = False
        self._running = True
        self._control_thread = threading.Thread(
            target=self._control_loop,
            name='sdwan-control-loop',
            daemon=True,
        )
        self._control_thread.start()
        logger.info(f'Control loop started (interval={self.control_interval}s)')

        # 5. Bắt đầu REST API (Flask hoặc stdlib ThreadingHTTPServer fallback)
        if self.app:
            self._api_thread = threading.Thread(
                target=lambda: self.app.run(
                    host='0.0.0.0',
                    port=self.api_port,
                    debug=False,
                    use_reloader=False,
                ),
                name='sdwan-api',
                daemon=True,
            )
            self._api_thread.start()
            self._wait_for_api_ready(timeout=10.0)
            logger.info(f'REST API started at http://0.0.0.0:{self.api_port} (flask={HAS_FLASK})')

        print(f'[SDWAN] Controller started')
        print(f'[SDWAN] REST API: http://localhost:{self.api_port}')
        print(f'[SDWAN] Status:   http://localhost:{self.api_port}/api/status')
        if self.ppo_enabled:
            print(f'[SDWAN] PPO Self-Healing: ENABLED (dry_run={self.ppo_dry_run}, interval={self.ppo_interval_sec}s)')
            print(f'[SDWAN] PPO Decisions Log: {self.ppo_log_path}')

    def _wait_for_api_ready(self, timeout: float = 10.0) -> bool:
        """Đợi REST API trên 127.0.0.1:{api_port}/api/health thực sự sẵn sàng nhận request."""
        import urllib.request

        url = f'http://127.0.0.1:{self.api_port}/api/health'
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._api_thread and not self._api_thread.is_alive():
                logger.error(f'REST API thread exited early on port {self.api_port}')
                return False
            try:
                with urllib.request.urlopen(url, timeout=1.0) as resp:
                    if resp.status == 200:
                        return True
            except Exception:
                pass
            time.sleep(0.2)
        logger.warning(f'REST API not ready after {timeout:.1f}s on port {self.api_port}')
        return False

    def stop(self):
        """Dừng controller."""
        self._stopping = True
        self._running = False
        self.monitor.stop()
        if self.proactive:
            self.proactive.stop()
        # Stop PPO Inference
        if self.ppo_inference:
            self.ppo_inference.stop()
        if self._ppo_thread and self._ppo_thread.is_alive():
            self._ppo_thread.join(timeout=10)
        if hasattr(self.app, 'shutdown'):
            self.app.shutdown()
        if self._control_thread and self._control_thread.is_alive():
            self._control_thread.join(timeout=10)
        logger.info('SD-WAN Controller stopped')

    # ─────────────────────────────────────────
    # PPO Self-Healing Integration
    # ─────────────────────────────────────────

    def start_ppo_inference(self):
        """Khởi động PPO inference loop background thread."""
        if not self.ppo_enabled:
            logger.warning("[SDWAN] PPO not enabled — skipping start_ppo_inference")
            return
        if not HAS_PPO_INFERENCE:
            logger.error("[SDWAN] PPO Inference module not available (import failed)")
            return
        if self.ppo_inference is not None:
            logger.warning("[SDWAN] PPO Inference already running")
            return

        logger.info("[SDWAN] Starting PPO Inference Engine...")
        self.ppo_inference = SDNInference(
            model_path=self.ppo_model_path,
            scaler_path=self.ppo_scaler_path,
            dry_run=self.ppo_dry_run,
            interval_sec=self.ppo_interval_sec,
            faucet_api_url=self.ppo_faucet_url,
            log_path=self.ppo_log_path,
            config_path=self.ppo_config_path,
        )
        try:
            self.ppo_inference.load_model()
            self.ppo_inference.load_scaler()
            self.ppo_inference.setup_collector()
            self.ppo_inference.setup_executor()
            self.ppo_inference.setup_log()
        except Exception as e:
            logger.error(f"[SDWAN] Failed to initialize PPO Inference: {e}")
            self.ppo_inference = None
            raise

        # Run in background thread
        self._ppo_thread = threading.Thread(
            target=self.ppo_inference.run_loop,
            name="ppo-inference-loop",
            daemon=True,
        )
        self._ppo_thread.start()
        logger.info("[SDWAN] PPO Inference started (dry_run=%s, interval=%.1fs)", self.ppo_dry_run, self.ppo_interval_sec)

    def get_ppo_status(self) -> dict:
        """Lấy trạng thái PPO Inference cho REST API."""
        if not self.ppo_enabled or not self.ppo_inference:
            return {'enabled': False, 'running': False}
        return {
            'enabled': True,
            'running': self._ppo_thread is not None and self._ppo_thread.is_alive(),
            'dry_run': self.ppo_dry_run,
            'interval_sec': self.ppo_interval_sec,
            'model_path': self.ppo_model_path,
            'scaler_path': self.ppo_scaler_path,
            'faucet_url': self.ppo_faucet_url,
            'log_path': self.ppo_log_path,
        }

    def get_ppo_recent_decisions(self, limit: int = 50) -> list:
        """Đọc các quyết định PPO gần đây từ JSONL log."""
        try:
            from pathlib import Path
            log_path = Path(self.ppo_log_path)
            if not log_path.exists():
                return []
            decisions = []
            with open(log_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        decisions.append(json.loads(line))
            return decisions[-limit:]
        except Exception as e:
            logger.error(f"[SDWAN] Failed to read PPO decisions log: {e}")
            return []

    # ─────────────────────────────────────────
    # Control Loop
    # ─────────────────────────────────────────

    def _record_event(self, event: dict):
        self.events.append(event)
        if len(self.events) > 1000:
            self.events.pop(0)

    def _build_proactive_path_inputs(self, states: dict) -> tuple[Dict[str, str], Dict[str, float], Dict[str, float]]:
        """Chuyển đổi PathState sang dicts cho ProactiveEngine (status, loss_pct, bw_mbps)."""
        path_status: Dict[str, str] = {}
        path_loss: Dict[str, float] = {}
        bw_telemetry: Dict[str, float] = {}

        for ctrl_name, state in states.items():
            pname = to_proactive_path_name(ctrl_name)
            if state.status == PathStatus.DOWN:
                st = 'down'
            elif state.status == PathStatus.UNKNOWN:
                st = 'unknown'
            else:
                st = 'up'
            path_status[pname] = st
            path_loss[pname] = float(getattr(state, 'loss_pct', 0.0) or 0.0)
            bw_val = getattr(state, 'bandwidth_mbps', 0.0)
            if bw_val is not None and pname in self.capacity_mbps:
                bw_telemetry[pname] = float(bw_val)

        return path_status, path_loss, bw_telemetry

    def _log_lstm_predictions(self, predictions: dict, telemetry: dict):
        """Log LSTM predictions to JSONL for live evaluation.

        Logs: timestamp, path, actual_util, pred_util_t+20s, pre_congestion_flag, action
        """
        import json
        from pathlib import Path

        log_dir = Path("data/logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "lstm_live_predictions.jsonl"

        ts = time.time()
        admission_flags = self.proactive.admission.get_flags() if self.proactive else {}

        for path_name, (pred_util, pred_flag) in predictions.items():
            # Get actual utilization from telemetry
            actual_util = 0.0
            if path_name in telemetry:
                if isinstance(telemetry[path_name], dict):
                    actual_util = telemetry[path_name].get('utilization', 0.0)
                else:
                    actual_util = telemetry[path_name]

            # Determine action taken for this path
            action = "NONE"
            for flow_type, flow in self.managed_flows.items():
                if flow.current_path == path_name:
                    action = "ACTIVE"
                    break

            log_entry = {
                "timestamp": ts,
                "path": path_name,
                "actual_utilization": round(actual_util, 4),
                "predicted_utilization_t+20s": round(pred_util, 4),
                "pre_congestion_flag": pred_flag,
                "admission_flag": admission_flags.get(path_name, False),
                "action": action,
            }

            try:
                with open(log_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(log_entry) + "\n")
            except Exception as e:
                logger.debug(f"Failed to write JSONL log: {e}")

    def _apply_steering(self, flow_type: str, ctrl_path: str) -> bool:
        """Áp dụng chuyển tuyến theo steering_mode ('pbr' theo DSCP hoặc 'primary')."""
        if not self.steerer:
            return False

        ctrl_path = normalize_path_name(ctrl_path)
        src_sites = ['BL', 'NT', 'HCM']
        applied = False

        for from_site in src_sites:
            if from_site not in (self.mininet_gws or {}):
                continue
            if self.steering_mode == 'pbr':
                if self.steerer.steer_by_dscp(from_site, 'DC', flow_type, ctrl_path):
                    applied = True
            elif flow_type == 'real_time':
                if self.steerer.steer_traffic(from_site, 'DC', ctrl_path):
                    applied = True
        return applied

    def _ensure_initial_steering(self, flow_type: str, ctrl_path: str):
        """Đảm bảo route/rule ban đầu đã được cài đặt trên GW nếu chưa có lịch sử."""
        if not self.steerer:
            return
        for from_site in ('BL', 'NT', 'HCM'):
            if from_site not in (self.mininet_gws or {}):
                continue
            if self.steering_mode == 'pbr':
                if (from_site, 'DC', flow_type) not in self.steerer.current_pbr_paths:
                    self.steerer.steer_by_dscp(from_site, 'DC', flow_type, ctrl_path)
            elif flow_type == 'real_time' and (from_site, 'DC') not in self.steerer.current_paths:
                self.steerer.steer_traffic(from_site, 'DC', ctrl_path)

    def _run_control_step(self):
        """Thực thi 1 chu kỳ MAPE-K (tách riêng để test standalone không cần sleep)."""
        states = self.monitor.get_all_states()

        # Phase 2: Multivariate telemetry collection (initialized before if-block to avoid UnboundLocalError)
        multivariate_telemetry = {}

        if self.mininet_gws:
            # Get probe host and interfaces for multivariate scraping
            probe_site = 'BL' if 'BL' in self.mininet_gws else next(iter(self.mininet_gws))
            probe_host = self.mininet_gws.get(probe_site)
            probe_lock = self._gw_locks.get(probe_site)

            # Source interfaces for each WAN path
            source_intfs = {
                p: PassiveMultiMetricScraper.interface_name(probe_site, p)
                for p in ('MPLS', 'FIVEG', 'INET')
                if PassiveMultiMetricScraper.interface_name(probe_site, p)
            }

            # Probe targets (DC SP GW IPs)
            probe_targets = {
                'MPLS': '172.16.10.4',
                'FIVEG': '172.16.40.4',
                'INET': '172.16.20.4',
            }

            # Collect multivariate metrics for each path
            for path_name in ['MPLS', 'FIVEG', 'INET']:
                proactive_name = path_name.lower() if path_name != 'FIVEG' else '5g'
                intf = source_intfs.get(path_name)
                target_ip = probe_targets.get(path_name)

                # Get latency/jitter/loss from PathMonitor (avoid duplicate ping)
                path_state = states.get(path_name)
                pm_latency = getattr(path_state, 'latency_ms', -1.0) if path_state else -1.0
                pm_jitter = getattr(path_state, 'jitter_ms', -1.0) if path_state else -1.0
                pm_loss = getattr(path_state, 'loss_pct', 0.0) if path_state else 0.0
                pm_status = getattr(path_state, 'status', PathStatus.UNKNOWN) if path_state else PathStatus.UNKNOWN
                pm_bw_mbps = getattr(path_state, 'bandwidth_mbps', 0.0) if path_state else 0.0

                # Only scrape bandwidth if path is UP
                if probe_host and intf and target_ip and pm_status == PathStatus.UP:
                    # Get bandwidth utilization from passive counters
                    bw_mbps = self.multi_metric_scraper._calc_bandwidth_mbps(probe_host, intf, path_name)

                    # Fallback to PathMonitor's bandwidth if passive scraping returns 0 (e.g., test with FakeGW)
                    if bw_mbps == 0.0 and pm_bw_mbps > 0:
                        bw_mbps = pm_bw_mbps

                    capacity_map = {'MPLS': 100.0, 'FIVEG': 200.0, 'INET': 100.0}
                    capacity = capacity_map.get(path_name, 100.0)
                    utilization = min(bw_mbps / capacity, 1.0) if capacity > 0 else 0.0

                    # Use PathMonitor's latency/jitter/loss (avoid duplicate ping)
                    metrics = {
                        'utilization': utilization,
                        'jitter_ms': pm_jitter if pm_jitter >= 0 else 0.0,
                        'loss_pct': pm_loss if pm_loss >= 0 else 0.0,
                        'delay_ms': pm_latency if pm_latency >= 0 else 0.0,
                    }

                    # Phase 2: Push telemetry even when utilization == 0 (steady-state matters)
                    multivariate_telemetry[proactive_name] = metrics

                    # Also update state for policy engine
                    if path_name in states:
                        states[path_name].bandwidth_mbps = metrics['utilization'] * self.capacity_mbps.get(proactive_name, 100.0)
                        states[path_name].latency_ms = metrics['delay_ms']
                        states[path_name].jitter_ms = metrics['jitter_ms']
                        states[path_name].loss_pct = metrics['loss_pct']

        decisions = self.policy.evaluate_all_traffic(states)
        self.last_decisions = {tc.value: path for tc, path in decisions.items()}

        if not self.proactive:
            primary_path = decisions.get(TrafficClass.VOIP)
            if primary_path and self.steerer:
                self._apply_steering('real_time', primary_path)
            return

        path_status, path_loss, bw_telemetry = self._build_proactive_path_inputs(states)

        # Phase 2: Push multivariate telemetry to proactive engine (push even when utilization == 0)
        if multivariate_telemetry:
            self.proactive.push_telemetry_multivariate(multivariate_telemetry)
        elif bw_telemetry:
            # Fallback to univariate
            self.proactive.push_telemetry(bw_telemetry)

        predictions = self.proactive.force_lstm_predict()

        # Phase 2: JSONL logging for live evaluation
        self._log_lstm_predictions(predictions, multivariate_telemetry or bw_telemetry)

        reactive_targets = {
            'real_time': decisions.get(TrafficClass.VOIP),
            'elastic':   decisions.get(TrafficClass.BACKUP),
        }

        for flow_type, flow in self.managed_flows.items():
            # Ưu tiên Reactive Failover nếu đường hiện tại đang DOWN
            if path_status.get(flow.current_path) == 'down':
                reactive_ctrl = reactive_targets.get(flow_type) or decisions.get(TrafficClass.VOIP)
                if reactive_ctrl:
                    new_pname = to_proactive_path_name(reactive_ctrl)
                    if new_pname != flow.current_path:
                        old_ctrl = normalize_path_name(flow.current_path)
                        path_status_ext = {
                            p: {'status': path_status[p], 'loss_pct': path_loss[p]}
                            for p in path_status
                        }
                        self.proactive.dampening.can_switch_path(flow.flow_id, path_status_ext)
                        self.proactive.dampening.register_path_switch(flow.flow_id, new_pname, flow_type)
                        flow.current_path = new_pname
                        self._apply_steering(flow_type, reactive_ctrl)
                        self._record_event({
                            'timestamp':     time.time(),
                            'type':          'FAILOVER',
                            'flow_id':       flow.flow_id,
                            'flow_type':     flow_type,
                            'failed_path':   old_ctrl,
                            'new_path':      normalize_path_name(reactive_ctrl),
                            'steering_mode': self.steering_mode,
                        })
                        self.last_proactive_decisions[flow_type] = {
                            'flow_id':   flow.flow_id,
                            'action':    'FAILOVER',
                            'old_path':  old_ctrl,
                            'new_path':  normalize_path_name(reactive_ctrl),
                            'reason':    'reactive_current_path_down',
                            'timestamp': time.time(),
                        }
                        continue

            decision = self.proactive.decide(flow, path_status, path_loss=path_loss)
            ctrl_new_path = normalize_path_name(decision.new_path)
            ctrl_old_path = normalize_path_name(decision.old_path)

            self.last_proactive_decisions[flow_type] = {
                'flow_id':    decision.flow_id,
                'action':     decision.action,
                'old_path':   ctrl_old_path,
                'new_path':   ctrl_new_path,
                'flow_type':  decision.flow_type,
                'final_score': round(decision.final_score, 4),
                'decided_by': decision.decided_by,
                'reason':     decision.reason,
                'timestamp':  decision.timestamp,
            }

            if decision.action == 'STEER':
                flow.current_path = decision.new_path
                self._apply_steering(flow_type, ctrl_new_path)
                self._record_event({
                    'timestamp':     time.time(),
                    'type':          'PROACTIVE_STEER',
                    'flow_id':       decision.flow_id,
                    'flow_type':     decision.flow_type,
                    'old_path':      ctrl_old_path,
                    'new_path':      ctrl_new_path,
                    'final_score':   round(decision.final_score, 4),
                    'reason':        decision.reason,
                    'steering_mode': self.steering_mode,
                })
            else:
                self._ensure_initial_steering(flow_type, ctrl_new_path)

    def _control_loop(self):
        """
        Main control loop.
        Mỗi control_interval giây:
          1. Lấy path states & passive bandwidth từ monitor
          2. Đẩy telemetry vào ProactiveEngine (Pure-LSTM)
          3. Nếu đường hiện tại DOWN → Reactive failover; ngược lại chạy Proactive decide()
          4. Thực thi steering (DSCP PBR hoặc Primary path)
        """
        while self._running:
            time.sleep(self.control_interval)
            try:
                self._run_control_step()
            except Exception as e:
                logger.error(f'Control loop error: {e}')

    def _on_path_state_change(self, path_name: str, old_status, new_status, new_state):
        """
        Callback khi 1 path thay đổi trạng thái.
        Trigger immediate re-evaluation và steering.
        """
        if self._stopping:
            return

        self._record_event({
            'timestamp':  time.time(),
            'type':       'PATH_STATE_CHANGE',
            'path':       path_name,
            'old_status': old_status.value,
            'new_status': new_status.value,
            'latency_ms': new_state.latency_ms,
            'loss_pct':   new_state.loss_pct,
        })

        if new_status == PathStatus.DOWN:
            logger.warning(f'[SDWAN] PATH DOWN: {path_name} → Immediate failover!')
            self._immediate_failover(path_name)
        elif old_status == PathStatus.DOWN and new_status == PathStatus.UP:
            logger.info(f'[SDWAN] PATH RECOVERED: {path_name}')

    def _immediate_failover(self, failed_path: str):
        """Failover ngay lập tức khi 1 path DOWN (không chờ control_loop)."""
        if self._stopping:
            return
        try:
            states = self.monitor.get_all_states()
            decisions = self.policy.evaluate_all_traffic(states)
            failed_pname = to_proactive_path_name(failed_path)

            if self.proactive and self.steering_mode == 'pbr':
                reactive_targets = {
                    'real_time': decisions.get(TrafficClass.VOIP),
                    'elastic':   decisions.get(TrafficClass.BACKUP),
                }
                path_status, path_loss, _ = self._build_proactive_path_inputs(states)
                path_status_ext = {
                    p: {'status': path_status[p], 'loss_pct': path_loss[p]}
                    for p in path_status
                }
                for flow_type, flow in self.managed_flows.items():
                    target = reactive_targets.get(flow_type) or decisions.get(TrafficClass.VOIP)
                    if not target or to_proactive_path_name(target) == failed_pname:
                        continue
                    if flow.current_path == failed_pname:
                        new_pname = to_proactive_path_name(target)
                        self.proactive.dampening.can_switch_path(flow.flow_id, path_status_ext)
                        self.proactive.dampening.register_path_switch(flow.flow_id, new_pname, flow_type)
                        flow.current_path = new_pname
                        if self.steerer:
                            self._apply_steering(flow_type, target)
                        self._record_event({
                            'timestamp':     time.time(),
                            'type':          'FAILOVER',
                            'flow_id':       flow.flow_id,
                            'flow_type':     flow_type,
                            'failed_path':   failed_path,
                            'new_path':      normalize_path_name(target),
                            'steering_mode': self.steering_mode,
                        })
                return

            primary_path = decisions.get(TrafficClass.VOIP)
            if primary_path and primary_path != failed_path and self.steerer:
                logger.info(f'[SDWAN] Failover: {failed_path} → {primary_path}')
                src_sites = ['BL', 'NT', 'HCM']
                for from_site in src_sites:
                    if from_site in (self.mininet_gws or {}):
                        self.steerer.steer_traffic(from_site, 'DC', primary_path)

                self._record_event({
                    'timestamp':   time.time(),
                    'type':        'FAILOVER',
                    'failed_path': failed_path,
                    'new_path':    primary_path,
                })
        except Exception as e:
            logger.error(f'Failover error: {e}')

    # ─────────────────────────────────────────
    # REST API (Shared Dispatch + Flask / Stdlib Fallback)
    # ─────────────────────────────────────────

    def _api_manual_steer(self, data: Optional[dict]) -> tuple[dict, int]:
        if not data:
            return {'error': 'No JSON body'}, 400
        from_site = data.get('from_site')
        to_site = data.get('to_site', 'DC')
        path_name = data.get('path')
        if not all([from_site, path_name]):
            return {'error': 'from_site and path required'}, 400
        if not self.steerer:
            return {'error': 'No steerer (standalone mode)'}, 503

        ok = self.steerer.steer_traffic(from_site, to_site, path_name)
        self._record_event({
            'timestamp': time.time(),
            'type':      'MANUAL_STEER',
            'from_site': from_site,
            'to_site':   to_site,
            'path':      path_name,
            'success':   ok,
            'source':    'REST_API',
        })
        return {'status': 'ok' if ok else 'failed', 'path': path_name}, 200

    def _api_steer_all(self, data: Optional[dict]) -> tuple[dict, int]:
        data = data or {}
        path_name = data.get('path')
        if not path_name:
            return {'error': 'path required'}, 400
        if not self.steerer:
            return {'error': 'No steerer'}, 503
        results = self.steerer.steer_all_to_path(path_name)
        return {
            'status':  'ok',
            'path':    path_name,
            'results': {f'{k[0]}→{k[1]}': v for k, v in results.items()},
        }, 200

    def _api_proactive_status(self) -> tuple[dict, int]:
        if not self.proactive:
            return {'error': 'ProactiveEngine disabled'}, 503

        pbr_paths = {}
        if self.steerer:
            pbr_paths = {
                f'{k[0]}->{k[1]}:{k[2]}': v
                for k, v in self.steerer.current_pbr_paths.items()
            }

        return {
            'enabled':       True,
            'steering_mode': self.steering_mode,
            'capacity_mbps': self.capacity_mbps,
            'managed_flows': {
                ft: {
                    'flow_id':      fl.flow_id,
                    'dst_port':     fl.dst_port,
                    'protocol':     fl.protocol,
                    'dscp':         fl.dscp,
                    'current_path': normalize_path_name(fl.current_path),
                }
                for ft, fl in self.managed_flows.items()
            },
            'last_proactive_decisions': self.last_proactive_decisions,
            'pbr_paths':     pbr_paths,
            'proactive':     self.proactive.get_summary(),
            'timestamp':     time.time(),
        }, 200

    def _api_proactive_telemetry(self, data: Optional[dict]) -> tuple[dict, int]:
        if not self.proactive:
            return {'error': 'ProactiveEngine disabled'}, 503
        if not isinstance(data, dict) or not data:
            return {'error': 'JSON object required'}, 400

        raw_tel = data.get('telemetry') if isinstance(data.get('telemetry'), dict) else {
            k: v for k, v in data.items() if k != 'predict'
        }
        if not raw_tel:
            return {'error': 'telemetry dict required'}, 400

        normalized_tel: Dict[str, float] = {}
        for k, v in raw_tel.items():
            try:
                normalized_tel[to_proactive_path_name(k)] = float(v)
            except (TypeError, ValueError):
                return {'error': f'Invalid numeric telemetry value for {k}'}, 400

        self.proactive.push_telemetry(normalized_tel)

        states = self.monitor.get_all_states()
        for pname, val in normalized_tel.items():
            ctrl_name = normalize_path_name(pname)
            if ctrl_name in states:
                cap = self.capacity_mbps.get(pname, 100.0)
                states[ctrl_name].bandwidth_mbps = val if val > 1.5 else round(val * cap, 4)

        run_predict = bool(data.get('predict', True))
        predictions = self.proactive.force_lstm_predict() if run_predict else {}

        return {
            'status':      'ok',
            'telemetry':   normalized_tel,
            'predictions': {
                p: {'predicted_utilization': round(u, 4), 'pre_congestion': f}
                for p, (u, f) in predictions.items()
            },
            'flags':       self.proactive.admission.get_flags(),
            'timestamp':   time.time(),
        }, 200

    def _api_proactive_decide(self, data: Optional[dict]) -> tuple[dict, int]:
        if not self.proactive:
            return {'error': 'ProactiveEngine disabled'}, 503

        data = data or {}
        flow_payload = data.get('flow') if isinstance(data.get('flow'), dict) else data
        flow_id = flow_payload.get('flow_id')
        if not flow_id:
            return {'error': 'flow_id required'}, 400

        flow = FlowInfo(
            flow_id=str(flow_id),
            src_ip=str(flow_payload.get('src_ip', '0.0.0.0')),
            dst_ip=str(flow_payload.get('dst_ip', '0.0.0.0')),
            src_port=int(flow_payload.get('src_port', 0)),
            dst_port=int(flow_payload.get('dst_port', 0)),
            protocol=str(flow_payload.get('protocol', 'TCP')),
            dscp=int(flow_payload.get('dscp', 0)),
            app_hint=str(flow_payload.get('app_hint', '')),
            current_path=to_proactive_path_name(flow_payload.get('current_path', 'mpls')),
        )

        states = self.monitor.get_all_states()
        default_status, default_loss, _ = self._build_proactive_path_inputs(states)

        raw_status = data.get('path_status')
        if isinstance(raw_status, dict):
            path_status = {to_proactive_path_name(k): str(v).lower() for k, v in raw_status.items()}
        else:
            path_status = default_status

        raw_loss = data.get('path_loss')
        if isinstance(raw_loss, dict):
            path_loss = {to_proactive_path_name(k): float(v) for k, v in raw_loss.items()}
        else:
            path_loss = default_loss

        decision = self.proactive.decide(flow, path_status, path_loss=path_loss)
        ctrl_new = normalize_path_name(decision.new_path)
        ctrl_old = normalize_path_name(decision.old_path)

        applied = False
        if bool(data.get('apply', False)) and decision.action == 'STEER' and self.steerer:
            applied = self._apply_steering(decision.flow_type, ctrl_new)
            if applied:
                self._record_event({
                    'timestamp':     time.time(),
                    'type':          'PROACTIVE_STEER',
                    'flow_id':       decision.flow_id,
                    'flow_type':     decision.flow_type,
                    'old_path':      ctrl_old,
                    'new_path':      ctrl_new,
                    'final_score':   round(decision.final_score, 4),
                    'reason':        decision.reason,
                    'steering_mode': self.steering_mode,
                    'source':        'REST_API',
                })

        return {
            'flow_id':        decision.flow_id,
            'old_path':       ctrl_old,
            'new_path':       ctrl_new,
            'proactive_path': decision.new_path,
            'action':         decision.action,
            'reason':         decision.reason,
            'flow_type':      decision.flow_type,
            'final_score':    round(decision.final_score, 4),
            'decided_by':     decision.decided_by,
            'applied':        applied,
            'timestamp':      decision.timestamp,
        }, 200

    def _dispatch_api(
        self,
        method: str,
        path: str,
        data: Optional[dict] = None,
        query: Optional[dict] = None,
    ) -> tuple[Any, int]:
        """Điều phối request chung cho cả Flask lẫn stdlib HTTP fallback."""
        query = query or {}
        key = (method.upper(), path)

        if key == ('GET', '/api/status'):
            return self.monitor.get_summary(), 200
        if key == ('GET', '/api/decisions'):
            return {'decisions': self.last_decisions, 'timestamp': time.time()}, 200
        if key == ('POST', '/api/steer'):
            return self._api_manual_steer(data)
        if key == ('POST', '/api/steer_all'):
            return self._api_steer_all(data)
        if key == ('GET', '/api/events'):
            limit = int(query.get('limit', 50))
            return self.events[-limit:], 200
        if key == ('GET', '/api/history'):
            return (self.steerer.get_history() if self.steerer else []), 200
        if key == ('GET', '/api/policy'):
            return self.policy.get_policy_summary(), 200
        if key == ('POST', '/api/policy/reload'):
            self.policy.reload()
            return {'status': 'reloaded'}, 200
        if key == ('GET', '/api/health'):
            up_count = len(self.monitor.get_up_paths())
            ppo_status = self.get_ppo_status()
            return {
                'status':            'healthy' if up_count > 0 else 'degraded',
                'paths_up':          up_count,
                'proactive_enabled': self.proactive is not None,
                'ppo_enabled':       ppo_status.get('enabled', False),
                'ppo_running':       ppo_status.get('running', False),
                'ppo_dry_run':       ppo_status.get('dry_run', True),
                'steering_mode':     self.steering_mode,
                'timestamp':         time.time(),
            }, 200
        if key == ('GET', '/api/proactive/status'):
            return self._api_proactive_status()
        if key == ('POST', '/api/proactive/telemetry'):
            return self._api_proactive_telemetry(data)
        if key == ('POST', '/api/proactive/decide'):
            return self._api_proactive_decide(data)

        # PPO Self-Healing endpoints
        if key == ('GET', '/api/ppo/status'):
            return self.get_ppo_status(), 200
        if key == ('GET', '/api/ppo/decisions'):
            limit = int(query.get('limit', 50))
            return {'decisions': self.get_ppo_recent_decisions(limit), 'timestamp': time.time()}, 200
        if key == ('POST', '/api/ppo/toggle'):
            # Toggle PPO dry_run mode (for safety)
            if not self.ppo_enabled or not self.ppo_inference:
                return {'error': 'PPO not enabled or not running'}, 503
            new_dry_run = not self.ppo_dry_run
            self.ppo_dry_run = new_dry_run
            self.ppo_inference.dry_run = new_dry_run
            if self.ppo_inference._executor:
                self.ppo_inference._executor.dry_run = new_dry_run
            return {
                'status': 'ok',
                'dry_run': new_dry_run,
                'message': f'PPO mode changed to {"DRY-RUN" if new_dry_run else "LIVE"}',
            }, 200

        return {'error': f'Not found: {method} {path}'}, 404

    def _setup_routes(self):
        """Cài đặt Flask REST API endpoints."""
        app = self.app

        def _flask_wrap(method: str, route: str):
            def _handler():
                if method == 'GET':
                    q = {k: v for k, v in request.args.items()}
                    payload, status = self._dispatch_api('GET', route, query=q)
                else:
                    body = request.get_json(silent=True)
                    payload, status = self._dispatch_api('POST', route, data=body)
                return jsonify(payload), status
            _handler.__name__ = f"route_{method.lower()}_{route.strip('/').replace('/', '_')}"
            return _handler

        for method, route in (
            ('GET', '/api/status'),
            ('GET', '/api/decisions'),
            ('POST', '/api/steer'),
            ('POST', '/api/steer_all'),
            ('GET', '/api/events'),
            ('GET', '/api/history'),
            ('GET', '/api/policy'),
            ('POST', '/api/policy/reload'),
            ('GET', '/api/health'),
            ('GET', '/api/proactive/status'),
            ('POST', '/api/proactive/telemetry'),
            ('POST', '/api/proactive/decide'),
            # PPO Self-Healing endpoints
            ('GET', '/api/ppo/status'),
            ('GET', '/api/ppo/decisions'),
            ('POST', '/api/ppo/toggle'),
        ):
            app.add_url_rule(route, view_func=_flask_wrap(method, route), methods=[method])

    # ─────────────────────────────────────────
    # Public helpers
    # ─────────────────────────────────────────

    def get_current_path(self, from_site: str = 'BL', to_site: str = 'DC') -> Optional[str]:
        """Trả về path đang active cho 1 route pair."""
        if self.steerer:
            return self.steerer.current_paths.get((from_site, to_site))
        return None

    def force_path(self, path_name: str):
        """Force tất cả sites dùng path này (dùng bởi AI Engine)."""
        if self.steerer:
            self.steerer.steer_all_to_path(path_name)


class _FallbackResponse:
    """Response tối giản tương thích Flask test_client()."""

    def __init__(self, status_code: int, payload: Any):
        self.status_code = status_code
        self._payload = payload

    def get_json(self) -> Any:
        return self._payload


class _FallbackTestClient:
    """Test client dùng trực tiếp bộ điều phối nội bộ khi không có Flask."""

    def __init__(self, dispatcher):
        self._dispatch = dispatcher

    def get(self, url: str) -> _FallbackResponse:
        parsed = urlparse(url)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        payload, code = self._dispatch('GET', parsed.path, query=query)
        return _FallbackResponse(code, payload)

    def post(self, url: str, json: Optional[dict] = None) -> _FallbackResponse:
        parsed = urlparse(url)
        payload, code = self._dispatch('POST', parsed.path, data=json)
        return _FallbackResponse(code, payload)


class _FallbackRESTApp:
    """Stdlib ThreadingHTTPServer fallback khi môi trường không cài Flask."""

    def __init__(self, dispatcher):
        self._dispatch = dispatcher
        self._server: Optional[ThreadingHTTPServer] = None

    def test_client(self) -> _FallbackTestClient:
        return _FallbackTestClient(self._dispatch)

    def run(self, host: str = '0.0.0.0', port: int = 7070, **_kwargs):
        dispatcher = self._dispatch

        class _Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, payload: Any):
                body = json.dumps(payload).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                parsed = urlparse(self.path)
                query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                payload, code = dispatcher('GET', parsed.path, query=query)
                self._send(code, payload)

            def do_POST(self):
                parsed = urlparse(self.path)
                length = int(self.headers.get('Content-Length', 0) or 0)
                raw = self.rfile.read(length) if length > 0 else b'{}'
                try:
                    data = json.loads(raw.decode('utf-8')) if raw else {}
                except json.JSONDecodeError:
                    self._send(400, {'error': 'Invalid JSON'})
                    return
                payload, code = dispatcher('POST', parsed.path, data=data)
                self._send(code, payload)

            def log_message(self, format, *args):
                return

        self._server = ThreadingHTTPServer((host, port), _Handler)
        self._server.serve_forever()

    def shutdown(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


# ─────────────────────────────────────────────────────────────
# Standalone entry point
# ─────────────────────────────────────────────────────────────

if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='SD-WAN Controller')
    parser.add_argument('--port', type=int, default=7070, help='REST API port')
    parser.add_argument('--probe-interval', type=float, default=3.0)
    parser.add_argument('--control-interval', type=float, default=10.0)
    # PPO Self-Healing options
    parser.add_argument('--enable-ppo', action='store_true', default=False, help='Enable PPO Self-Healing inference')
    parser.add_argument('--ppo-model', type=str, default='data/models/ppo_sdn_base_model', help='PPO model path (no .zip)')
    parser.add_argument('--ppo-scaler', type=str, default='data/models/scaler.joblib', help='PPO scaler path')
    parser.add_argument('--ppo-dry-run', action='store_true', default=True, help='PPO dry-run mode (default: True)')
    parser.add_argument('--no-ppo-dry-run', dest='ppo_dry_run', action='store_false', help='PPO live mode (calls Faucet API)')
    parser.add_argument('--ppo-faucet-url', type=str, default='http://localhost:9302', help='Faucet REST API URL')
    parser.add_argument('--ppo-interval', type=float, default=10.0, help='PPO inference interval (seconds)')
    args = parser.parse_args()

    print('SD-WAN Controller - Standalone Mode (no Mininet steerer)')
    print('Monitoring only - use REST API to view path states')
    print(f'API: http://localhost:{args.port}')
    if args.enable_ppo:
        print(f'PPO Self-Healing: ENABLED (dry_run={args.ppo_dry_run}, interval={args.ppo_interval}s)')
        print(f'PPO Model: {args.ppo_model}.zip')
        print(f'PPO Scaler: {args.ppo_scaler}')
    print('Ctrl+C to stop\n')

    controller = SDWANController(
        mininet_gws=None,   # Standalone: chỉ monitor, không steer
        probe_interval=args.probe_interval,
        control_interval=args.control_interval,
        api_port=args.port,
        enable_ppo=args.enable_ppo,
        ppo_model_path=args.ppo_model,
        ppo_scaler_path=args.ppo_scaler,
        ppo_dry_run=args.ppo_dry_run,
        ppo_faucet_url=args.ppo_faucet_url,
        ppo_interval_sec=args.ppo_interval,
    )
    controller.start()

    try:
        while True:
            time.sleep(10)
            states = controller.monitor.get_summary()
            print('\n=== WAN Path Status ===')
            for name, s in states.items():
                print(f'  {name:6s}: {s["status"]:8s} | '
                      f'latency={s["latency_ms"]:6.1f}ms | '
                      f'loss={s["loss_pct"]:5.2f}%')
            if args.enable_ppo:
                ppo_status = controller.get_ppo_status()
                print(f'PPO Status: running={ppo_status.get("running")}, dry_run={ppo_status.get("dry_run")}')
    except KeyboardInterrupt:
        print('\nStopping...')
        controller.stop()

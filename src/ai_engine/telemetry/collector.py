"""
ai_engine/telemetry/collector.py
Bộ thu thập Telemetry và tổng hợp State Vector chu kỳ 10 giây.
Triển khai TIẾN TRÌNH 2: TELEMETRY SCRAPER & LABELER theo nghiên cứu Makiyah et al. (2026):
  1. Cào 8D State vector s_t từ Prometheus API (Mỗi 10 giây):
     s_t = [ccpu, cres_mem, cvirt_mem, fsent, ferr, fconn, fdisc, pdown]^T
  2. Đọc fault_log -> Gắn nhãn phi_t (fault_label) & Thời gian kéo dài delta_t (duration)
  3. Ghi dòng dữ liệu tổng hợp vào tệp dataset CSV (11 trường)
"""

from __future__ import annotations

import csv
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import yaml

from .prometheus_client import PrometheusClient
from .fault_log_reader import FaultLogReader
from .context_metadata_parser import ContextMetadataParser, ContextMetadata
from .vector_assembler import VectorAssembler, StateVector

logger = logging.getLogger("ai_engine.telemetry.collector")

# Bảng 11 cột chuẩn theo nghiên cứu của Makiyah et al. (2026)
CSV_HEADER = [
    "timestamp",
    "ccpu",
    "cres_mem",
    "cvirt_mem",
    "fsent",
    "ferr",
    "fconn",
    "fdisc",
    "pdown",
    "fault_label",
    "duration",
]


class TelemetryCollector:
    """Bộ thu thập dữ liệu tập trung: truy vấn Exporter trực tiếp / Prometheus, đồng bộ nhãn lỗi và xuất dataset CSV."""

    def __init__(
        self,
        config_path_or_dict: Union[str, Path, dict] = "config/telemetry_config.yaml",
        base_dir: Optional[Union[str, Path]] = None,
        direct_mode: Optional[str] = None,
    ):
        if base_dir is None:
            self.base_dir = Path(__file__).resolve().parents[2]
        else:
            self.base_dir = Path(base_dir)

        if isinstance(config_path_or_dict, (str, Path)):
            cfg_file = self.base_dir / config_path_or_dict if not os.path.isabs(config_path_or_dict) else Path(config_path_or_dict)
            with open(cfg_file, "r", encoding="utf-8") as f:
                self.config = yaml.safe_load(f) or {}
        else:
            self.config = config_path_or_dict or {}

        # Cấu hình Scrape
        scrape_cfg = self.config.get("scrape", {})
        self.interval = float(scrape_cfg.get("interval_seconds", 10.0))

        # Prometheus client
        prom_cfg = self.config.get("prometheus", {})
        base_url = prom_cfg.get("base_url", "http://localhost:9091")
        timeout = int(prom_cfg.get("timeout_seconds", 5))
        self.prom = PrometheusClient(base_url=base_url, timeout=timeout)

        # Cấu hình Exporters (hỗ trợ cào trực tiếp khi Prometheus server chưa chạy)
        exp_cfg = self.config.get("exporters", {})
        self.gauge_url = exp_cfg.get("gauge_url", "http://localhost:9303/metrics")
        self.faucet_url = exp_cfg.get("faucet_url", "http://localhost:9302/metrics")
        self.node_url = exp_cfg.get("node_url", "http://localhost:9100/metrics")
        self.direct_mode = direct_mode or exp_cfg.get("direct_mode", "auto")

        # Output paths
        output_cfg = self.config.get("output", {})
        csv_rel = output_cfg.get("csv_path", "data/sdn_telemetry_dataset.csv")
        self.csv_path = self.base_dir / csv_rel if not os.path.isabs(csv_rel) else Path(csv_rel)

        raw_rel = output_cfg.get("raw_log_path", "data/telemetry_log.jsonl")
        self.raw_log_path = self.base_dir / raw_rel if not os.path.isabs(raw_rel) else Path(raw_rel)

        fault_log_rel = output_cfg.get("fault_log_path", "data/logs/fault_log")
        self.fault_log_path = self.base_dir / fault_log_rel if not os.path.isabs(fault_log_rel) else Path(fault_log_rel)

        # Header cấu hình (11 cột chuẩn, có thể thêm metadata nếu cấu hình bật)
        include_meta = output_cfg.get("include_metadata", False)
        if include_meta:
            self.csv_header = CSV_HEADER + ["target_dpid", "target_port", "error_cookie", "data_quality"]
        else:
            self.csv_header = list(CSV_HEADER)

        # Sub-modules
        self.fault_reader = FaultLogReader(self.fault_log_path)
        self.ctx_parser = ContextMetadataParser(self.prom)

        # Snapshot bộ đếm lần trước để tính Delta cho Monotonic Counter
        self._prev_counters: dict = {
            "ccpu":  None,   # faucet_cpu_seconds_total
            "fsent": None,   # of_messages_sent_total
            "ferr":  None,   # of_errors_total
            "fdisc": None,   # of_datapath_disconnections_total
        }

        # Bước 1 & Bước 2 trong quy trình
        self._ensure_output_dirs()

    def _ensure_output_dirs(self):
        """
        Bước 1: Khởi tạo tệp CSV (Initialize CSV file).
        Bước 2: Xác minh tệp Nhật ký Sự cố (Ensure fault log exists).
        """
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.csv_path.exists() or self.csv_path.stat().st_size == 0:
            with open(self.csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=self.csv_header)
                writer.writeheader()
            logger.info(f"[CSV] Đã khởi tạo tệp dataset mới (11 cột): {self.csv_path}")

        self.raw_log_path.parent.mkdir(parents=True, exist_ok=True)

        # Bước 2: Xác minh tệp fault_log tồn tại để đối chiếu nhãn
        self.fault_reader.ensure_log_exists()

    def query_direct_exporters(self) -> Tuple[bool, Dict[str, float], ContextMetadata]:
        """
        Truy vấn trực tiếp Gauge Exporter (:9303) và Faucet Exporter (:9302)
        theo chuẩn thực thi của test_fault_scenarios.py.
        Đảm bảo đọc đầy đủ 8 chỉ số trạng thái ngay cả khi không có máy chủ Prometheus.
        """
        data: Dict[str, float] = {
            "ccpu": 0.0,
            "cres_mem": 0.0,
            "cvirt_mem": 0.0,
            "fsent": 0.0,
            "ferr": 0.0,
            "fconn": 0.0,
            "fdisc": 0.0,
            "pdown": 0.0,
        }
        ctx = ContextMetadata()
        gauge_success = False
        faucet_success = False

        # 1. Gauge Exporter (:9303) -> fconn, pdown, fsent, ferr, fdisc, port status
        try:
            req = urllib.request.Request(self.gauge_url, headers={"User-Agent": "TelemetryCollector"})
            with urllib.request.urlopen(req, timeout=2) as resp:
                content = resp.read().decode("utf-8")
                gauge_success = True
                for line in content.splitlines():
                    line = line.strip()
                    if line.startswith("#") or not line:
                        continue
                    parts = line.split()
                    if len(parts) >= 2:
                        name, val_str = parts[0], parts[1]
                        try:
                            val = float(val_str)
                        except ValueError:
                            continue
                        if name == "of_datapath_connected":
                            data["fconn"] = val
                        elif name == "port_status_down_total":
                            data["pdown"] = val
                        elif name == "of_messages_sent_total":
                            data["fsent"] = val
                        elif name == "of_errors_total":
                            data["ferr"] = val
                            if val > 0 and not ctx.error_cookie:
                                ctx.error_cookie = f"ERR_{int(val)}"
                        elif "of_errors_total{" in name and val > 0:
                            m_dp = re.search(r'dp_name="([^"]+)"', name)
                            m_cookie = re.search(r'cookie="([^"]+)"', name)
                            if m_dp and not ctx.target_dpid:
                                ctx.target_dpid = m_dp.group(1)
                            if m_cookie:
                                ctx.error_cookie = m_cookie.group(1)
                        elif name == "of_datapath_disconnections_total":
                            data["fdisc"] = val
                        elif "of_port_status" in name and val == 0.0:
                            m_dp = re.search(r'dp_name="([^"]+)"', name)
                            m_port = re.search(r'port="([^"]+)"', name)
                            if m_dp and not ctx.target_dpid:
                                ctx.target_dpid = m_dp.group(1)
                            if m_port and ctx.target_port == -1:
                                p_str = m_port.group(1)
                                try:
                                    if "eth" in p_str:
                                        digits = "".join(filter(str.isdigit, p_str))
                                        ctx.target_port = int(digits) if digits else -1
                                    else:
                                        ctx.target_port = int(p_str)
                                except ValueError:
                                    ctx.target_port = -1
                        elif "faucet_dp_status" in name and val == 0.0:
                            m_dp = re.search(r'dp_name="([^"]+)"', name)
                            if m_dp:
                                dpid = m_dp.group(1)
                                if dpid not in ctx.disconnected_dpids:
                                    ctx.disconnected_dpids.append(dpid)
                                if not ctx.target_dpid:
                                    ctx.target_dpid = dpid
        except Exception as e:
            logger.debug(f"[Collector] Không đọc được Gauge Exporter ({self.gauge_url}): {e}")

        # 2. Faucet Exporter (:9302) -> ccpu, cres_mem, cvirt_mem
        try:
            req = urllib.request.Request(self.faucet_url, headers={"User-Agent": "TelemetryCollector"})
            with urllib.request.urlopen(req, timeout=1) as resp:
                content = resp.read().decode("utf-8")
                faucet_success = True
                for line in content.splitlines():
                    line = line.strip()
                    if line.startswith("#") or not line:
                        continue
                    parts = line.split()
                    if len(parts) >= 2:
                        name, val_str = parts[0], parts[1]
                        try:
                            val = float(val_str)
                        except ValueError:
                            continue
                        if "faucet_cpu_seconds_total" in name:
                            data["ccpu"] = val
                        elif "process_resident_memory_bytes" in name:
                            data["cres_mem"] = val
                        elif "process_virtual_memory_bytes" in name:
                            data["cvirt_mem"] = val
        except Exception as e:
            logger.debug(f"[Collector] Không đọc được Faucet Exporter ({self.faucet_url}): {e}")

        # 3. Node Exporter fallback (:9100) nếu Faucet chưa có RAM
        if (data["cres_mem"] == 0.0 or data["cvirt_mem"] == 0.0) and self.node_url:
            try:
                req = urllib.request.Request(self.node_url, headers={"User-Agent": "TelemetryCollector"})
                with urllib.request.urlopen(req, timeout=1) as resp:
                    content = resp.read().decode("utf-8")
                    for line in content.splitlines():
                        line = line.strip()
                        if line.startswith("#") or not line:
                            continue
                        parts = line.split()
                        if len(parts) >= 2:
                            name, val_str = parts[0], parts[1]
                            try:
                                val = float(val_str)
                            except ValueError:
                                continue
                            if "process_resident_memory_bytes" in name and data["cres_mem"] == 0.0:
                                data["cres_mem"] = val
                            elif "process_virtual_memory_bytes" in name and data["cvirt_mem"] == 0.0:
                                data["cvirt_mem"] = val
            except Exception:
                pass

        # 4. Trực tiếp từ Linux /sys/class/net nếu Exporter chưa chạy nhưng Mininet đang active
        if not gauge_success and os.path.exists("/sys/class/net"):
            try:
                switches = set()
                ports_down = 0
                for iface in os.listdir("/sys/class/net"):
                    if "-eth" in iface:
                        switches.add(iface.split("-eth")[0])
                        flags_f = Path(f"/sys/class/net/{iface}/flags")
                        if flags_f.exists():
                            try:
                                if (int(flags_f.read_text().strip(), 16) & 1) == 0:
                                    ports_down += 1
                            except Exception:
                                pass
                if switches:
                    data["fconn"] = float(len(switches))
                    data["pdown"] = float(ports_down)
                    gauge_success = True
            except Exception:
                pass

        success = gauge_success or faucet_success
        return success, data, ctx

    def collect_once(self) -> Dict[str, Any]:
        """
        Thực hiện một chu kỳ cào và tổng hợp 8D vector.
        Bước 4: Truy vấn chỉ số từ Prometheus API (cào 8D State vector s_t).
        Bước 5: Trích xuất fault_log & Gắn nhãn phi_t và duration delta.
        Bước 6: Ghi dòng dữ liệu vào CSV dataset.
        """
        ts = datetime.now(timezone.utc).isoformat()
        metrics_cfg = self.config.get("metrics", {})

        # Bước 4: Truy vấn chỉ số từ Prometheus Server hoặc Exporter trực tiếp
        direct_ok = False
        direct_metrics: Dict[str, float] = {}
        direct_ctx = ContextMetadata()

        if self.direct_mode in ("auto", "direct"):
            direct_ok, direct_metrics, direct_ctx = self.query_direct_exporters()

        vec: Optional[StateVector] = None
        ctx: ContextMetadata = direct_ctx

        if direct_ok:
            raw = direct_metrics
        else:
            prom_online = self.prom.is_reachable()
            if not prom_online:
                logger.warning("[Collector] Cả Exporter lẫn Prometheus đều không phản hồi -> dùng fallback")

            def q(key: str) -> float:
                m = metrics_cfg.get(key, {})
                promql = m.get("query", key)
                fallback = m.get("fallback", 0.0)
                if not prom_online:
                    if fallback == "last_known":
                        return self.prom._last_known.get(promql, 0.0)
                    try:
                        return float(fallback)
                    except (ValueError, TypeError):
                        return 0.0
                return self.prom.query_with_fallback(promql, fallback)

            raw = {
                "ccpu":     q("ccpu"),
                "cres_mem": q("cres_mem"),
                "cvirt_mem":q("cvirt_mem"),
                "fsent":    q("fsent"),
                "ferr":     q("ferr"),
                "fconn":    q("fconn"),
                "fdisc":    q("fdisc"),
                "pdown":    q("pdown"),
            }
            ctx = self.ctx_parser.parse() if prom_online else ContextMetadata()

        # Tính Delta cho các Monotonic Counter trong chu kỳ 10 giây
        delta_keys = ("ccpu", "fsent", "ferr", "fdisc")
        computed: dict = {}
        for key in delta_keys:
            current_val = raw.get(key, 0.0)
            prev_val = self._prev_counters[key]
            if prev_val is None:
                computed[key] = 0.0
            elif current_val < prev_val:
                computed[key] = current_val
            else:
                computed[key] = current_val - prev_val
            self._prev_counters[key] = current_val

        computed["cres_mem"]  = raw.get("cres_mem", 0.0)
        computed["cvirt_mem"] = raw.get("cvirt_mem", 0.0)
        computed["fconn"]     = raw.get("fconn", 0.0)
        computed["pdown"]     = raw.get("pdown", 0.0)

        vec = VectorAssembler.assemble(
            ccpu=computed["ccpu"],
            cres_mem=computed["cres_mem"],
            cvirt_mem=computed["cvirt_mem"],
            fsent=computed["fsent"],
            ferr=computed["ferr"],
            fconn=computed["fconn"],
            fdisc=computed["fdisc"],
            pdown=computed["pdown"],
        )
        if direct_ok:
            vec.data_quality = "OK"
        else:
            vec.data_quality = "STALE" if bool(self.prom._last_known) else "MISSING"

        if direct_ok:
            for k, v in raw.items():
                m = metrics_cfg.get(k, {})
                promql = m.get("query", k)
                self.prom._last_known[promql] = v

        # Bước 5: Trích xuất fault_log -> Gắn nhãn phi_t & Thời gian kéo dài duration delta
        fault_label, duration_sec = self.fault_reader.get_current_fault()

        row: Dict[str, Any] = {
            "timestamp": ts,
            "ccpu": round(vec.ccpu, 4),
            "cres_mem": int(vec.cres_mem),
            "cvirt_mem": int(vec.cvirt_mem),
            "fsent": int(vec.fsent),
            "ferr": int(vec.ferr),
            "fconn": round(vec.fconn, 1),
            "fdisc": int(vec.fdisc),
            "pdown": int(vec.pdown),
            "fault_label": fault_label,
            "duration": round(duration_sec, 2),
            # Hỗ trợ thuộc tính mở rộng
            "duration_seconds": round(duration_sec, 2),
            "target_dpid": ctx.target_dpid,
            "target_port": ctx.target_port,
            "error_cookie": ctx.error_cookie,
            "data_quality": vec.data_quality,
        }

        # Bước 6: Ghi dòng dữ liệu vào CSV dataset
        try:
            with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=self.csv_header, extrasaction="ignore")
                writer.writerow(row)
        except Exception as e:
            logger.error(f"[CSV] Ghi thất bại: {e}")

        # Ghi raw log JSONL phục vụ debug
        try:
            with open(self.raw_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.debug(f"[JSONL] Ghi log thất bại: {e}")

        return row

    def run(self, max_cycles: Optional[int] = None, interval: Optional[float] = None):
        """
        Vòng lặp thu thập telemetry và gắn nhãn theo lưu đồ Fig. 5 (Makiyah et al. 2026).
        Chu kỳ mặc định: 10 giây/lần.
        """
        scrape_interval = interval if interval is not None else self.interval
        cycle = 0
        banner = (
            f"\n=======================================================\n"
            f" [TIẾN TRÌNH 2: TELEMETRY SCRAPER & LABELER]\n"
            f"  - Chu kỳ cào: {scrape_interval}s\n"
            f"  - Tệp CSV dataset: {self.csv_path}\n"
            f"  - Cột dữ liệu ({len(self.csv_header)} cột): {', '.join(self.csv_header)}\n"
            f"  - Tệp nhật ký sự cố: {self.fault_reader.log_path}\n"
            f"=======================================================\n"
        )
        try:
            print(banner, flush=True)
        except Exception:
            pass

        last_scrape_time = 0.0

        try:
            while True:
                now = time.time()
                # Lưu đồ Fig. 5: Đến chu kỳ cào 10s?
                if now - last_scrape_time >= scrape_interval:
                    last_scrape_time = now
                    cycle += 1
                    try:
                        row = self.collect_once()
                        # Định dạng thông báo chuẩn theo nghiên cứu của Makiyah et al. (2026):
                        # [SCRAPE 2025-06-25T16:59:02.833695] wrote row, last_fault='LINK_FAULT' duration=3.0s
                        scrape_log = (
                            f"[SCRAPE {row['timestamp']}] wrote row, "
                            f"last_fault='{row['fault_label']}' duration={row['duration']}s"
                        )
                        logger.info(scrape_log)
                        try:
                            print(f"  {scrape_log}", flush=True)
                        except Exception:
                            pass
                    except Exception as e:
                        logger.error(f"[SCRAPE ERROR {cycle:04d}] {e}", exc_info=True)
                        try:
                            print(f"  [SCRAPE ERROR {cycle:04d}] {e}", flush=True)
                        except Exception:
                            pass

                    if max_cycles is not None and cycle >= max_cycles:
                        print(f"\n[DONE] Finished {max_cycles} cycles.", flush=True)
                        break
                else:
                    # Lưu đồ Fig. 5: Không -> Tạm dừng/Chờ 1s
                    time.sleep(1.0)

        except KeyboardInterrupt:
            print("\n[STOP] Stopped by user (Ctrl+C).", flush=True)


# ---------------------------------------------------------------------------
# CLI entrypoint — chạy: python -m ai_engine.telemetry.collector [OPTIONS]
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Tiến Trình 2: Telemetry Scraper & Labeler (Makiyah et al. 2026)"
    )
    parser.add_argument(
        "--config",
        default="config/telemetry_config.yaml",
        help="Đường dẫn file cấu hình YAML (mặc định: config/telemetry_config.yaml)",
    )
    parser.add_argument(
        "--cycles",
        type=int,
        default=None,
        help="Số chu kỳ tối đa (None = chạy liên tục đến Ctrl+C)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="Ghi đè chu kỳ cào (giây). Mặc định lấy từ config.",
    )
    parser.add_argument(
        "--gauge-url",
        default=None,
        help="Ghi đè Gauge Exporter URL (mặc định: lấy từ config)",
    )
    parser.add_argument(
        "--faucet-url",
        default=None,
        help="Ghi đè Faucet Exporter URL (mặc định: lấy từ config)",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    collector = TelemetryCollector(config_path_or_dict=args.config)

    # Ghi đè URL nếu được truyền qua CLI
    if args.gauge_url:
        collector.gauge_url = args.gauge_url
    if args.faucet_url:
        collector.faucet_url = args.faucet_url

    collector.run(max_cycles=args.cycles, interval=args.interval)

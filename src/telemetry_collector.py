"""
telemetry_collector.py
Kịch bản thực thi chính TIẾN TRÌNH 2: TELEMETRY SCRAPER & LABELER (Makiyah et al. 2026).
- Cào 8D State vector st từ Prometheus API / Exporters (định kỳ 10 giây/lần).
- Đọc fault_log -> Gắn nhãn phi_t (fault_label) & thời gian kéo dài (duration).
- Ghi dữ liệu vào CSV dataset (11 cột chuẩn).

Sử dụng:
    python telemetry_collector.py
    python telemetry_collector.py --interval 10 --cycles 50
    python telemetry_collector.py --config config/telemetry_config.yaml
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
import logging

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s]: %(message)s",
)

current_dir = Path(__file__).resolve().parent
if str(current_dir) not in sys.path:
    sys.path.insert(0, str(current_dir))

from ai_engine.telemetry.collector import TelemetryCollector


def main():
    parser = argparse.ArgumentParser(
        description="TIẾN TRÌNH 2: SDN Telemetry Scraper & Dataset Labeler (Makiyah et al. 2026)"
    )
    parser.add_argument(
        "--config",
        type=str,
        default="config/telemetry_config.yaml",
        help="Đường dẫn file cấu hình YAML (mặc định: config/telemetry_config.yaml)",
    )
    parser.add_argument(
        "--cycles",
        type=int,
        default=None,
        help="Số chu kỳ cào dữ liệu trước khi tự dừng (mặc định: chạy liên tục)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=10.0,
        help="Khoảng thời gian chu kỳ cào dữ liệu (giây, mặc định: 10s)",
    )
    parser.add_argument(
        "--mode",
        type=str,
        default=None,
        choices=["auto", "direct", "prometheus"],
        help="Chế độ thu thập: auto (ưu tiên Exporter :9303/:9302), direct, hoặc prometheus",
    )
    parser.add_argument(
        "--csv",
        type=str,
        default=None,
        help="Đường dẫn file CSV xuất dữ liệu (ghi đè file cấu hình nếu có)",
    )

    args = parser.parse_args()

    collector = TelemetryCollector(
        config_path_or_dict=args.config,
        base_dir=current_dir,
        direct_mode=args.mode,
    )
    if args.csv:
        collector.csv_path = Path(args.csv)
        collector._ensure_output_dirs()

    collector.run(max_cycles=args.cycles, interval=args.interval)


if __name__ == "__main__":
    main()

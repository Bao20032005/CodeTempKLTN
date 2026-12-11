"""
ai_engine/telemetry/__main__.py
Entrypoint cho: python -m ai_engine.telemetry

Tách riêng để tránh RuntimeWarning khi Python load lại collector.py
dưới dạng __main__ trong khi __init__.py đã import nó rồi.

Dùng:
    python -m ai_engine.telemetry [OPTIONS]
    python -m ai_engine.telemetry.collector [OPTIONS]  ← vẫn hoạt động
"""

import argparse
import logging
from pathlib import Path

from ai_engine.telemetry.collector import TelemetryCollector


def main() -> None:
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
        help="Ghi đè Gauge Exporter URL",
    )
    parser.add_argument(
        "--faucet-url",
        default=None,
        help="Ghi đè Faucet Exporter URL",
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

    if args.gauge_url:
        collector.gauge_url = args.gauge_url
    if args.faucet_url:
        collector.faucet_url = args.faucet_url

    collector.run(max_cycles=args.cycles, interval=args.interval)


if __name__ == "__main__":
    main()

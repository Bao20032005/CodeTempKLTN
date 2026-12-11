"""
data/proactive/generate_sample_data.py
=============================================================================
Script tạo dữ liệu mẫu để train LSTM (khi chưa có dữ liệu Prometheus thực).

Mô phỏng traffic patterns theo paper arXiv:2112.02417:
  - Chu kỳ ngày: Thấp vào đêm, cao vào giờ làm việc
  - Spike định kỳ: Backup tự động 2:00 AM, giờ cao điểm 9:00-11:00
  - Noise ngẫu nhiên: Giả lập biến động mạng thực

Phase 1 (Multivariate): Tạo 4 features:
  - utilization: [0, 1] bandwidth utilization
  - jitter_ms:   [0, 100] ms jitter
  - loss_pct:    [0, 10] % packet loss
  - delay_ms:    [0, 200] ms latency

Tạo file: data/proactive/wan_{path_name}.csv
  Columns: timestamp, utilization, jitter_ms, loss_pct, delay_ms, bw_mbps, capacity_mbps

Chạy: python data/proactive/generate_sample_data.py
=============================================================================
"""

from __future__ import annotations

import csv
import math
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Cấu hình 3 đường WAN đang kích hoạt (MPLS, 5G, INET)
# ---------------------------------------------------------------------------

WAN_CONFIG = {
    "mpls": {
        "capacity_mbps": 100.0,
        "base_util":     0.35,   # Utilization nền (giờ bình thường)
        "peak_util":     0.75,   # Utilization giờ cao điểm
        "backup_spike":  0.90,   # Spike khi backup chạy
        "noise_std":     0.03,
        # Phase 1: Multivariate params
        "base_jitter_ms":   2.0,   # Jitter nền (ms)
        "peak_jitter_ms":   15.0,  # Jitter cao điểm
        "base_loss_pct":    0.01,  # Loss nền (%)
        "peak_loss_pct":    0.5,   # Loss cao điểm (%)
        "base_delay_ms":    10.0,  # Delay nền (ms)
        "peak_delay_ms":    50.0,  # Delay cao điểm (ms)
        "jitter_noise_std": 1.0,
        "loss_noise_std":   0.05,
        "delay_noise_std":  2.0,
    },
    "5g": {
        "capacity_mbps": 200.0,    # Fixed: 200 Mbps per config/wan_paths.yaml
        "base_util":     0.20,
        "peak_util":     0.55,
        "backup_spike":  0.60,
        "noise_std":     0.05,   # 5G có nhiều noise hơn
        # Phase 1: Multivariate params - 5G more volatile
        "base_jitter_ms":   5.0,
        "peak_jitter_ms":   50.0,  # Handover, beamforming spikes
        "base_loss_pct":    0.05,
        "peak_loss_pct":    3.0,   # Burst loss during handover
        "base_delay_ms":    15.0,
        "peak_delay_ms":    100.0,
        "jitter_noise_std": 5.0,
        "loss_noise_std":   0.3,
        "delay_noise_std":  10.0,
    },
    "inet": {
        "capacity_mbps": 100.0,
        "base_util":     0.40,
        "peak_util":     0.80,
        "backup_spike":  0.95,
        "noise_std":     0.04,
        # Phase 1: Multivariate params
        "base_jitter_ms":   3.0,
        "peak_jitter_ms":   30.0,
        "base_loss_pct":    0.02,
        "peak_loss_pct":    1.0,
        "base_delay_ms":    20.0,
        "peak_delay_ms":    80.0,
        "jitter_noise_std": 2.0,
        "loss_noise_std":   0.1,
        "delay_noise_std":  5.0,
    },
}

# ---------------------------------------------------------------------------
# Hàm tạo traffic pattern
# ---------------------------------------------------------------------------

def get_daily_cycle(hour: float) -> float:
    """
    Chu kỳ ngày (sine wave): thấp đêm, cao ngày
    Đỉnh lúc 10:00 và 15:00, thấp nhất lúc 3:00 AM
    """
    # Sine wave centered at noon, period 24h
    daily = 0.5 * (1 + math.sin(math.pi * (hour - 6) / 12))
    return max(0.0, daily)


def get_utilization_at(dt: datetime, cfg: dict) -> float:
    """
    Tính utilization tại thời điểm dt dựa trên:
      1. Chu kỳ ngày (sine wave: thấp đêm, cao ngày)
      2. Backup spike (2:00 AM - 2:30 AM)
      3. Morning burst (8:50 - 9:10 AM)
      4. Noise ngẫu nhiên
    """
    hour = dt.hour + dt.minute / 60.0

    daily_cycle = get_daily_cycle(hour)
    base = cfg["base_util"]
    peak = cfg["peak_util"]
    util = base + (peak - base) * daily_cycle

    # --- Backup spike (2:00 AM - 2:30 AM) ---
    if 2.0 <= hour <= 2.5:
        spike_progress = (hour - 2.0) / 0.5
        spike = cfg["backup_spike"] - util
        if spike_progress < 0.167:   # 5 phút rise
            util += spike * (spike_progress / 0.167)
        elif spike_progress < 0.667:  # 15 phút plateau
            util += spike
        else:                         # 10 phút fall
            util += spike * (1.0 - (spike_progress - 0.667) / 0.333)

    # --- Morning burst (8:50 - 9:10 AM) ---
    if 8.83 <= hour <= 9.17:
        burst = (peak - util) * 0.3
        util = min(util + burst, peak)

    # --- Noise ---
    noise = random.gauss(0, cfg["noise_std"])
    util = float(max(0.01, min(0.99, util + noise)))

    return util


def get_jitter_at(dt: datetime, cfg: dict) -> float:
    """Tính jitter (ms) dựa trên utilization và noise."""
    hour = dt.hour + dt.minute / 60.0
    daily_cycle = get_daily_cycle(hour)
    base = cfg["base_jitter_ms"]
    peak = cfg["peak_jitter_ms"]
    jitter = base + (peak - base) * daily_cycle

    # Handover spikes cho 5G (ngẫu nhiên ~1% thời gian)
    if cfg.get("capacity_mbps", 0) >= 200 and random.random() < 0.01:
        jitter += random.uniform(20, 80)  # Handover spike

    noise = random.gauss(0, cfg["jitter_noise_std"])
    return float(max(0.5, jitter + noise))


def get_loss_at(dt: datetime, cfg: dict) -> float:
    """Tính packet loss (%) dựa trên utilization và noise."""
    hour = dt.hour + dt.minute / 60.0
    daily_cycle = get_daily_cycle(hour)
    base = cfg["base_loss_pct"]
    peak = cfg["peak_loss_pct"]
    loss = base + (peak - base) * daily_cycle

    # Burst loss spikes (ngẫu nhiên ~0.5% thời gian)
    if random.random() < 0.005:
        loss += random.uniform(0.5, 5.0)

    noise = random.gauss(0, cfg["loss_noise_std"])
    return float(max(0.0, loss + noise))


def get_delay_at(dt: datetime, cfg: dict) -> float:
    """Tính latency/delay (ms) dựa trên utilization và noise."""
    hour = dt.hour + dt.minute / 60.0
    daily_cycle = get_daily_cycle(hour)
    base = cfg["base_delay_ms"]
    peak = cfg["peak_delay_ms"]
    delay = base + (peak - base) * daily_cycle

    # Queueing delay tăng khi utilization cao
    util = get_utilization_at(dt, cfg)
    delay *= (1 + util)  # delay tăng khi network bận

    noise = random.gauss(0, cfg["delay_noise_std"])
    return float(max(1.0, delay + noise))


def generate_wan_csv(
    path_name: str,
    cfg: dict,
    output_dir: Path,
    days: int = 7,
    interval_s: int = 10,
    seed: int = 42,
) -> Path:
    """
    Tạo CSV bandwidth history cho 1 đường WAN (Phase 1: Multivariate 4 features).

    Args:
        path_name  : Tên đường (mpls, 5g, ...)
        cfg        : Config dict từ WAN_CONFIG
        output_dir : Thư mục output
        days       : Số ngày dữ liệu (7 ngày = ~60480 samples với 10s interval)
        interval_s : Chu kỳ thu thập (giây)
        seed       : Random seed để reproducible

    Returns:
        Path đến file CSV đã tạo
    """
    random.seed(seed)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"wan_{path_name}.csv"

    capacity = cfg["capacity_mbps"]
    total_seconds = days * 24 * 3600
    num_samples = total_seconds // interval_s

    # Thời điểm bắt đầu: 1 tuần trước
    start_dt = datetime.now(timezone.utc) - timedelta(days=days)

    rows_written = 0
    fieldnames = ["timestamp", "utilization", "jitter_ms", "loss_pct", "delay_ms", "bw_mbps", "capacity_mbps"]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        current_dt = start_dt
        for _ in range(num_samples):
            util = get_utilization_at(current_dt, cfg)
            jitter = get_jitter_at(current_dt, cfg)
            loss = get_loss_at(current_dt, cfg)
            delay = get_delay_at(current_dt, cfg)
            bw_mbps = round(util * capacity, 3)

            writer.writerow({
                "timestamp":     current_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "utilization":   round(util, 6),
                "jitter_ms":     round(jitter, 3),
                "loss_pct":      round(loss, 4),
                "delay_ms":      round(delay, 3),
                "bw_mbps":       bw_mbps,
                "capacity_mbps": capacity,
            })
            rows_written += 1
            current_dt += timedelta(seconds=interval_s)

    print(
        f"  [OK] {path_name:6s}: {rows_written:,} samples "
        f"({days} days x {interval_s}s) -> {output_path.name}"
    )
    return output_path


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Tạo dữ liệu mẫu bandwidth cho LSTM training")
    parser.add_argument("--output", default=".", help="Thư mục output")
    parser.add_argument("--days",   type=int, default=7, help="Số ngày dữ liệu")
    parser.add_argument("--interval", type=int, default=10, help="Chu kỳ thu thập (giây)")
    args = parser.parse_args()

    output_dir = Path(args.output)

    print(f"\n[DATA] Creating MULTIVARIATE (4 features) sample data for 3 WAN paths (MPLS, 5G, INET)")
    print(f"   Features: utilization, jitter_ms, loss_pct, delay_ms")
    print(f"   Days    : {args.days}")
    print(f"   Interval: {args.interval} seconds")
    print(f"   Output  : {output_dir.resolve()}\n")

    for path_name, cfg in WAN_CONFIG.items():
        generate_wan_csv(
            path_name=path_name,
            cfg=cfg,
            output_dir=output_dir,
            days=args.days,
            interval_s=args.interval,
        )

    print(f"\n[OK] Done! Each file has ~{args.days * 24 * 3600 // args.interval:,} samples x 4 features.")
    print("   To train LSTM multivariate:")
    print("   python -m ai_engine.proactive.lstm_model --all-paths --data <dir> --preset sdwan --multivariate")

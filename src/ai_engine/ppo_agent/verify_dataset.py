"""
verify_dataset.py — Giai Đoạn 1: Xác Minh Dataset CSV
=========================================================
Kiểm tra dataset sdn_telemetry_dataset.csv đủ chất lượng trước khi train PPO.

Checklist theo PPO_Implementation_Plan.md §Giai Đoạn 1:
  ✓ File tồn tại: data/sdn_telemetry_dataset.csv
  ✓ Đủ 15 cột: [timestamp, ccpu, cres_mem, ..., data_quality]
  ✓ Ít nhất 500 dòng với data_quality='OK'
  ✓ Phân bố nhãn đa dạng (≥3 loại fault có mặt)
  ✓ Không có NaN trong 8 cột state

KPI: ≥500 mẫu OK, ≥3 loại nhãn lỗi có mặt.

Cách sử dụng:
  python -m ai_engine.ppo_agent.verify_dataset
  python -m ai_engine.ppo_agent.verify_dataset --csv data/sdn_telemetry_dataset.csv
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import List, Tuple

logger = logging.getLogger(__name__)

# 8 cột state vector theo §Bước 1 (State Vector 8D)
STATE_COLUMNS: List[str] = [
    "ccpu", "cres_mem", "cvirt_mem", "fsent",
    "ferr", "fconn", "fdisc", "pdown",
]

# Các nhãn lỗi hợp lệ
VALID_FAULT_LABELS = {
    "NONE", "SOFT_WARNING", "TEMP_WARNING",
    "FLOW_ERROR", "PORT_FAULT", "LINK_FAULT", "FAUCET_RELOAD",
}

# KPI tối thiểu
MIN_OK_SAMPLES = 500
MIN_FAULT_TYPES = 3


def verify_dataset(csv_path: str | Path) -> Tuple[bool, dict]:
    """
    Xác minh dataset CSV đủ chất lượng để train PPO.

    Parameters
    ----------
    csv_path : str | Path
        Đường dẫn tệp CSV.

    Returns
    -------
    passed : bool
        True nếu tất cả KPIs đạt.
    report : dict
        Chi tiết kết quả kiểm tra.
    """
    try:
        import numpy as np
        import pandas as pd
    except ImportError:
        raise ImportError("Cần cài: pip install pandas numpy")

    report: dict = {}
    passed = True

    # -----------------------------------------------------------------------
    # 1. Kiểm tra file tồn tại
    # -----------------------------------------------------------------------
    csv_path = Path(csv_path)
    report["file_exists"] = csv_path.exists()
    if not csv_path.exists():
        print(f"  ❌ File không tồn tại: {csv_path}")
        return False, report

    print(f"  ✅ File tồn tại: {csv_path.name}")

    # -----------------------------------------------------------------------
    # 2. Đọc CSV
    # -----------------------------------------------------------------------
    df = pd.read_csv(csv_path)
    report["total_rows"] = len(df)
    print(f"\n  Tổng số dòng: {len(df)}")
    print(f"  Cột hiện có : {list(df.columns)}")

    # Chuẩn hóa tên cột (hỗ trợ cả c_cpu lẫn ccpu)
    rename_map = {
        "c_cpu": "ccpu", "c_res_mem": "cres_mem", "c_virt_mem": "cvirt_mem",
        "f_sent": "fsent", "f_err": "ferr", "f_conn": "fconn",
        "f_disc": "fdisc", "p_down": "pdown", "duration_seconds": "duration",
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    # -----------------------------------------------------------------------
    # 3. Kiểm tra 8 cột state
    # -----------------------------------------------------------------------
    missing_cols = [c for c in STATE_COLUMNS if c not in df.columns]
    report["missing_state_cols"] = missing_cols
    if missing_cols:
        print(f"\n  ❌ Thiếu cột state: {missing_cols}")
        passed = False
    else:
        print(f"\n  ✅ Đủ 8 cột state: {STATE_COLUMNS}")

    # -----------------------------------------------------------------------
    # 4. Kiểm tra data_quality
    # -----------------------------------------------------------------------
    if "data_quality" in df.columns:
        ok_count = (df["data_quality"] == "OK").sum()
        report["ok_samples"] = int(ok_count)
        status = "✅" if ok_count >= MIN_OK_SAMPLES else "❌"
        print(f"\n  {status} Mẫu data_quality='OK': {ok_count} (yêu cầu ≥{MIN_OK_SAMPLES})")
        if ok_count < MIN_OK_SAMPLES:
            passed = False
    else:
        ok_count = len(df)
        report["ok_samples"] = int(ok_count)
        print(f"\n  ⚠️  Không có cột 'data_quality'. Dùng toàn bộ {ok_count} dòng.")

    # Lọc OK để kiểm tra tiếp
    if "data_quality" in df.columns:
        df_ok = df[df["data_quality"] == "OK"].copy()
    else:
        df_ok = df.copy()

    # -----------------------------------------------------------------------
    # 5. Kiểm tra phân bố nhãn lỗi
    # -----------------------------------------------------------------------
    if "fault_label" in df_ok.columns:
        label_counts = df_ok["fault_label"].value_counts()
        report["label_distribution"] = label_counts.to_dict()
        n_fault_types = len(label_counts)

        print(f"\n  Phân bố fault_label ({n_fault_types} loại):")
        for label, cnt in label_counts.items():
            pct = cnt / len(df_ok) * 100
            warn = " ⚠️ (<5%)" if pct < 5.0 and label != "NONE" else ""
            print(f"    {label:<20}: {cnt:>5} ({pct:5.1f}%){warn}")

        # Nhãn không hợp lệ
        unknown = set(df_ok["fault_label"].unique()) - VALID_FAULT_LABELS
        if unknown:
            print(f"\n  ⚠️  Nhãn không xác định: {unknown}")

        status = "✅" if n_fault_types >= MIN_FAULT_TYPES else "❌"
        print(f"\n  {status} Số loại nhãn: {n_fault_types} (yêu cầu ≥{MIN_FAULT_TYPES})")
        if n_fault_types < MIN_FAULT_TYPES:
            passed = False
    else:
        print("\n  ❌ Thiếu cột 'fault_label'")
        passed = False

    # -----------------------------------------------------------------------
    # 6. Kiểm tra NaN trong 8 cột state
    # -----------------------------------------------------------------------
    state_cols_present = [c for c in STATE_COLUMNS if c in df_ok.columns]
    if state_cols_present:
        nan_counts = df_ok[state_cols_present].isnull().sum()
        has_nan = nan_counts.any()
        report["nan_counts"] = nan_counts.to_dict()

        if has_nan:
            print(f"\n  ❌ Phát hiện NaN trong cột state:")
            for col, cnt in nan_counts[nan_counts > 0].items():
                print(f"    {col}: {cnt} NaN")
            passed = False
        else:
            print(f"\n  ✅ Không có NaN trong 8 cột state")

    # -----------------------------------------------------------------------
    # 7. Thống kê mô tả
    # -----------------------------------------------------------------------
    if state_cols_present and len(df_ok) > 0:
        print(f"\n  📊 Thống kê mô tả 8 cột state (trên {len(df_ok)} mẫu OK):")
        desc = df_ok[state_cols_present].describe()
        print(desc.to_string())

    # -----------------------------------------------------------------------
    # 8. Kết luận
    # -----------------------------------------------------------------------
    report["passed"] = passed
    print(f"\n{'='*60}")
    if passed:
        print(f"  ✅ Dataset XÁC MINH THÀNH CÔNG — Sẵn sàng train PPO!")
    else:
        print(f"  ❌ Dataset CHƯA ĐẠT CHẤT LƯỢNG — Cần sửa trước khi train!")
    print(f"{'='*60}\n")

    return passed, report


def _parse_args():
    parser = argparse.ArgumentParser(
        description="Giai Đoạn 1: Xác minh dataset CSV trước khi train PPO"
    )
    parser.add_argument(
        "--csv",
        default="data/sdn_telemetry_dataset.csv",
        help="Đường dẫn tệp CSV telemetry",
    )
    parser.add_argument(
        "--log-level",
        default="WARNING",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    print("\n" + "=" * 60)
    print("  GIAI ĐOẠN 1: XÁC MINH DATASET CSV")
    print("=" * 60)

    ok, report = verify_dataset(args.csv)
    sys.exit(0 if ok else 1)

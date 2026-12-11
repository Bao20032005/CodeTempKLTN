"""
scripts/generate_standard_dataset.py
Bộ phát sinh Dataset Telemetry chuẩn cho mô hình SDN Enterprise 21-Switch (Makiyah et al. 2026).
Tạo lại tập dữ liệu sdn_telemetry_dataset.csv phản ánh chính xác các đặc trưng toán học
của Vector trạng thái 8 chiều s_t cho đủ 7 nhãn sự cố.
"""

from __future__ import annotations

import csv
import datetime
import math
import os
import random
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CSV_PATH = BASE_DIR / "data" / "sdn_telemetry_dataset.csv"
BACKUP_PATH = BASE_DIR / "data" / "sdn_telemetry_dataset.csv.bak"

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

# Thống kê số lượng dòng mục tiêu khớp với tỷ lệ dataset ban đầu (tổng 4032 dòng)
TARGET_COUNTS = {
    "NONE": 1554,
    "FLOW_ERROR": 619,
    "PORT_FAULT": 612,
    "FAUCET_RELOAD": 584,
    "LINK_FAULT": 542,
    "SOFT_WARNING": 64,
    "TEMP_WARNING": 56,
}


def generate_row_for_label(label: str, duration: float) -> dict:
    """Sinh một dòng vector trạng thái 8 chiều chuẩn theo nhãn sự cố trên mô hình Enterprise 21-Switch."""
    if label == "NONE":
        ccpu = round(random.gauss(8.2, 0.3), 4)
        cres_mem = int(random.gauss(6.6e7, 5e5))
        cvirt_mem = int(random.gauss(7.9e7, 6e5))
        fsent = int(random.gauss(1100, 35))
        ferr = 0
        fconn = 21.0
        fdisc = 0
        pdown = 0

    elif label == "PORT_FAULT":
        # 1-2 cổng Access nối host down, kênh trunk và controller bình thường
        ccpu = round(random.gauss(8.22, 0.25), 4)
        cres_mem = int(random.gauss(6.67e7, 5e5))
        cvirt_mem = int(random.gauss(7.98e7, 6e5))
        fsent = int(random.gauss(1100, 35))
        ferr = 0
        fconn = 21.0
        fdisc = 0
        pdown = random.choice([1, 2, 2, 2])

    elif label == "LINK_FAULT":
        # Cổng trunk giữa các switch bị ngắt (cả 2 đầu link trunk down: 2-4 cổng)
        # fdisc tăng (3-4), fconn giảm (từ 21 xuống 18-19), fsent tăng do dò đường (1450)
        ccpu = round(random.gauss(9.5, 0.4), 4)
        cres_mem = int(random.gauss(6.8e7, 5e5))
        cvirt_mem = int(random.gauss(8.1e7, 6e5))
        fsent = int(random.gauss(1450, 60))
        ferr = random.choice([0, 1, 1])
        fconn = float(random.choice([18, 19, 19]))
        fdisc = random.choice([3, 4, 4])
        pdown = random.choice([3, 4, 4])

    elif label == "FLOW_ERROR":
        # Cổng vật lý vẫn UP (pdown = 0), nhưng ferr >> 0, ccpu và fsent tăng vọt do UDP flood
        ccpu = round(random.gauss(24.8, 1.2), 4)
        cres_mem = int(random.gauss(7.5e7, 8e5))
        cvirt_mem = int(random.gauss(8.8e7, 9e5))
        fsent = int(random.gauss(3200, 120))
        ferr = int(random.gauss(15, 2))
        if ferr < 8:
            ferr = 15
        fconn = 21.0
        fdisc = 0
        pdown = 0

    elif label == "FAUCET_RELOAD":
        # Faucet reload: fconn sụt giảm mạnh về gần 0, fdisc vọt lên (6-8), RAM/CPU reset về khởi tạo
        ccpu = round(random.gauss(1.2, 0.15), 4)
        cres_mem = int(random.gauss(4.5e7, 4e5))
        cvirt_mem = int(random.gauss(5.2e7, 5e5))
        fsent = int(random.gauss(120, 25))
        ferr = 0
        fconn = float(random.choice([0, 1, 2, 2]))
        fdisc = random.choice([6, 6, 7, 8])
        pdown = 0

    elif label == "SOFT_WARNING":
        # Suy giảm nhẹ: ferr = 1-2, ccpu tăng nhẹ (14.2), datapath fconn ổn định (21.0)
        ccpu = round(random.gauss(14.2, 0.6), 4)
        cres_mem = int(random.gauss(7.1e7, 6e5))
        cvirt_mem = int(random.gauss(8.2e7, 7e5))
        fsent = int(random.gauss(1250, 45))
        ferr = random.choice([1, 1, 2])
        fconn = 21.0
        fdisc = 0
        pdown = 0

    elif label == "TEMP_WARNING":
        # Biến động thoáng qua: các lỗi nghiêm trọng = 0, chỉ biến động nhỏ ở fsent (1150) hoặc CPU (9.1)
        ccpu = round(random.gauss(9.1, 0.35), 4)
        cres_mem = int(random.gauss(6.7e7, 5e5))
        cvirt_mem = int(random.gauss(8.0e7, 6e5))
        fsent = int(random.gauss(1150, 30))
        ferr = 0
        fconn = 21.0
        fdisc = 0
        pdown = 0

    else:
        raise ValueError(f"Nhãn sự cố không xác định: {label}")

    return {
        "ccpu": max(0.0, ccpu),
        "cres_mem": max(0, cres_mem),
        "cvirt_mem": max(0, cvirt_mem),
        "fsent": max(0, fsent),
        "ferr": max(0, ferr),
        "fconn": max(0.0, fconn),
        "fdisc": max(0, fdisc),
        "pdown": max(0, pdown),
        "fault_label": label,
        "duration": round(duration, 2),
    }


def generate_dataset(output_path: Path = CSV_PATH):
    """Tạo tệp dataset chuẩn theo cấu trúc xen kẽ chu kỳ sự cố và phục hồi."""
    if output_path.exists() and not BACKUP_PATH.exists():
        import shutil
        shutil.copy2(output_path, BACKUP_PATH)
        print(f"[*] Đã sao lưu dữ liệu cũ tại: {BACKUP_PATH}")

    rows = []
    current_time = datetime.datetime(2026, 11, 5, 15, 44, 45, tzinfo=datetime.timezone.utc)
    step_delta = datetime.timedelta(seconds=10.0)

    # Xây dựng các khối chu kỳ sự cố
    fault_labels_pool = ["PORT_FAULT", "LINK_FAULT", "FLOW_ERROR", "FAUCET_RELOAD", "SOFT_WARNING", "TEMP_WARNING"]
    remaining_counts = dict(TARGET_COUNTS)

    # 1. Tạo hàng khởi đầu NONE
    row = generate_row_for_label("NONE", duration=0.0)
    row["timestamp"] = current_time.isoformat()
    rows.append(row)
    remaining_counts["NONE"] -= 1

    while any(remaining_counts[k] > 0 for k in fault_labels_pool):
        # Chọn một nhãn lỗi còn thiếu
        available_faults = [f for f in fault_labels_pool if remaining_counts[f] > 0]
        if not available_faults:
            break
        chosen_fault = random.choice(available_faults)

        # Quyết định số bước duy trì lỗi trong chu kỳ này (1 đến 3 bước, mỗi bước 10s)
        cycle_len = min(remaining_counts[chosen_fault], random.randint(1, 3))
        dur_base = random.uniform(3.5, 5.5)

        for step in range(cycle_len):
            current_time += step_delta
            dur = dur_base + (step * 10.0)
            r = generate_row_for_label(chosen_fault, duration=dur)
            r["timestamp"] = current_time.isoformat()
            rows.append(r)
            remaining_counts[chosen_fault] -= 1

        # Xen kẽ khoảng nghỉ NONE (1 đến 2 bước)
        if remaining_counts["NONE"] > 0:
            none_len = min(remaining_counts["NONE"], random.randint(1, 2))
            for _ in range(none_len):
                current_time += step_delta
                r = generate_row_for_label("NONE", duration=0.0)
                r["timestamp"] = current_time.isoformat()
                rows.append(r)
                remaining_counts["NONE"] -= 1

    # Thêm các hàng NONE còn lại nếu có
    while remaining_counts["NONE"] > 0:
        current_time += step_delta
        r = generate_row_for_label("NONE", duration=0.0)
        r["timestamp"] = current_time.isoformat()
        rows.append(r)
        remaining_counts["NONE"] -= 1

    # Ghi ra CSV
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADER)
        writer.writeheader()
        writer.writerows(rows)

    print(f"[THÀNH CÔNG] Đã tạo xong tập dữ liệu chuẩn: {output_path}")
    print(f"Tổng số dòng: {len(rows)}")
    from collections import Counter
    counts = Counter(r["fault_label"] for r in rows)
    for lbl, cnt in counts.items():
        print(f"  - {lbl:<15}: {cnt:>5} dòng")


if __name__ == "__main__":
    generate_dataset()


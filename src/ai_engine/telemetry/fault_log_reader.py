"""
ai_engine/telemetry/fault_log_reader.py
Đọc nhật ký tiêm sự cố từ fault_log (định dạng Makiyah et al. 2026),
fault_log.txt hoặc fault_log.json để trích xuất:
- Nhãn lỗi phi_t (fault_label): LINK_FAULT, PORT_FAULT, FLOW_ERROR, FAUCET_RELOAD, NONE
- Thời gian kéo dài sự cố delta_t (duration) tính bằng giây
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple, Union

logger = logging.getLogger("ai_engine.telemetry.fault_reader")

STANDARD_FAULT_LABELS = {
    "LINK_FAULT",
    "PORT_FAULT",
    "FLOW_ERROR",
    "FAUCET_RELOAD",
    "SOFT_WARNING",
    "TEMP_WARNING",
    "NONE",
}

CATEGORY_TO_PHI = {
    # 4 lỗi chính chuẩn của Makiyah et al. (2026)
    "LINK_FAULT": "LINK_FAULT",
    "TRUNK_DOWN": "LINK_FAULT",
    "LINK_DOWN": "LINK_FAULT",
    "PORT_FAULT": "PORT_FAULT",
    "PORT_DOWN": "PORT_FAULT",
    "FLOW_ERROR": "FLOW_ERROR",
    "UDP_FLOOD": "FLOW_ERROR",
    "CONGESTION": "FLOW_ERROR",
    "FAUCET_RELOAD": "FAUCET_RELOAD",
    "CONTROLLER_RELOAD": "FAUCET_RELOAD",
    # Mở rộng cho kịch bản F01-F12
    "WAN_DEGRADATION": "SOFT_WARNING",
    "TEMP_WARNING": "TEMP_WARNING",
    "SOFT_WARNING": "SOFT_WARNING",
    "QOS_DEGRADATION": "TEMP_WARNING",        # F10 VoIP jitter/latency spike
    "MULTI_METRIC_ANOMALY": "FAUCET_RELOAD",  # F12 Controller reload + CPU
    "ROUTING_FAULT": "SOFT_WARNING",         # F03 OSPF convergence
    "VPN_FAULT": "SOFT_WARNING",             # F08 VPN tunnel failure
    "SERVER_FAULT": "SOFT_WARNING",          # F11 Edge server down
}

RECOVERY_KEYWORDS = {
    "RECOVER",
    "TRUNK_UP",
    "PORT_UP",
    "LINK_UP",
    "FLOW_RESTORE",
    "NORMAL",
    "NONE",
    "CLEAR",
    "FAULT_END",
}


class FaultLogReader:
    """
    Đọc nhật ký sự cố do FaultInjector phát sinh để đồng bộ nhãn lỗi phi_t
    và tính thời gian kéo dài delta_t (duration) vào State Vector theo nghiên cứu Makiyah et al. (2026).
    """

    def __init__(self, log_path: Union[str, Path] = "data/logs/fault_log"):
        self.log_path = Path(log_path)
        # Các đường dẫn ứng viên theo thứ tự ưu tiên
        self.candidate_paths = [
            self.log_path,
            self.log_path.with_suffix(".txt") if self.log_path.suffix != ".txt" else self.log_path,
            self.log_path.with_suffix(".json") if self.log_path.suffix != ".json" else self.log_path,
        ]

    def ensure_log_exists(self) -> Path:
        """
        Bước 2 trong quy trình: Xác minh tệp Nhật ký Sự cố (Ensure fault log exists).
        Nếu tệp chưa tồn tại, tự động tạo tệp rỗng để script thu thập không bị lỗi.
        """
        for p in self.candidate_paths:
            if p.exists():
                return p

        # Nếu chưa file nào tồn tại, tạo file log_path mặc định
        primary_path = self.candidate_paths[0]
        try:
            primary_path.parent.mkdir(parents=True, exist_ok=True)
            if not primary_path.exists():
                with open(primary_path, "w", encoding="utf-8") as f:
                    pass
                logger.info(f"[FaultLogReader] Đã khởi tạo tệp nhật ký sự cố mới: {primary_path}")
        except Exception as e:
            logger.warning(f"[FaultLogReader] Không thể tạo file log {primary_path}: {e}")
        return primary_path

    def get_current_fault(self) -> Tuple[str, float]:
        """
        Xác định trạng thái lỗi hiện tại:
        Trả về: (fault_label: str, duration: float).
        Nếu mạng bình thường hoặc đã khôi phục -> ("NONE", 0.0).
        """
        # Ưu tiên đọc file được cập nhật mới nhất
        existing_files = [p for p in self.candidate_paths if p.exists() and p.stat().st_size > 0]
        if not existing_files:
            return "NONE", 0.0

        # Sắp xếp theo thời gian sửa đổi gần nhất (mtime giảm dần)
        existing_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)

        for path in existing_files:
            if path.suffix == ".json":
                res = self._read_jsonl(path)
                if res is not None:
                    return res
            else:
                res = self._read_text_log(path)
                if res is not None:
                    return res

        return "NONE", 0.0

    def _parse_iso_timestamp(self, ts_str: str) -> Optional[datetime]:
        """Phân tích chuỗi ISO-8601 sang đối tượng datetime UTC an toàn."""
        ts_cleaned = ts_str.strip().strip("[]").replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(ts_cleaned)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            return None

    def _read_text_log(self, path: Path) -> Optional[Tuple[str, float]]:
        """
        Đọc tệp log dạng text:
        Hỗ trợ định dạng chuẩn của Makiyah et al. (2026):
          *** [Timestamp ISO-8601] [Loại Lỗi] [Tên Giao diện / Switch / Tiến trình]
          Ví dụ: *** 2025-06-22T09:17:09.120301 TRUNK_DOWN sw2-eth25<->sw3-eth24
        Hỗ trợ định dạng phục hồi:
          *** 2025-06-22T09:17:39.120301 TRUNK_UP sw2-eth25<->sw3-eth24
          *** 2025-06-22T09:17:39.120301 RECOVER NONE
        Đồng thời hỗ trợ định dạng pipe-delimited và thẻ [INJECT]/[RECOVER].
        """
        now = datetime.now(timezone.utc)
        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = [line.strip() for line in f if line.strip()]
        except Exception as e:
            logger.error(f"[FaultLogReader] Lỗi đọc text log {path}: {e}")
            return None

        # Đọc từ cuối tệp lên (sự kiện mới nhất)
        for line in reversed(lines):
            # 1. Định dạng chuẩn Makiyah et al. (2026): dòng bắt đầu bằng '***' hoặc chứa timestamp ISO-8601
            raw_line = line
            if raw_line.startswith("***"):
                raw_line = raw_line.lstrip("*").strip()

            tokens = raw_line.split()
            if len(tokens) >= 2:
                # Token 0 có thể là timestamp ISO-8601
                event_dt = self._parse_iso_timestamp(tokens[0])
                if event_dt is not None:
                    fault_type = tokens[1].strip().upper()

                    # Kiểm tra xem đây có phải là lệnh khôi phục hay không
                    if any(kw in fault_type for kw in RECOVERY_KEYWORDS):
                        return "NONE", 0.0

                    # Ánh xạ fault_type sang nhãn chuẩn phi_t
                    phi_t = CATEGORY_TO_PHI.get(fault_type)
                    if not phi_t:
                        # Kiểm tra từ khóa trong chuỗi
                        for cat, mapped in CATEGORY_TO_PHI.items():
                            if cat in fault_type:
                                phi_t = mapped
                                break
                    if not phi_t:
                        phi_t = fault_type if fault_type in STANDARD_FAULT_LABELS else "FLOW_ERROR"

                    # Tính thời gian kéo dài delta_t = t_now - t_event
                    duration = max(0.0, (now - event_dt).total_seconds())
                    return phi_t, round(duration, 2)

            # 2. Định dạng pipe-delimited: timestamp | event_type | fault_type | ...
            if "|" in line:
                parts = [p.strip() for p in line.split("|")]
                if len(parts) >= 3:
                    ts_str, event_type, fault_type = parts[0], parts[1].upper(), parts[2].upper()
                    if any(kw in event_type for kw in RECOVERY_KEYWORDS) or any(kw in fault_type for kw in RECOVERY_KEYWORDS):
                        return "NONE", 0.0

                    event_dt = self._parse_iso_timestamp(ts_str)
                    duration = max(0.0, (now - event_dt).total_seconds()) if event_dt else 0.0
                    phi_t = CATEGORY_TO_PHI.get(fault_type, fault_type)
                    return phi_t, round(duration, 2)

            # 3. Định dạng tag: [TIMESTAMP] [RECOVER] hoặc [TIMESTAMP] [INJECT]
            if "[RECOVER]" in line:
                return "NONE", 0.0

            if "[INJECT]" in line:
                # Trích xuất timestamp từ trong ngoặc đầu tiên nếu có
                m_ts = re.search(r"\[([0-9]{4}-[0-9]{2}-[0-9]{2}T[^\]]+)\]", line)
                duration = 0.0
                if m_ts:
                    event_dt = self._parse_iso_timestamp(m_ts.group(1))
                    if event_dt:
                        duration = max(0.0, (now - event_dt).total_seconds())

                for cat in CATEGORY_TO_PHI:
                    if cat in line:
                        return CATEGORY_TO_PHI[cat], round(duration, 2)
                return "FLOW_ERROR", round(duration, 2)

        return "NONE", 0.0

    def _read_jsonl(self, path: Path) -> Optional[Tuple[str, float]]:
        """Đọc file JSON Lines từ dòng cuối lên (sự kiện mới nhất)."""
        now = datetime.now(timezone.utc)
        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = [line.strip() for line in f if line.strip()]
        except Exception as e:
            logger.error(f"[FaultLogReader] Lỗi đọc JSONL {path}: {e}")
            return None

        for line in reversed(lines):
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            event_type = event.get("event_type", "").upper()
            status = event.get("status", "").upper()
            category = event.get("category", "").upper()
            ts_str = event.get("timestamp", "")
            duration_sec = float(event.get("duration_sec", 0.0))

            if event_type == "RECOVER" and status in ("SUCCESS", "DRY_RUN"):
                return "NONE", 0.0

            if event_type == "INJECT" and status in ("SUCCESS", "DRY_RUN", "START"):
                phi_t = CATEGORY_TO_PHI.get(category, "FLOW_ERROR")
                duration = 0.0
                if ts_str:
                    event_dt = self._parse_iso_timestamp(ts_str)
                    if event_dt:
                        duration = max(0.0, (now - event_dt).total_seconds())

                if duration_sec > 0 and duration > duration_sec + 5.0:
                    return "NONE", 0.0

                return phi_t, round(duration, 2)

        return "NONE", 0.0

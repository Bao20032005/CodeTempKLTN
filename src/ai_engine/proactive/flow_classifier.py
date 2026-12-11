"""
ai_engine/proactive/flow_classifier.py
=============================================================================
Phân loại luồng lưu lượng theo mức độ ưu tiên ứng dụng (Application-Aware Priority)
cho hệ thống Proactive Self-Healing thuần LSTM.

Dựa vào port/protocol/DSCP để xác định:
  - 'real_time' : VoIP, Video Call (ưu tiên cao, yêu cầu độ trễ thấp, tránh nghẽn)
  - 'elastic'   : Backup, Cloud Sync, File Transfer (chủ động dời sớm khi LSTM dự báo nghẽn)
  - 'unknown'   : Lưu lượng thông thường

Điểm đánh giá tuyến đường được tính toán dựa trên độ an toàn dự báo từ LSTM (LSTM Safety Score).
=============================================================================
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple
import numpy as np


# ---------------------------------------------------------------------------
# Hằng số phân loại
# ---------------------------------------------------------------------------

# Ports dành cho Real-time (VoIP, Video)
REALTIME_DST_PORTS = frozenset([
    5060, 5061,          # SIP (VoIP signaling)
    1720,                # H.323
    5004, 5005,          # RTP media (even/odd)
    3478, 3479, 5349,    # STUN/TURN (WebRTC)
    8554,                # RTSP (video streaming)
    1935,                # RTMP (live streaming)
])

# Ports dành cho Elastic (Backup, Sync, Transfer)
ELASTIC_DST_PORTS = frozenset([
    21, 20,              # FTP
    22,                  # SCP/SFTP
    445, 139,            # SMB/CIFS (Windows file share)
    873,                 # rsync
    8080, 8443,          # HTTP/HTTPS backup APIs
    443,                 # HTTPS (cloud backup: S3, GDrive, OneDrive)
    2049,                # NFS
    9100,                # Custom backup port
])

# Protocols dành cho Real-time
REALTIME_PROTOCOLS = frozenset(["RTP", "RTCP", "SIP", "H323", "SRTP", "RTSP"])

# DSCP marks cho Real-time (EF=46, AF41=34, AF42=36)
REALTIME_DSCP = frozenset([46, 34, 36])

# DSCP marks cho Elastic/Background (CS1=8, AF11=10)
ELASTIC_DSCP = frozenset([8, 10, 0])


# ---------------------------------------------------------------------------
# Trọng số ưu tiên tuyến đường mặc định theo loại ứng dụng
# (Đường truyền có chất lượng vật lý cao hơn được gán hệ số ưu tiên cao hơn)
# ---------------------------------------------------------------------------

# MUỐN ĐỔI ƯU TIÊN WAN? SỬA CÁC HỆ SỐ TRONG BLOCK NÀY:
# - Chỉnh từng loại flow: "real_time" (VoIP), "elastic" (backup), "unknown".
# - Trong mỗi loại, hệ số càng cao thì WAN càng được ưu tiên (nhưng LSTM safety
#   vẫn ảnh hưởng điểm cuối: điểm = safety_score × hệ số ưu tiên).
# - Ví dụ muốn VoIP ưu tiên 5G hơn MPLS: tăng "5g" và/hoặc giảm "mpls" ở real_time.
# Đây là ưu tiên của Proactive/LSTM; ip rule pref trong traffic_steerer.py chỉ
# quyết định thứ tự xét luật Linux, không phải trọng số ưu tiên WAN.
PATH_PREFERENCE_WEIGHTS: Dict[str, Dict[str, float]] = {
    "real_time": {
        "mpls": 1.00,
        "5g":   0.90,
        "inet": 0.70,
        # "vpn":  0.65,
        # "lte":  0.40,
    },
    "elastic": {
        "inet": 1.00,
        # "vpn":  0.95,
        "5g":   0.80,
        # "lte":  0.70,
        "mpls": 0.50,  # Nhường MPLS cho real_time
    },
    "unknown": {
        "mpls": 0.85,
        "5g":   0.80,
        "inet": 0.75,
        # "vpn":  0.70,
        # "lte":  0.50,
    },
}


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class FlowInfo:
    """Mô tả một luồng lưu lượng cần phân loại."""
    flow_id:      str
    src_ip:       str         = "0.0.0.0"
    dst_ip:       str         = "0.0.0.0"
    src_port:     int         = 0
    dst_port:     int         = 0
    protocol:     str         = "TCP"       # TCP, UDP, RTP, SIP, ...
    dscp:         int         = 0           # DSCP mark
    app_hint:     str         = ""          # Gợi ý từ DPI: "voip", "backup", ...
    current_path: str         = ""          # Đường WAN đang dùng
    extra:        dict        = field(default_factory=dict)


@dataclass
class ClassificationResult:
    """Kết quả phân loại một luồng."""
    flow_id:            str
    flow_type:          str            # 'real_time' | 'elastic' | 'unknown'
    priority_level:     int            # 1: High (real_time), 2: Normal (elastic), 3: Low
    preemptive_offload: bool           # True nếu cho phép chủ động dời sớm trước khi nghẽn
    reason:             str            # Lý do phân loại (để log/debug)


# ---------------------------------------------------------------------------
# Classifier
# ---------------------------------------------------------------------------

class FlowClassifier:
    """
    Phân loại luồng theo mức độ nhạy cảm trễ và nhu cầu băng thông:
      1. App hint (nếu DPI/controller cung cấp)
      2. Protocol name
      3. Destination port
      4. DSCP mark
      5. Fallback: 'unknown'
    """

    def __init__(self, path_preferences: Optional[Dict[str, Dict[str, float]]] = None):
        self.path_preferences = dict(PATH_PREFERENCE_WEIGHTS)
        if path_preferences:
            for flow_type, prefs in path_preferences.items():
                if flow_type in self.path_preferences:
                    self.path_preferences[flow_type].update(prefs)

    def classify(self, flow: FlowInfo) -> ClassificationResult:
        """
        Phân loại 1 luồng.

        Args:
            flow: FlowInfo object mô tả luồng

        Returns:
            ClassificationResult
        """
        # --- Phương pháp 1: App hint (từ DPI hoặc controller) ---
        if flow.app_hint:
            hint = flow.app_hint.lower()
            if any(k in hint for k in ["voip", "video", "call", "real", "stream"]):
                return self._make_result(flow.flow_id, "real_time", f"app_hint={flow.app_hint}")
            if any(k in hint for k in ["backup", "sync", "ftp", "transfer", "cloud", "file"]):
                return self._make_result(flow.flow_id, "elastic", f"app_hint={flow.app_hint}")

        # --- Phương pháp 2: Protocol name ---
        proto = flow.protocol.upper()
        if proto in REALTIME_PROTOCOLS:
            return self._make_result(flow.flow_id, "real_time", f"protocol={proto}")

        # --- Phương pháp 3: Destination port ---
        if flow.dst_port in REALTIME_DST_PORTS:
            return self._make_result(flow.flow_id, "real_time", f"dst_port={flow.dst_port}")
        if flow.dst_port in ELASTIC_DST_PORTS:
            return self._make_result(flow.flow_id, "elastic", f"dst_port={flow.dst_port}")

        # --- Phương pháp 4: DSCP ---
        if flow.dscp in REALTIME_DSCP:
            return self._make_result(flow.flow_id, "real_time", f"dscp={flow.dscp}")
        if flow.dscp in ELASTIC_DSCP and flow.dscp != 0:
            return self._make_result(flow.flow_id, "elastic", f"dscp={flow.dscp}")

        # --- Phương pháp 5: UDP không xác định → real_time an toàn ---
        if proto == "UDP" and flow.dst_port == 0:
            return self._make_result(flow.flow_id, "real_time", "udp_unknown_port")

        # --- Fallback ---
        return self._make_result(flow.flow_id, "unknown", "fallback")

    def classify_simple(
        self,
        flow_id: str,
        dst_port: int = 0,
        protocol: str = "TCP",
        dscp: int = 0,
        app_hint: str = "",
    ) -> ClassificationResult:
        """Phiên bản tiện lợi không cần tạo FlowInfo object."""
        flow = FlowInfo(
            flow_id=flow_id,
            dst_port=dst_port,
            protocol=protocol,
            dscp=dscp,
            app_hint=app_hint,
        )
        return self.classify(flow)

    def _make_result(self, flow_id: str, flow_type: str, reason: str) -> ClassificationResult:
        if flow_type == "real_time":
            priority = 1
            preemptive = False
        elif flow_type == "elastic":
            priority = 2
            preemptive = True
        else:
            priority = 3
            preemptive = False

        return ClassificationResult(
            flow_id=flow_id,
            flow_type=flow_type,
            priority_level=priority,
            preemptive_offload=preemptive,
            reason=reason,
        )

    def compute_path_score(
        self,
        flow_type: str,
        path_name: str,
        lstm_safety_score: float,
    ) -> float:
        """
        Tính điểm tối ưu cho tuyến đường dựa thuần túy trên dự báo LSTM và ưu tiên ứng dụng.

        Args:
            flow_type        : 'real_time' | 'elastic' | 'unknown'
            path_name        : Tên tuyến đường ('mpls', '5g', ...)
            lstm_safety_score: Điểm an toàn từ LSTM [0.0 – 1.0] (1.0 = không tắc nghẽn)

        Returns:
            final_score [0.0 – 1.0]
        """
        prefs = self.path_preferences.get(flow_type, self.path_preferences["unknown"])
        path_weight = prefs.get(path_name, 0.5)

        # Điểm tổng hợp = Độ an toàn dự báo bởi LSTM × Hệ số ưu tiên kênh
        return float(np.clip(lstm_safety_score * path_weight, 0.0, 1.0))

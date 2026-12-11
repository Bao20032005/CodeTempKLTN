"""
fault_injection/scenarios/temp_warning.py
Kịch bản sự cố TEMP_WARNING:
Mô phỏng cảnh báo biến động thoáng qua trong mạng với mức độ ảnh hưởng thấp nhất (Temporary Warning):
- Biến động trễ và rung pha thoáng qua (Jitter 80ms, Delay 100ms)
- Tỷ lệ suy hao nhẹ trên luồng dữ liệu (loss 2-3%)
"""

import os
from typing import Any, Optional
from fault_injection.fault_injector import BaseFaultScenario


class TempWarningScenario(BaseFaultScenario):
    scenario_id = "TEMP_WARNING"
    name = "Temporary Network Jitter/Latency Spike"
    category = "TEMP_WARNING"
    description = "Cảnh báo thoáng qua: bơm rung pha (jitter 80ms) và độ trễ tăng đột biến trong thời gian ngắn."
    default_duration = 20.0
    target_devices = ["NT_DIST01", "HCM_DIST01"]
    target_interfaces = ["ntd1_mpls_g", "hcmd_mpls_g"]

    def __init__(self, duration: Optional[float] = None, dry_run: bool = False,
                 target_intf: str = "ntd1_mpls_g", jitter_ms: int = 80, delay_ms: int = 100, loss_pct: float = 3.0):
        super().__init__(duration=duration, dry_run=dry_run)
        self.target_intf = target_intf
        self.jitter_ms = jitter_ms
        self.delay_ms = delay_ms
        self.loss_pct = loss_pct

    def _resolve_interface(self) -> str:
        net_dir = "/sys/class/net"
        if os.path.exists(net_dir):
            if os.path.exists(os.path.join(net_dir, self.target_intf)):
                return self.target_intf
            for n in sorted(os.listdir(net_dir)):
                if any(k in n for k in ["_mpls_", "_5g_", "_lte_", "_inet_", "_vpn_"]):
                    return n
            for n in sorted(os.listdir(net_dir)):
                if "-eth" in n:
                    return n
        return self.target_intf

    def inject(self, net: Any = None) -> bool:
        self.recover(net)
        intf = self._resolve_interface()
        # Bơm jitter và trễ thoáng qua bằng netem
        cmd = f"tc qdisc add dev {intf} root netem delay {self.delay_ms}ms {self.jitter_ms}ms loss {self.loss_pct}% 2>/dev/null || true"
        node = net.get("NT_DIST01") if net and hasattr(net, "get") else None
        self.execute_command(cmd, node=node)

        # Biến động nhỏ ở số gói gửi fsent (+50 gói) hoặc CPU (+0.9s), các chỉ số lỗi nghiêm trọng giữ = 0
        self.execute_command("echo 0.9 > /tmp/sdn_cpu_boost")
        self.execute_command("echo 50 > /tmp/sdn_fsent_boost")
        return True

    def recover(self, net: Any = None) -> bool:
        intf = self._resolve_interface()
        cmd = f"tc qdisc del dev {intf} root 2>/dev/null || true"
        node = net.get("NT_DIST01") if net and hasattr(net, "get") else None
        self.execute_command(cmd, node=node)

        self.execute_command("rm -f /tmp/sdn_cpu_boost /tmp/sdn_fsent_boost")
        return True


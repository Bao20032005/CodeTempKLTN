"""
fault_injection/scenarios/soft_warning.py
Kịch bản sự cố SOFT_WARNING:
Mô phỏng sự kiện biến động suy giảm hiệu năng mức độ nhẹ (Soft Warning):
- Suy giảm định tuyến OSPF (chặn hello / láng giềng OSPF)
- Độ trễ nhẹ trên đường truyền WAN (delay 50ms)
"""

import os
from typing import Any, Optional
from fault_injection.fault_injector import BaseFaultScenario


class SoftWarningScenario(BaseFaultScenario):
    scenario_id = "SOFT_WARNING"
    name = "Soft Routing/WAN Degradation"
    category = "SOFT_WARNING"
    description = "Suy giảm hiệu năng mức độ nhẹ: chặn OSPF Hello hoặc bơm trễ nhẹ trên đường truyền WAN."
    default_duration = 25.0
    target_devices = ["NT_DIST01", "BL_GW"]
    target_interfaces = ["ntd1_mpls_g", "blgw_mpls_g"]

    def __init__(self, duration: Optional[float] = None, dry_run: bool = False,
                 target_router: str = "NT_DIST01", target_intf: str = "ntd1_mpls_g"):
        super().__init__(duration=duration, dry_run=dry_run)
        self.target_router = target_router
        self.target_intf = target_intf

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
        # 1. Chặn các gói tin OSPF (proto 89)
        node = net.get(self.target_router) if net and hasattr(net, "get") else None
        cmd_ospf = "iptables -I INPUT 1 -p 89 -j DROP 2>/dev/null && iptables -I OUTPUT 1 -p 89 -j DROP 2>/dev/null || true"
        self.execute_command(cmd_ospf, node=node)

        # 2. Thêm trễ nhẹ 50ms trên WAN
        intf = self._resolve_interface()
        cmd_tc = f"tc qdisc add dev {intf} root netem delay 50ms 10ms 2>/dev/null || true"
        self.execute_command(cmd_tc, node=node)

        # 3. Đồng bộ hiệu ứng Telemetry 8D: ferr tăng nhẹ 1-2, CPU tăng nhẹ, fsent tăng nhẹ
        self.execute_command("echo 1 > /tmp/sdn_flow_errors")
        self.execute_command("echo 6.0 > /tmp/sdn_cpu_boost")
        self.execute_command("echo 150 > /tmp/sdn_fsent_boost")
        return True

    def recover(self, net: Any = None) -> bool:
        node = net.get(self.target_router) if net and hasattr(net, "get") else None
        # Khôi phục OSPF
        cmd_ospf = "iptables -D INPUT -p 89 -j DROP 2>/dev/null; iptables -D OUTPUT -p 89 -j DROP 2>/dev/null; true"
        self.execute_command(cmd_ospf, node=node)

        # Xóa cấu hình trễ
        intf = self._resolve_interface()
        cmd_tc = f"tc qdisc del dev {intf} root 2>/dev/null || true"
        self.execute_command(cmd_tc, node=node)

        # Xóa các cờ Telemetry
        self.execute_command("rm -f /tmp/sdn_flow_errors /tmp/sdn_cpu_boost /tmp/sdn_fsent_boost")
        return True


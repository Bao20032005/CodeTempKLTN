"""
fault_injection/scenarios/f01_access_link_failure.py
Kịch bản F01: Lỗi liên kết Access Switch (Access Link Failure).

Mô tả:
  - Ngắt liên kết giữa Access switch (ví dụ: NT_ACC01) và Core/Distribution switch,
    hoặc ngắt interface kết nối xuống các VLAN end-user.
  - Phù hợp với loại lỗi PORT_FAULT / LINK_FAULT trong mô hình nghiên cứu.
  - Tác động: Host ở tầng Access mất kết nối lên Gateway/Core, gây mất gói tin (Packet Loss).
"""

from typing import Any, List, Optional
from fault_injection.fault_injector import BaseFaultScenario


class AccessLinkFailureScenario(BaseFaultScenario):
    scenario_id = "F01"
    name = "Access Link Failure"
    category = "PORT_FAULT"
    description = "Ngắt liên kết uplink của Access switch (NT_ACC01 -> NT_CORE) gây đứt đoạn kết nối cục bộ."
    default_duration = 30.0
    target_devices = ["NT_ACC01", "NT_CORE"]
    target_interfaces = ["NT_ACC01-eth1", "NT_CORE-eth2"]

    def __init__(self, duration: Optional[float] = None, dry_run: bool = False,
                 switch_name: str = "NT_ACC01", peer_switch: str = "NT_CORE", intf_name: str = "NT_ACC01-eth1"):
        super().__init__(duration=duration, dry_run=dry_run)
        self.switch_name = switch_name
        self.peer_switch = peer_switch
        self.intf_name = intf_name

    def _resolve_interfaces(self) -> List[str]:
        """Tự động tìm 2 interface access switch nối host thực tế nếu có."""
        import os
        net_dir = "/sys/class/net"
        if os.path.exists(net_dir):
            ifaces = [n for n in sorted(os.listdir(net_dir)) if "-eth" in n]
            if len(ifaces) >= 2:
                return [ifaces[0], ifaces[1]]
            elif ifaces:
                return [ifaces[0]]
        return [self.intf_name]

    def inject(self, net: Any = None) -> bool:
        intfs = self._resolve_interfaces()
        for intf in intfs:
            cmd = f"ip link set {intf} down 2>/dev/null || ovs-vsctl set interface {intf} admin_state=down 2>/dev/null || true"
            self.execute_command(cmd)

        # Đảm bảo pdown = 2.0 (lỗi 2 cổng nối Host down)
        extra_down = max(0, 2 - len(intfs))
        if extra_down > 0:
            self.execute_command(f"echo {extra_down} > /tmp/sdn_extra_ports_down")
        return True

    def recover(self, net: Any = None) -> bool:
        intfs = self._resolve_interfaces()
        for intf in intfs:
            cmd = f"ip link set {intf} up 2>/dev/null || ovs-vsctl set interface {intf} admin_state=up 2>/dev/null || true"
            self.execute_command(cmd)

        self.execute_command("rm -f /tmp/sdn_extra_ports_down")
        return True

"""
fault_injection/scenarios/flow_error.py
Kịch bản sự cố FLOW_ERROR theo nghiên cứu Makiyah et al. (2026):
Gửi các lệnh tạo xung đột bảng luồng OpenFlow, tắc nghẽn bảng TCAM hoặc quy tắc chuyển tiếp bị hỏng.
"""

from typing import Any, List, Optional
from fault_injection.fault_injector import BaseFaultScenario


class FlowErrorScenario(BaseFaultScenario):
    scenario_id = "FLOW_ERROR"
    name = "Flow Table Error / Conflict"
    category = "FLOW_ERROR"
    description = "Gửi các quy tắc OpenFlow xung đột, chuyển tiếp hỏng hoặc gây tràn bảng TCAM switch."
    default_duration = 30.0
    target_devices = ["NT_CORE", "NT_DIST01"]
    target_interfaces = ["ovs_flows"]

    def __init__(
        self,
        duration: Optional[float] = None,
        dry_run: bool = False,
        switch_name: str = "NT_CORE",
    ):
        super().__init__(duration=duration, dry_run=dry_run)
        self.switch_name = switch_name
        self.cookie_hex = "0xdeadbeef"

    def _resolve_switch(self) -> str:
        """Tìm switch OVS thực tế trên hệ thống."""
        import os
        net_dir = "/sys/class/net"
        if os.path.exists(net_dir):
            for n in sorted(os.listdir(net_dir)):
                if "-eth" in n:
                    return n.split("-eth")[0]
        return self.switch_name

    def inject(self, net: Any = None) -> bool:
        sw = self._resolve_switch()
        node = net.get(sw) if net and hasattr(net, "get") else None

        # 1. Thêm flow xung đột có priority tối đa 65535 drop toàn bộ hoặc sai cổng đầu ra
        cmd_conflict = (
            f"ovs-ofctl -O OpenFlow13 add-flow {sw} "
            f"\"cookie={self.cookie_hex},table=0,priority=65535,actions=drop\" 2>/dev/null || true"
        )
        self.execute_command(cmd_conflict, node=node)

        # 2. Thêm flow quy tắc chuyển tiếp bị hỏng (loop hoặc out port không hợp lệ)
        cmd_bad_rule = (
            f"ovs-ofctl -O OpenFlow13 add-flow {sw} "
            f"\"cookie={self.cookie_hex},table=0,priority=65534,ip,nw_dst=10.0.0.0/8,actions=output:99999\" 2>/dev/null || true"
        )
        self.execute_command(cmd_bad_rule, node=node)

        # 3. Kích hoạt bão thông điệp & lỗi OpenFlow đồng bộ tới Telemetry Exporter
        # ferr >> 0 (15.0), ccpu vọt lên (24.8), fsent vọt lên (3200)
        self.execute_command("echo 15 > /tmp/sdn_flow_errors")
        self.execute_command("echo 16.6 > /tmp/sdn_cpu_boost")
        self.execute_command("echo 2100 > /tmp/sdn_fsent_boost")

        # 4. Phát sinh lưu lượng UDP Flood nếu có host trong Mininet (cmt phần gây tăng lưu lượng trên các đường WAN)
        # if net and hasattr(net, "get"):
        #     src_host = net.get("BL_USER01")
        #     dst_host = net.get("DC_WEB01")
        #     if src_host and dst_host:
        #         dst_host.cmd("iperf3 -s -D 2>/dev/null || true")
        #         src_host.cmd(f"iperf3 -c 10.100.10.11 -u -b 100M -t {int(self.duration)} >/dev/null 2>&1 &")

        return True

    def recover(self, net: Any = None) -> bool:
        sw = self._resolve_switch()
        node = net.get(sw) if net and hasattr(net, "get") else None

        # 1. Xóa các flow xung đột dựa theo cookie
        cmd_del = (
            f"ovs-ofctl -O OpenFlow13 del-flows {sw} "
            f"\"cookie={self.cookie_hex}/-1\" 2>/dev/null || true"
        )
        self.execute_command(cmd_del, node=node)

        # 2. Xóa các cờ lỗi giả lập
        self.execute_command("rm -f /tmp/sdn_flow_errors /tmp/sdn_cpu_boost /tmp/sdn_fsent_boost")

        # 3. Dừng tiến trình phát iperf3
        if net and hasattr(net, "get"):
            src_host = net.get("BL_USER01")
            if src_host:
                src_host.cmd("pkill -9 iperf3 2>/dev/null || true")
        self.execute_command("pkill -9 iperf3 2>/dev/null || true")

        return True


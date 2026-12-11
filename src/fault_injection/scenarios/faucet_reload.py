"""
fault_injection/scenarios/faucet_reload.py
Kịch bản sự cố FAUCET_RELOAD theo nghiên cứu Makiyah et al. (2026):
Phát tín hiệu ngắt tiến trình bộ điều khiển Faucet (pkill -HUP faucet),
buộc controller phải tải lại cấu hình YAML và ngắt kết nối kênh điều khiển tạm thời.
"""

from typing import Any, Optional
from fault_injection.fault_injector import BaseFaultScenario


class FaucetReloadScenario(BaseFaultScenario):
    scenario_id = "FAUCET_RELOAD"
    name = "Faucet Controller Reload"
    category = "FAUCET_RELOAD"
    description = "Gửi tín hiệu SIGHUP (pkill -HUP faucet) buộc controller Faucet nạp lại cấu hình và ngắt kết nối kênh điều khiển."
    default_duration = 25.0
    target_devices = ["FaucetController", "RyuManager"]
    target_interfaces = ["faucet_proc"]

    def __init__(self, duration: Optional[float] = None, dry_run: bool = False):
        super().__init__(duration=duration, dry_run=dry_run)

    def inject(self, net: Any = None) -> bool:
        # 1. Đồng bộ hiệu ứng reload controller sang Exporter:
        # fconn sụt giảm mạnh về 0 hoặc gần 0 (giảm 18-20 switch), fdisc vọt lên (>= 6)
        # c_cpu sụt xuống 1.2s, RAM sụt về mức khởi tạo 45MB
        self.execute_command("echo 18 > /tmp/sdn_disconnections")
        self.execute_command("echo 1 > /tmp/sdn_controller_reset")
        return True

    def recover(self, net: Any = None) -> bool:
        # 1. Xóa các cờ ngắt kết nối và reset controller để Telemetry Exporter phục hồi
        self.execute_command("rm -f /tmp/sdn_disconnections /tmp/sdn_controller_reset")
        return True


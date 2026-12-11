"""
controller/sdn/faucet_controller.py
Phase 14 - Quản lý SDN Telemetry Exporters (:9302, :9303) và cấu hình OVS OpenFlow 1.3.
Không phụ thuộc gói PyPI `faucet` bên ngoài; sử dụng telemetry_exporter.py nội bộ và OVS standalone OpenFlow13.
"""

import os
import socket
import subprocess
import sys
import tempfile
import time

FAUCET_API_PORT = 9302  # Faucet Exporter HTTP Port (/metrics)
GAUGE_API_PORT  = 9303  # Gauge Exporter HTTP Port (/metrics)


class FaucetController:
    """
    Quản lý tiến trình SDN Telemetry Exporter (:9302, :9303, :9100)
    và cấu hình OpenFlow 1.3 cho các OVS switches trong topology Mininet.
    """

    def __init__(self, config_path: str = 'config/faucet.yaml'):
        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if not os.path.isabs(config_path):
            config_path = os.path.join(base_dir, config_path)
        self.config_path = config_path
        self.process = None
        self.controller_active = False

    @staticmethod
    def is_port_listening(host: str = '127.0.0.1', port: int = FAUCET_API_PORT, timeout: float = 0.5) -> bool:
        """Kiểm tra dịch vụ TCP/HTTP trên `host:port` có đang lắng nghe hay không."""
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def is_exporters_ready(self) -> bool:
        """Xác nhận cả 2 cổng SDN Exporter (:9302 và :9303) đều đang lắng nghe."""
        return (
            self.is_port_listening('127.0.0.1', FAUCET_API_PORT)
            and self.is_port_listening('127.0.0.1', GAUGE_API_PORT)
        )

    def start(self) -> bool:
        """
        Khởi động SDN Telemetry Exporters nội bộ (`telemetry_exporter.py`) trên :9302 và :9303.
        Nếu các cổng này đã được bật sẵn bên ngoài thì tái sử dụng trực tiếp.
        """
        if self.is_exporters_ready():
            self.controller_active = True
            print(f'[SDN] Exporters already active on ports {FAUCET_API_PORT} and {GAUGE_API_PORT}.')
            return True

        exporter_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'telemetry_exporter.py')
        log_path = os.path.join(tempfile.gettempdir(), 'sdn_exporter.log')
        try:
            with open(log_path, 'w', encoding='utf-8') as log_f:
                self.process = subprocess.Popen(
                    [sys.executable, exporter_script],
                    stdout=log_f,
                    stderr=subprocess.STDOUT,
                )
            for _ in range(20):
                if self.process.poll() is not None:
                    err_msg = ''
                    try:
                        with open(log_path, 'r', encoding='utf-8', errors='replace') as lf:
                            err_msg = lf.read().strip()
                    except Exception:
                        pass
                    print(f'[SDN] Telemetry Exporter exited early: {err_msg}')
                    self.controller_active = False
                    return False
                if self.is_exporters_ready():
                    self.controller_active = True
                    print(
                        f'[SDN] Started Telemetry Exporters (PID={self.process.pid}, '
                        f'ports={FAUCET_API_PORT},{GAUGE_API_PORT})'
                    )
                    return True
                time.sleep(0.25)

            print(f'[SDN] Warning: Exporters started (PID={self.process.pid}) but :9302/:9303 not ready yet.')
            self.controller_active = False
            return False
        except Exception as e:
            print(f'[SDN] Could not start telemetry exporter: {e}')
            self.controller_active = False
            return False

    def stop(self):
        """Ngừng tiến trình Telemetry Exporter do FaucetController khởi tạo."""
        if self.process:
            try:
                self.process.terminate()
                self.process.wait(timeout=5)
            except Exception:
                pass
            self.process = None
        self.controller_active = False
        print('[SDN] Controller exporters stopped.')

    def connect_ovs_switches(self, switch_names: list[str], **_kwargs) -> bool:
        """
        Cấu hình OpenFlow 1.3 (`protocols=OpenFlow13`) và đảm bảo `fail-mode=standalone`
        trên danh sách OVS switches (không trỏ controller ngoài để giữ switching L2 ổn định).
        """
        all_ok = True
        for sw_name in switch_names:
            try:
                subprocess.run(['ovs-vsctl', 'del-controller', sw_name], capture_output=True)
                subprocess.run(
                    ['ovs-vsctl', 'set-fail-mode', sw_name, 'standalone'],
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    ['ovs-vsctl', 'set', 'bridge', sw_name, 'protocols=OpenFlow13'],
                    check=True,
                    capture_output=True,
                )
                print(f'[SDN] Configured {sw_name} → OpenFlow13 (standalone)')
            except Exception as e:
                print(f'[SDN] Failed to configure {sw_name}: {e}')
                all_ok = False
        return all_ok

    def disconnect_ovs_switches(self, switch_names: list[str]):
        """Đảm bảo xóa controller binding (nếu có) và giữ OVS ở standalone mode."""
        for sw_name in switch_names:
            try:
                subprocess.run(['ovs-vsctl', 'del-controller', sw_name], check=True, capture_output=True)
                print(f'[SDN] Reset controller binding on {sw_name}.')
            except Exception as e:
                print(f'[SDN] Failed to reset {sw_name}: {e}')

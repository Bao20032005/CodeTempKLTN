"""
controller/sdn/faucet_controller.py
Phase 14 - Quản lý Faucet SDN Controller process và OVS Switch OpenFlow bindings.
"""

import os
import shutil
import socket
import subprocess
import sys
import time

FAUCET_CONFIG_PATH = '/tmp/faucet.yaml'
FAUCET_LOG_PATH    = '/tmp/faucet.log'
FAUCET_PORT        = 6653  # OpenFlow TCP Port
FAUCET_API_PORT    = 9302  # Faucet REST / Prometheus API Port


class FaucetController:
    """
    Quản lý Faucet Controller process và kết nối các OVS switches
    trong topology Mininet với Faucet SDN Controller (OpenFlow 1.3).
    """

    def __init__(self, config_path: str = 'config/faucet.yaml'):
        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if not os.path.isabs(config_path):
            config_path = os.path.join(base_dir, config_path)
        self.config_path = config_path
        self.process = None
        self.exporter_process = None
        self.controller_active = False

    @staticmethod
    def find_faucet_executable() -> str | None:
        """Tìm binary `faucet` trong PATH hoặc cùng thư mục bin của Python interpreter."""
        found = shutil.which('faucet')
        if found:
            return found
        venv_candidate = os.path.join(os.path.dirname(sys.executable), 'faucet')
        if os.path.isfile(venv_candidate) and os.access(venv_candidate, os.X_OK):
            return venv_candidate
        return None

    @staticmethod
    def is_controller_listening(host: str = '127.0.0.1', port: int = FAUCET_PORT, timeout: float = 0.5) -> bool:
        """Kiểm tra cổng OpenFlow TCP controller có đang lắng nghe thực sự hay không."""
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def prepare_config(self):
        """Copy faucet.yaml vào /tmp/ để Faucet daemon đọc."""
        if os.path.exists(self.config_path):
            shutil.copy(self.config_path, FAUCET_CONFIG_PATH)
            print(f'[Faucet] Config copied from {self.config_path} to {FAUCET_CONFIG_PATH}')
        else:
            print(f'[Faucet] Warning: Config file {self.config_path} not found!')

    def start(self) -> bool:
        """
        Khởi động Faucet SDN Controller process.
        Trả về True nếu OpenFlow controller thực sự lắng nghe trên FAUCET_PORT.
        """
        self.prepare_config()

        if self.is_controller_listening('127.0.0.1', FAUCET_PORT):
            self.controller_active = True
            print(f'[Faucet] OpenFlow controller already listening on 127.0.0.1:{FAUCET_PORT}.')
            return True

        faucet_bin = self.find_faucet_executable()
        if not faucet_bin:
            print(
                f"[Faucet] ERROR: 'faucet' executable not found in PATH or {os.path.dirname(sys.executable)}. "
                f'OpenFlow controller on :{FAUCET_PORT} is NOT running.'
            )
            print('[Faucet] Starting Telemetry Exporter fallback (:9302, :9303) only (no OpenFlow control plane)...')
            exporter_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'telemetry_exporter.py')
            try:
                self.exporter_process = subprocess.Popen([sys.executable, exporter_script])
                time.sleep(1)
                print('[Faucet] Telemetry Exporters active on ports 9302 and 9303.')
            except Exception as e:
                print(f'[Faucet] Could not start telemetry exporter: {e}')
            self.controller_active = False
            return False

        env = os.environ.copy()
        env['FAUCET_CONFIG'] = FAUCET_CONFIG_PATH
        env['FAUCET_LOG'] = FAUCET_LOG_PATH
        env['FAUCET_PROMETHEUS_PORT'] = str(FAUCET_API_PORT)

        try:
            self.process = subprocess.Popen(
                [faucet_bin, '--ryu-ofp-tcp-listen-port', str(FAUCET_PORT)],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for _ in range(20):
                if self.process.poll() is not None:
                    _, err = self.process.communicate(timeout=1)
                    err_msg = err.decode('utf-8', errors='replace').strip()
                    print(f'[Faucet] Failed to launch faucet ({faucet_bin}). Check {FAUCET_LOG_PATH}. {err_msg}')
                    self.controller_active = False
                    return False
                if self.is_controller_listening('127.0.0.1', FAUCET_PORT):
                    self.controller_active = True
                    print(f'[Faucet] Started Faucet Controller (PID={self.process.pid}, OF_Port={FAUCET_PORT})')
                    return True
                time.sleep(0.25)

            print(f'[Faucet] Warning: Faucet process started (PID={self.process.pid}) but :{FAUCET_PORT} is not listening yet.')
            self.controller_active = False
            return False
        except Exception as e:
            print(f'[Faucet] Error launching faucet executable: {e}')
            self.controller_active = False
            return False

    def stop(self):
        """Ngừng Faucet process và exporter fallback (nếu có)."""
        for proc in (self.process, self.exporter_process):
            if proc:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    pass
        self.process = None
        self.exporter_process = None
        self.controller_active = False
        print('[Faucet] Controller stopped.')

    def connect_ovs_switches(
        self,
        switch_names: list[str],
        controller_ip: str = '127.0.0.1',
        require_controller: bool = False,
    ) -> bool:
        """
        Cấu hình OpenFlow 1.3 trên các OVS switches và gán controller TCP endpoint
        nếu OpenFlow controller đang lắng nghe trên `controller_ip:FAUCET_PORT`.
        """
        for sw_name in switch_names:
            try:
                subprocess.run(
                    ['ovs-vsctl', 'set', 'bridge', sw_name, 'protocols=OpenFlow13'],
                    check=True,
                    capture_output=True,
                )
            except Exception as e:
                print(f'[Faucet] Failed to set OpenFlow13 protocol on {sw_name}: {e}')

        if not self.is_controller_listening(controller_ip, FAUCET_PORT):
            msg = (
                f'[Faucet] ERROR: OpenFlow controller is NOT listening on {controller_ip}:{FAUCET_PORT}. '
                f'Skipping ovs-vsctl set-controller to avoid leaving switches without a controller.'
            )
            if require_controller:
                raise RuntimeError(msg)
            print(msg)
            return False

        all_ok = True
        for sw_name in switch_names:
            try:
                subprocess.run(
                    ['ovs-vsctl', 'set-controller', sw_name, f'tcp:{controller_ip}:{FAUCET_PORT}'],
                    check=True,
                    capture_output=True,
                )
                print(f'[Faucet] Connected {sw_name} → tcp:{controller_ip}:{FAUCET_PORT} (OpenFlow13)')
            except Exception as e:
                print(f'[Faucet] Failed to set controller on {sw_name}: {e}')
                all_ok = False
        return all_ok

    def disconnect_ovs_switches(self, switch_names: list[str]):
        """Xóa controller binding khỏi OVS switches, đưa về standalone mode."""
        for sw_name in switch_names:
            try:
                subprocess.run(['ovs-vsctl', 'del-controller', sw_name], check=True, capture_output=True)
                print(f'[Faucet] Disconnected {sw_name} from Faucet controller.')
            except Exception as e:
                print(f'[Faucet] Failed to disconnect {sw_name}: {e}')

# """
# controller/sdwan/probes/wan_prober.py
# ICMP + iperf3 probe để đo đặc tính của mỗi WAN path.

# Probe targets (DC_SP_GW trên mỗi path):
#   MPLS:  172.16.10.4
#   FIVEG: 172.16.40.4
#   INET:  172.16.20.4
#   VPN:   172.16.50.4
#   LTE:   172.16.30.4
# """

# import subprocess
# import time
# import re
# from typing import Optional

# import sys, os
# sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..'))

# from controller.sdwan.models.path_state import PathState, PathStatus


# # DC_SP_GW IP trên mỗi WAN path (octet .4 = DC site)
# DEFAULT_PROBE_TARGETS = {
#     'MPLS':  '172.16.10.4',
#     'FIVEG': '172.16.40.4',
#     'INET':  '172.16.20.4',
#     'VPN':   '172.16.50.4',
#     'LTE':   '172.16.30.4',
# }


# class WanProber:
#     """
#     Probe WAN paths bằng ICMP ping.
#     Tùy chọn: iperf3 để đo bandwidth thực.
#     """

#     def __init__(self,
#                  probe_targets: dict = None,
#                  probe_count: int = 5,
#                  timeout_s: int = 2,
#                  enable_iperf: bool = False):
#         """
#         probe_targets: {path_name: target_ip}. Mặc định = DEFAULT_PROBE_TARGETS.
#         probe_count:   Số ICMP packet mỗi lần probe.
#         timeout_s:     Timeout mỗi packet (giây).
#         enable_iperf:  Nếu True, đo bandwidth bằng iperf3 (chậm hơn).
#         """
#         self.targets     = probe_targets or DEFAULT_PROBE_TARGETS
#         self.count       = probe_count
#         self.timeout     = timeout_s
#         self.enable_iperf = enable_iperf

#     def probe_path(self, path_name: str) -> PathState:
#         """
#         Probe 1 WAN path, trả về PathState với metrics cập nhật.
#         """
#         target_ip = self.targets.get(path_name)
#         if not target_ip:
#             state = PathState(name=path_name, status=PathStatus.UNKNOWN)
#             return state

#         state = PathState(name=path_name)
#         state.last_probe  = time.time()
#         state.probe_count += 1

#         # ICMP probe
#         latency, jitter, loss = self._ping_probe(target_ip)

#         if loss >= 100.0:
#             state.status   = PathStatus.DOWN
#             state.loss_pct = 100.0
#             state.fail_count += 1
#             return state

#         state.latency_ms = latency
#         state.jitter_ms  = jitter
#         state.loss_pct   = loss
#         state.fail_count = 0

#         # Đánh dấu DEGRADED nếu loss > 5%
#         if loss > 5.0:
#             state.status = PathStatus.DEGRADED
#         else:
#             state.status = PathStatus.UP

#         #------
#         # # Optional: iperf3 bandwidth measurement
#         # if self.enable_iperf:
#         #     bw = self._iperf_probe(target_ip)
#         #     state.bandwidth_mbps = bw
#         #------

#         return state

#     def probe_all(self) -> dict:
#         """Probe tất cả paths. Trả về {path_name: PathState}."""
#         results = {}
#         for path_name in self.targets:
#             results[path_name] = self.probe_path(path_name)
#         return results

#     def _ping_probe(self, target_ip: str) -> tuple:
#         """
#         Chạy ping, parse output.
#         Trả về (latency_ms, jitter_ms, loss_pct).
#         Nếu unreachable: (-1, -1, 100.0).
#         """
#         try:
#             result = subprocess.run(
#                 ['ping', '-c', str(self.count), '-W', str(self.timeout), target_ip],
#                 capture_output=True,
#                 text=True,
#                 timeout=self.count * (self.timeout + 1) + 2
#             )

#             output = result.stdout + result.stderr

#             # Parse loss
#             loss_match = re.search(r'(\d+(?:\.\d+)?)% packet loss', output)
#             loss_pct = float(loss_match.group(1)) if loss_match else 100.0

#             if loss_pct >= 100.0 or result.returncode != 0:
#                 return -1.0, -1.0, 100.0

#             # Parse RTT: "rtt min/avg/max/mdev = 19.2/20.1/21.3/0.8 ms"
#             rtt_match = re.search(
#                 r'rtt min/avg/max/mdev = [\d.]+/([\d.]+)/[\d.]+/([\d.]+) ms',
#                 output
#             )
#             if rtt_match:
#                 latency_ms = float(rtt_match.group(1))   # avg
#                 jitter_ms  = float(rtt_match.group(2))   # mdev (approximation)
#             else:
#                 latency_ms = -1.0
#                 jitter_ms  = -1.0

#             return latency_ms, jitter_ms, loss_pct

#         except subprocess.TimeoutExpired:
#             return -1.0, -1.0, 100.0
#         except Exception as e:
#             return -1.0, -1.0, 100.0

#     def _iperf_probe(self, target_ip: str, duration: int = 3) -> float:
#         """
#         Đo bandwidth bằng iperf3 UDP.
#         Trả về bandwidth (Mbps). -1 nếu fail.
#         Yêu cầu: iperf3 server chạy trên target_ip port 5201.
#         """
#         try:
#             result = subprocess.run(
#                 ['iperf3', '-c', target_ip, '-u', '-b', '200M',
#                  '-t', str(duration), '-J'],
#                 capture_output=True,
#                 text=True,
#                 timeout=duration + 5
#             )
#             import json
#             data = json.loads(result.stdout)
#             bps = data['end']['sum']['bits_per_second']
#             return bps / 1_000_000  # Convert to Mbps
#         except Exception:
#             return -1.0

#     def check_path_up(self, path_name: str, fast: bool = False) -> bool:
#         """
#         Quick check: path có UP không?
#         fast=True: chỉ ping 2 packet (nhanh hơn nhưng ít chính xác hơn).
#         """
#         count = 2 if fast else self.count
#         target_ip = self.targets.get(path_name)
#         if not target_ip:
#             return False

#         try:
#             result = subprocess.run(
#                 ['ping', '-c', str(count), '-W', '1', target_ip],
#                 capture_output=True,
#                 timeout=count * 2 + 1
#             )
#             return result.returncode == 0
#         except Exception:
#             return False


"""
controller/sdwan/probes/wan_prober.py
ICMP + iperf3 probe để đo đặc tính của mỗi WAN path.

Probe targets (DC_SP_GW trên mỗi path):
  MPLS:  172.16.10.4
  FIVEG: 172.16.40.4
  INET:  172.16.20.4
  VPN:   172.16.50.4
  LTE:   172.16.30.4
"""

import subprocess
import shutil
import time
import re
from typing import Optional
from threading import Lock

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..'))

from controller.sdwan.models.path_state import PathState, PathStatus


# DC_SP_GW IP trên mỗi WAN path (octet .4 = DC site)
# WAN endpoints tại DC (octet .4); giữ đồng bộ với wan_paths.yaml.
DEFAULT_PROBE_TARGETS = {
    'MPLS':  '172.16.10.4',
    'FIVEG': '172.16.40.4',
    'INET':  '172.16.20.4',
    # 'VPN':   '172.16.50.4',
    # 'LTE':   '172.16.30.4',
}


class WanProber:
    """
    Probe WAN paths bằng ICMP ping.
    Tùy chọn: iperf3 để đo bandwidth thực.
    """

    def __init__(self,
                 probe_targets: dict = None,
                 probe_count: int = 5,
                 timeout_s: int = 2,
                 probe_host=None,
                 source_intfs: dict = None,
                 host_lock=None):
                 # enable_iperf: bool = False):  # iperf giả lập tải — tạm thời disabled
        """
        probe_targets: {path_name: target_ip}. Mặc định = DEFAULT_PROBE_TARGETS.
        probe_count:   Số ICMP packet mỗi lần probe.
        timeout_s:     Timeout mỗi packet (giây).
        probe_host:    Mininet GW host (vd: BL_GW) để chạy ping trong đúng network namespace.
        source_intfs:  {path_name: intf_name} để bind `-I <intf>` cho từng WAN path.
        host_lock:     threading.RLock bảo vệ probe_host.cmd() khi fallback dùng pty.
        """
        self.targets      = probe_targets or DEFAULT_PROBE_TARGETS
        self.count        = probe_count
        self.timeout      = timeout_s
        # In Mininet, probe from a host namespace that has the WAN interfaces.
        self.probe_host   = probe_host
        self.source_intfs = source_intfs or {}
        self.host_lock    = host_lock
        # self.enable_iperf = enable_iperf

    def probe_path(self, path_name: str) -> PathState:
        """
        Probe 1 WAN path, trả về PathState với metrics cập nhật.
        """
        target_ip = self.targets.get(path_name)
        if not target_ip:
            state = PathState(name=path_name, status=PathStatus.UNKNOWN)
            return state

        state = PathState(name=path_name)
        state.last_probe  = time.time()
        state.probe_count += 1

        # ICMP probe
        latency, jitter, loss = self._ping_probe(target_ip, path_name=path_name)

        if loss >= 100.0:
            state.status   = PathStatus.DOWN
            state.loss_pct = 100.0
            state.fail_count += 1
            return state

        state.latency_ms = latency
        state.jitter_ms  = jitter
        state.loss_pct   = loss
        state.fail_count = 0

        # Đánh dấu DEGRADED nếu loss > 5%
        if loss > 5.0:
            state.status = PathStatus.DEGRADED
        else:
            state.status = PathStatus.UP

        # Optional: iperf3 bandwidth measurement — tạm thời disabled
        # if self.enable_iperf:
        #     bw = self._iperf_probe(target_ip)
        #     state.bandwidth_mbps = bw

        return state

    def probe_all(self) -> dict:
        """Probe tất cả paths. Trả về {path_name: PathState}."""
        results = {}
        for path_name in self.targets:
            results[path_name] = self.probe_path(path_name)
        return results

    @staticmethod
    def _mnexec_pid(host) -> Optional[int]:
        pid = getattr(host, 'pid', None)
        if isinstance(pid, int) and pid > 0 and shutil.which('mnexec'):
            return pid
        return None

    def _run_ping_cmd(
        self,
        target_ip: str,
        count: int,
        timeout: int,
        path_name: Optional[str] = None,
    ) -> tuple[int, str]:
        """Chạy ping trong namespace của probe_host qua mnexec (ưu tiên) hoặc pty fallback."""
        src_intf = self.source_intfs.get(path_name) if path_name else None
        iface_args = ['-I', src_intf] if src_intf else []

        if self.probe_host is not None:
            pid = self._mnexec_pid(self.probe_host)
            if pid is not None:
                result = subprocess.run(
                    ['mnexec', '-a', str(pid), 'ping', '-c', str(count), '-W', str(timeout), *iface_args, target_ip],
                    capture_output=True,
                    text=True,
                    timeout=count * (timeout + 1) + 2,
                )
                return result.returncode, (result.stdout + result.stderr)

            iface_flag = f' -I {src_intf}' if src_intf else ''
            cmd = f'ping -c {count} -W {timeout}{iface_flag} {target_ip} 2>&1'
            if self.host_lock is not None:
                with self.host_lock:
                    output = str(self.probe_host.cmd(cmd))
            else:
                output = str(self.probe_host.cmd(cmd))
            return 0, output

        result = subprocess.run(
            ['ping', '-c', str(count), '-W', str(timeout), *iface_args, target_ip],
            capture_output=True,
            text=True,
            timeout=count * (timeout + 1) + 2,
        )
        return result.returncode, (result.stdout + result.stderr)

    def _ping_probe(self, target_ip: str, path_name: Optional[str] = None) -> tuple:
        """
        Chạy ping, parse output.
        Trả về (latency_ms, jitter_ms, loss_pct).
        Nếu unreachable: (-1, -1, 100.0).
        """
        try:
            returncode, output = self._run_ping_cmd(
                target_ip, self.count, self.timeout, path_name=path_name
            )

            # Parse loss
            loss_match = re.search(r'(\d+(?:\.\d+)?)% packet loss', output)
            loss_pct = float(loss_match.group(1)) if loss_match else 100.0

            if loss_pct >= 100.0 or returncode != 0:
                return -1.0, -1.0, 100.0

            # Parse RTT: "rtt min/avg/max/mdev = 19.2/20.1/21.3/0.8 ms"
            rtt_match = re.search(
                r'rtt min/avg/max/mdev = [\d.]+/([\d.]+)/[\d.]+/([\d.]+) ms',
                output
            )
            if rtt_match:
                latency_ms = float(rtt_match.group(1))   # avg
                jitter_ms  = float(rtt_match.group(2))   # mdev (approximation)
            else:
                latency_ms = -1.0
                jitter_ms  = -1.0

            return latency_ms, jitter_ms, loss_pct

        except subprocess.TimeoutExpired:
            return -1.0, -1.0, 100.0
        except Exception as e:
            return -1.0, -1.0, 100.0

    # iperf3 bandwidth probe — tạm thời disabled (giả lập tăng tải trên WAN)
    # def _iperf_probe(self, target_ip: str, duration: int = 3) -> float:
    #     """
    #     Đo bandwidth bằng iperf3 UDP.
    #     Trả về bandwidth (Mbps). -1 nếu fail.
    #     Yêu cầu: iperf3 server chạy trên target_ip port 5201.
    #     """
    #     try:
    #         result = subprocess.run(
    #             ['iperf3', '-c', target_ip, '-u', '-b', '200M',
    #              '-t', str(duration), '-J'],
    #             capture_output=True,
    #             text=True,
    #             timeout=duration + 5
    #         )
    #         import json
    #         data = json.loads(result.stdout)
    #         bps = data['end']['sum']['bits_per_second']
    #         return bps / 1_000_000  # Convert to Mbps
    #     except Exception:
    #         return -1.0

    def check_path_up(self, path_name: str, fast: bool = False) -> bool:
        """
        Quick check: path có UP không?
        fast=True: chỉ ping 2 packet (nhanh hơn nhưng ít chính xác hơn).
        """
        count = 2 if fast else self.count
        target_ip = self.targets.get(path_name)
        if not target_ip:
            return False

        try:
            returncode, output = self._run_ping_cmd(
                target_ip, count, 1, path_name=path_name
            )
            if self.probe_host is not None and self._mnexec_pid(self.probe_host) is None:
                loss_match = re.search(r'(\d+(?:\.\d+)?)% packet loss', output)
                return bool(loss_match and float(loss_match.group(1)) < 100.0)
            return returncode == 0
        except Exception:
            return False


class PassiveBandwidthScraper:
    """
    Thu thập băng thông thụ động (Mbps) từ bộ đếm kernel `tx_bytes`/`rx_bytes`
    trên WAN interfaces của các Mininet GW (không sinh tải nền iperf3).
    """

    PATH_TO_CODE = {
        'MPLS':  'mpls',
        'FIVEG': '5g',
        'INET':  'inet',
    }
    SITE_ABBREV = {
        'BL':  'blgw',
        'NT':  'ntd1',
        'HCM': 'hcmd',
        'DC':  'dcgw',
    }

    def __init__(self):
        self._prev_counters: dict[tuple, tuple[float, int]] = {}

    @classmethod
    def interface_name(cls, site_code: str, path_name: str) -> Optional[str]:
        site_prefix = cls.SITE_ABBREV.get(site_code)
        path_code = cls.PATH_TO_CODE.get(path_name.upper())
        if not site_prefix or not path_code:
            return None
        return f'{site_prefix}_{path_code}_g'[:15]

    @staticmethod
    def _read_proc_net_dev_bytes(pid: int, intf: str) -> Optional[int]:
        """Đọc trực tiếp rx_bytes + tx_bytes từ /proc/<pid>/net/dev trên Linux (không chạm pty)."""
        proc_path = f'/proc/{pid}/net/dev'
        if not os.path.exists(proc_path):
            return None
        try:
            with open(proc_path, 'r', encoding='utf-8') as f:
                for line in f:
                    if ':' not in line:
                        continue
                    iface_part, stats_part = line.split(':', 1)
                    if iface_part.strip() == intf:
                        cols = stats_part.split()
                        if len(cols) >= 9:
                            return int(cols[0]) + int(cols[8])
        except Exception:
            return None
        return None

    def sample_gws(
        self,
        mininet_gws: dict,
        paths: list = None,
        src_sites: list = None,
        host_locks: dict = None,
    ) -> dict:
        """
        Đọc tổng delta (tx_bytes + rx_bytes) qua tất cả src_sites cho từng WAN path.
        Ưu tiên đọc /proc/<pid>/net/dev (zero-pty), fallback gw.cmd() có lock.
        Trả về: {path_name: bw_mbps}
        """
        if not mininet_gws:
            return {}

        paths = paths or ['MPLS', 'FIVEG', 'INET']
        src_sites = src_sites or [s for s in ('BL', 'NT', 'HCM') if s in mininet_gws]
        host_locks = host_locks or {}
        now = time.time()
        bw_by_path: dict[str, float] = {}

        for path_name in paths:
            total_mbps = 0.0
            measured = False
            for site_code in src_sites:
                gw = mininet_gws.get(site_code)
                intf = self.interface_name(site_code, path_name)
                if not gw or not intf:
                    continue

                total_bytes: Optional[int] = None
                pid = getattr(gw, 'pid', None)
                if isinstance(pid, int) and pid > 0:
                    total_bytes = self._read_proc_net_dev_bytes(pid, intf)

                if total_bytes is None:
                    cmd = (
                        f'cat /sys/class/net/{intf}/statistics/tx_bytes '
                        f'/sys/class/net/{intf}/statistics/rx_bytes 2>/dev/null'
                    )
                    lock = host_locks.get(site_code)
                    if lock is not None:
                        with lock:
                            out = gw.cmd(cmd)
                    else:
                        out = gw.cmd(cmd)
                    nums = re.findall(r'\d+', str(out))
                    if len(nums) < 2:
                        continue
                    total_bytes = int(nums[0]) + int(nums[1])
                key = (site_code, path_name)
                prev = self._prev_counters.get(key)
                self._prev_counters[key] = (now, total_bytes)
                if prev is not None:
                    dt = now - prev[0]
                    delta = total_bytes - prev[1]
                    if dt > 0 and delta >= 0:
                        total_mbps += (delta * 8.0) / (dt * 1_000_000.0)
                        measured = True
            if measured:
                bw_by_path[path_name] = round(total_mbps, 4)

        return bw_by_path


class PassiveMultiMetricScraper:
    """
    Đọc passive counters từ /sys/class/net/<intf>/statistics/
    + parse ping output để lấy latency, jitter, loss
    Trả về dict: {utilization, jitter_ms, loss_pct, delay_ms}
    """

    # Mapping cho tên interface Mininet: BL_MPL_S_g -> blgw_mpls_g
    SITE_ABBREV = {
        'BL': 'bl',
        'NT': 'nt',
        'HCM': 'hcm',
        'DC': 'dc',
    }
    PATH_TO_CODE = {
        'MPLS': 'mpl',
        'FIVEG': '5g',
        'INET': 'inet',
    }

    def __init__(self):
        self._prev_counters: dict[tuple, tuple[float, int]] = {}
        self._lock = Lock()

    def scrape(self, host, path_name: str, src_intf: str, target_ip: str, probe_count: int = 5, timeout_s: int = 2) -> dict:
        """
        Returns: {
            'utilization': float,    # 0-1 (delta bytes / capacity / interval)
            'jitter_ms': float,      # from ping
            'loss_pct': float,       # from ping
            'delay_ms': float        # from ping (avg rtt)
        }
        """
        # 1. Bandwidth utilization từ sysfs counters (delta tx_bytes/rx_bytes)
        bw_mbps = self._calc_bandwidth_mbps(host, src_intf, path_name)

        # Capacity lookup
        capacity_map = {
            'MPLS': 100.0,
            'FIVEG': 200.0,
            'INET': 100.0,
        }
        capacity = capacity_map.get(path_name, 100.0)
        utilization = min(bw_mbps / capacity, 1.0) if capacity > 0 else 0.0

        # 2. Latency, jitter, loss từ ping
        latency, jitter, loss = self._ping_probe(host, target_ip, src_intf, probe_count, timeout_s)

        return {
            'utilization': utilization,
            'jitter_ms': jitter,
            'loss_pct': loss,
            'delay_ms': latency
        }

    def _calc_bandwidth_mbps(self, host, intf: str, path_name: str) -> float:
        """Tính bandwidth Mbps từ delta counters (tx + rx)"""
        import time
        now = time.time()
        total_bytes: Optional[int] = None

        pid = getattr(host, 'pid', None)
        if isinstance(pid, int) and pid > 0:
            total_bytes = self._read_proc_net_dev_bytes(pid, intf)

        if total_bytes is None:
            cmd = f'cat /sys/class/net/{intf}/statistics/tx_bytes /sys/class/net/{intf}/statistics/rx_bytes 2>/dev/null'
            out = host.cmd(cmd)
            nums = re.findall(r'\d+', str(out))
            if len(nums) >= 2:
                total_bytes = int(nums[0]) + int(nums[1])

        key = (host.name, intf)
        prev = self._prev_counters.get(key)
        self._prev_counters[key] = (now, total_bytes or 0)

        if prev is not None and total_bytes is not None:
            dt = now - prev[0]
            delta = total_bytes - prev[1]
            if dt > 0 and delta >= 0:
                return (delta * 8.0) / (dt * 1_000_000.0)
        return 0.0

    @staticmethod
    def _read_proc_net_dev_bytes(pid: int, intf: str) -> Optional[int]:
        """Đọc rx_bytes + tx_bytes từ /proc/<pid>/net/dev"""
        proc_path = f'/proc/{pid}/net/dev'
        if not os.path.exists(proc_path):
            return None
        try:
            with open(proc_path, 'r', encoding='utf-8') as f:
                for line in f:
                    if ':' not in line:
                        continue
                    iface_part, stats_part = line.split(':', 1)
                    if iface_part.strip() == intf:
                        cols = stats_part.split()
                        if len(cols) >= 9:
                            return int(cols[0]) + int(cols[8])
        except Exception:
            return None
        return None

    def _ping_probe(self, host, target_ip: str, src_intf: str, count: int = 5, timeout: int = 2) -> tuple:
        """
        Chạy ping trong namespace của host qua mnexec.
        Trả về (latency_ms, jitter_ms, loss_pct).
        """
        try:
            pid = getattr(host, 'pid', None)
            iface_args = ['-I', src_intf] if src_intf else []

            if pid is not None and shutil.which('mnexec'):
                result = subprocess.run(
                    ['mnexec', '-a', str(pid), 'ping', '-c', str(count), '-W', str(timeout), *iface_args, target_ip],
                    capture_output=True,
                    text=True,
                    timeout=count * (timeout + 1) + 2,
                )
                output = result.stdout + result.stderr
            else:
                iface_flag = f' -I {src_intf}' if src_intf else ''
                cmd = f'ping -c {count} -W {timeout}{iface_flag} {target_ip} 2>&1'
                output = str(host.cmd(cmd))

            # Parse loss
            loss_match = re.search(r'(\d+(?:\.\d+)?)% packet loss', output)
            loss_pct = float(loss_match.group(1)) if loss_match else 100.0

            if loss_pct >= 100.0:
                return -1.0, -1.0, 100.0

            # Parse RTT: "rtt min/avg/max/mdev = 19.2/20.1/21.3/0.8 ms"
            rtt_match = re.search(
                r'rtt min/avg/max/mdev = [\d.]+/([\d.]+)/[\d.]+/([\d.]+) ms',
                output
            )
            if rtt_match:
                latency_ms = float(rtt_match.group(1))   # avg
                jitter_ms  = float(rtt_match.group(2))   # mdev (approximation)
            else:
                latency_ms = -1.0
                jitter_ms  = -1.0

            return latency_ms, jitter_ms, loss_pct

        except subprocess.TimeoutExpired:
            return -1.0, -1.0, 100.0
        except Exception as e:
            return -1.0, -1.0, 100.0

    @classmethod
    def interface_name(cls, site_code: str, path_name: str) -> Optional[str]:
        site_prefix = cls.SITE_ABBREV.get(site_code)
        path_code = cls.PATH_TO_CODE.get(path_name.upper())
        if not site_prefix or not path_code:
            return None
        return f'{site_prefix}_{path_code}_g'[:15]

    @staticmethod
    def _read_proc_net_dev_bytes(pid: int, intf: str) -> Optional[int]:
        """Đọc trực tiếp rx_bytes + tx_bytes từ /proc/<pid>/net/dev trên Linux (không chạm pty)."""
        proc_path = f'/proc/{pid}/net/dev'
        if not os.path.exists(proc_path):
            return None
        try:
            with open(proc_path, 'r', encoding='utf-8') as f:
                for line in f:
                    if ':' not in line:
                        continue
                    iface_part, stats_part = line.split(':', 1)
                    if iface_part.strip() == intf:
                        cols = stats_part.split()
                        if len(cols) >= 9:
                            return int(cols[0]) + int(cols[8])
        except Exception:
            return None
        return None

    def sample_gws(
        self,
        mininet_gws: dict,
        paths: list = None,
        src_sites: list = None,
        host_locks: dict = None,
    ) -> dict:
        """
        Đọc tổng delta (tx_bytes + rx_bytes) qua tất cả src_sites cho từng WAN path.
        Ưu tiên đọc /proc/<pid>/net/dev (zero-pty), fallback gw.cmd() có lock.
        Trả về: {path_name: bw_mbps}
        """
        if not mininet_gws:
            return {}

        paths = paths or ['MPLS', 'FIVEG', 'INET']
        src_sites = src_sites or [s for s in ('BL', 'NT', 'HCM') if s in mininet_gws]
        host_locks = host_locks or {}
        now = time.time()
        bw_by_path: dict[str, float] = {}

        for path_name in paths:
            total_mbps = 0.0
            measured = False
            for site_code in src_sites:
                gw = mininet_gws.get(site_code)
                intf = self.interface_name(site_code, path_name)
                if not gw or not intf:
                    continue

                total_bytes: Optional[int] = None
                pid = getattr(gw, 'pid', None)
                if isinstance(pid, int) and pid > 0:
                    total_bytes = self._read_proc_net_dev_bytes(pid, intf)

                if total_bytes is None:
                    cmd = (
                        f'cat /sys/class/net/{intf}/statistics/tx_bytes '
                        f'/sys/class/net/{intf}/statistics/rx_bytes 2>/dev/null'
                    )
                    lock = host_locks.get(site_code)
                    if lock is not None:
                        with lock:
                            out = gw.cmd(cmd)
                    else:
                        out = gw.cmd(cmd)
                    nums = re.findall(r'\d+', str(out))
                    if len(nums) < 2:
                        continue
                    total_bytes = int(nums[0]) + int(nums[1])
                key = (site_code, path_name)
                prev = self._prev_counters.get(key)
                self._prev_counters[key] = (now, total_bytes)
                if prev is not None:
                    dt = now - prev[0]
                    delta = total_bytes - prev[1]
                    if dt > 0 and delta >= 0:
                        total_mbps += (delta * 8.0) / (dt * 1_000_000.0)
                        measured = True
            if measured:
                bw_by_path[path_name] = round(total_mbps, 4)

        return bw_by_path

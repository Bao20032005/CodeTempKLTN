"""
controller/sdwan/traffic_steerer.py
Phase 10 - Thực thi path switching trên GW hosts

Khi SD-WAN Controller quyết định chuyển path, TrafficSteerer
thực thi bằng cách thay đổi ip route trên GW hosts của từng site.
"""

import shutil
import subprocess
import time
import logging
from typing import Optional

logger = logging.getLogger(__name__)


# Subnet đích của mỗi site (traffic ra khỏi site sẽ dùng route này)
SITE_DESTINATIONS = {
    'BL':  '10.10.0.0/16',
    'NT':  '10.20.0.0/16',
    'HCM': '10.30.0.0/16',
    'DC':  '10.100.0.0/16',
}

# Tên chuẩn trong controller/config và bí danh của ProactiveEngine (3 đường active: MPLS, FIVEG, INET).
PROACTIVE_TO_CONTROLLER_PATH = {
    'mpls': 'MPLS',
    '5g': 'FIVEG',
    'inet': 'INET',
    # 'vpn': 'VPN',
    # 'lte': 'LTE',
}
CONTROLLER_TO_PROACTIVE_PATH = {
    controller_name: proactive_name
    for proactive_name, controller_name in PROACTIVE_TO_CONTROLLER_PATH.items()
}


# Bảng định tuyến Linux riêng cho từng đường WAN (Policy-Based Routing)
PATH_ROUTING_TABLES = {
    'MPLS':  101,
    'FIVEG': 102,
    'INET':  103,
}

# Quy tắc Policy-Based Routing bằng fwmark + iptables mangle (-m dscp)
# Lý do: Linux `ip rule tos` chỉ nhận legacy 4-bit TOS (<= 0x1e), từ chối DSCP 6-bit (0xb8/0x68/0x48/0x28).
# Đồng bộ DSCP với config/qos.yaml: VoIP RTP=46, SIP=26, DB=18, Web=10
PBR_FLOW_FWMARK_RULES = {
    'real_time': {
        'fwmark': 10,
        'pref':   100,
        'dscps':  [46, 26, 18],
    },
    'elastic': {
        'fwmark': 20,
        'pref':   120,
        'dscps':  [10],
    },
}


def normalize_path_name(path_name: str) -> str:
    """Chuẩn hóa tên path LSTM/controller về tên trong wan_paths.yaml."""
    name = str(path_name).strip()
    return PROACTIVE_TO_CONTROLLER_PATH.get(name.lower(), name.upper())


def to_proactive_path_name(path_name: str) -> str:
    """Đổi tên path chuẩn của controller sang tên BandwidthPredictor dùng."""
    normalized = normalize_path_name(path_name)
    return CONTROLLER_TO_PROACTIVE_PATH.get(normalized, normalized.lower())


class TrafficSteerer:
    """
    Thực thi route changes trên Mininet GW hosts để steer traffic.
    Mỗi site → DC có thể đi qua 1 trong 5 WAN paths.
    """

    def __init__(self, mininet_gws: dict, wan_profile: dict = None, host_locks: dict = None):
        """
        mininet_gws: {site_code: mininet_host_object}
          VD: {'BL': bl_gw, 'NT': nt_dist01, 'HCM': hcm_dist01, 'DC': dc_sp_gw}

        wan_profile: đặc tính paths, load từ wan_paths.yaml
          VD: {'MPLS': {'subnet': '172.16.10', ...}, ...}
        """
        self.gws          = mininet_gws
        self.wan_profile  = wan_profile or self._load_wan_profile()
        self.host_locks   = host_locks or {}
        self.current_paths: dict[tuple, str] = {}       # (from, to) → path_name
        self.current_pbr_paths: dict[tuple, str] = {}   # (from, to, flow_type) → path_name
        self._pbr_dscp_marks_ready: set[str] = set()    # site_codes đã cài iptables DSCP->fwmark
        self._history: list[dict] = []

    def _gw_cmd(self, site_code: str, command: str) -> str:
        gw = self.gws[site_code]
        pid = getattr(gw, 'pid', None)
        if isinstance(pid, int) and pid > 0 and shutil.which('mnexec'):
            res = subprocess.run(
                ['mnexec', '-a', str(pid), 'sh', '-c', command],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return res.stdout + res.stderr

        lock = self.host_locks.get(site_code)
        if lock is not None:
            with lock:
                return str(gw.cmd(command))
        return str(gw.cmd(command))

    def _load_wan_profile(self) -> dict:
        """Load wan_paths.yaml."""
        import yaml, os
        config_path = os.path.join(
            os.path.dirname(__file__), '..', '..', 'config', 'wan_paths.yaml'
        )
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                cfg = yaml.safe_load(f)
            return cfg.get('paths', {})
        except FileNotFoundError:
            logger.warning('wan_paths.yaml not found, using empty profile')
            return {}

    # ─────────────────────────────────────────
    # Steer operations
    # ─────────────────────────────────────────

    def steer_traffic(self, from_site: str, to_site: str, path_name: str) -> bool:
        """
        Chuyển traffic từ from_site → to_site qua path_name.

        Implementation:
          1. Tính via_ip từ path subnet + to_site octet
          2. Xóa route cũ
          3. Cài route mới

        Trả về: True nếu thành công.
        """
        path_name = normalize_path_name(path_name)

        if from_site not in self.gws:
            logger.error(f'Unknown site: {from_site}')
            return False

        gw = self.gws[from_site]
        dst_subnet = SITE_DESTINATIONS.get(to_site)
        if not dst_subnet:
            logger.error(f'Unknown destination site: {to_site}')
            return False

        via_ip = self._get_via_ip(to_site, path_name)
        if not via_ip:
            logger.error(f'Cannot resolve via IP for {to_site} on path {path_name}')
            return False

        # Xóa route cũ
        self._gw_cmd(from_site, f'ip route del {dst_subnet} 2>/dev/null')

        # Cài route mới
        result = self._gw_cmd(from_site, f'ip route add {dst_subnet} via {via_ip} 2>&1')
        if 'Error' in result or 'error' in result:
            # Thử replace nếu route đã tồn tại
            self._gw_cmd(from_site, f'ip route replace {dst_subnet} via {via_ip} 2>/dev/null')

        old_path = self.current_paths.get((from_site, to_site), 'N/A')
        self.current_paths[(from_site, to_site)] = path_name

        event = {
            'timestamp':  time.time(),
            'from_site':  from_site,
            'to_site':    to_site,
            'old_path':   old_path,
            'new_path':   path_name,
            'via_ip':     via_ip,
        }
        self._history.append(event)
        if len(self._history) > 500:
            self._history.pop(0)

        if old_path != path_name:
            logger.info(
                f'[Steerer] {from_site}→{to_site}: '
                f'{old_path} → {path_name} (via {via_ip})'
            )

        return True

    def _ensure_path_table_route(
        self,
        from_site: str,
        dst_subnet: str,
        via_ip: str,
        table_id: int,
    ):
        """Cài/cập nhật route trong bảng định tuyến riêng cho WAN path."""
        res = self._gw_cmd(from_site, f'ip route replace {dst_subnet} via {via_ip} table {table_id} 2>&1')
        if 'Error' in res or 'error' in res:
            self._gw_cmd(from_site, f'ip route del {dst_subnet} table {table_id} 2>/dev/null')
            self._gw_cmd(from_site, f'ip route add {dst_subnet} via {via_ip} table {table_id} 2>/dev/null')

    def _ensure_dscp_fwmark_rules(self, from_site: str):
        """
        Cài iptables mangle PREROUTING/OUTPUT ánh xạ DSCP -> fwmark (idempotent).
        Đảm bảo `ip rule fwmark` khớp cả gói đi qua GW lẫn gói sinh trực tiếp từ GW.
        """
        if from_site in self._pbr_dscp_marks_ready:
            return
        for rule_cfg in PBR_FLOW_FWMARK_RULES.values():
            mark = rule_cfg['fwmark']
            for dscp in rule_cfg['dscps']:
                for chain in ('PREROUTING', 'OUTPUT'):
                    self._gw_cmd(
                        from_site,
                        f'iptables -t mangle -C {chain} -m dscp --dscp {dscp} -j MARK --set-mark {mark} 2>/dev/null || '
                        f'iptables -t mangle -A {chain} -m dscp --dscp {dscp} -j MARK --set-mark {mark} 2>/dev/null',
                    )
        self._pbr_dscp_marks_ready.add(from_site)

    def _ensure_all_path_tables(self, from_site: str, to_site: str, dst_subnet: str):
        """Đảm bảo đủ bảng 101 (MPLS), 102 (FIVEG), 103 (INET) để kiểm tra & failover nhanh."""
        for p_name, tbl_id in PATH_ROUTING_TABLES.items():
            v_ip = self._get_via_ip(to_site, p_name)
            if v_ip:
                self._ensure_path_table_route(from_site, dst_subnet, v_ip, tbl_id)

    def steer_by_dscp(
        self,
        from_site: str,
        to_site: str,
        flow_type: str,
        path_name: str,
    ) -> bool:
        """
        Policy-Based Routing (PBR) theo DSCP:
          - Cập nhật route cho path trong bảng riêng `PATH_ROUTING_TABLES[path_name]`.
          - Ánh xạ DSCP -> fwmark qua `iptables -t mangle` và gắn `ip rule fwmark`
            cho `real_time` (VoIP RTP/SIP, DB -> mark 10) và `elastic` (Web AF11 -> mark 20).
          - Với `elastic`/`unknown`, gắn thêm `ip rule to <dst_subnet> pref 200` + cập nhật
            bảng `main` để lưu lượng Best-Effort (DSCP 0) tự động đi theo đường offload
            (ưu tiên trước route OSPF /24 trong `main`) trong khi VoIP giữ ở đường ưu tiên.
        """
        path_name = normalize_path_name(path_name)

        if from_site not in self.gws:
            logger.error(f'Unknown site: {from_site}')
            return False

        dst_subnet = SITE_DESTINATIONS.get(to_site)
        if not dst_subnet:
            logger.error(f'Unknown destination site: {to_site}')
            return False

        via_ip = self._get_via_ip(to_site, path_name)
        if not via_ip:
            logger.error(f'Cannot resolve via IP for {to_site} on path {path_name}')
            return False

        table_id = PATH_ROUTING_TABLES.get(path_name)
        if table_id is None:
            logger.error(f'No routing table configured for path {path_name}')
            return False

        self._ensure_all_path_tables(from_site, to_site, dst_subnet)
        self._ensure_path_table_route(from_site, dst_subnet, via_ip, table_id)
        self._ensure_dscp_fwmark_rules(from_site)

        fw_cfg = PBR_FLOW_FWMARK_RULES.get(flow_type)
        if fw_cfg:
            mark = fw_cfg['fwmark']
            pref = fw_cfg['pref']
            self._gw_cmd(from_site, f'ip rule del fwmark {mark} pref {pref} 2>/dev/null')
            self._gw_cmd(from_site, f'ip rule add fwmark {mark} table {table_id} pref {pref} 2>/dev/null')

        if flow_type in ('elastic', 'unknown'):
            # Rule ưu tiên trước bảng `main` để không bị route OSPF /24 trong `main` ghi đè route /16
            self._gw_cmd(from_site, f'ip rule del to {dst_subnet} pref 200 2>/dev/null')
            self._gw_cmd(from_site, f'ip rule add to {dst_subnet} table {table_id} pref 200 2>/dev/null')
            res = self._gw_cmd(from_site, f'ip route replace {dst_subnet} via {via_ip} 2>&1')
            if 'Error' in res or 'error' in res:
                self._gw_cmd(from_site, f'ip route del {dst_subnet} 2>/dev/null')
                self._gw_cmd(from_site, f'ip route add {dst_subnet} via {via_ip} 2>/dev/null')

        old_path = self.current_pbr_paths.get((from_site, to_site, flow_type), 'N/A')
        self.current_pbr_paths[(from_site, to_site, flow_type)] = path_name
        if flow_type == 'real_time' or (from_site, to_site) not in self.current_paths:
            self.current_paths[(from_site, to_site)] = path_name

        event = {
            'timestamp':  time.time(),
            'mode':       'pbr',
            'flow_type':  flow_type,
            'from_site':  from_site,
            'to_site':    to_site,
            'old_path':   old_path,
            'new_path':   path_name,
            'via_ip':     via_ip,
            'table_id':   table_id,
        }
        self._history.append(event)
        if len(self._history) > 500:
            self._history.pop(0)

        if old_path != path_name:
            logger.info(
                f'[Steerer-PBR] {from_site}→{to_site} [{flow_type}]: '
                f'{old_path} → {path_name} (table={table_id}, via {via_ip})'
            )

        return True

    def steer_pbr_all(
        self,
        class_paths: dict,
        src_sites: list = None,
        dst_site: str = 'DC',
    ) -> dict:
        """Áp dụng DSCP PBR cho tất cả src_sites theo map {flow_type: path_name}."""
        if src_sites is None:
            src_sites = [s for s in self.gws if s != dst_site]

        results = {}
        for from_site in src_sites:
            for flow_type, path_name in class_paths.items():
                if path_name:
                    results[(from_site, dst_site, flow_type)] = self.steer_by_dscp(
                        from_site, dst_site, flow_type, path_name
                    )
        return results

    def steer_all_to_path(self, path_name: str,
                           src_sites: list = None,
                           dst_site: str = 'DC') -> dict:
        """
        Chuyển tất cả src_sites → dst_site qua path_name.
        Trả về: {(from, to): success_bool}
        """
        if src_sites is None:
            src_sites = [s for s in self.gws if s != dst_site]

        results = {}
        for from_site in src_sites:
            ok = self.steer_traffic(from_site, dst_site, path_name)
            results[(from_site, dst_site)] = ok

        return results

    def apply_decisions(self, decisions: dict) -> dict:
        """
        Áp dụng dict quyết định: {(from, to): path_name}.
        Trả về: {(from, to): success_bool}
        """
        results = {}
        for (from_site, to_site), path_name in decisions.items():
            if path_name:
                results[(from_site, to_site)] = self.steer_traffic(
                    from_site, to_site, path_name
                )
        return results

    def get_current_paths(self) -> dict:
        """Trả về routing state hiện tại."""
        return dict(self.current_paths)

    def get_history(self, limit: int = 50) -> list:
        """Lấy steering history."""
        return list(self._history[-limit:])

    # ─────────────────────────────────────────
    # Helpers
    # ─────────────────────────────────────────

    def _get_via_ip(self, to_site: str, path_name: str) -> Optional[str]:
        """
        Tính via_ip: IP của to_site GW trên WAN path.
        VD: DC trên MPLS = 172.16.10.4
        """
        profile = self.wan_profile.get(normalize_path_name(path_name), {})
        subnet  = profile.get('subnet')
        if not subnet:
            return None

        # site_octets từ wan_paths.yaml
        import yaml, os
        config_path = os.path.join(
            os.path.dirname(__file__), '..', '..', 'config', 'wan_paths.yaml'
        )
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                cfg = yaml.safe_load(f)
            octet = cfg.get('site_octets', {}).get(to_site, 4)
        except Exception:
            octets = {'BL': 1, 'NT': 2, 'HCM': 3, 'DC': 4}
            octet  = octets.get(to_site, 4)

        return f'{subnet}.{octet}'

    def verify_route(self, from_site: str, dst_subnet: str) -> Optional[str]:
        """
        Xác minh route hiện tại của from_site đến dst_subnet.
        Trả về via_ip string hoặc None.
        """
        gw = self.gws.get(from_site)
        if not gw:
            return None

        result = gw.cmd(f'ip route get {dst_subnet.split("/")[0]} 2>/dev/null')
        # Parse "via X.X.X.X"
        import re
        match = re.search(r'via (\d+\.\d+\.\d+\.\d+)', result)
        return match.group(1) if match else None

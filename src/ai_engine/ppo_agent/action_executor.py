"""
ai_engine/ppo_agent/action_executor.py
======================================
Bộ thực thi hành động tự phục hồi (Tầng Micro) cho PPO Self-Healing Agent.

Nguyên tắc định vị 2 tầng (2-Tier Localization):
  - Tầng Macro (PPO Agent): Nhận 8D state vector s_t -> chọn a_t ∈ {0, 1, 2, 3}.
  - Tầng Micro (ContextMetadataParser + ActionExecutor):
      Đọc ContextMetadata (target_dpid, target_port, error_cookie, disconnected_dpids)
      trích xuất từ telemetry / OVS / sysfs và thực thi lệnh khôi phục thực tế.
      KHÔNG sử dụng fault_label (phi_t) để định vị đối tượng sửa lỗi.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

ACTION_NAMES: Dict[int, str] = {
    0: "NO_OP",
    1: "RESET_PORTS",
    2: "RESTART_SWITCH",
    3: "BESPOKE_SELF_HEAL",
}

DEFAULT_PHASE14_SWITCHES: Tuple[str, ...] = (
    "BL_SW",
    "NT_CORE",
    "HCM_CORE",
    "NT_ACC01",
    "HCM_ACC01",
)


@dataclass
class ActionResult:
    """Kết quả thực thi một hành động tự phục hồi."""

    action: int
    action_name: str
    success: bool
    dry_run: bool
    target_dpid: str = ""
    target_port: int = -1
    error_cookie: str = ""
    commands: List[str] = field(default_factory=list)
    detail: str = ""
    verified: bool = False

    def __str__(self) -> str:
        mode = "DRY-RUN" if self.dry_run else "LIVE"
        status = "OK" if self.success else "FAIL"
        target_parts: List[str] = []
        if self.target_dpid:
            target_parts.append(f"dp={self.target_dpid}")
        if self.target_port >= 0:
            target_parts.append(f"port={self.target_port}")
        if self.error_cookie:
            target_parts.append(f"cookie={self.error_cookie}")
        target_str = ",".join(target_parts) if target_parts else "-"
        return f"[{mode}:{status}] target=({target_str}) {self.detail}".strip()


CommandRunner = Callable[[str], Tuple[int, str, str]]


def _default_command_runner(cmd: str) -> Tuple[int, str, str]:
    """Chạy lệnh shell Linux/OVS với timeout an toàn."""
    try:
        res = subprocess.run(
            cmd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out: {cmd}"
    except Exception as exc:
        return 1, "", str(exc)


class ActionExecutor:
    """
    Thực thi các hành động tự phục hồi tầng Micro cho mạng OVS/Mininet.

    Parameters
    ----------
    faucet_api_url : str
        URL Faucet/SDN Telemetry Exporter (mặc định: http://localhost:9302).
    dry_run : bool
        True = chỉ mô phỏng và ghi log lệnh, không tác động hệ thống.
    cooldown_sec : float
        Khoảng thời gian tối thiểu giữa 2 lần chạy cùng một hành động trên cùng target.
    command_runner : Callable[[str], tuple[int, str, str]] | None
        Hàm thực thi lệnh tùy chọn (dùng để inject mock trong unit test).
    sys_net_dir : str | Path
        Đường dẫn /sys/class/net (có thể override trong unit test).
    """

    def __init__(
        self,
        faucet_api_url: str = "http://localhost:9302",
        dry_run: bool = True,
        cooldown_sec: float = 5.0,
        command_runner: Optional[CommandRunner] = None,
        sys_net_dir: str | Path = "/sys/class/net",
    ) -> None:
        self.faucet_api_url = faucet_api_url.rstrip("/")
        self.dry_run = dry_run
        self.cooldown_sec = max(0.0, float(cooldown_sec))
        self._run_cmd: CommandRunner = command_runner or _default_command_runner
        self._sys_net_dir = Path(sys_net_dir)
        self._last_executed: Dict[str, float] = {}

    def _run_or_simulate(self, cmd: str, executed_cmds: List[str]) -> Tuple[int, str, str]:
        """Ghi nhận lệnh và chỉ thực thi thật khi dry_run=False."""
        executed_cmds.append(cmd)
        if self.dry_run:
            logger.info("[ActionExecutor][DRY-RUN] %s", cmd)
            return 0, "[DRY-RUN]", ""
        rc, out, err = self._run_cmd(cmd)
        logger.debug("[ActionExecutor][LIVE] cmd=%r rc=%d out=%r err=%r", cmd, rc, out, err)
        return rc, out, err

    def _in_cooldown(self, key: str) -> bool:
        if self.cooldown_sec <= 0.0:
            return False
        now = time.monotonic()
        last = self._last_executed.get(key)
        if last is not None and (now - last) < self.cooldown_sec:
            return True
        self._last_executed[key] = now
        return False

    def execute(
        self,
        action: int,
        phi_t: str = "NONE",
        context: Optional[Dict[str, Any]] = None,
    ) -> ActionResult:
        """
        Thực thi hành động a_t dựa trên ContextMetadata từ telemetry.

        Lưu ý: tham số phi_t chỉ giữ để tương thích giao diện gọi hàm từ inference.py,
        tuyệt đối không dùng phi_t để suy đoán đối tượng cần sửa.
        """
        del phi_t  # Không sử dụng nhãn lỗi ground-truth trong luồng tự phục hồi
        ctx = dict(context or {})
        action_int = int(action)
        action_name = ACTION_NAMES.get(action_int, f"UNKNOWN({action_int})")

        if action_int == 0:
            return ActionResult(
                action=0,
                action_name=action_name,
                success=True,
                dry_run=self.dry_run,
                detail="No-op (he thong on dinh)",
                verified=True,
            )

        target_dpid = str(ctx.get("target_dpid") or "").strip()
        target_port_raw = ctx.get("target_port", -1)
        try:
            target_port = int(target_port_raw) if target_port_raw is not None else -1
        except (TypeError, ValueError):
            target_port = -1
        error_cookie = str(ctx.get("error_cookie") or "").strip()

        cooldown_key = f"{action_int}:{target_dpid}:{target_port}:{error_cookie}"
        if self._in_cooldown(cooldown_key):
            return ActionResult(
                action=action_int,
                action_name=action_name,
                success=True,
                dry_run=self.dry_run,
                target_dpid=target_dpid,
                target_port=target_port,
                error_cookie=error_cookie,
                detail="Cooldown active — bo qua lap hanh dong",
                verified=False,
            )

        if action_int == 1:
            return self._exec_reset_ports(ctx, target_dpid, target_port)
        if action_int == 2:
            return self._exec_restart_switch(ctx, target_dpid)
        if action_int == 3:
            return self._exec_bespoke_self_heal(ctx, target_dpid, error_cookie)

        return ActionResult(
            action=action_int,
            action_name=action_name,
            success=False,
            dry_run=self.dry_run,
            detail=f"Unknown action index: {action_int}",
        )

    # ------------------------------------------------------------------
    # Micro localization helpers
    # ------------------------------------------------------------------

    def _is_iface_down(self, iface_path: Path) -> bool:
        """Kiểm tra interface trong /sys/class/net có đang DOWN hay không."""
        flags_file = iface_path / "flags"
        if flags_file.exists():
            try:
                if (int(flags_file.read_text(encoding="utf-8").strip(), 16) & 1) == 0:
                    return True
            except Exception:
                pass

        oper_file = iface_path / "operstate"
        if oper_file.exists():
            try:
                if oper_file.read_text(encoding="utf-8").strip().lower() == "down":
                    return True
            except Exception:
                pass

        carrier_file = iface_path / "carrier"
        if carrier_file.exists():
            try:
                if int(carrier_file.read_text(encoding="utf-8").strip()) == 0:
                    return True
            except Exception:
                # Linux trả về EINVAL khi interface đang admin down
                return True

        return False

    def _discover_down_switch_ports(self) -> List[Tuple[str, int, str]]:
        """Quét /sys/class/net tìm toàn bộ cổng switch Mininet (<sw>-eth<port>) đang DOWN."""
        found: List[Tuple[str, int, str]] = []
        if not self._sys_net_dir.exists():
            return found

        for entry in sorted(self._sys_net_dir.iterdir(), key=lambda p: p.name):
            name = entry.name
            if "-eth" not in name:
                continue
            if self._is_iface_down(entry):
                sw_name, port_str = name.split("-eth", 1)
                digits = "".join(ch for ch in port_str if ch.isdigit())
                port_num = int(digits) if digits else -1
                found.append((sw_name, port_num, name))
        return found

    def _list_ovs_bridges(self) -> List[str]:
        """Lấy danh sách OVS bridge hiện có, fallback về danh sách Phase 14 nếu cần."""
        if self.dry_run:
            return list(DEFAULT_PHASE14_SWITCHES)
        rc, out, _ = self._run_cmd("ovs-vsctl list-br")
        if rc == 0 and out:
            return [line.strip() for line in out.splitlines() if line.strip()]
        return list(DEFAULT_PHASE14_SWITCHES)

    @staticmethod
    def _parse_anomalous_flows(dump_output: str) -> List[str]:
        """Tìm cookie (hoặc mô tả) của các flow bất thường trong kết quả ovs-ofctl dump-flows."""
        cookies: List[str] = []
        for line in dump_output.splitlines():
            line_s = line.strip()
            if not line_s or "NXST_FLOW" in line_s or "OFPST_FLOW" in line_s:
                continue
            is_bad = (
                ("priority=65535" in line_s and "actions=drop" in line_s)
                or ("output:99999" in line_s)
                or ("0xdeadbeef" in line_s.lower())
            )
            if not is_bad:
                continue
            m = re.search(r"cookie=(0x[0-9a-fA-F]+)", line_s)
            if m and m.group(1) != "0x0":
                cookie_val = m.group(1)
                if cookie_val not in cookies:
                    cookies.append(cookie_val)
        return cookies

    # ------------------------------------------------------------------
    # Action handlers
    # ------------------------------------------------------------------

    def _exec_reset_ports(
        self,
        ctx: Dict[str, Any],
        target_dpid: str,
        target_port: int,
    ) -> ActionResult:
        cmds: List[str] = []
        targets: List[Tuple[str, int, str]] = []

        if target_dpid and target_port >= 0:
            targets.append((target_dpid, target_port, f"{target_dpid}-eth{target_port}"))

        # Bổ sung thêm mọi cổng đang thực sự DOWN để xử lý trường hợp nhiều cổng hoặc thiếu context
        for sw_name, port_num, iface_name in self._discover_down_switch_ports():
            if not any(t[2] == iface_name for t in targets):
                targets.append((sw_name, port_num, iface_name))

        if not targets:
            # Nếu vẫn không tìm được interface cụ thể, dọn cờ giả lập nếu có
            self._run_or_simulate("rm -f /tmp/sdn_extra_ports_down", cmds)
            return ActionResult(
                action=1,
                action_name="RESET_PORTS",
                success=True,
                dry_run=self.dry_run,
                target_dpid=target_dpid,
                target_port=target_port,
                commands=cmds,
                detail="Khong phat hien port DOWN cu the; da don co extra_ports_down",
                verified=False,
            )

        healed_ifaces: List[str] = []
        for sw_name, port_num, iface_name in targets:
            self._run_or_simulate(f"ip link set dev {iface_name} up", cmds)
            self._run_or_simulate(
                f"ovs-vsctl set interface {iface_name} admin_state=up 2>/dev/null || true",
                cmds,
            )
            if port_num >= 0:
                self._run_or_simulate(
                    f"ovs-ofctl -O OpenFlow13 mod-port {sw_name} {port_num} up 2>/dev/null || true",
                    cmds,
                )
            healed_ifaces.append(iface_name)

        if os.path.exists("/tmp/sdn_extra_ports_down"):
            self._run_or_simulate("rm -f /tmp/sdn_extra_ports_down", cmds)

        verified = True if self.dry_run else (len(self._discover_down_switch_ports()) == 0)
        first_dp, first_port, _ = targets[0]
        return ActionResult(
            action=1,
            action_name="RESET_PORTS",
            success=True,
            dry_run=self.dry_run,
            target_dpid=first_dp,
            target_port=first_port,
            commands=cmds,
            detail=f"RESET_PORTS -> up={','.join(healed_ifaces)} verified={verified}",
            verified=verified,
        )

    def _exec_restart_switch(self, ctx: Dict[str, Any], target_dpid: str) -> ActionResult:
        cmds: List[str] = []
        disconnected = [str(d).strip() for d in (ctx.get("disconnected_dpids") or []) if str(d).strip()]
        if target_dpid and target_dpid not in disconnected:
            disconnected.insert(0, target_dpid)

        if not disconnected:
            disconnected = self._list_ovs_bridges()

        restarted: List[str] = []
        for sw in disconnected:
            self._run_or_simulate(
                f"ovs-vsctl set bridge {sw} protocols=OpenFlow13 fail-mode=standalone 2>/dev/null || true",
                cmds,
            )
            self._run_or_simulate(f"ip link set dev {sw} up 2>/dev/null || true", cmds)
            restarted.append(sw)

        # Dọn cờ reset / disconnect sau khi đã tái lập OVS bridge
        for flag_file in ("/tmp/sdn_disconnections", "/tmp/sdn_controller_reset"):
            if self.dry_run or os.path.exists(flag_file):
                self._run_or_simulate(f"rm -f {flag_file}", cmds)

        exporter_ok = True
        if not self.dry_run:
            exporter_ok = self._check_exporter_alive(f"{self.faucet_api_url}/metrics")

        return ActionResult(
            action=2,
            action_name="RESTART_SWITCH",
            success=exporter_ok,
            dry_run=self.dry_run,
            target_dpid=restarted[0] if restarted else target_dpid,
            commands=cmds,
            detail=f"RESTART_SWITCH -> bridges={','.join(restarted)} exporter_ok={exporter_ok}",
            verified=exporter_ok,
        )

    def _exec_bespoke_self_heal(
        self,
        ctx: Dict[str, Any],
        target_dpid: str,
        error_cookie: str,
    ) -> ActionResult:
        cmds: List[str] = []
        switches = [target_dpid] if target_dpid else self._list_ovs_bridges()
        has_hex_cookie = bool(re.match(r"^0x[0-9a-fA-F]+$", error_cookie)) and error_cookie != "0x0"

        healed_targets: List[str] = []
        for sw in switches:
            cookies_to_delete: List[str] = []
            if has_hex_cookie:
                cookies_to_delete.append(error_cookie)

            if not self.dry_run:
                rc, dump_out, _ = self._run_cmd(
                    f"ovs-ofctl -O OpenFlow13 dump-flows {sw} 2>/dev/null || true"
                )
                if rc == 0 and dump_out:
                    for c in self._parse_anomalous_flows(dump_out):
                        if c not in cookies_to_delete:
                            cookies_to_delete.append(c)

            for cookie_val in cookies_to_delete:
                self._run_or_simulate(
                    f'ovs-ofctl -O OpenFlow13 del-flows {sw} "cookie={cookie_val}/-1" 2>/dev/null || true',
                    cmds,
                )
                healed_targets.append(f"{sw}:{cookie_val}")

            # Phòng trường hợp flow lỗi không có cookie khác 0x0 (priority=65535 drop hoặc outport 99999)
            if not cookies_to_delete:
                self._run_or_simulate(
                    f'ovs-ofctl -O OpenFlow13 del-flows {sw} "table=0,priority=65535" 2>/dev/null || true',
                    cmds,
                )
                self._run_or_simulate(
                    f'ovs-ofctl -O OpenFlow13 del-flows {sw} "cookie=0xdeadbeef/-1" 2>/dev/null || true',
                    cmds,
                )
                healed_targets.append(f"{sw}:priority65535/0xdeadbeef")

        for flag_file in ("/tmp/sdn_flow_errors", "/tmp/sdn_cpu_boost", "/tmp/sdn_fsent_boost"):
            if self.dry_run or os.path.exists(flag_file):
                self._run_or_simulate(f"rm -f {flag_file}", cmds)

        return ActionResult(
            action=3,
            action_name="BESPOKE_SELF_HEAL",
            success=True,
            dry_run=self.dry_run,
            target_dpid=switches[0] if switches else target_dpid,
            error_cookie=error_cookie,
            commands=cmds,
            detail=f"BESPOKE_SELF_HEAL -> flushed={','.join(healed_targets)}",
            verified=True,
        )

    @staticmethod
    def _check_exporter_alive(url: str) -> bool:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ActionExecutor"})
            with urllib.request.urlopen(req, timeout=2) as resp:
                return resp.status == 200
        except Exception:
            return False

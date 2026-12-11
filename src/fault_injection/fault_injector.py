"""
fault_injection/fault_injector.py
API chung & Framework điều phối tiêm lỗi có kiểm soát cho mạng SDN/SD-WAN.
Triển khai TIẾN TRÌNH 1: FAULT & CONGESTION INJECTOR theo nghiên cứu của Makiyah et al. (2026):
  1. Tiêm ngẫu nhiên 4 kịch bản lỗi:
     - LINK_FAULT / TRUNK_DOWN
     - PORT_FAULT
     - FLOW_ERROR
     - FAUCET_RELOAD
  2. Tạo lưu lượng tắc nghẽn (UDP Flood Congestion) giữa các host bằng iperf/iperf3
  3. Ghi nhật ký sự cố tức thì (fault_log) với định dạng chuẩn:
     *** [Timestamp ISO-8601] [Loại Lỗi] [Tên Giao diện / Switch / Tiến trình]
"""

from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
import random
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, Union

# Đảm bảo import được package fault_injection khi chạy trực tiếp file script
_SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

logger = logging.getLogger("fault_injector")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s]: %(message)s",
)


@dataclass
class FaultEventLog:
    """Cấu trúc ghi nhật ký sự cố có mốc thời gian chuẩn ISO-8601."""
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )
    scenario_id: str = ""
    scenario_name: str = ""
    category: str = ""
    event_type: str = "INJECT"   # INJECT | RECOVER | FAILED
    target_devices: List[str] = field(default_factory=list)
    target_interfaces: List[str] = field(default_factory=list)
    duration_sec: float = 0.0
    details: Dict[str, Any] = field(default_factory=dict)
    status: str = "SUCCESS"      # SUCCESS | FAILED | DRY_RUN

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


class BaseFaultScenario(ABC):
    """
    Lớp cơ sở trừu tượng cho tất cả các kịch bản tiêm lỗi.
    """

    scenario_id: str = "F00"
    name: str = "Base Scenario"
    category: str = "GENERAL"  # LINK_FAULT, PORT_FAULT, FLOW_ERROR, FAUCET_RELOAD, etc.
    description: str = "Mô tả kịch bản tiêm lỗi"
    default_duration: float = 30.0
    target_devices: List[str] = []
    target_interfaces: List[str] = []

    def __init__(self, duration: Optional[float] = None, dry_run: bool = False):
        self.duration = duration if duration is not None else self.default_duration
        self.dry_run = dry_run
        self.is_active = False
        self.start_time: Optional[float] = None
        self.end_time: Optional[float] = None

    def execute_command(self, cmd: Union[str, List[str]], node: Any = None) -> tuple[int, str, str]:
        """
        Thực thi lệnh shell hoặc lệnh trên Mininet node.
        Hỗ trợ dry_run an toàn khi chạy trên máy test không có môi trường Linux Mininet.
        """
        cmd_str = cmd if isinstance(cmd, str) else " ".join(cmd)
        if self.dry_run:
            logger.info(f"[DRY-RUN] Executing on node={node}: {cmd_str}")
            return 0, "[DRY-RUN OK]", ""

        if node is not None and hasattr(node, "cmd"):
            logger.debug(f"[NODE {node.name}] cmd: {cmd_str}")
            out = node.cmd(cmd_str)
            return 0, out, ""
        else:
            logger.debug(f"[HOST SHELL] cmd: {cmd_str}")
            cmd_to_run = cmd_str
            if hasattr(os, "geteuid") and os.geteuid() != 0 and not cmd_str.startswith("sudo"):
                cmd_to_run = f"sudo -n {cmd_str}"

            res = subprocess.run(cmd_to_run, shell=True, capture_output=True, text=True)
            if res.returncode != 0 and cmd_to_run != cmd_str:
                res = subprocess.run(cmd_str, shell=True, capture_output=True, text=True)

            return res.returncode, res.stdout, res.stderr

    @abstractmethod
    def inject(self, net: Any = None) -> bool:
        """Thực hiện gây lỗi trên mạng. Trả về True nếu thành công."""
        pass

    @abstractmethod
    def recover(self, net: Any = None) -> bool:
        """Khôi phục mạng về trạng thái bình thường. Trả về True nếu thành công."""
        pass

    def run(self, net: Any = None, duration: Optional[float] = None) -> bool:
        """Chạy trọn gói: Inject -> Giữ thời gian -> Recover."""
        dur = duration if duration is not None else self.duration
        logger.info(f"=== Bắt đầu kịch bản [{self.scenario_id}] {self.name} (Thời lượng: {dur}s) ===")
        inject_ok = self.inject(net)
        if not inject_ok:
            logger.error(f"[{self.scenario_id}] Tiêm lỗi thất bại!")
            return False

        self.is_active = True
        self.start_time = time.time()
        try:
            logger.info(f"[{self.scenario_id}] Đang duy trì trạng thái lỗi trong {dur}s...")
            time.sleep(dur)
        except KeyboardInterrupt:
            logger.warning(f"[{self.scenario_id}] Bị ngắt bởi người dùng, đang tiến hành phục hồi khẩn cấp...")
        finally:
            logger.info(f"[{self.scenario_id}] Đang khôi phục hệ thống...")
            recover_ok = self.recover(net)
            self.is_active = False
            self.end_time = time.time()
            if recover_ok:
                logger.info(f"=== Hoàn tất kịch bản [{self.scenario_id}] {self.name} thành công ===")
            else:
                logger.error(f"[{self.scenario_id}] Khôi phục lỗi thất bại! Cần can thiệp thủ công.")
        return recover_ok


class FaultInjector:
    """
    Bộ điều phối tập trung các kịch bản tiêm lỗi & tắc nghẽn (Tiến trình 1).
    Ghi nhật ký tức thì ra tệp fault_log theo định dạng chuẩn của Makiyah et al. (2026).
    """

    def __init__(
        self,
        net: Any = None,
        log_file: Optional[Union[str, Path]] = None,
        dry_run: bool = False,
    ):
        self.net = net
        self.dry_run = dry_run

        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        log_dir = os.path.join(base_dir, "data", "logs")
        os.makedirs(log_dir, exist_ok=True)

        if log_file is None:
            self.raw_log_file = os.path.join(log_dir, "fault_log")
            self.txt_log_file = os.path.join(log_dir, "fault_log.txt")
            self.json_log_file = os.path.join(log_dir, "fault_log.json")
        else:
            p = Path(log_file)
            self.raw_log_file = str(p.with_suffix(""))
            self.txt_log_file = str(p.with_suffix(".txt"))
            self.json_log_file = str(p.with_suffix(".json"))

        self.registered_scenarios: Dict[str, Type[BaseFaultScenario]] = {}
        self.active_scenarios: Dict[str, BaseFaultScenario] = {}
        self.is_congestion_active = False

    def register(self, scenario_cls: Type[BaseFaultScenario], alias: Optional[str] = None):
        """Đăng ký một lớp kịch bản lỗi vào bộ điều phối."""
        key = (alias if alias else scenario_cls.scenario_id).upper()
        self.registered_scenarios[key] = scenario_cls
        logger.debug(f"Đã đăng ký kịch bản: {key} - {scenario_cls.name}")

    def log_event(self, event: FaultEventLog):
        """
        Ghi nhận log sự cố tức thì (fault_log).
        Định dạng chuẩn Makiyah et al. (2026):
          *** [Timestamp ISO-8601] [Loại Lỗi] [Tên Giao diện / Switch / Tiến trình]
          Ví dụ: *** 2025-06-22T09:17:09.120301 TRUNK_DOWN sw2-eth25<->sw3-eth24
        """
        # Xác định chuỗi Loại Lỗi
        cat = event.category.upper()
        if event.event_type == "INJECT":
            if cat == "LINK_FAULT":
                event_code = "TRUNK_DOWN"
            elif cat == "PORT_FAULT":
                event_code = "PORT_DOWN"
            elif cat == "FLOW_ERROR":
                event_code = "FLOW_ERROR"
            elif cat == "FAUCET_RELOAD":
                event_code = "FAUCET_RELOAD"
            elif cat == "UDP_FLOOD":
                event_code = "UDP_FLOOD"
            elif cat in ("SOFT_WARNING", "ROUTING_FAULT", "WAN_DEGRADATION"):
                event_code = "SOFT_WARNING"
            elif cat in ("TEMP_WARNING", "QOS_DEGRADATION"):
                event_code = "TEMP_WARNING"
            else:
                event_code = cat
        else:  # RECOVER
            if cat == "LINK_FAULT":
                event_code = "TRUNK_UP"
            elif cat == "PORT_FAULT":
                event_code = "PORT_UP"
            elif cat == "FLOW_ERROR":
                event_code = "FLOW_RESTORE"
            elif cat in ("SOFT_WARNING", "TEMP_WARNING", "ROUTING_FAULT", "QOS_DEGRADATION"):
                event_code = "RECOVER"
            elif cat == "FAUCET_RELOAD":
                event_code = "RECOVER"
            elif cat == "UDP_FLOOD":
                event_code = "RECOVER"
            else:
                event_code = "RECOVER"

        # Xác định chuỗi Target
        if event.target_interfaces:
            if len(event.target_interfaces) >= 2:
                target_str = f"{event.target_interfaces[0]}<->{event.target_interfaces[1]}"
            else:
                target_str = event.target_interfaces[0]
        elif event.target_devices:
            if len(event.target_devices) >= 2:
                target_str = f"{event.target_devices[0]}<->{event.target_devices[1]}"
            else:
                target_str = event.target_devices[0]
        else:
            target_str = "system"

        formatted_line = f"*** {event.timestamp} {event_code} {target_str}\n"

        # Ghi đồng thời ra fault_log (không đuôi), fault_log.txt và fault_log.json
        try:
            for log_p in [self.raw_log_file, self.txt_log_file]:
                with open(log_p, "a", encoding="utf-8") as f:
                    f.write(formatted_line)
                    f.flush()

            with open(self.json_log_file, "a", encoding="utf-8") as f:
                f.write(event.to_json() + "\n")
                f.flush()

            logger.info(f"[FAULT_LOG] {formatted_line.strip()}")
        except Exception as e:
            logger.error(f"Không thể ghi log sự cố: {e}")

    def trigger_udp_flood(
        self,
        src: str = "BL_USER01",
        dst: str = "DC_WEB01",
        dst_ip: str = "10.100.10.11",
        bandwidth: str = "100M",
        duration: float = 20.0,
    ) -> bool:
        """
        Cơ chế tạo Lưu lượng Tắc nghẽn (UDP Flood Congestion):
        Khởi tạo đợt phát lưu lượng UDP flood dung lượng cao giữa các cặp host bằng iperf/iperf3.
        """
        logger.info(f"[CONGESTION] Khởi phát UDP flood: {src} -> {dst} ({bandwidth}, {duration}s)")
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()

        # (cmt phần code gây tăng lưu lượng trên các đường WAN)
        # if self.dry_run:
        #     logger.info(f"[DRY-RUN] iperf3 -c {dst_ip} -u -b {bandwidth} -t {duration}")
        # else:
        #     if self.net and hasattr(self.net, "get"):
        #         s_node = self.net.get(src)
        #         d_node = self.net.get(dst)
        #         if d_node and s_node:
        #             d_node.cmd("iperf3 -s -D 2>/dev/null || iperf -s -D 2>/dev/null || true")
        #             s_node.cmd(f"iperf3 -c {dst_ip} -u -b {bandwidth} -t {int(duration)} >/dev/null 2>&1 &")
        #     else:
        #         subprocess.run(
        #             f"iperf3 -c {dst_ip} -u -b {bandwidth} -t {int(duration)} >/dev/null 2>&1 &",
        #             shell=True,
        #         )
        logger.info(f"[CONGESTION] (Đã comment) Bỏ qua phát luồng UDP flood gây tăng lưu lượng WAN: {src} -> {dst}")

        self.is_congestion_active = True
        self.log_event(FaultEventLog(
            timestamp=ts,
            scenario_id="CONGESTION",
            scenario_name="UDP Flood Congestion",
            category="FLOW_ERROR",
            event_type="INJECT",
            target_devices=[src, dst],
            target_interfaces=[f"{src}->{dst}"],
            duration_sec=duration,
            status="SUCCESS",
        ))
        return True

    def stop_udp_flood(self):
        """Dừng lưu lượng tắc nghẽn và ghi log phục hồi."""
        if not self.is_congestion_active:
            return
        logger.info("[CONGESTION] Dừng lưu lượng UDP flood.")
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()

        if not self.dry_run:
            if self.net and hasattr(self.net, "get"):
                for hname in ["BL_USER01", "DC_WEB01", "BL_ADM01"]:
                    h = self.net.get(hname)
                    if h:
                        h.cmd("pkill -9 iperf3 2>/dev/null || pkill -9 iperf 2>/dev/null || true")
            else:
                subprocess.run("pkill -9 iperf3 2>/dev/null || pkill -9 iperf 2>/dev/null || true", shell=True)

        self.is_congestion_active = False
        self.log_event(FaultEventLog(
            timestamp=ts,
            scenario_id="CONGESTION",
            scenario_name="UDP Flood Congestion",
            category="FLOW_ERROR",
            event_type="RECOVER",
            target_devices=["all_hosts"],
            status="SUCCESS",
        ))

    def inject(self, scenario_id: str, duration: Optional[float] = None) -> bool:
        """Kích hoạt tiêm lỗi theo mã kịch bản."""
        sid = scenario_id.upper()
        if sid not in self.registered_scenarios:
            logger.error(f"Kịch bản '{sid}' chưa được đăng ký trong hệ thống!")
            return False

        scenario_cls = self.registered_scenarios[sid]
        instance = scenario_cls(duration=duration, dry_run=self.dry_run)

        ok = instance.inject(self.net)
        event = FaultEventLog(
            scenario_id=instance.scenario_id,
            scenario_name=instance.name,
            category=instance.category,
            event_type="INJECT",
            target_devices=instance.target_devices,
            target_interfaces=instance.target_interfaces,
            duration_sec=instance.duration,
            status="SUCCESS" if ok else "FAILED",
        )
        self.log_event(event)

        if ok:
            self.active_scenarios[sid] = instance
        return ok

    def recover(self, scenario_id: str) -> bool:
        """Khôi phục lỗi cho một kịch bản đang active hoặc theo ID."""
        sid = scenario_id.upper()
        instance = self.active_scenarios.get(sid)
        if instance is None:
            if sid in self.registered_scenarios:
                instance = self.registered_scenarios[sid](dry_run=self.dry_run)
            else:
                logger.error(f"Kịch bản '{sid}' không tồn tại!")
                return False

        ok = instance.recover(self.net)
        event = FaultEventLog(
            scenario_id=instance.scenario_id,
            scenario_name=instance.name,
            category=instance.category,
            event_type="RECOVER",
            target_devices=instance.target_devices,
            target_interfaces=instance.target_interfaces,
            duration_sec=instance.duration,
            status="SUCCESS" if ok else "FAILED",
        )
        self.log_event(event)

        if sid in self.active_scenarios:
            del self.active_scenarios[sid]
        return ok

    def run_scenario(self, scenario_id: str, duration: Optional[float] = None) -> bool:
        """Chạy trọn gói kịch bản (tiêm lỗi -> giữ thời gian -> phục hồi)."""
        sid = scenario_id.upper()
        if sid not in self.registered_scenarios:
            logger.error(f"Kịch bản '{sid}' không tồn tại!")
            return False

        scenario_cls = self.registered_scenarios[sid]
        instance = scenario_cls(duration=duration, dry_run=self.dry_run)
        dur = duration if duration is not None else instance.duration

        self.inject(sid, duration=dur)
        try:
            time.sleep(dur)
        except KeyboardInterrupt:
            logger.warning("Bị ngắt bởi người dùng, đang phục hồi...")
        finally:
            self.recover(sid)
        return True

    def recover_all(self):
        """Khôi phục tất cả các kịch bản đang active và dừng tắc nghẽn."""
        for sid in list(self.active_scenarios.keys()):
            self.recover(sid)
        self.stop_udp_flood()
        # Ghi log xác nhận hệ thống hoàn toàn bình thường (NONE)
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.log_event(FaultEventLog(
            timestamp=ts,
            scenario_id="NONE",
            scenario_name="Normal Network",
            category="NONE",
            event_type="RECOVER",
            target_devices=["all"],
            status="SUCCESS",
        ))

    def run_auto_injector(
        self,
        duration_per_fault: float = 20.0,
        normal_interval: float = 10.0,
        max_cycles: Optional[int] = None,
        with_congestion: bool = True,
        scenarios_mode: str = "all",
    ):
        """
        Vận hành TIẾN TRÌNH 1: FAULT & CONGESTION INJECTOR độc lập và tự động.
        Tiêm ngẫu nhiên:
          - Mặc định ("all"): Đủ 6 loại sự cố (LINK_FAULT, PORT_FAULT, FLOW_ERROR,
            FAUCET_RELOAD, SOFT_WARNING, TEMP_WARNING) + NONE tạo thành 7 nhãn.
          - Chế độ "core": 4 loại sự cố cốt lõi + NONE tạo thành 5 nhãn.
        Tạo lưu lượng tắc nghẽn: iperf UDP Flood giữa các host.
        Ghi nhật ký fault_log liên tục cho Tiến trình 2 cào dữ liệu.
        """
        if scenarios_mode == "core":
            fault_pool = ["LINK_FAULT", "PORT_FAULT", "FLOW_ERROR", "FAUCET_RELOAD"]
        else:
            fault_pool = [
                "LINK_FAULT",
                "PORT_FAULT",
                "FLOW_ERROR",
                "FAUCET_RELOAD",
                "SOFT_WARNING",
                "TEMP_WARNING",
            ]

        banner = (
            f"\n=======================================================\n"
            f" [TIẾN TRÌNH 1: AUTOMATED FAULT & CONGESTION INJECTOR]\n"
            f"  - Danh mục sự cố ({len(fault_pool)} loại): {', '.join(fault_pool)}\n"
            f"  - Tổng số nhãn sinh ra: {len(fault_pool) + 1} nhãn (kèm NONE)\n"
            f"  - UDP Flood Congestion: {with_congestion}\n"
            f"  - Thời lượng lỗi: {duration_per_fault}s | Khoảng nghỉ: {normal_interval}s\n"
            f"  - Tệp nhật ký: {self.raw_log_file}\n"
            f"=======================================================\n"
        )
        print(banner, flush=True)

        cycle = 0
        try:
            # Khởi tạo mạng ở trạng thái bình thường ban đầu
            self.recover_all()
            time.sleep(2.0)

            while True:
                cycle += 1
                fault_to_inject = random.choice(fault_pool)
                do_flood = with_congestion and random.random() < 0.6

                logger.info(
                    f"\n>>> [CHU KỲ {cycle:04d}] Tiêm lỗi ngẫu nhiên: {fault_to_inject} "
                    f"(UDP Flood: {do_flood}) trong {duration_per_fault}s"
                )

                # if do_flood:
                #     self.trigger_udp_flood(duration=duration_per_fault)

                self.inject(fault_to_inject, duration=duration_per_fault)

                # Duy trì lỗi
                time.sleep(duration_per_fault)

                # Phục hồi lỗi & dừng flood
                self.recover(fault_to_inject)
                if do_flood:
                    self.stop_udp_flood()

                logger.info(f"<<< [CHU KỲ {cycle:04d}] Đã phục hồi về trạng thái NONE. Nghỉ {normal_interval}s...")

                if max_cycles is not None and cycle >= max_cycles:
                    logger.info(f"[HOÀN THÀNH] Đã thực hiện đủ {max_cycles} chu kỳ tiêm lỗi.")
                    break

                # Nghỉ trạng thái NONE để collector cào mẫu bình thường
                time.sleep(normal_interval)

        except KeyboardInterrupt:
            logger.warning("\n[DỪNG] Tiến trình tiêm lỗi nhận tín hiệu dừng (Ctrl+C).")
        finally:
            self.recover_all()
            logger.info("Đã khôi phục toàn bộ mạng về trạng thái an toàn.")


def create_default_injector(net: Any = None, dry_run: bool = False, log_file: Optional[str] = None) -> FaultInjector:
    """Tạo bộ injector mặc định với đủ 4 kịch bản chuẩn Makiyah et al. và các kịch bản mở rộng F01–F12."""
    from fault_injection.scenarios import ALL_SCENARIOS

    injector = FaultInjector(net=net, dry_run=dry_run, log_file=log_file)
    for sid, scenario_cls in ALL_SCENARIOS.items():
        injector.register(scenario_cls, alias=sid)
    return injector


def main():
    """CLI entrypoint cho bộ tiêm lỗi."""
    parser = argparse.ArgumentParser(description="SDN Fault & Congestion Injector (Makiyah et al. 2026)")
    parser.add_argument("--scenario", "-s", type=str, help="Mã kịch bản cần chạy (VD: LINK_FAULT, PORT_FAULT, FLOW_ERROR, FAUCET_RELOAD, F01..F12)")
    parser.add_argument("--duration", "-d", type=float, default=20.0, help="Thời gian duy trì lỗi (giây, mặc định: 20s)")
    parser.add_argument("--action", "-a", choices=["run", "inject", "recover", "recover-all"], default="run")
    parser.add_argument("--auto", "--random", action="store_true", help="Chạy chế độ tiêm ngẫu nhiên các loại lỗi và tắc nghẽn tự động độc lập")
    parser.add_argument("--labels", choices=[5, 7], type=int, default=7, help="Số lượng nhãn tạo ra: 7 (đầy đủ 6 lỗi + NONE, mặc định) hoặc 5 (4 lỗi cốt lõi + NONE)")
    parser.add_argument("--core-only", action="store_true", help="Chỉ tiêm 4 lỗi cốt lõi + NONE (5 nhãn)")
    parser.add_argument("--normal-interval", type=float, default=10.0, help="Khoảng nghỉ mạng bình thường giữa các lần tiêm lỗi (giây)")
    parser.add_argument("--congestion", "--udp-flood", action="store_true", default=True, help="Tự động phát UDP Flood tắc nghẽn song song")
    parser.add_argument("--no-congestion", action="store_false", dest="congestion", help="Tắt tạo UDP Flood tắc nghẽn")
    parser.add_argument("--cycles", type=int, default=None, help="Số chu kỳ chạy tự động (mặc định: vô hạn)")
    parser.add_argument("--list", "-l", action="store_true", help="Liệt kê danh sách kịch bản lỗi")
    parser.add_argument("--dry-run", action="store_true", help="Chạy thử nghiệm không tác động lên mạng thật")
    parser.add_argument("--log-file", type=str, default=None, help="Đường dẫn file fault_log")
    args = parser.parse_args()

    injector = create_default_injector(dry_run=args.dry_run, log_file=args.log_file)

    if args.list:
        print("\n" + "=" * 70)
        print("DANH SÁCH KỊCH BẢN TIÊM LỖI - SD-WAN / SDN SELF-HEALING NETWORK")
        print("=" * 70)
        for sid, cls in sorted(injector.registered_scenarios.items()):
            print(f"[{sid:<15}] {cls.name:<32} | {cls.category:<16} | Default: {cls.default_duration}s")
        sys.exit(0)

    if args.auto:
        scenarios_mode = "core" if args.core_only or args.labels == 5 else "all"
        injector.run_auto_injector(
            duration_per_fault=args.duration,
            normal_interval=args.normal_interval,
            max_cycles=args.cycles,
            with_congestion=args.congestion,
            scenarios_mode=scenarios_mode,
        )
        sys.exit(0)

    if not args.scenario:
        if args.action == "recover-all":
            injector.recover_all()
            sys.exit(0)
        parser.print_help()
        sys.exit(1)

    sid = args.scenario.upper()
    if args.action == "run":
        injector.run_scenario(sid, duration=args.duration)
    elif args.action == "inject":
        injector.inject(sid, duration=args.duration)
    elif args.action == "recover":
        injector.recover(sid)
    elif args.action == "recover-all":
        injector.recover_all()


if __name__ == "__main__":
    main()

"""
fault_injection/scenarios/__init__.py
Registry tập trung cho các kịch bản lỗi (F01–F12 và đầy đủ 7 kịch bản chuẩn).
"""

from typing import Dict, Optional, Type
from fault_injection.fault_injector import BaseFaultScenario

from fault_injection.scenarios.f01_access_link_failure import AccessLinkFailureScenario
from fault_injection.scenarios.f02_distribution_failure import DistributionFailureScenario
from fault_injection.scenarios.f03_ospf_failure import OSPFFailureScenario
from fault_injection.scenarios.f04_mpls_down import MPLSDownScenario
from fault_injection.scenarios.f05_internet_down import InternetDownScenario
from fault_injection.scenarios.f06_lte_down import LTEDownScenario
from fault_injection.scenarios.f07_5g_degradation import FiveGDegradationScenario
from fault_injection.scenarios.f08_vpn_failure import VPNFailureScenario
from fault_injection.scenarios.f09_wan_congestion import WANCongestionScenario
from fault_injection.scenarios.f10_voip_degradation import VoIPDegradationScenario
from fault_injection.scenarios.f11_server_failure import ServerFailureScenario
from fault_injection.scenarios.f12_multi_metric_anomaly import MultiMetricAnomalyScenario
from fault_injection.scenarios.flow_error import FlowErrorScenario
from fault_injection.scenarios.faucet_reload import FaucetReloadScenario
from fault_injection.scenarios.soft_warning import SoftWarningScenario
from fault_injection.scenarios.temp_warning import TempWarningScenario

ALL_SCENARIOS: Dict[str, Type[BaseFaultScenario]] = {
    "F01": AccessLinkFailureScenario,
    "F02": DistributionFailureScenario,
    "F03": OSPFFailureScenario,
    "F04": MPLSDownScenario,
    "F05": InternetDownScenario,
    "F06": LTEDownScenario,
    "F07": FiveGDegradationScenario,
    "F08": VPNFailureScenario,
    "F09": WANCongestionScenario,
    "F10": VoIPDegradationScenario,
    "F11": ServerFailureScenario,
    "F12": MultiMetricAnomalyScenario,
    # 6 loại sự cố chuẩn (kết hợp với NONE tạo thành đủ 7 nhãn)
    "PORT_FAULT": AccessLinkFailureScenario,       # PORT_DOWN / PORT_FAULT
    "LINK_FAULT": DistributionFailureScenario,     # TRUNK_DOWN / LINK_FAULT
    "FLOW_ERROR": FlowErrorScenario,               # OpenFlow rule conflict / TCAM error
    "FAUCET_RELOAD": FaucetReloadScenario,         # SIGHUP faucet reload
    "SOFT_WARNING": SoftWarningScenario,           # OSPF / WAN soft degradation
    "TEMP_WARNING": TempWarningScenario,           # Temporary Jitter / Latency spike
    # Các nhãn alias bổ trợ
    "CONGESTION": WANCongestionScenario,
    "TRUNK_DOWN": DistributionFailureScenario,
    "PORT_DOWN": AccessLinkFailureScenario,
}


def get_scenario_by_id(scenario_id: str) -> Optional[Type[BaseFaultScenario]]:
    """Lấy lớp kịch bản theo mã ID (F01..F12) hoặc tên nhãn."""
    return ALL_SCENARIOS.get(scenario_id.upper())


__all__ = [
    "ALL_SCENARIOS",
    "get_scenario_by_id",
    "AccessLinkFailureScenario",
    "DistributionFailureScenario",
    "OSPFFailureScenario",
    "MPLSDownScenario",
    "InternetDownScenario",
    "LTEDownScenario",
    "FiveGDegradationScenario",
    "VPNFailureScenario",
    "WANCongestionScenario",
    "VoIPDegradationScenario",
    "ServerFailureScenario",
    "MultiMetricAnomalyScenario",
    "FlowErrorScenario",
    "FaucetReloadScenario",
    "SoftWarningScenario",
    "TempWarningScenario",
]

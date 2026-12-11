# ai_engine/
# AI Fault-Recovery Engine — trọng tâm của luận văn.
# Pipeline: Telemetry → Anomaly Detection → RCA → Decision → Executor
#
# Submodules:
# - telemetry/    : thu thập dữ liệu từ Prometheus/Gauge/Faucet (8D State Vector) [XONG]
# - environment/  : Custom SDN Gym Environment + Reward Calculator [MODULE 3 - XONG]
# - ppo_agent/    : PPO RL Agent - Train, Evaluate, Transfer Learning [MODULE 4]
# - detection/    : Isolation Forest phát hiện bất thường (ML #1) [kế hoạch]
# - rca/          : Random Forest phân loại nguyên nhân gốc rễ (ML #2) [kế hoạch]
# - decision/     : rule-based engine ánh xạ root cause → hành động [kế hoạch]
# - executor/     : gọi REST API của Ryu / SD-WAN Controller để thực thi [kế hoạch]
# - main.py       : khởi động toàn bộ engine [kế hoạch]

from ai_engine import telemetry
from ai_engine import environment
from ai_engine import ppo_agent

__all__ = ["telemetry", "environment", "ppo_agent"]

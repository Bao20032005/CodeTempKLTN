# ai_engine/environment/
# Module 3: Custom SDN Gym Environment — Trung tâm huấn luyện PPO Agent
#
# Kiến trúc:
#   dataset_loader.py    — Đọc & tiền xử lý CSV telemetry (8D state vector)
#   reward_calculator.py — Hàm phần thưởng có trọng số nghiêm trọng (Severity-Weighted)
#   sdn_gym_env.py       — Gymnasium Environment chính: reset(), step()
#
# Luồng dữ liệu:
#   CSV (sdn_telemetry_dataset.csv)
#       → DatasetLoader (normalize, encode phi_t)
#           → SDNGymEnv (observation_space=Box(8,), action_space=Discrete(4))
#               → RewardCalculator (r_t theo Eq.1-9 trong kế hoạch nghiên cứu)
#                   → PPO Agent (stable-baselines3)
#
# Tham chiếu thiết kế: Model_Research_and_Implementation_Plan.md §3, §6, §7

from ai_engine.environment.dataset_loader import DatasetLoader
from ai_engine.environment.reward_calculator import RewardCalculator
from ai_engine.environment.sdn_gym_env import SDNGymEnv

__all__ = ["DatasetLoader", "RewardCalculator", "SDNGymEnv"]

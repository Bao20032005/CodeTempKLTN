"""
ppo_agent/ — PPO Self-Healing Agent Package
=============================================
Giai Đoạn triển khai theo PPO_Implementation_Plan.md:

  Giai Đoạn 1 : verify_dataset.py  — Xác minh dataset CSV
  Giai Đoạn 2 : (tests/test_gym_env.py) — Unit test Gym environment
  Giai Đoạn 3 : train.py           — Huấn luyện PPO (10,000 timesteps)
  Giai Đoạn 4 : evaluate.py        — Đánh giá State-Conditional Policy Matrix
  Giai Đoạn 5 : transfer_learning.py — Fine-tune topology lớn hơn
  Giai Đoạn 6 : inference.py       — Live inference với Faucet Controller

Kiến trúc MLP Policy:
  s_t ∈ ℝ^8 → Dense(64,tanh) → Dense(64,tanh) → Dense(4,linear) → Softmax → a_t ∈ {0,1,2,3}

Hyperparameters (L^CLIP objective):
  lr = 2.5e-4 | ε_clip = 0.35 | n_steps = 2048 | batch = 64 | epochs = 10
  γ = 0.99 | GAE λ = 0.95 | ent_coef = 0.01 | vf_coef = 0.5
"""

from __future__ import annotations

__all__ = [
    "PPOTrainer",
    "SDNEvaluator",
    "TransferLearner",
    "SDNInference",
]


def _lazy_import(name: str):
    """Import lazily để tránh lỗi khi stable-baselines3 chưa cài."""
    import importlib
    return importlib.import_module(f"ai_engine.ppo_agent.{name}")

"""
test_step_by_step_inference.py
==============================
Chạy thử nghiệm từng bước (Step-by-step Execution):
- Lấy mỗi nhãn lỗi 3 dòng thực tế từ file data/sdn_telemetry_dataset.csv (tổng cộng 7 nhãn x 3 dòng = 21 test cases).
- In ra chi tiết:
  1. Vector 8D thô (raw telemetry) và Vector 8D chuẩn hóa (s_t sau MinMaxScaler).
  2. Cơ chế biến đổi tuyến tính qua Mạng nơ-ron:
     - Đối với mạng MLP nhiều lớp: s_t -> Lớp ẩn (64) -> Lớp ẩn (64) -> Action Layer (Ma trận W [4x64] & Bias b [4]).
     - Hoặc tương đương ma trận hiệu dụng tuyến tính (Effective Weights).
  3. Giá trị Logits thô z = [z0, z1, z2, z3].
  4. Công thức Softmax: P(a_i) = exp(z_i) / sum(exp(z_j)) và bảng xác suất %.
  5. Hành động được chọn (Argmax / Deterministic Action).
  6. Điểm thưởng Reward r_t tính theo công thức RewardCalculator.
"""

from __future__ import annotations

import io
import logging
import sys
from pathlib import Path
import numpy as np
import pandas as pd
import torch
from stable_baselines3 import PPO
import joblib

# Fix encoding on Windows terminal
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")

SRC_ROOT = Path(__file__).resolve().parent.parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ai_engine.environment.reward_calculator import RewardCalculator, FAULT_LABEL_MAP
from ai_engine.environment.dataset_loader import STATE_COLUMNS

logging.basicConfig(level=logging.ERROR)

STATE_COLS = list(STATE_COLUMNS)

ACTION_NAMES = {
    0: "NO_OP (Giữ nguyên quan sát)",
    1: "RESET_PORTS (Kích hoạt lại port sập)",
    2: "RESTART_SWITCH (Khởi động lại Datapath Switch)",
    3: "BESPOKE_SELF_HEAL (Xóa & nạp lại luật luồng Flow)"
}

ALL_LABELS = [
    "NONE",
    "TEMP_WARNING",
    "SOFT_WARNING",
    "FLOW_ERROR",
    "PORT_FAULT",
    "LINK_FAULT",
    "FAUCET_RELOAD"
]


def softmax_with_math_trace(logits: np.ndarray):
    """
    Tính Softmax và giải thích chi tiết từng bước theo công thức.
    """
    # Tránh tràn số (numerical stability): trừ max(z)
    shift_z = logits - np.max(logits)
    exp_z = np.exp(shift_z)
    sum_exp = np.sum(exp_z)
    probs = exp_z / sum_exp
    return exp_z, sum_exp, probs


def run_detailed_test():
    csv_path = Path("data/sdn_telemetry_dataset.csv")
    if not csv_path.exists():
        csv_path = Path("KeHoachTamThoi/sdn_telemetry_dataset.csv")
    
    df = pd.read_csv(csv_path)

    # Đảm bảo tên cột khớp với chuẩn STATE_COLUMNS
    col_mapping = {
        "c_cpu": "ccpu", "c_res_mem": "cres_mem", "c_virt_mem": "cvirt_mem",
        "f_sent": "fsent", "f_err": "ferr", "f_conn": "fconn",
        "f_disc": "fdisc", "p_down": "pdown", "duration_seconds": "duration"
    }
    df = df.rename(columns=col_mapping)

    # Load MinMaxScaler
    scaler_path = Path("data/models/scaler.joblib")
    if scaler_path.exists():
        scaler = joblib.load(scaler_path)
    else:
        from sklearn.preprocessing import MinMaxScaler
        scaler = MinMaxScaler()
        scaler.fit(df[STATE_COLS].values)

    # Load Model PPO
    model_path = Path("data/models/ppo_sdn_base_model.zip")
    model = PPO.load(model_path)
    policy = model.policy
    policy.eval()

    # Khởi tạo Reward Calculator
    rc = RewardCalculator()

    # Lấy W và b của lớp action_net cuối cùng (Linear 64 -> 4)
    w_action_net = policy.action_net.weight.detach().cpu().numpy()  # [4, 64]
    b_action_net = policy.action_net.bias.detach().cpu().numpy()    # [4]

    print("=" * 100)
    print(" BÁO CÁO THỰC THI TỪNG BƯỚC: VECTOR 8D -> LOGITS THÔ -> SOFTMAX -> HÀNH ĐỘNG -> REWARD ")
    print("=" * 100)
    print(f"\n[THÔNG TIN MẠNG NƠ-RON CỦA PPO ACTOR]")
    print(f"- Cấu trúc Actor: Linear(8 -> 64) -> Tanh() -> Linear(64 -> 64) -> Tanh() -> ActionNet(64 -> 4)")
    print(f"- Ma trận trọng số tầng quyết định cuối W_action_net: Kích thước {w_action_net.shape} (4 hàng ứng với 4 hành động, 64 cột)")
    print(f"- Vector Bias b_action_net: Kích thước {b_action_net.shape} = [{b_action_net[0]:.4f}, {b_action_net[1]:.4f}, {b_action_net[2]:.4f}, {b_action_net[3]:.4f}]")
    print(f"\n[CÔNG THỨC TOÁN HỌC ÁP DỤNG]")
    print(f"1. Logits thô: z = W_action_net * h_last + b_action_net  (trong đó h_last là vector đặc trưng 64D trích xuất từ 8D)")
    print(f"2. Softmax:    P(a_i) = e^(z_i) / SUM(e^(z_j)) với j từ 0 đến 3")
    print(f"3. Reward r_t: r_t = -(2 * p_down) - f_err - |rho| - delta + beta * I(a in {{1,2,3}}) + bonus")
    print("=" * 100)

    # Lấy mỗi nhãn 3 dòng và đan xen (Round-Robin Interleaving) để cùng nhãn KHÔNG kề nhau
    label_samples = {}
    for label in ALL_LABELS:
        sub_df = df[df["fault_label"] == label]
        label_samples[label] = sub_df.head(3)

    interleaved_rows = []
    # 3 lượt (round 1, round 2, round 3), mỗi lượt duyệt qua 7 nhãn khác nhau
    for round_idx in range(3):
        for label in ALL_LABELS:
            sub = label_samples[label]
            if round_idx < len(sub):
                interleaved_rows.append(sub.iloc[round_idx])

    samples = pd.DataFrame(interleaved_rows)

    for idx, (_, row) in enumerate(samples.iterrows(), 1):
        label = str(row["fault_label"])
        phi = FAULT_LABEL_MAP.get(label, 0)
        raw_8d = row[STATE_COLS].values.astype(float)
        duration = float(row.get("duration", 0.0))
        p_down_raw = float(row.get("pdown", row.get("p_down", 0.0)))
        f_err_raw = float(row.get("ferr", row.get("f_err", 0.0)))

        # Bước 1: Chuẩn hóa 8D
        norm_8d = scaler.transform([raw_8d])[0]
        norm_8d = np.clip(norm_8d, 0.0, 1.0)

        # Bước 2: Cho qua mạng nơ-ron Actor
        obs_tensor = torch.as_tensor(norm_8d, dtype=torch.float32).unsqueeze(0)
        with torch.no_grad():
            # Trích xuất đặc trưng lớp ẩn (64D)
            features = policy.extract_features(obs_tensor, policy.pi_features_extractor)
            latent_pi = policy.mlp_extractor.forward_actor(features)  # [1, 64]
            h_64 = latent_pi.cpu().numpy()[0]

            # Nhân ma trận trọng số tầng cuối để ra logits
            # z = W_action_net * h_64 + b
            logits = policy.action_net(latent_pi).cpu().numpy()[0]

        # Bước 3: Tính Softmax
        exp_z, sum_exp, probs = softmax_with_math_trace(logits)

        # Bước 4: Lấy action tối ưu (Deterministic)
        best_action = int(np.argmax(probs))

        # Bước 5: Tính điểm thưởng r_t
        r_t = rc.compute(
            phi_next=phi,
            action=best_action,
            p_down=p_down_raw,
            f_err=f_err_raw,
            duration=duration
        )

        print(f"\n--> [Mẫu {idx}/21 - Dòng CSV #{row.name} - Nhãn: {label} (phi={phi})]:")
        print(f"  1. Vector 8D thô (Telemetry):")
        print(f"     [ccpu={raw_8d[0]:.1f}%, cres={raw_8d[1]:.1f}MB, cvirt={raw_8d[2]:.1f}MB, fsent={raw_8d[3]:.0f}, "
              f"ferr={raw_8d[4]:.0f}, fconn={raw_8d[5]:.0f}, fdisc={raw_8d[6]:.0f}, pdown={raw_8d[7]:.0f}]")
        print(f"     Chuẩn hóa [0,1] s_t: [{', '.join([f'{v:.3f}' for v in norm_8d])}]")
        print(f"     Tham số sự cố: p_down={p_down_raw}, f_err={f_err_raw}, duration={duration:.2f}s")

        print(f"  2. Phép nhân ma trận Weights & Bias tầng ra quyết định:")
        print(f"     * h_64 (vector đặc trưng lớp ẩn rút gọn 4 phần tử đầu): [{h_64[0]:.3f}, {h_64[1]:.3f}, {h_64[2]:.3f}, {h_64[3]:.3f}, ...]")
        print(f"     * Phép nhân: z_i = SUM_j(W[i,j] * h_64[j]) + b[i]")
        print(f"     -> Ra 4 Logits thô z: [z0={logits[0]:.4f}, z1={logits[1]:.4f}, z2={logits[2]:.4f}, z3={logits[3]:.4f}]")

        print(f"  3. Tính toán Softmax qua công thức: P(a_i) = e^(z_i) / SUM(e^z)")
        for a_i in range(4):
            print(f"     - a_{a_i} ({ACTION_NAMES[a_i]:<40}): z={logits[a_i]:>+7.4f} -> e^z={exp_z[a_i]:>10.4f} -> P={probs[a_i]*100:>6.2f}%")
        print(f"     * Tổng SUM(e^z) = {sum_exp:.4f} | Tổng xác suất = {np.sum(probs)*100:.1f}%")

        print(f"  4. Quyết định & Điểm thưởng:")
        print(f"     ==> Action được chọn : {best_action} - {ACTION_NAMES[best_action]}")
        print(f"     ==> Điểm thưởng r_t  : {r_t:>+6.2f} điểm")


if __name__ == "__main__":
    run_detailed_test()

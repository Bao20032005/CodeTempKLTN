Analyzed train.py:L1-372
Analyzed test_reward.py:L1-271
Analyzed test_gym_env.py:L1-497
Analyzed reward_calculator.py:L1-289
Analyzed sdn_gym_env.py:L1-100

Dưới đây là phân tích chi tiết về **nội dung đã được cài đặt** và **cơ chế hoạt động cụ thể** của lệnh chạy huấn luyện PPO cùng 3 tệp nguồn và kiểm thử tương ứng:

---

### 🌐 Sơ Đồ Kiến Trúc & Mối Quan Hệ Giữa Các Thành Phần

```mermaid
flowchart TD
    subgraph Env_Reward_Layer["Tầng Môi Trường & Hàm Thưởng"]
        RC["reward_calculator.py<br/>(Hàm thưởng có trọng số mức độ nghiêm trọng)"]
        ENV["sdn_gym_env.py<br/>(Môi trường Custom Gymnasium)"]
        DATA["sdn_telemetry_dataset.csv<br/>(Dữ liệu Telemetry SDN)"]
        RC --> ENV
        DATA --> ENV
    end

    subgraph Testing_Layer["Tầng Kiểm Thử (Unit & Integration Tests)"]
        TR["test_reward.py<br/>(Unit test kiểm tra công thức reward độc lập)"]
        TG["test_gym_env.py<br/>(Kiểm tra API Gym & tích hợp step/reset/reward)"]
        TR -.-> RC
        TG -.-> ENV
    end

    subgraph Training_Layer["Tầng Huấn Luyện RL"]
        TRN["python -m ai_engine.ppo_agent.train<br/>(PPOTrainer: Huấn luyện PPO 10k steps)"]
        ENV --> TRN
        TRN --> MODEL["ppo_sdn_base_model.zip<br/>& TensorBoard logs"]
    end
```

---

### 1. `python -m ai_engine.ppo_agent.train` (`ai_engine/ppo_agent/train.py`)

#### 🔹 Đã cài đặt những gì trong file:
1. **Kiến trúc mạng nơ-ron (MLP Policy)**:
   - Cấu hình mạng Policy và Value: 2 lớp ẩn `[64, 64]`, kích hoạt bằng hàm `tanh`, đầu ra 4 actions rời rạc thông qua Softmax.
2. **Bộ siêu tham số (Hyperparameters) chuẩn PPO**:
   - `learning_rate = 2.5e-4` (Adam optimizer).
   - `clip_range = 0.35` ($\epsilon_{clip}$ trong hàm mục tiêu $L^{CLIP}$).
   - `n_steps = 2048` (kích thước Rollout buffer thu thập trước mỗi lần update).
   - `batch_size = 64`, `n_epochs = 10` (chia mini-batch cập nhật 10 lần).
   - $\gamma = 0.99$ (discount factor), $\lambda = 0.95$ (GAE - Generalized Advantage Estimation).
   - $c_2 = 0.01$ (`ent_coef` - thưởng Entropy chống hội tụ non) và $c_1 = 0.5$ (`vf_coef` - trọng số Value loss).
3. **Lớp đóng gói `PPOTrainer`**:
   - Quản lý vòng đời huấn luyện: khởi tạo môi trường Gym, khởi tạo mô hình PPO của `stable-baselines3`, gọi `model.learn()`, lưu checkpoint mô hình `.zip` và TensorBoard logs.
   - Sửa lỗi phổ biến: sử dụng `hyperparams.get()` thay vì `dict.pop()` để tránh lỗi side-effect khi train lại.
   - Cung cấp phương thức `load()` để tải lại mô hình phục vụ suy luận/kiểm thử.
4. **Giao diện dòng lệnh (CLI - `argparse`)**:
   - Cho phép tùy biến qua cờ: `--csv`, `--steps` (mặc định 10,000), `--save`, `--ep-len` (mặc định 200), `--seed`, `--log-level`.

#### 🔹 Nó làm gì khi thực thi:
Khi chạy lệnh `python -m ai_engine.ppo_agent.train`:
1. Nạp dataset telemetry từ `data/sdn_telemetry_dataset.csv`.
2. Khởi tạo môi trường `SDNGymEnv` (bước thời gian mô phỏng mạng SDN với 8 chiều trạng thái và 4 hành động can thiệp).
3. Khởi tạo tác tử PPO (`MlpPolicy`) gắn với môi trường và cấu hình logging TensorBoard tại `data/models/ppo_sdn_tensorboard`.
4. Tiến hành vòng lặp huấn luyện trong `10,000 timesteps`:
   - Thu thập mẫu kinh nghiệm qua các rollout buffer.
   - Tính toán hàm mục tiêu $L(\theta) = L^{CLIP}(\theta) - c_1 L^{VF}(\theta) + c_2 L^{ENT}(\theta)$ và cập nhật trọng số mạng.
5. Xuất và lưu trọng số mô hình ra file nén: `data/models/ppo_sdn_base_model.zip`.
6. Hiển thị báo cáo kết thúc cùng các KPI đối chiếu:
   - $ep\_rew\_mean \ge 1,550$
   - $ep\_len\_mean \ge 2,200$ bước
   - $train/approx\_kl < 0.02$

---

### 2. `ai_engine/environment/reward_calculator.py`

#### 🔹 Đã cài đặt những gì trong file:
1. **Bảng trọng số mức độ nghiêm trọng (`SEVERITY_TABLE`)**:
   Ánh xạ từng nhãn sự cố $\phi_t$ sang cặp giá trị $(\rho, \beta)$ theo lý thuyết bài báo Makiyah et al. (2026):
   - `LINK_FAULT`: phạt $\rho = -10$, thưởng phục hồi $\beta = +12$ (đứt đường truyền giữa các switch).
   - `PORT_FAULT`: phạt $\rho = -7$, thưởng phục hồi $\beta = +10$ (sập port host).
   - `FLOW_ERROR`: phạt $\rho = -5$, thưởng phục hồi $\beta = +8$ (lỗi/xung đột flow rules).
   - `SOFT_WARNING`: $\rho = -2, \beta = +2$ | `TEMP_WARNING`: $\rho = -1, \beta = +1$.
   - `NONE`: $\rho = 0, \beta = 0$ (mạng bình thường).
   - `FAUCET_RELOAD`: ca đặc biệt, thưởng cố định $\beta = +20$.
2. **Ánh xạ hành động tối ưu (`OPTIMAL_ACTION_MAP`) & Phân loại can thiệp**:
   - `Action 0 (NO_OP)`: Không can thiệp (tối ưu cho trạng thái `NONE`).
   - `Action 1 (RESET_PORTS)`: Reset cổng mạng (tối ưu cho `PORT_FAULT`, `LINK_FAULT`).
   - `Action 2 (RESTART_SWITCH)`: Khởi động lại switch (tối ưu cho `FAUCET_RELOAD`).
   - `Action 3 (BESPOKE_SELF_HEAL)`: Tự sửa flow/cấu hình (tối ưu cho `FLOW_ERROR`, `WARNING`).
3. **Các hằng số phạt/thưởng phụ trợ**:
   - `HEALTHY_NOOP_BONUS = +2.0`: Thưởng khi mạng khỏe mà tác tử giữ nguyên (no-op).
   - `UNNECESSARY_ACTION_PENALTY = -8.0`: Phạt rất nặng khi mạng khỏe mà tự ý can thiệp (chống việc tác tử spam action nhằm kiếm điểm).
   - `WRONG_ACTION_PENALTY = -4.0`: Phạt khi có lỗi nhưng áp dụng sai giải pháp can thiệp.
4. **Lớp `RewardCalculator` và hàm `calculate_reward()`**:
   - Cung cấp phương thức `compute(phi_next, action, p_down, f_err, duration)` tính điểm $r_t$.
   - Cơ chế kiểm tra tính bất đối xứng $\beta \ge |\rho|$ ngay khi khởi tạo (`_verify_asymmetry`).

#### 🔹 Cơ chế tính toán (Nó làm gì):
- **Trường hợp lỗi Controller (`FAUCET_RELOAD`)**:
  - Nếu chọn đúng $a_t = 2$ (`RESTART_SWITCH`) $\rightarrow r_t = +20.0$.
  - Nếu can thiệp sai ($a_t \in \{1, 3\}$) $\rightarrow r_t = -1.0 - \delta_t$ ($\delta_t$ là thời gian lỗi chưa được xử lý).
  - Nếu đứng yên ($a_t = 0$) $\rightarrow r_t = -2.0 - \delta_t$.
- **Trường hợp lỗi mạng thông thường**:
  - Tính điểm phạt nền:
    $$r_{fault} = -2.0 \cdot p_{down} - 1.0 \cdot f_{err} - |\rho(\phi_t)| - \delta_t$$
  - Nếu chọn đúng hành động chữa lành ($a_t == OPTIMAL\_ACTION\_MAP[\phi_t]$) $\rightarrow r_{fault} \mathrel{+}= \beta(\phi_t)$.
  - Nếu can thiệp nhưng sai loại $\rightarrow r_{fault} \mathrel{+}= -4.0$.
- **Trường hợp mạng khỏe (`NONE`)**:
  - Nếu $a_t = 0$ $\rightarrow r_t = +2.0$.
  - Nếu $a_t \in \{1, 2, 3\}$ $\rightarrow r_t = -8.0$ (can thiệp thừa).

---

### 3. `tests/test_reward.py`

#### 🔹 Đã cài đặt những gì trong file:
Bộ Unit Test độc lập cho `RewardCalculator` sử dụng framework `unittest` của Python, gồm 6 test suites bao quát 10 tiêu chí nghiệm thu (R1 $\rightarrow$ R10):
1. `TestRewardCalculatorSpecialCases` (R1, R2): Kiểm thử độc quyền ca `FAUCET_RELOAD` (chỉ action 2 mới được +20; action 0, 1, 3 tuyệt đối không được +20 và phải nhận điểm âm).
2. `TestRewardCalculatorNormalOperation` (R3, R4): Kiểm thử trạng thái `NONE` (action 0 được +2.0; can thiệp thừa bị phạt âm).
3. `TestRewardCalculatorFaultCases` (R5 $\rightarrow$ R7): Đối chiếu công thức toán học với các lỗi cụ thể (`LINK_FAULT`, `PORT_FAULT`, `FLOW_ERROR`), kiểm tra điều kiện *healing action luôn cho reward cao hơn no-op*.
4. `TestRewardCalculatorAsymmetry` (R8): Kiểm tra điều kiện $\beta \ge |\rho|$ trên toàn bộ bảng và bắt buộc $\beta > |\rho|$ đối với các lỗi nghiêm trọng (LINK, PORT, FLOW).
5. `TestRewardCalculatorFiniteness` & `TestRewardCalculatorAllCombinations` (R9, R10): Quét qua tất cả 7 nhãn lỗi $\times$ 4 hành động $\times$ 3 biến thể trạng thái mạng để đảm bảo kết quả luôn là số thực hữu hạn, không bị `NaN`, `Inf` hoặc ném exception.
6. `TestRewardCalculatorIntrospection`: Kiểm tra helper function `calculate_reward` và khoảng kỳ vọng $[r_{min}, r_{max}]$.

#### 🔹 Nó làm gì:
Xác minh tính đúng đắn toán học của hàm reward một cách cô lập hoàn toàn trước khi đưa vào môi trường Gym, ngăn chặn hiện tượng reward hacking hoặc tính toán sai lệch khiến tác tử học sai chính sách.

---

### 4. `tests/test_gym_env.py`

#### 🔹 Đã cài đặt những gì trong file:
Bộ kiểm thử tích hợp (Integration Test) cho môi trường `SDNGymEnv` (kết hợp `DatasetLoader` + `RewardCalculator`), bao gồm:
1. **Kiểm tra không gian trạng thái & hành động (T1–T2 - `TestSpaces`)**:
   - `observation_space`: Shape chuẩn `(8,)`, kiểu dữ liệu `float32`, miền giá trị MinMax chuẩn hóa trong $[0.0, 1.0]$.
   - `action_space`: Không gian rời rạc `Discrete(4)`, chỉ chấp nhận $\{0, 1, 2, 3\}$.
2. **Kiểm tra hàm khởi tạo lại (T3 - `TestReset`)**:
   - `reset()` trả về đúng `(obs, info)`, chứa đầy đủ metadata (`phi_t`, `fault_label`, `duration`, v.v.).
3. **Kiểm tra bước tương tác (T4 - `TestStep`)**:
   - `step(a)` trả về đúng chuẩn Gymnasium 5-tuple: `(obs, reward, terminated, truncated, info)` với cả 4 actions.
4. **Kiểm soát vòng đời Episode (T5–T6 - `TestEpisodeControl`)**:
   - Kiểm tra cờ `truncated=True` được kích hoạt chính xác sau `episode_length` bước.
   - Thử nghiệm chạy nhiều episode liên tiếp (multi-episode) không gây leak bộ nhớ hay crash.
5. **Tích hợp tính thưởng (R1–R7 - `TestRewardCalculator`)**:
   - Kiểm tra các ca thực tế khi gọi qua môi trường: PORT_FAULT chọn action 1 $\rightarrow -1.0$; NONE chọn action 0 $\rightarrow +2.0$; NONE chọn action 1 $\rightarrow -8.0$; FAUCET_RELOAD chọn action 2 $\rightarrow +20.0$, v.v.
6. **Kiểm tra chất lượng Dataset (D1–D3 - `TestDatasetDiversity`)**:
   - Kiểm tra dataset có $\ge 2$ loại nhãn sự cố, không có dòng nào chứa `NaN` và hàm `inverse_transform` tái tạo lại số liệu raw chính xác.
7. **Kiểm tra vòng lặp tác tử ngẫu nhiên (A1 - `TestAgentLoop`)**:
   - Chạy 1 tác tử hành động ngẫu nhiên qua 10 bước liên tiếp để chứng minh môi trường vận hành trơn tru từ đầu đến cuối mà không gặp lỗi runtime.

#### 🔹 Nó làm gì:
Đảm bảo toàn bộ môi trường mô phỏng `SDNGymEnv` tuân thủ 100% đặc tả Gymnasium API, giúp thư viện `stable-baselines3` trong `train.py` có thể kết nối, giao tiếp và thu thập dữ liệu một cách ổn định, tin cậy.

---

### 📊 Bảng Tóm Tắt Vai Trò 4 Tệp

| Tệp / Lệnh | Thành phần chính | Nhiệm vụ chính |
| :--- | :--- | :--- |
| **`python -m ai_engine.ppo_agent.train`** | `PPOTrainer`, PPO algorithm, MLP `[64,64]` | Thực thi huấn luyện tác tử RL giải bài toán tự phục hồi SDN, sinh ra file model `.zip` |
| **`reward_calculator.py`** | `RewardCalculator`, `SEVERITY_TABLE`, `OPTIMAL_ACTION_MAP` | Tính toán hàm thưởng $r_t$ định hướng tác tử chọn đúng hành động khắc phục sự cố |
| **`test_reward.py`** | Unit test `R1` $\rightarrow$ `R10` | Kiểm tra độc lập tính đúng đắn công thức toán học và bảng thưởng/phạt |
| **`test_gym_env.py`** | Integration test `T1-T6`, `R1-R7`, `D1-D3`, `A1` | Đảm bảo môi trường Gymnasium API và luồng dữ liệu telemetry hoạt động chuẩn xác |
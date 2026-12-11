# GIẢI THÍCH CHI TIẾT CƠ CHẾ THƯỞNG / PHẠT (REWARD FUNCTION) TRONG MÔ HÌNH PPO SDN

Tài liệu này giải thích chi tiết cách thức môi trường Gymnasium tính toán điểm thưởng $r_t$ khi Agent PPO đọc từng dòng dữ liệu từ file [sdn_telemetry_dataset.csv](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/sdn_telemetry_dataset.csv) và lưu ra trong [reward_simulation_breakdown.csv](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/reward_simulation_breakdown.csv).

---

## 1. CÔNG THỨC TOÁN HỌC TỔNG QUÁT (Theo Mục §6.3 Kế Hoạch Nghiên Cứu)

Hàm thưởng tổng quát tại mỗi bước thời gian $t$ được định nghĩa:

$$r_t = -(2 \times p_{\text{down}}) - f_{\text{err}} - |\rho| - \delta + \beta \cdot \mathbb{I}(a_t \in \text{HealingActions}) + r_{\text{bonus}}$$

Trong đó:
* **$p_{\text{down}}$**: Số cổng (ports) vật lý đang bị sập (down). Mỗi cổng sập bị trừ $2 \times p_{\text{down}}$.
* **$f_{\text{err}}$**: Số lượng luồng OpenFlow bị lỗi (Flow errors).
* **$\delta$ (`duration_sec`)**: Thời gian sự cố đã tồn tại tính bằng giây mà chưa được xử lý.
* **$|\rho|$ (`rho`)**: Mức phạt cơ bản quy định theo độ nghiêm trọng của nhãn lỗi.
* **$\beta$ (`beta`)**: Điểm cộng thưởng khuyến khích khi Agent chọn hành động phục hồi ($a_t \in \{1, 2, 3\}$).
* **$\mathbb{I}(\dots)$**: Hàm chỉ thị, bằng $1$ nếu Agent chọn hành động cứu mạng, bằng $0$ nếu Agent chọn `NO_OP` ($a_t = 0$).

### Bảng trọng số nghiêm trọng ($\rho, \beta$):

| Nhãn sự cố (`fault_label`) | Mã $\phi$ | Mức phạt $|\rho|$ | Thưởng cứu mạng $\beta$ | Ý nghĩa mạng |

|:---|:---:|:---:|:---:|:---| 

| **`NONE`** | 0 | $0.0$ | $0.0$ | Mạng bình thường, xử lý theo quy tắc riêng |

| **`TEMP_WARNING`** | 2 | $1.0$ | $1.0$ | Cảnh báo tạm thời (Jitter / Delay nhẹ) | 

| **`SOFT_WARNING`** | 1 | $2.0$ | $2.0$ | Cảnh báo mềm (OSPF flap, suy hao đường truyền) | 

| **`FLOW_ERROR`** | 3 | $5.0$ | $8.0$ | Lỗi luồng dữ liệu (Flow mod fail, kẹt hàng đợi) | 

| **`PORT_FAULT`** | 4 | $7.0$ | $10.0$ | Sập cổng switch truy cập (Access port down) | 

| **`LINK_FAULT`** | 5 | $10.0$ | $12.0$ | Đứt liên kết trục WAN / Distribution (Nghiêm trọng nhất) | 

| **`FAUCET_RELOAD`**| 6 | $0.0$ | $20.0$ | SDN Controller Faucet đang reload/reconfig | 

---

## 2. VÍ DỤ THẾ SỐ CHI TIẾT TỪNG TRƯỜNG HỢP TRONG FILE CSV

---

### TRƯỜNG HỢP 1: MẠNG BÌNH THƯỜNG (Dòng 1 trong file CSV)
* **Dữ liệu đọc được:**
  * `fault_label` = `NONE`
  * $p_{\text{down}} = 0.0$
  * $f_{\text{err}} = 0.0$
  * $\delta$ (`duration`) = $0.0\text{s}$

#### 👉 TH1.1: Agent chọn `action = 0` (NO_OP - Ngồi yên quan sát)
* **Quy tắc:** Mạng đang yên ổn, Agent không can thiệp bậy bạ $\to$ Được thưởng $+2.0$ điểm (`HEALTHY_NOOP_BONUS`).
* **Thế số:**
  $$r = -(2 \times 0) - 0 - 0 - 0 + 2.0 = \mathbf{+2.00}$$
* **Ý nghĩa:** PPO học được: *"Khi hệ thống ổn định, không làm gì là quyết định hoàn hảo nhất."*

#### 👉 TH1.2: Agent chọn `action = 1, 2 hoặc 3` (RESET_PORTS / RESTART_SWITCH)
* **Quy tắc:** Mạng đang tốt mà Agent bấm nút reset/khởi động lại $\to$ Bị phạt can thiệp thừa $-1.0$ điểm (`UNNECESSARY_ACTION_PENALTY`).
* **Thế số:**
  $$r = -(2 \times 0) - 0 - 0 - 0 - 1.0 = \mathbf{-1.00}$$
* **Ý nghĩa:** Ngăn chặn AI có thói quen bấm nút linh tinh gây gián đoạn mạng của người dùng.

---

### TRƯỜNG HỢP 2: SẬP CỔNG MẠNG (Dòng 3 trong file CSV)
* **Dữ liệu đọc được:**
  * `fault_label` = `PORT_FAULT` $\implies |\rho| = 7.0, \beta = 10.0$
  * $p_{\text{down}} = 1.0$ (có 1 port bị down)
  * $f_{\text{err}} = 0.0$
  * $\delta$ = $0.55\text{s}$

#### 👉 TH2.1: Agent chọn `action = 0` (NO_OP - Bỏ mặc sự cố)
* Không được nhận $\beta$ ($\mathbb{I} = 0$).
* **Thế số vào công thức:**
  $$r = -(2 \times 1.0) - 0.0 - 7.0 - 0.55 = -2.0 - 7.0 - 0.55 = \mathbf{-9.55}$$
* **Ý nghĩa:** Điểm phạt rất nặng $(-9.55)$ vì cổng switch sập mà kỹ sư không hề có phản ứng gì.

#### 👉 TH2.2: Agent chọn `action = 1, 2 hoặc 3` (Ví dụ: RESET_PORTS)
* Được cộng thêm điểm thưởng khắc phục $\beta = +10.0$.
* **Thế số vào công thức:**
  $$r = -(2 \times 1.0) - 0.0 - 7.0 - 0.55 + 10.0 = -9.55 + 10.0 = \mathbf{+0.45}$$
* **Ý nghĩa:** Can thiệp tức thời kéo điểm từ $-9.55$ vọt lên thành dương $+0.45$. PPO lập tức hiểu rằng phải bấm nút sửa ngay.

---

### TRƯỜNG HỢP 3: ĐỨT LIÊN KẾT TRỤC KÉO DÀI (Dòng 8 trong file CSV)
* **Dữ liệu đọc được:**
  * `fault_label` = `LINK_FAULT` $\implies |\rho| = 10.0, \beta = 12.0$
  * $p_{\text{down}} = 1.0$
  * $f_{\text{err}} = 0.0$
  * $\delta = 4.66\text{s}$ (Sự cố đã trôi qua $4.66$ giây mà chưa xong)

#### 👉 TH3.1: Agent chọn `action = 0` (NO_OP)
* **Thế số vào công thức:**
  $$r = -(2 \times 1.0) - 0.0 - 10.0 - 4.66 = -2.0 - 10.0 - 4.66 = \mathbf{-16.66}$$
* **Ý nghĩa:** Điểm phạt thảm khốc $(-16.66)$ do lỗi đứt cáp trục là lỗi nghiêm trọng nhất ($|\rho|=10$), cộng với việc để thời gian trôi tự do tới $4.66$ giây.

#### 👉 TH3.2: Agent chọn `action = 3` (BESPOKE_SELF_HEAL - Chuyển luồng sang link phụ)
* Nhận điểm thưởng phục hồi $\beta = +12.0$.
* **Thế số vào công thức:**
  $$r = -16.66 + 12.0 = \mathbf{-4.66}$$
* **Ý nghĩa:** Dù vẫn bị âm $(-4.66)$ do đã để đứt cáp mất $4.66$ giây, nhưng việc chọn hành động cứu mạng đã **giảm thiểu thiệt hại tới $+12.0$ điểm** so với việc ngồi yên.

---

### TRƯỜNG HỢP 4: NGHẼN LUỒNG DỮ LIỆU (Dòng 9 trong file CSV)
* **Dữ liệu đọc được:**
  * `fault_label` = `FLOW_ERROR` $\implies |\rho| = 5.0, \beta = 8.0$
  * $p_{\text{down}} = 0.0$ (Cổng vật lý vẫn sáng đèn)
  * $f_{\text{err}} = 0.0$
  * $\delta = 0.54\text{s}$

#### 👉 TH4.1: Agent chọn `action = 0` (NO_OP)
* **Thế số vào công thức:**
  $$r = -(2 \times 0.0) - 0.0 - 5.0 - 0.54 = \mathbf{-5.54}$$

#### 👉 TH4.2: Agent chọn `action = 3` (BESPOKE_SELF_HEAL)
* **Thế số vào công thức:**
  $$r = -5.54 + 8.0 = \mathbf{+2.46}$$
* **Ý nghĩa:** Giải tỏa luồng nghẽn ngay ở giây thứ $0.54$ đem lại điểm thưởng dương rất cao $(+2.46)$.

---

### TRƯỜNG HỢP 5: CONTROLLER RELOAD (Dòng 18 trong file CSV)
* **Dữ liệu đọc được:**
  * `fault_label` = `FAUCET_RELOAD`
  * $\delta = 0.56\text{s}$

#### 👉 TH5.1: Agent chọn `action = 0` (NO_OP)
* Áp dụng công thức suy hao thông thường:
  $$r = -(2 \times 0) - 0 - 0 - 0.56 = \mathbf{-0.56}$$

#### 👉 TH5.2: Agent chọn `action = 1, 2 hoặc 3` (Bất kỳ hành động hỗ trợ nào)
* **Quy tắc đặc biệt (§6.3 Kế hoạch):** Khi SDN Controller khởi động lại cấu hình, việc gửi lệnh đồng bộ hóa mạng được coi là hành động bảo vệ sống còn $\to$ Thưởng cố định ngay lập tức:
  $$r = \mathbf{+20.00}$$
* **Ý nghĩa:** PPO được khuyến khích tối đa phải chủ động tái thiết lập kết nối khi Controller vừa sống dậy.

---

## 3. TỔNG KẾT BÀI HỌC MÀ PPO ĐÃ RÚT RA

Nhờ cơ chế thế số toán học khắt khe trên:
1. **PPO học được sự phân biệt ranh giới:** Tuyệt đối không bấm nút bậy bạ khi mạng bình thường (tránh mất $-1.0$).
2. **PPO học được độ ưu tiên:** 
   * Gặp `LINK_FAULT` hoặc `PORT_FAULT` phải ưu tiên sửa trước vì nếu bỏ mặc sẽ bị trừ tới $-16.66$.
3. **PPO học được giá trị của thời gian:**
   * Vì trong công thức có thành phần phạt $-\delta$ (thời gian trôi), AI học được phản xạ sửa lỗi trong mili-giây đầu tiên để nhận điểm thưởng tối đa!

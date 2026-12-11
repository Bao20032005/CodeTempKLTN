# Kiến Trúc Hệ Thống Tự Phục Hồi (Self-Healing) Trong Mạng SDN / SD-WAN

> **Đối tượng tài liệu:** Kỹ sư hệ thống / kỹ sư mạng cần nắm rõ bài toán, kiến trúc phân tầng, luồng dữ liệu, cơ chế ra quyết định và các điểm giới hạn kỹ thuật của hệ thống Self-Healing.

---

## 1. Mục đích và Bài toán hệ thống

Hệ thống Self-Healing được thiết kế theo mô hình **Vòng lặp điều khiển khép kín (Closed-Loop Assurance / MAPE-K)**, đóng vai trò lớp đảm bảo tự động (Assurance Layer) cho **Intent-Based Networking (IBN)** trên hạ tầng SDN/SD-WAN.

### Các vấn đề hệ thống giải quyết
1. **Nhược điểm của phản ứng thủ công & Rule-based tĩnh:** Trong mạng SDN tập trung, các sự cố đa tầng (đứt liên kết trunk, sập cổng access, xung đột/tràn bảng flow OpenFlow, hoặc quá tải/treo controller) gây mất kết nối end-to-end và tăng packet loss. Giải pháp dựa trên quy tắc tĩnh (Rule-based) thường mất $\ge 45\text{s}$ để xử lý và thiếu cái nhìn tổng thể về sức khỏe controller (CPU, RAM) kết hợp trạng thái Data Plane.
2. **Bài toán nghẽn chủ động & Small Sample Size tại biên SD-WAN:**
   * Các đợt bùng nổ lưu lượng (ví dụ: lịch sao lưu dữ liệu) hoặc suy giảm chất lượng liên kết (tăng jitter/packet loss khi link chưa down) làm rớt luồng thời gian thực (VoIP, Video) trước khi hệ thống hậu phát kịp kích hoạt.
   * Các tuyến WAN mới hoặc tuyến dự phòng (5G, LTE) thiếu dữ liệu lịch sử (Cold Start), dẫn đến overfitting nếu huấn luyện mô hình dự báo từ đầu, trong khi thiết bị biên lại không có GPU và yêu cầu độ trễ suy luận $< 5\text{ms}$.

### Mục tiêu định lượng
* **Nhánh Hậu phát (Reactive):** Phát hiện, phân loại và khôi phục 4 nhóm sự cố SDN (`LINK_FAULT`, `PORT_FAULT`, `FLOW_ERROR`, `FAUCET_RELOAD`) với thời gian phục hồi trung bình $\le 30\text{s}$ (đạt $26 \pm 11\text{s}$ trên Base Topology), tỷ lệ mất gói proxy $PL_{\text{proxy}} \le 3.2\%$, tỷ lệ lỗi OpenFlow $\le 0.38$ lỗi/bước và độ chính xác chọn hành động $> 85\%$.
* **Nhánh Tiền phát (Proactive):** Dự báo lưu lượng trước $15 - 30\text{s}$ trên CPU biên với độ trễ suy luận $< 5\text{ms}$, chủ động điều hướng luồng ưu tiên và triệt tiêu hiện tượng dao động tuyến (route flapping).

---

## 2. Các thành phần chính (Kiến trúc 4 lớp)

Hệ thống được tổ chức thành 4 lớp chức năng phối hợp theo chu kỳ 10 giây, cùng một môi trường huấn luyện/giả lập ngoại tuyến:

### Lớp 1: Data Plane & SD-WAN Overlay
* **Hạ tầng chuyển mạch:** Các OpenFlow Switch (`s1, s2, s3` ở Base Tree Topology; mở rộng lên Linear 8-switch và Fat-tree 16-switch trên Mininet) giao tiếp qua giao thức OpenFlow v1.3.
* **Liên kết WAN:** Đa đường truyền kết hợp giữa đường trục chính (MPLS) và các đường phụ/dự phòng (5G, LTE, Internet Broadband, VPN).

### Lớp 2: Monitoring & Telemetry Stack
* **Exporters:**
  * `Faucet Exporter (:9302)`: Thu thập mức tiêu thụ CPU của tiến trình controller.
  * `Gauge Exporter (:9303)` & `telemetry_exporter.py`: Đọc trạng thái thực tế từ nhân Linux (`/sys/class/net/`) để lấy số switch kết nối, gói tin truyền (`tx_packets`), trạng thái vật lý cổng (`carrier`) và lỗi truyền (`tx_errors`).
  * `Node Exporter (:9100)`: Thu thập dung lượng RAM thực (`resident`) và bộ nhớ ảo (`virtual`).
* **Prometheus Server (`:9091`):** Scrape định kỳ mỗi **10 giây** và lưu trữ chuỗi thời gian (TSDB).
* **Telemetry Collector (`ai_engine/telemetry/`):**
  * `PrometheusClient`: Truy vấn HTTP API `/api/v1/query`, có cơ chế retry và fallback về `last_known` khi mất kết nối tạm thời.
  * `FaultLogReader`: Đọc `fault_log.json` (do Fault Injector ghi) từ cuối lên để xác định nhãn lỗi hiện tại $\phi_t$ và thời gian tồn tại $\delta_t$.
  * `ContextMetadataParser`: Truy vấn per-datapath để trích xuất vị trí sự cố chi tiết (`target_dpid`, `target_port`, `error_cookie`).
  * `VectorAssembler`: Hợp nhất thành State Vector 8 chiều ($s_t$), xử lý tách biệt giữa chỉ số tức thời (**Gauge**) và chỉ số sai phân chu kỳ 10s (**Delta**).

### Lớp 3: Decision & Intelligence Engine (2 nhánh độc lập)

#### A. Nhánh Tiền phát — Proactive Engine (`ai_engine/proactive/`)
* **Tiền xử lý & Dự báo (`lstm_model.py`, `bandwidth_predictor.py`):**
  * Pipeline làm sạch 4 bước: Lọc dị biệt `MAD` ($n=3.0$) $\rightarrow$ Điền khuyết `KNN` ($K=5$) $\rightarrow$ Chuẩn hóa `Min-Max [0, 1]` $\rightarrow$ Tạo cửa sổ trượt (`Sliding Window`).
  * Kiến trúc `BandwidthLSTM_Torch` (`EdgeLSTMModel`): 2 tầng LSTM (64 hidden units, Dropout 0.2) + Dense(32, ReLU) + Dense(1, Linear), khoảng 52,545 tham số (~200–250KB).
  * **Transfer Learning:** Pre-train trên miền nguồn giàu dữ liệu (MPLS / `int.csv`), sau đó chuyển giao trọng số sang miền đích ít mẫu (5G, LTE / `isp.csv`) và fine-tune (có hỗ trợ đóng băng tầng LSTM 1 để giữ bộ lọc đặc trưng thời gian tổng quát).
* **Bộ điều phối 3 nguyên tắc (`proactive_engine.py`):**
  1. **Admission Control (`admission_control.py`):** Cắm cờ `PRE-CONGESTION` khi utilization dự báo vượt **85%** (chỉ gỡ cờ khi hạ xuống dưới **70%** theo cơ chế Hysteresis) và loại các tuyến này khỏi danh sách ứng viên cứu trợ; dùng *Least Bad Fallback* nếu tất cả tuyến đều nghẽn.
  2. **Dampening Manager (`dampening_manager.py`):** Áp dụng Hold-down Timer (**60s** cho Real-time, **30s** cho Elastic) ngay sau khi chuyển tuyến để chống ping-pong flapping; tự động hủy khóa (*Emergency Override*) nếu tuyến hiện tại bị `DOWN` hoặc mất gói $> 30\%$.
  3. **Flow Classifier (`flow_classifier.py`):** Phân tách luồng **Real-time** (VoIP, Video — ưu tiên MPLS/5G) và **Elastic** (Backup, Sync — ưu tiên đẩy sang INET/VPN) dựa trên điểm an toàn nhân trọng số tuyến đường.

#### B. Nhánh Hậu phát — Reactive Engine (`ai_engine/environment/` & `ai_engine/ppo_agent/`)
* **Adapter dữ liệu (`dataset_loader.py`):** Đọc file CSV 15 cột, chuẩn hóa 8 cột trạng thái về `[0, 1]` cho mạng nơ-ron, đồng thời giữ `scaler` để `inverse_transform()` về giá trị thô phục vụ tính hàm thưởng.
* **Hàm phần thưởng (`reward_calculator.py`):** Thiết kế theo cơ chế **Severity-Weighted** bất đối xứng ($\beta(\phi_t) > |\rho(\phi_t)|$), phạt nặng theo số cổng sập ($-2 \cdot p_{\text{down}}$), lỗi OpenFlow ($-f_{\text{err}}$), mức nghiêm trọng lỗi ($-\rho$) và thời gian kéo dài ($-\delta_t$). Thưởng $+2.0$ cho `No-op` khi mạng khỏe, phạt $-1.0$ nếu can thiệp thừa, và thưởng cố định $+20.0$ cho `FAUCET_RELOAD`.
* **Môi trường & Tác tử (`sdn_gym_env.py`, `train.py`):** Môi trường chuẩn Gymnasium (`Box(8,)` $\rightarrow$ `Discrete(4)`). Tác tử PPO (`MlpPolicy` `[64, 64]` với `tanh`, `clip_range=0.35`, `lr=2.5e-4`) nhận trực tiếp vector 8D đã chuẩn hóa để xuất ra 1 trong 4 hành động: `0: No-op`, `1: Reset ports`, `2: Restart switch`, `3: Bespoke self-heal`.

### Lớp 4: Control & Execution Plane (Two-Tier Targeting)
* **Cơ chế định vị 2 tầng:**
  * **Tầng Macro (PPO Agent):** Quyết định *loại hành động* ($a_t \in \{0,1,2,3\}$) từ vector tổng hợp $s_t$.
  * **Tầng Micro (`ContextMetadata` + Execution Engine):** Ghép $a_t$ với định danh thiết bị cụ thể (`target_dpid`, `target_port`, `error_cookie`).
* **SDN Controller (`Faucet`, cổng `6653`):** Chuyển đổi thành lệnh OpenFlow v1.3 (`OFPPC_PORT_DOWN`/`UP`, `OFPFC_DELETE` + tái nạp flow rule, hoặc tái khởi động kết nối Datapath).

*(Phục vụ huấn luyện & kiểm thử còn có **Fault Injector** tiêm kịch bản lỗi tự động vào Mininet và ghi `fault_log.json` để làm ground-truth gán nhãn cho quá trình train).*

---

## 3. Cách hoạt động (Diễn đạt quá trình vận hành)

Toàn bộ hệ thống tự phục hồi vận hành như một **vòng lặp khép kín liên tục theo chu kỳ 10 giây**. Thay vì chờ sự cố tích tụ rồi mới xử lý thủ công, hệ thống lặp đi lặp lại bốn giai đoạn: **Quan sát trạng thái mạng, Phân tích nguy cơ hoặc lỗi, Ra quyết định điều chỉnh, và Thực thi xuống thiết bị**, sau đó lại tiếp tục quan sát kết quả ở chu kỳ kế tiếp.

### Bước 1: Thu thập và làm sạch dữ liệu giám sát (Mỗi 10 giây)
Ở điểm bắt đầu của mỗi chu kỳ, Prometheus tự động quét số liệu từ ba nguồn: mức tiêu thụ CPU của bộ điều khiển Faucet, bộ nhớ RAM thực/ảo của tiến trình hệ thống, và các chỉ số giao thông mạng thực tế (số gói tin gửi đi, số lỗi OpenFlow, số switch đang kết nối, số lần ngắt kết nối và số cổng đang bị tắt). 

Ngay sau đó, bộ thu thập Telemetry (Telemetry Collector) gọi API của Prometheus để lấy về 8 chỉ số này. Với những con số đo trạng thái tức thời tại thời điểm kiểm tra (như RAM đang chiếm dụng, số switch đang kết nối hay số cổng đang tắt), hệ thống giữ nguyên giá trị đo được. Riêng với các bộ đếm cộng dồn theo thời gian (như thời gian CPU đã chạy, tổng số gói tin đã gửi hay tổng số lỗi đã phát sinh), hệ thống lấy giá trị hiện tại trừ đi giá trị của 10 giây trước đó để biết chính xác *tốc độ biến động* trong đúng một chu kỳ; nếu bộ điều khiển vừa khởi động lại khiến bộ đếm quay về 0, hệ thống lấy luôn giá trị mới làm mức biến động. Song song với việc tổng hợp 8 con số này thành một vector trạng thái toàn cục, hệ thống cũng truy vấn chi tiết theo từng switch để ghi nhận sẵn "địa chỉ" cụ thể của nơi đang có vấn đề (switch nào, cổng số mấy, hoặc mã luồng nào bị lỗi).

### Bước 2: Phân nhánh xử lý — Chủ động phòng ngừa hay Khẩn cấp sửa lỗi
Khi đã có bức tranh sức khỏe mạng trong tay, hệ thống đưa dữ liệu vào hai nhánh trí tuệ nhân tạo hoạt động song song tùy theo tình huống:

* **Khi mạng chưa sập nhưng có dấu hiệu sắp nghẽn (Nhánh Tiền phát):**
  Dữ liệu lưu lượng theo chuỗi thời gian trên từng tuyến WAN (như MPLS, 5G hay Internet phụ) được đưa qua bộ tiền xử lý để lọc nhiễu bất thường, điền khuyết nếu thiếu mẫu và đưa về cùng một thang đo chuẩn. Mô hình LSTM gọn nhẹ (đã được học chuyển giao từ các tuyến trục giàu dữ liệu sang các tuyến biên ít mẫu) sẽ dự đoán mức sử dụng băng thông trong 15 đến 30 giây tới. Nếu phát hiện tuyến chính sắp vượt ngưỡng an toàn 85%, bộ điều phối lập tức cắm cờ báo động tiền nghẽn và loại tuyến này khỏi danh sách nhận thêm lưu lượng mới (cờ chỉ được gỡ khi tải dự báo hạ xuống dưới 70%). Tiếp đó, hệ thống phân loại các luồng đang chạy: các luồng nhạy cảm với độ trễ như cuộc gọi VoIP hay hội nghị video được ưu tiên chuyển sang tuyến phụ tốt nhất còn rảnh, trong khi các luồng sao lưu dữ liệu chịu được trễ có thể dời sang đường khác để nhường chỗ. Ngay khi vừa chuyển đường xong, một bộ đếm khóa chống rung lắc được bật lên trong 30 đến 60 giây để giữ luồng ổn định trên tuyến mới, tránh nhảy qua nhảy lại liên tục; chỉ khi tuyến mới bất ngờ đứt hẳn hoặc mất quá 30% gói tin thì hệ thống mới phá khóa để cứu hộ khẩn cấp.

* **Khi sự cố thực sự đã xảy ra (Nhánh Hậu phát):**
  Khi mạng xuất hiện lỗi thực tế như đứt liên kết, sập cổng mạng, xung đột luật chuyển tiếp OpenFlow hay switch mất kết nối với controller, vector trạng thái 8 chiều được chuẩn hóa về đoạn từ 0 đến 1 và đưa thẳng vào mạng nơ-ron của tác tử PPO. Điểm đáng chú ý là khi vận hành thực tế, tác tử này không cần phải chạy thêm một bước đoán tên lỗi riêng lẻ; nhờ đã được huấn luyện kỹ bằng cơ chế thưởng phạt trước đó, nó nhìn thẳng vào hình thái của 8 con số để chọn ngay một trong bốn hành động: giữ nguyên hiện trạng nếu mạng bình thường, khởi động lại cổng bị tắt, khởi động lại switch bị treo/mất kết nối, hoặc xóa các luật luồng bị hỏng để nạp lại luật sạch. Nhờ hàm phần thưởng đánh phạt nặng gấp đôi đối với lỗi cổng vật lý so với lỗi luồng dữ liệu, khi nhiều sự cố xảy ra cùng lúc, tác tử sẽ tự nhiên ưu tiên khôi phục phần kết nối vật lý trước rồi mới dọn dẹp bảng luồng sau.

### Bước 3: Định vị hai tầng và Thực thi xuống đúng thiết bị
Quyết định mà tác tử PPO đưa ra ở bước trên mới chỉ dừng ở mức tổng quát (ví dụ: "cần khởi động lại cổng" chứ chưa nói rõ là cổng nào). Lúc này, cơ chế định vị hai tầng phát huy tác dụng: bộ thực thi sẽ ghép loại hành động vừa chọn với thông tin ngữ cảnh đã thu thập ở Bước 1 (chẳng hạn `target_dpid` là `s1` và `target_port` là `2`). Bộ điều khiển SDN Faucet nhận lệnh hoàn chỉnh này và phát bản tin OpenFlow tương ứng xuống đúng cổng số 2 trên switch `s1` để hạ rồi nâng lại cổng, hoặc xóa đúng mã luồng lỗi trên switch `s2` và đẩy lại luật mới.

### Bước 4: Đóng vòng lặp kiểm chứng
Sau khi lệnh điều khiển được gửi xuống hạ tầng mạng, hệ thống chờ đến chu kỳ 10 giây tiếp theo. Đội ngũ giám sát lại thu thập bộ 8 chỉ số mới: nếu cổng mạng đã lên lại bình thường hoặc số lỗi OpenFlow đã về 0, tác tử ở chu kỳ mới sẽ chuyển về trạng thái giữ nguyên (không can thiệp thừa), khép lại một vòng tự phục hồi hoàn chỉnh và tiếp tục canh gác mạng ở các chu kỳ sau.

---

## 4. Dữ liệu vào và ra

### Dữ liệu đầu vào (Inputs)
| Nguồn dữ liệu | Thành phần nhận | Chi tiết |
| :--- | :--- | :--- |
| **8 chỉ số Telemetry** | `VectorAssembler` $\rightarrow$ `PPO Agent` | `Δccpu` (Delta), `cres_mem` (Gauge), `cvirt_mem` (Gauge), `Δfsent` (Delta), `Δferr` (Delta), `fconn` (Gauge), `Δfdisc` (Delta), `pdown` (Gauge). |
| **Context Metadata** | `ContextMetadataParser` $\rightarrow$ `Execution Engine` | `target_dpid` (ID switch lỗi), `target_port` (cổng lỗi), `error_cookie` (mã flow rule lỗi). |
| **Ground-truth Log** | `FaultLogReader` $\rightarrow$ `RewardCalculator` | `fault_label` ($\phi_t \in$ 7 lớp lỗi) và `duration` ($\delta_t$ tính bằng giây) — chỉ dùng khi gán nhãn dataset / train / evaluate. |
| **Chuỗi lưu lượng WAN** | `BandwidthPredictor` (LSTM-TL) | Chuỗi thời gian băng thông/utilization theo từng tuyến (cửa sổ trượt $W=6$ hoặc $W=10$ bước tùy cấu hình). |

### Dữ liệu đầu ra (Outputs)
* **Dataset trung gian:** File `sdn_telemetry_dataset.csv` gồm **15 cột** (`timestamp`, 8 cột state, `fault_label`, `duration`, `target_dpid`, `target_port`, `error_cookie`, `data_quality`).
* **Từ Nhánh Tiền phát:** Giá trị utilization dự báo cho 15–30s tới, cờ trạng thái `PRE-CONGESTION`, và quyết định chuyển luồng ưu tiên sang tuyến an toàn.
* **Từ Nhánh Hậu phát:** Chỉ số hành động $a_t \in \{0, 1, 2, 3\}$ kết hợp Context Metadata thành lệnh OpenFlow/hệ thống cụ thể gửi qua Faucet Controller xuống thiết bị đích.
* **Chỉ số đánh giá (KPIs):** Thời gian phục hồi $T_{\text{recovery}}$, tỷ lệ mất gói proxy $PL_{\text{proxy}}$, tỷ lệ lỗi OpenFlow $OF_{\text{error\_rate}}$, tỷ lệ phục hồi thành công $SRR$ (cho Hậu phát); và $MAPE$, $RMSE$, $R^2$ (cho Tiền phát).

---

## 5. Giới hạn, Điều kiện vận hành và Rủi ro kỹ thuật

### Giới hạn hiện tại của hệ thống
1. **Khoảng trống tích hợp Live trên nhánh Hậu phát (`Stub Execution`):** Trong chế độ huấn luyện/kiểm thử offline với CSV, `SDNGymEnv.step()` mới dừng ở việc ghi log hành động (stub) chứ chưa gọi trực tiếp API của Faucet Controller. Ngoài ra, `target_dpid` và `target_port` hiện mới truyền qua `info` dict chứ chưa tham gia vào hàm reward; khi đưa vào vận hành live cần bổ sung lớp `FaucetExecutor` kết nối trực tiếp controller.
2. **Không khắc phục được lỗi vật lý thuần túy:** Hệ thống chỉ thực thi lệnh ở tầng phần mềm (bật/tắt port logic, xóa/nạp flow rule, restart tiến trình switch, điều hướng sang link dự phòng). Nếu cáp vật lý bị đứt hẳn hoặc phần cứng hỏng nguồn mà không có tuyến dự phòng, hệ thống chỉ có thể cô lập lỗi chứ không thể tự khôi phục phần cứng.
3. **Phụ thuộc độ phủ và chất lượng Dataset:** Để huấn luyện PPO (10,000 timesteps) không bị overfitting hoặc lặp episode, dataset cần đạt tối thiểu $\ge 500$ mẫu có `data_quality='OK'` và có mặt đầy đủ các nhãn sự cố (kỳ vọng mỗi nhãn $> 5\%$ tổng số mẫu).

### Điều kiện tiên quyết để chạy
* **Hạ tầng:** Môi trường Linux (Ubuntu 20.04/22.04 hoặc WSL2), Mininet v2.3+, Faucet SDN Controller (`:6653`), Prometheus (`:9091`) với các exporter hoạt động ổn định.
* **Thư viện:** Python 3.8+, `torch`, `gymnasium`, `stable-baselines3`, `pandas`, `scikit-learn`.
* **Độ dự phòng liên kết:** Nhánh Tiền phát yêu cầu topology có ít nhất 2 tuyến WAN trở lên (ví dụ MPLS + 5G/INET) để có đích đến khi thực hiện preemptive steering.

### Rủi ro và Điểm cần lưu ý khi tinh chỉnh
* **Rủi ro lọc nhiễu MAD cắt nhầm đỉnh tải thật:** Nếu đặt hệ số $n$ trong `MADOutlierFilter` quá nhỏ (ví dụ $n=1$ hoặc $2$), bộ lọc có thể coi nhầm một đợt tăng lưu lượng đột biến thực sự (real traffic burst) là điểm dị biệt và cắt phẳng nó đi, khiến LSTM dự báo thấp hơn thực tế và cắm cờ `PRE-CONGESTION` bị trễ.
* **Rủi ro tràn biên Min-Max Scaling (Out-of-bounds):** Khi lưu lượng thực tế vượt qua giá trị $X_{\max}$ của tập huấn luyện, giá trị sau chuẩn hóa sẽ vượt ngưỡng $1.0$, dễ gây sai lệch suy luận cho cả LSTM và PPO. Hệ thống bắt buộc phải bật **Clipping `[0.0, 1.0]`** khi chạy live inference.
* **Suy giảm hiệu năng khi mở rộng quy mô Topology:** Khi chuyển từ Base Topology (3 switch) lên Linear (8 switch) hoặc Fat-tree (16 switch), thời gian phục hồi trung bình tăng tương ứng từ $26\text{s}$ lên $34\text{s}$ và $42\text{s}$. Cần chạy bước Transfer Learning (fine-tune ~5,000 steps) cho từng quy mô mạng mới thay vì dùng trực tiếp trọng số cũ.

---

## 6. Bảng thuật ngữ kỹ thuật cốt lõi

| Thuật ngữ | Định nghĩa trong ngữ cảnh hệ thống |
| :--- | :--- |
| **MAPE-K** | Mô hình vòng lặp tự trị gồm 4 pha *Monitor – Analyze – Plan – Execute* xoay quanh kho tri thức chung (*Knowledge*). |
| **State Vector 8D ($s_t$)** | Vector 8 chiều biểu diễn trạng thái toàn cục của mạng tại bước thời gian $t$, hợp nhất từ số liệu Controller (CPU, RAM, OpenFlow) và Data Plane (Port down). |
| **Gauge vs. Delta Metric** | *Gauge* là giá trị đo tức thời tại thời điểm scrape; *Delta* là phần chênh lệch phát sinh trong đúng 1 chu kỳ 10s ($\Delta x_t = x_t - x_{t-1}$). |
| **Two-Tier Targeting** | Kiến trúc tách biệt giữa quyết định cấp **Macro** (AI chọn *loại hành động* $a_t$) và gắn kết cấp **Micro** (Parser xác định *thiết bị/cổng đích* DPID/Port/Cookie). |
| **Severity-Weighted Reward** | Hàm thưởng đánh trọng số theo mức độ nghiêm trọng của sự cố, thiết kế bất đối xứng ($\beta > |\rho|$) để ép Agent ưu tiên cứu mạng và tránh can thiệp thừa. |
| **Clip Range ($\epsilon = 0.35$)** | Tham số giới hạn mức thay đổi chính sách trong hàm mục tiêu $L^{\text{CLIP}}$ của PPO, giúp quá trình cập nhật trọng số ổn định. |
| **Transfer Learning & Layer Freezing** | Kỹ thuật kế thừa trọng số từ mô hình đã pre-train ở miền giàu dữ liệu sang miền ít dữ liệu; có thể đóng băng tầng đầu (`requires_grad = False`) để tránh catastrophic forgetting. |
| **Hysteresis (85% / 70%)** | Cơ chế hai ngưỡng trễ khi cắm/gỡ cờ `PRE-CONGESTION` nhằm tránh trạng thái bật/tắt cờ liên tục khi lưu lượng dao động quanh ngưỡng. |
| **Hold-down Timer & Emergency Override** | Bộ đếm khóa tuyến (30s/60s) sau khi chuyển hướng để chống flapping; tự động bị vô hiệu hóa ngay lập tức nếu tuyến hiện tại sập (`DOWN`) hoặc mất gói $> 30\%$. |

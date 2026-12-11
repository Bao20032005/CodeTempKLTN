@workspace Tôi muốn bạn đóng vai trò Senior ML Engineer để triển khai và tích hợp phương pháp từ bài báo **"Network Traffic Prediction Based on LSTM and Transfer Learning" (IEEE Access, 2022, DOI: 10.1109/ACCESS.2022.3199372)** vào hệ thống dự báo lưu lượng mạng SD-WAN hiện tại (`src/ai_engine/proactive/`).

Trước khi viết bất kỳ dòng code nào, hãy đọc kỹ toàn bộ đặc tả trích xuất từ bài báo dưới đây và **trả lời/xác nhận rõ ràng 10 câu hỏi chốt thiết kế** để đảm bảo chúng ta triển khai bám sát 100% bài báo nhưng vẫn tương thích với hệ thống hiện tại.

---

### PHẦN 1: ĐẶC TẢ KỸ THUẬT TỪ BÀI BÁO CẦN BÁM SÁT
1. **Tiền xử lý dữ liệu (Data Preprocessing - Section III.A):**
   - **Outlier Detection:** Dùng thuật toán **MAD (Median Absolute Deviation)** theo công thức: tính $X_{median}$, tính $bias = |X_i - X_{median}|$, tính $MAD = bias_{median}$, và kẹp (clip) các giá trị vượt ngưỡng về $X_{median} \pm n \cdot MAD$.
   - **Missing Values:** Dùng thuật toán **KNN Imputer** (khoảng cách Euclidean cho dữ liệu liên tục).
   - **Data Scaling:** Dùng **Min-Max Normalization** đưa dữ liệu về đoạn $[0, 1]$ theo công thức $X' = (X - X_{min}) / (X_{max} - X_{min})$.
   - **Supervised Framing:** Dùng cửa sổ trượt (Sliding Window) với `step_size = 10` (hoặc đồng bộ với `W` của hệ thống), `batch_size = 10`, `input_size = 1` (univariate).
2. **Kiến trúc & Siêu tham số (Model & Training - Section III.B & IV.A):**
   - Framework: **PyTorch**.
   - Hàm mất mát (Loss): **MSE** ($MSE = \frac{1}{m}\sum(y_i - \hat{y}_i)^2$).
   - Optimizer: **Adam**, `learning_rate = 0.02`, `epochs = 50`.
3. **Cơ chế Học chuyển giao (Parameter Transfer - Section III.C):**
   - **Giai đoạn 1 (Source Domain):** Huấn luyện mô hình gốc trên tập dữ liệu nguồn dồi dào (10.000 mẫu, 50 epochs) và lưu toàn bộ mô hình (`torch.save`).
   - **Giai đoạn 2 (Target Domain):** Nạp lại mô hình nguồn (`torch.load`), đưa dữ liệu miền đích đã tiền xử lý vào huấn luyện tiếp (fine-tune 50 epochs) trên các tập mẫu nhỏ (`10`, `100`, `1.000` mẫu).
4. **Đánh giá & Đối chứng (Evaluation - Section IV.B):**
   - Thước đo chính: **RMSE**, **MAE**, **MAPE**, **$R^2$**.
   - Phải chạy thực nghiệm đối chứng song song giữa **Transfer Learning Model** vs. **Direct Training Model** (train từ đầu không qua transfer) trên cùng tập test (10.000 mẫu) và kiểm thử cả chiều **Forward Transfer** (MPLS/Backbone $\rightarrow$ 5G/LTE) lẫn **Reverse Transfer** (5G/LTE $\rightarrow$ MPLS).

---

### PHẦN 2: CÂU HỎI YÊU CẦU ANTIGRAVITY LÀM RÕ & ĐỀ XUẤT TRƯỚC KHI CODE

Hãy phân tích codebase hiện tại (`src/ai_engine/proactive/lstm_model.py` và `tests/test_proactive.py`) và trả lời chi tiết từng câu hỏi sau:

1. **Tham số tiền xử lý:** Trong hàm lọc nhiễu MAD và nội suy KNN, bạn sẽ cài đặt hệ số $n$ (mặc định $n=3$) và số láng giềng $K$ (mặc định $K=5$) như thế nào? Làm sao để lưu trạng thái `(X_median, MAD, X_min, X_max)` vào file `scaler_*.pkl` để khi suy luận thời gian thực (inference) không bị rò rỉ dữ liệu (data leakage) và xử lý được lỗi tràn biên (out-of-bounds) nếu lưu lượng thực tế vượt `X_max`?
2. **Đồng bộ kiến trúc mạng:** Bài báo dùng `step_size = 10`, `lr = 0.02`, `50 epochs`, trong khi `BandwidthLSTM_Torch` hiện tại của dự án dùng 2 tầng LSTM 64 units (`W = 6`, `H = 2`). Bạn sẽ thiết kế tham số cấu hình (config) như thế nào để có thể chạy được **cả 2 chế độ**: (a) tái lập nguyên bản bài báo (`step_size=10, lr=0.02`) và (b) chế độ tối ưu cho SD-WAN (`W=6, H=2, lr fine-tune nhỏ hơn`)?
3. **Chiến lược Fine-tuning (Đóng băng tầng):** Khi thực hiện `Parameter Transfer` (Mục III.C.2), bài báo nạp toàn bộ trọng số và cập nhật tất cả các tầng. Bạn sẽ viết hàm `transfer_train()` hỗ trợ cả 2 tùy chọn: `freeze_lstm=False` (full fine-tuning giống hệt bài báo) và `freeze_lstm=True` (chỉ train lại các lớp Linear/FC) để so sánh hiệu quả trên tuyến 5G và LTE chứ?
4. **Cấu trúc module & File lưu trữ:** Bạn dự định tách thêm các file nào trong `src/ai_engine/proactive/` (ví dụ: `preprocessing.py`, `transfer_trainer.py`, `evaluate_ablation.py`) để không phá vỡ 34 unit tests đang chạy xanh (`PASSED`) hiện tại?
5. **Kịch bản kiểm thử từng thành phần (Unit & Ablation Tests):** Bạn sẽ viết các hàm test cụ thể nào trong `tests/test_transfer_learning.py` để chứng minh từng thành phần hoạt động đúng như bài báo:
   - Test 1: Bộ lọc MAD làm mượt đúng các điểm gai nhiễu nhân tạo và KNN điền đúng các giá trị `NaN`.
   - Test 2: Trọng số sau khi `save` từ Source Model và `load` sang Target Model khớp chính xác 100% trước khi fine-tune.
   - Test 3: Chạy thực nghiệm so sánh `Transfer Model` vs `Direct Training Model` ở các mốc dữ liệu `10`, `100`, `1.000` mẫu (chuyển giao từ `wan_mpls.csv` sang `wan_5g.csv` và `wan_lte.csv`), xuất ra bảng so sánh RMSE, MAPE, $R^2$ và vẽ biểu đồ đường cong loss (`Test loss vs. epoch` giống Hình 7 của bài báo) để kiểm chứng mức cải thiện hiệu năng?

---

**Yêu cầu hành động:** Hãy trả lời 5 câu hỏi trên kèm theo **sơ đồ luồng dữ liệu (Data Pipeline)** và **danh sách các file sẽ tạo/sửa**. Sau khi tôi duyệt phương án của bạn, chúng ta sẽ bắt đầu viết code.
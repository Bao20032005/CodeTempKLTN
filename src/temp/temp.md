

### Giai đoạn 1: Dữ liệu & Tiền xử lý (Data & Preprocessing)

*Mục tiêu: Hiểu rõ cách tác giả làm sạch nhiễu và biến chuỗi thời gian thô thành ma trận đầu vào cho mạng.*

1. **Ngưỡng của bộ lọc MAD (Median Absolute Deviation):** Trong công thức (1) điều chỉnh điểm dị biệt ($X_{median} \pm n \cdot MAD$), hệ số $n$ được chọn bằng bao nhiêu (ví dụ $n=3$) và giá trị $n$ này có thay đổi giữa tập nguồn (`int`) và tập đích (`isp`) hay không?


2. **Tham số nội suy K-Nearest Neighbors (KNN):** Khi điền dữ liệu bị khuyết (missing values), giá trị $K$ (số láng giềng gần nhất) được chọn là bao nhiêu, và việc tính khoảng cách Euclidean được thực hiện trên cửa sổ thời gian cục bộ hay trên toàn bộ tập dữ liệu?


3. **Phạm vi chuẩn hóa Min-Max Scaling:** Khi chuẩn hóa về đoạn $[0, 1]$, cặp giá trị $(X_{min}, X_{max})$ được tính riêng biệt trên từng miền (Source tính riêng, Target tính riêng) hay dùng chung một bộ tham số? Nếu tính riêng, làm sao tránh hiện tượng lệch phân phối (covariate shift) khi chuyển giao trọng số?


4. **Cấu trúc tensor đầu vào/đầu ra (Supervised Data):** Ở Mục IV.A tác giả ghi `step size = 10` và `input size = 1`, nhưng trong Hình 3 và Hình 6 lại vẽ kích thước tầng là `(None, 1, 23)` và `(None, 23)`. Chính xác thì cửa sổ trượt đầu vào có chiều dài bao nhiêu bước thời gian và bài toán đang dự báo 1 bước (single-step) hay nhiều bước (multi-step) tiếp theo?



---

### Giai đoạn 2: Cấu trúc Mô hình & Cơ chế Học chuyển giao (Architecture & Transfer Learning)

*Mục tiêu: Nắm rõ kiến trúc mạng PyTorch và cách đóng/mở các lớp khi fine-tune.*

5. **Chi tiết kiến trúc PyTorch:** Số lượng tầng ẩn (hidden layers), số lượng nút (hidden units) trong mỗi tầng LSTM và hàm kích hoạt ở tầng đầu ra cuối cùng là gì (Hình 6 vẽ hàm `sigmoid`, nhưng thực tế dự báo hồi quy thường dùng tuyến tính `Linear` hoặc `ReLU`)?


6. **Chiến lược đóng băng tầng (Layer Freezing vs. Full Fine-tuning):** Trong Mục III.C.2, tác giả nêu *"lưu toàn bộ mô hình và nạp lại tất cả"* (`save complete model and load all`). Khi huấn luyện lại trên miền đích (`isp`), toàn bộ trọng số các cổng của LSTM đều được cập nhật tiếp hay có đóng băng (freeze) tầng LSTM và chỉ huấn luyện lại tầng đầu ra (Fully Connected)?


7. **Điều chỉnh siêu tham số khi Fine-tune:** Cả giai đoạn huấn luyện nguồn (10.000 mẫu) và huấn luyện lại trên đích (1.000 mẫu) đều dùng chung `learning rate = 0.02` và `50 epochs` với optimizer Adam. Việc giữ nguyên `lr = 0.02` khá lớn ở giai đoạn 2 có gây ra hiện tượng "quên thảm họa" (catastrophic forgetting — làm mất kiến thức đã học từ miền nguồn) hay không?


8. **Tính chất truyền ngược (Reverse Transfer):** Trong Bảng 2, tác giả chứng minh chuyển giao ngược từ `isp` sang `int` cũng hiệu quả. Điều kiện tiên quyết về độ tương đồng phân phối thống kê giữa miền nguồn và miền đích (ví dụ: hệ số tương quan, chu kỳ ngày/đêm) phải đạt mức nào thì Transfer Learning mới phát huy tác dụng thay vì gây phản tác dụng (Negative Transfer)?



---

### Giai đoạn 3: Triển khai Hệ thống (Deployment & Production)

*Mục tiêu: Đảm bảo mô hình chạy mượt trong môi trường thực tế, đặc biệt là hệ thống thời gian thực.*

9. **Quy trình cập nhật mô hình (Offline vs. Online):** Mô hình được huấn luyện lại theo định kỳ (batch retraining) hay cập nhật trực tuyến mỗi khi có gói dữ liệu mới đổ về? Nếu chạy thực tế, chi phí thời gian cho 50 epochs fine-tune trên CPU/GPU là bao nhiêu?


10. **Xử lý tràn biên (Out-of-bounds) khi suy luận:** Tác giả có cảnh báo ở Mục III.A.3 rằng nếu dữ liệu thực tế vượt ngoài khoảng $[X_{min}, X_{max}]$ lúc huấn luyện thì Min-Max Scaling sẽ bị lỗi tràn biên. Trong code triển khai thực tế, hệ thống xử lý tình huống lưu lượng tăng đột biến vượt đỉnh lịch sử như thế nào (cắt ngưỡng clipping hay cập nhật động `X_max`)?


11. **Đóng gói và quản lý phiên bản (Model Registry):** Khi áp dụng cho nhiều tuyến mạng khác nhau (như 5 tuyến WAN trong hệ thống của bạn), ta nên duy trì một mô hình nguồn (Base Model) dùng chung cho tất cả rồi rẽ nhánh ra 5 file trọng số riêng, hay mỗi tuyến lại cần một cặp `(model.pt, scaler.pkl)` độc lập?



---

### Giai đoạn 4: Kiểm thử & Đánh giá Thành phần (Testing & Ablation Evaluation)

*Mục tiêu: Xây dựng bộ tiêu chí đo lường khách quan để chứng minh từng khối trong kiến trúc thực sự mang lại giá trị.*

12. **Tách biệt tập dữ liệu (Data Leakage Check):** Trong Mục IV.A, tác giả lấy 1.000 dòng đầu để train và 10.000 dòng của chính tập `isp` để test. Làm sao đảm bảo 1.000 dòng huấn luyện không nằm trùng bên trong 10.000 dòng kiểm thử, và thứ tự thời gian (không xáo trộn ngẫu nhiên `shuffle=False`) được tuân thủ nghiêm ngặt?


13. **Đánh giá từng thành phần tiền xử lý (Ablation Study on Preprocessing):** Nếu loại bỏ bước lọc nhiễu MAD hoặc thay KNN bằng nội suy tuyến tính đơn giản, chỉ số RMSE thay đổi bao nhiêu phần trăm? (Để biết độ chính xác đến từ thuật toán Transfer Learning hay đến từ việc làm mượt dữ liệu).


14. **Tìm điểm bão hòa dữ liệu (Data Efficiency Curve):** Bài báo thử nghiệm ở các mốc `10`, `100`, và `1.000` dòng dữ liệu. Ở mốc dữ liệu bao nhiêu thì mô hình huấn luyện trực tiếp (Direct Training) đuổi kịp mô hình Transfer Learning để ta biết chính xác khi nào nên ngừng fine-tune?


15. **Đa dạng hóa thước đo đánh giá (Metrics):** Bài báo chỉ dùng duy nhất chỉ số **RMSE** (vốn nhạy cảm với giá trị lớn và phụ thuộc vào thang đo đã chuẩn hóa hay chưa). Nếu đánh giá thêm bằng **MAPE** (sai số phần trăm tương đối) và **$R^2$** trên dữ liệu đã giải chuẩn hóa (inverse transform về đơn vị Mbps/bps thực tế), độ lệch dự báo có còn giữ được mức cải thiện $>40\%$ không?


16. **Kiểm thử độ ổn định khởi tạo (Statistical Significance):** Mạng nơ-ron khởi tạo trọng số ngẫu nhiên nên kết quả mỗi lần chạy có thể lệch nhau. Các con số RMSE trong Bảng 1, 2, 3, 4 là kết quả của một lần chạy may mắn nhất hay là trung bình cộng và độ lệch chuẩn (mean ± std) qua ít nhất 5–10 lần chạy độc lập?




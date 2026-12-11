**Hàm Softmax** là một hàm kích hoạt (activation function) toán học đóng vai trò chuyển đổi các giá trị đầu ra thô của mạng nơ-ron thành một **phân bố xác suất chuẩn hóa** . Dưới đây là diễn giải chi tiết về cơ chế hoạt động, công thức toán học và ví dụ minh họa cách Softmax tạo ra xác suất cho 4 hành động trong mô hình PPO: 

# 1. Tại sao cần hàm Softmax? 

Ở lớp đầu ra của mạng nơ-ron (Actor Network), mô hình tính toán ra 4 giá trị số thực thô gọi là **logits** \\(z_0, z_1, z_2, z_3\\). Các giá trị logits này có nhược điểm: 

- Chúng có thể là **bất kỳ số thực nào** (âm, dương, rất lớn hoặc rất nhỏ, ví dụ: \\(-2.5, 0.1, 5.8, 12.0\\)). 

- Tổng của chúng **không bằng 1** (hoặc \\(100\%\\)). 

Hàm Softmax giải quyết vấn đề này bằng cách ép tất cả các giá trị về khoảng từ **0 đến 1** và đảm bảo **tổng xác suất của 4 hành động luôn đúng bằng \\(1\\) (\\(100\%\\))** . 

# 2. Công thức toán học và 2 đặc tính cốt lõi 

Công thức tính xác suất cho hành động thứ \\(i\\) (trong 4 hành động \\(0, 1, 2, 3\\)): \\P(a_i) = \frac{e^{z_i}}{\sum_{j=0}^{3} e^{z_j}} = \frac{e^{z_i}}{e^{z_0} + e^{z_1} + e^{z_2} + e^{z_3}}\\ 

Công thức này hoạt động dựa trên 2 nguyên lý toán học: 

- **Hàm mũ \\(e^{z_i}\\) (Exponential function):** 

- **Triệt tiêu số âm:** Vì cơ số \\(e \approx 2.718\\), \\(e^x\\) luôn dương với mọi số thực \\(x\ \). Điều này đảm bảo xác suất không bao giờ bị âm. 

- **Khuếch đại sự chênh lệch (Magnifying differences):** Hàm mũ tăng trưởng rất nhanh. Nếu một hành động có logit \\(z_i\\) lớn hơn các hành động khác một chút, giá trị \\ (e^{z_i}\\) của nó sẽ vượt trội hoàn toàn. Điều này giúp mạng nơ-ron thể hiện sự "ưu tiên vượt trội" cho hành động tốt nhất. 

- **Phép chia cho tổng \\(\sum e^{z_j}\\) (Normalization):** 

- Chia từng giá trị \\(e^{z_i}\\) cho tổng của cả 4 giá trị giúp quy đổi toàn bộ đầu ra về tỷ lệ phần trăm (tổng bằng \\(1.0\\) hay \\(100\%\\)). 

# 3. Ví dụ tính toán số liệu chi tiết 

Giả sử khi gặp sự cố **Lỗi luồng (FLOW_ERROR)** , mạng nơ-ron của PPO xuất ra 4 logits thô cho các hành động lần lượt là: 

- \\(z_0 = 1.0\\) (No-op) 

- \\(z_1 = 1.2\\) (Reset ports) 

- \\(z_2 = 1.3\\) (Restart switch) 

- \\(z_3 = 3.5\\) (Bespoke self-heal) 

Quy trình Softmax biến đổi như sau: 

- **Bước 1: Lấy mũ \\(e\\) cho từng logit:** 

- \\(e^{z_0} = e^{1.0} \approx 2.72\\) 

- \\(e^{z_1} = e^{1.2} \approx 3.32\\) 

- \\(e^{z_2} = e^{1.3} \approx 3.67\\) 

- \\(e^{z_3} = e^{3.5} \approx 33.12\\) 

   - **Bước 2: Tính tổng các giá trị mũ:** 

   - \\(\text{Tổng} = 2.72 + 3.32 + 3.67 + 33.12 = \mathbf{42.83}\\) 

   - **Bước 3: Chia từng giá trị cho Tổng để ra xác suất %:** 

   - \\(P(\text{Action 0}) = \frac{2.72}{42.83} \approx 0.0635 \implies \mathbf{6.4\%}\\) 

   - \\(P(\text{Action 1}) = \frac{3.32}{42.83} \approx 0.0775 \implies \mathbf{7.8\%}\\) 

   - \\(P(\text{Action 2}) = \frac{3.67}{42.83} \approx 0.0857 \implies \mathbf{8.6\%}\\) 

- \\(P(\text{Action 3}) = \frac{33.12}{42.83} \approx 0.7733 \implies \mathbf{77.3\%}\\) 

- **Nhận xét:** Mặc dù điểm thô \\(z_3 = 3.5\\) chỉ lớn gấp khoảng 3 lần \\(z_0 = 1.0\\), nhưng qua hàm mũ của Softmax, xác suất chọn **Action 3** đã vọt lên tới **77.3%** (gấp hơn 12 lần Action 0). 

# 4. Ý nghĩa của Softmax đối với thuật toán PPO 

1. **Cho phép lấy mẫu ngẫu nhiên (Sampling for Exploration):** Nhờ có tỷ lệ % rõ ràng (\ \(6.4\%, 7.8\%, 8.6\%, 77.3\%\\)), trong lúc huấn luyện, tác nhân PPO có thể tung xúc xắc theo phân bố này để vừa ưu tiên Action 3 vừa giữ khả năng khám phá các hành động khác. 

2. **Hỗ trợ lan truyền ngược (Backpropagation):** Hàm Softmax là một hàm liên tục và có đạo hàm (differentiable). Điều này cho phép PPO tính toán độ lệch gradient và cập nhật trực tiếp trọng số mạng nơ-ron qua thuật toán Lan truyền ngược khi nhận được phần thưởng (Reward) hoặc hình phạt (Penalty) từ môi trường. 

🤖 Bạn có muốn tìm hiểu xem thành phần **Entropy Bonus** trong hàm mục tiêu của PPO ảnh hưởng thế nào đến độ "phẳng" hay "dốc" của phân bố Softmax này không? 


Để xuất ra 4 số thô (được gọi là **logits** \\(z_0, z_1, z_2, z_3\\)), thuật toán PPO sử dụng một mạng nơ-ron có kiến trúc **Perceptron đa lớp (MLP Policy)** 1, 2. Mạng nơ-ron này hoạt động như một hàm toán học phức tạp biến đổi vector trạng thái 8 chiều đầu vào thành 4 giá trị đầu ra 1, 3. 

Dưới đây là chi tiết quy trình tính toán bên trong mạng nơ-ron từ đầu vào đến 4 số thô đầu ra: 

# 1. Đầu vào (Input Layer): Vector trạng thái 8 chiều 

Mỗi 10 giây, mạng nơ-ron nhận đầu vào là một vector trạng thái \\(s_t \in \mathbb{R}^8\\) gồm 8 chỉ số đo lường 1:\\[s_t = c_{cpu}, c_{res\_mem}, c_{virt\_mem}, f_{sent}, f_{err}, f_{conn}, f_{disc}, p_{down}^\top\\] 

# 2. Các lớp ẩn (Hidden Layers): Trích xuất đặc trưng 

Vector 8 số này được truyền qua các lớp ẩn (Hidden Layers) của mạng MLP 2: 

1. **Phép nhân ma trận và cộng độ lệch (Bias):** Tại mỗi lớp ẩn, dữ liệu đầu vào được nhân với một **Ma trận trọng số (\\(W\\))** và cộng với một **Vector độ lệch (\\(b\\))** . 

2. **Hàm kích hoạt phi tuyến (Non-linear Activation):** Kết quả sau phép tính tuyến tính được đưa qua một hàm kích hoạt (như Tanh hoặc ReLU) để giúp mạng nơ-ron học được các mối quan hệ phi tuyến phức tạp giữa các chỉ số mạng (ví dụ: mối tương quan giữa mức tăng CPU controller và số lượng lỗi OpenFlow \\(f_{err}\\)) 1. 

Công thức tổng quát tại lớp ẩn \\(k\\):\\h_k = \text{Activation}(W_k \cdot h_{k-1} + b_k)\\ 

# 3. Lớp đầu ra (Linear Output Layer): Tạo ra 4 số thô (Logits) 

Lớp cuối cùng của mạng nơ-ron Actor gồm **4 nơ-ron** đại diện cho 4 hành động rời rạc \\(A = \{0, 1, 2, 3\}\\) 3. 

Lớp này là một **lớp tuyến tính thuần túy (Linear Layer)** , không áp dụng bất kỳ hàm kích hoạt phi tuyến nào (chưa qua Softmax) 3. Phép tính tại đây diễn ra như sau: \\\begin{bmatrix} z_0 \\ z_1 \\ z_2 \\ z_3 \end{bmatrix} = W_{\text{out}} \cdot h_{\text{cuối}} + b_{\text{out}}\\ 

Trong đó: 

- \\(h_{\text{cuối}}\\) là vector đặc trưng thu được từ lớp ẩn cuối cùng. 

- \\(W_{\text{out}}\\) là ma trận trọng số của lớp đầu ra (kích thước \\(4 \times N_{\text{hidden}}\\)). 

- \\(b_{\text{out}} = b_0, b_1, b_2, b_3^\top\\) là vector bias của lớp đầu ra. 

Kết quả tính toán \\(z_0, z_1, z_2, z_3\\) chính là **4 giá trị logits thô** . Mỗi số \\(z_i\\) đại diện cho giá trị ưu tiên tuyến tính mà mạng nơ-ron gán cho hành động thứ \\(i\\) 3. 

# 4. Nhờ đâu mà 4 số thô này phản ánh đúng tình trạng lỗi? 

Ban đầu khi chưa huấn luyện, các trọng số \\(W\\) và bias \\(b\\) được khởi tạo ngẫu nhiên, nên 4 số thô \\(z_0, z_1, z_2, z_3\\) xuất ra hoàn toàn ngẫu nhiên. Trong quá trình huấn luyện: 

- Mỗi khi tác nhân đưa ra quyết định sai (ví dụ: xuất \\(z_1\\) cao để chọn Reset Port khi mạng đang khỏe mạnh), hệ thống trả về **hình phạt \\(-1\\)** 4, 5. 

- Thuật toán PPO tính toán **tín hiệu lợi thế (\\(\hat{A}_t\\))** và **gradient của hàm mục tiêu cắt giảm (\\(L^{\text{CLIP}}\\))** 6. 

- Thông qua quá trình **lan truyền ngược (Backpropagation)** , các trọng số \\(W\\) và bias \\(b\\) liên tục được cập nhật và điều chỉnh 6, 7. 

Sau hàng ngàn bước tương tác, bộ trọng số \\(W\\) đã học được cách biến đổi: khi nhận vector \\(s_t\\) chứa dấu hiệu của FLOW_ERROR, phép nhân ma trận \\(W_{\text{out}} \cdot h_{\text{cuối}} + b_{\text{out}}\\) tự động tạo ra giá trị \\(z_3\\) lớn vượt trội so với \\(z_0, z_1, z_2\\), từ đó sẵn sàng cho bước chuyển đổi Softmax tiếp theo 3, 8. Bộ trọng số \\(W\\) và bias \\(b\\) được tinh chỉnh trong quá trình huấn luyện chính là "kho kiến thức" giúp chuyển đổi 8 số đo telemetry thành 4 số thô này. 


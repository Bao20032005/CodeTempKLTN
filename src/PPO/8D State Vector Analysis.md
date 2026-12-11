Dưới đây là một kịch bản giả lập từng bước chi tiết dựa trên **một dòng vector trạng thái 8 chiều (\\(s_t\\)) thực tế** được trích xuất trực tiếp từ nhật ký chạy thử nghiệm trong bài báo 1. 

# 1. Dữ liệu đầu vào: Dòng Vector 8D từ Prometheus 

Giả sử tại thời điểm \\(t\\), hệ thống Prometheus thu thập và trích xuất một dòng dữ liệu vector trạng thái 8 chiều 1, 2:\\[s_t = 8.22, \; 6.67 \times 10^7, \; 7.98 \times 10^7, \; 1100.0, \; 0.0, \; 4.0, \; 3.0, \; 2.0^\top\\] 

Ý nghĩa chi tiết từng chỉ số trong vector 2: 

   - \\(c_{cpu} = 8.22\\): Thời gian CPU của tiến trình bộ điều khiển Faucet 2. 

   - \\(c_{res\_mem} = 6.67 \times 10^7\\) bytes (\\(\approx 66.7 \text{ MB}\\)): Bộ nhớ RAM thực tế đang dùng 2. 

   - \\(c_{virt\_mem} = 7.98 \times 10^7\\) bytes (\\(\approx 79.8 \text{ MB}\\)): Bộ nhớ ảo đang dùng 2. 

   - \\(f_{sent} = 1100.0\\): Tổng số thông điệp OpenFlow đã gửi 2. 

   - \\(f_{err} = 0.0\\): Tổng số lỗi OpenFlow ghi nhận (\\(f_{err} = 0\\)) 2. 

   - \\(f_{conn} = 4.0\\): Số kết nối datapath đang hoạt động 2. 

   - \\(f_{disc} = 3.0\\): Số lần ngắt kết nối datapath 2. 

- \\(p_{down} = 2.0\\): **Tổng số cổng hiện đang bị hỏng/tắt (\\(p_{down} = 2\\))** 2. 

- **Chẩn đoán ngữ cảnh:** Do \\(p_{down} = 2.0\\), nhãn lỗi tương ứng của hệ thống được xác định là **PORT_FAULT** 3. 

# 2. Giai đoạn 1: Mạng nơ-ron Actor (MLP) tính toán các điểm số thô (Logits) 

Vector 8D \\(s_t\\) được đưa qua các lớp ẩn của mạng nơ-ron MLP. Sau phép nhân ma trận trọng số \\(W\\) và bias \\(b\\), lớp đầu ra 4 nơ-ron tính ra 4 điểm số thô \\(z = z_0, z_1, z_2, z_3^\top\\) 4. 

Nhờ đã được huấn luyện với các kịch bản lỗi cổng, bộ trọng số mạng nơ-ron tạo ra giá trị \\ (z_1\\) vượt trội 5: 

- \\(z_0 = 0.5\\) _(No-op)_ 

- \\(z_1 = 3.8\\) _(Reset all ports on affected switch)_ 

- \\(z_2 = 1.2\\) _(Restart affected switch)_ 

- \\(z_3 = 1.0\\) _(Bespoke self-heal procedure)_ 

# 3. Giai đoạn 2: Hàm Softmax quy đổi thành Xác suất % 

Áp dụng công thức Softmax \\(P(a_i) = \frac{e^{z_i}}{\sum e^{z_j}}\\): 

- **Lấy mũ \\(e\\):** 

- \\(e^{z_0} = e^{0.5} \approx 1.65\\) 

- \\(e^{z_1} = e^{3.8} \approx 44.70\\) 

- \\(e^{z_2} = e^{1.2} \approx 3.32\\) 

- \\(e^{z_3} = e^{1.0} \approx 2.72\\) 

- **Tính Tổng:** \\(\text{Tổng} = 1.65 + 44.70 + 3.32 + 2.72 = \mathbf{52.39}\\) 

- **Tính xác suất % cho 4 hành động 6:** 

- \\(P(a_0 = \text{No-op}) = \frac{1.65}{52.39} \approx \mathbf{3.1\%}\\) 

- \\(P(a_1 = \text{Reset ports}) = \frac{44.70}{52.39} \approx \mathbf{85.3\%}\\) 

   - \\(P(a_2 = \text{Restart switch}) = \frac{3.32}{52.39} \approx \mathbf{6.3\%}\\) 

   - \\(P(a_3 = \text{Self-heal}) = \frac{2.72}{52.39} \approx \mathbf{5.2\%}\\) 

4. Giai đoạn 3: Ra quyết định & Thực thi qua Vòng lặp điều khiển 

   - **Lựa chọn hành động:** Khi vận hành thực tế, tác nhân chọn hành động có xác suất cao nhất \\(\arg\max\\), tức chọn **Action 1 (Reset all ports on affected switch)** với mức tin tưởng **85.3%** 5, 6. 

   - **Chuyển giao tới Faucet:** Quyết định chọn Action 1 được gửi tới bộ điều khiển Faucet 7, 8. 

   - **Định vị và sửa lỗi:** Vòng lặp phản hồi đối chiếu chỉ số Prometheus thời gian thực để tìm ra chính xác switch đang chứa 2 cổng bị hỏng (\\(p_{down} = 2\\)) và hạ lệnh reset cổng trên switch đó ở hạ tầng Mininet 7, 9. 

# 5. Giai đoạn 4: Tính toán phần thưởng phản hồi (Reward Calculation) 

Phần thưởng được tính theo công thức hàm phần thưởng có trọng số 3:\\[r_t = -2 \cdot p_{down} - f_{err} - \rho(\phi_t) - \delta_t + \beta(\phi_t) \cdot 1a_t \in \{1, 2, 3\}\\] Thay các thông số thực tế vào công thức 3: 

   - Phạt cổng hỏng: \\(-2 \cdot p_{down} = -2 \cdot 2 = -4\\) 3 

   - Phạt lỗi OpenFlow: \\(-f_{err} = 0\\) 3 

   - Mức phạt nghiêm trọng của PORT_FAULT: \\(\rho(\text{PORT\_FAULT}) = 7\\) 3 

   - Thời gian kéo dài lỗi (bước đầu tiên): \\(\delta_t = 0\\) 3 

- Thưởng khôi phục lỗi cổng khi chọn Action 1: \\(\beta(\text{PORT\_FAULT}) = +10\\) 3 

- \\\implies r_t = -4 - 0 - 7 - 0 + 10 = \mathbf{-1}\\ 

   - **So sánh hiệu quả:** Nếu tác nhân không làm gì (chọn Action 0), phần thưởng sẽ là \\(r_t = -4 - 7 = -11\\) 3. Việc chọn Action 1 giúp cứu phần thưởng từ \\(-11\\) lên \\(-1\\) (tăng \\ (+10\\) điểm) 3. 

   - Ở bước thời gian tiếp theo (\\(t+1\\)), sau khi các cổng được đặt lại thành công, \\ (p_{down}\\) giảm về \\(0\\), mạng trở lại trạng thái khỏe mạnh (NONE) và tác nhân nhận điểm thưởng duy trì \\(+2\\) 3. 

# 6. Giai đoạn 5: Cập nhật mô hình PPO 

- Mức chênh lệch phần thưởng tạo ra tín hiệu lợi thế dương (\\(\hat{A}_t > 0\\)) 10. 

- Hàm mục tiêu cắt giảm \\(L^{\text{CLIP}}(\theta)\\) cập nhật các trọng số \\(W\\) và \\(b\\) của mạng nơ-ron, làm tăng xác suất chọn Action 1 cho các dòng vector trạng thái có \\ (p_{down} > 0\\) trong các chu kỳ sau 10, 11. 

🎯 Bạn có muốn chạy thử nghiệm tiếp một giả lập vector 8D cho trường hợp tắc nghẽn luồng (FLOW_ERROR) hoặc khởi động lại controller (FAUCET_RELOAD) không? 


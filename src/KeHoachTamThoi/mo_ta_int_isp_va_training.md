# Mô Tả Chi Tiết Hai Tập Dữ Liệu `int.csv`, `isp.csv` và Quy Trình Huấn Luyện LSTM / Transfer Learning

Tài liệu này mô tả đầy đủ hai tập dữ liệu chuỗi thời gian lưu lượng mạng thực tế [`int.csv`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/int.csv) và [`isp.csv`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/isp.csv) từ **nguồn gốc thu thập đến chi tiết từng cột dữ liệu**, cùng toàn bộ **quy trình tiền xử lý, huấn luyện mô hình nguồn (Pre-training) và học chuyển giao (Transfer Learning)** được triển khai trong module `ai_engine/proactive/`.

---

## 1. Tổng Quan & Vai Trò Trong Hệ Thống

Trong nhánh dự báo chủ động (`ai_engine/proactive/`), bên cạnh bộ dữ liệu mô phỏng mạng SD-WAN nội bộ (`wan_*.csv`), hệ thống sử dụng hai tập dữ liệu thực nghiệm `int.csv` và `isp.csv` nhằm:

1. **Kiểm chứng quy trình tiền xử lý và huấn luyện LSTM** theo phương pháp của bài báo *IEEE Access (2022)* — *"Network Traffic Prediction Based on LSTM and Transfer Learning"* (`DOI: 10.1109/ACCESS.2022.3199372`) kết hợp kiến trúc gọn nhẹ từ *arXiv:2112.02417*.
2. **Đánh giá hiệu quả của Transfer Learning** trong bài toán *Small Sample Size* (tập đích chỉ có `10`, `100`, hoặc `1.000` cửa sổ huấn luyện) theo cả hai chiều:
   * **Forward Transfer:** `int.csv` (miền nguồn) $\rightarrow$ `isp.csv` (miền đích).
   * **Reverse Transfer:** `isp.csv` (miền nguồn) $\rightarrow$ `int.csv` (miền đích).

---

## 2. Phân Tích Tập Dữ Liệu `int.csv` (Từ Nguồn Gốc Đến Cột Dữ Liệu)

### 2.1. Nguồn gốc & Ngữ cảnh thu thập
* **Vị trí tệp:** [`data/proactive/int.csv`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/int.csv)
* **Bối cảnh thực tế (trích từ header của tệp):**
  > *"Internet traffic data (in bits) from an ISP. Aggregated traffic in the United Kingdom academic network backbone. It was collected between 19 November 2004, at 09:30 hours and 27 January 2005, at 11:11 hours. Data collected at five minute intervals."*
* **Diễn giải nguồn gốc:** Đây là tập dữ liệu lưu lượng Internet tổng hợp (*aggregated traffic*) đo trên mạng trục học thuật Vương quốc Anh (UK academic network backbone), được lấy mẫu định kỳ mỗi **5 phút** (`300` giây) trong khoảng thời gian hơn 2 tháng (từ tháng 11/2004 đến tháng 01/2005). Bộ dữ liệu này là chuẩn đối sánh phổ biến trong các nghiên cứu dự báo lưu lượng mạng bằng LSTM và Transfer Learning (bao gồm bài báo *IEEE Access 2022*).

### 2.2. Quy mô & Tính toàn vẹn thời gian
* **Tổng số dòng trong tệp:** `19.889` dòng (`1` dòng tiêu đề + `19.888` bản ghi dữ liệu).
* **Khoảng thời gian thực tế trong dữ liệu:** `2004-11-19 09:30:00` $\rightarrow$ `2005-01-27 10:45:00`.
* **Chu kỳ lấy mẫu:** Đồng đều tuyệt đối `300` giây (`5` phút) trên toàn bộ `19.887` bước chuyển tiếp liên tiếp.
* **Giá trị thiếu / khoảng trống thời gian:** `0` giá trị `NaN`/rỗng; `0` khoảng trống thời gian (sau `fill_time_gaps=True` vẫn giữ nguyên `19.888` mẫu).

### 2.3. Chi tiết các cột dữ liệu

Tệp `int.csv` có cấu trúc **2 cột** (định dạng chuỗi thời gian đơn biến — *univariate time series*):

| STT | Tên cột (Header gốc) | Kiểu & Định dạng | Đơn vị & Thang đo | Vai trò trong pipeline |
|---:|---|---|---|---|
| 1 | `"Time"` | Chuỗi thời gian có dấu ngoặc kép, định dạng `YYYY-MM-DD HH:MM:SS` | Mốc thời gian lấy mẫu (bước `300s`) | Parse timestamp để kiểm tra thứ tự và điền khoảng trống (`fill_time_gaps`) nếu có |
| 2 | `"Internet traffic data (in bits) from an ISP. Aggregated traffic in the United Kingdom academic network backbone. ..."` | Số thực dấu phẩy động (`float64`) | Header ghi `in bits`; giá trị thực tế trong file dao động quanh `1.060` – `10.671` | Chuỗi lưu lượng đầu vào duy nhất (`input_size = 1`) cho MAD, KNN, MinMax và LSTM |

### 2.4. Thống kê mô tả trên toàn bộ chuỗi `int.csv` (`19.888` mẫu)
* **Giá trị nhỏ nhất (`Min`):** `1.060,2724`
* **Giá trị lớn nhất (`Max`):** `10.670,6873`
* **Trung bình (`Mean`):** `3.866,9355`
* **Trung vị (`Median`):** `3.493,9276`
* **Độ lệch chuẩn (`Std`):** `1.852,8694`
* **Chỉ số MAD toàn chuỗi:** `MAD = 1.195,0120`; ngưỡng trên $3 \cdot \text{MAD}$ là `7.078,9635` (`1.459` điểm vượt ngưỡng trên toàn chuỗi).

**5 dòng đầu tiên của `int.csv`:**
```csv
"Time","Internet traffic data (in bits) from an ISP. Aggregated traffic in the United Kingdom academic network backbone. It was collected between 19 November 2004, at 09:30 hours and 27 January 2005, at 11:11 hours. Data collected at five minute intervals."
"2004-11-19 09:30:00",4838.6653764143
"2004-11-19 09:35:00",4845.17660886383
"2004-11-19 09:40:00",5157.99566038366
"2004-11-19 09:45:00",5637.87553691444
```

---

## 3. Phân Tích Tập Dữ Liệu `isp.csv` (Từ Nguồn Gốc Đến Cột Dữ Liệu)

### 3.1. Nguồn gốc & Ngữ cảnh thu thập
* **Vị trí tệp:** [`data/proactive/isp.csv`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/isp.csv)
* **Bối cảnh thực tế (trích từ header của tệp):**
  > *"Internet traffic data (in bits) from a private ISP with centres in 11 European cities. The data corresponds to a transatlantic link and was collected from 06:57 hours on 7 June to 11:17 hours on 31 July 2005. Data collected at five minute intervals."*
* **Diễn giải nguồn gốc:** Đây là tập dữ liệu lưu lượng Internet đo trên một tuyến cáp xuyên Đại Tây Dương (*transatlantic link*) thuộc một nhà cung cấp dịch vụ Internet tư nhân (private ISP) có các trung tâm tại 11 thành phố châu Âu. Dữ liệu được thu thập theo chu kỳ **5 phút** (`300` giây) trong tháng 06–07/2005. Do khác biệt về khu vực địa lý, đối tượng sử dụng (ISP thương mại xuyên lục địa so với mạng học thuật UK) và đặc biệt là **thang đo giá trị**, `isp.csv` được dùng làm cặp miền đối xứng với `int.csv` để kiểm chứng Transfer Learning.

### 3.2. Quy mô & Tính toàn vẹn thời gian
* **Tổng số dòng trong tệp:** `14.773` dòng (`1` dòng tiêu đề + `14.772` bản ghi dữ liệu).
* **Khoảng thời gian thực tế trong dữ liệu:** `2005-06-07 07:00:00` (`6/7/2005 7:00`) $\rightarrow$ `2005-07-28 13:55:00` (`7/28/2005 13:55`).
* **Chu kỳ lấy mẫu:** Đồng đều tuyệt đối `300` giây (`5` phút) trên toàn bộ `14.771` bước chuyển tiếp liên tiếp.
* **Giá trị thiếu / khoảng trống thời gian:** `0` giá trị `NaN`/rỗng; `0` khoảng trống thời gian (sau `fill_time_gaps=True` vẫn giữ nguyên `14.772` mẫu).

### 3.3. Chi tiết các cột dữ liệu

Tệp `isp.csv` cũng có cấu trúc **2 cột** nhưng khác định dạng ngày giờ và thang đo so với `int.csv`:

| STT | Tên cột (Header gốc) | Kiểu & Định dạng | Đơn vị & Thang đo | Vai trò trong pipeline |
|---:|---|---|---|---|
| 1 | `Time` | Chuỗi thời gian không có ngoặc kép, định dạng `M/D/YYYY H:MM` | Mốc thời gian lấy mẫu (bước `300s`) | Parse timestamp (`"%m/%d/%Y %H:%M"`) để kiểm tra liên tục thời gian |
| 2 | `Internet traffic data (in bits) from a private ISP with centres in 11 European cities. ...` | Số nguyên lớn (đọc vào `float64`) | Bits (`~7.22 × 10^8` đến `8.82 × 10^9`) | Chuỗi lưu lượng đầu vào duy nhất (`input_size = 1`) cho MAD, KNN, MinMax và LSTM |

### 3.4. Thống kê mô tả trên toàn bộ chuỗi `isp.csv` (`14.772` mẫu)
* **Giá trị nhỏ nhất (`Min`):** `722.332.762,0000`
* **Giá trị lớn nhất (`Max`):** `8.822.889.474,0000`
* **Trung bình (`Mean`):** `3.811.261.555,8720`
* **Trung vị (`Median`):** `2.974.371.068,5000`
* **Độ lệch chuẩn (`Std`):** `2.161.162.508,3871`
* **Chỉ số MAD toàn chuỗi:** `MAD = 1.229.518.940,0000`; ngưỡng trên $3 \cdot \text{MAD}$ là `6.662.927.888,5000` (`2.770` điểm vượt ngưỡng trên toàn chuỗi).

**5 dòng đầu tiên của `isp.csv`:**
```csv
Time,Internet traffic data (in bits) from a private ISP with centres in 11 European cities. The data corresponds to a transatlantic link and was collected from 06:57 hours on 7 June to 11:17 hours on 31 July 2005. Data collected at five minute intervals.
6/7/2005 7:00,3562279127
6/7/2005 7:05,3710215571
6/7/2005 7:10,3877469703
6/7/2005 7:15,3876354871
```

### 3.5. So sánh nhanh `int.csv` và `isp.csv`

| Tiêu chí | `int.csv` | `isp.csv` |
|---|---|---|
| **Mạng lưới nguồn** | UK academic network backbone | Private ISP (11 thành phố châu Âu, transatlantic link) |
| **Số mẫu hợp lệ** | `19.888` | `14.772` |
| **Định dạng cột `Time`** | `"YYYY-MM-DD HH:MM:SS"` | `M/D/YYYY H:MM` |
| **Chu kỳ lấy mẫu** | `5` phút (`300s`), không khuyết | `5` phút (`300s`), không khuyết |
| **Khoảng giá trị** | `1.060,27` – `10.670,69` | `7.22 × 10^8` – `8.82 × 10^9` |
| **Đặc điểm quan trọng** | Thang đo nhỏ hơn ~`10^6` lần so với `isp.csv` | Có nhiều điểm đỉnh vượt $3 \cdot \text{MAD}$ hơn (`2.770` vs `1.459`) |

> **Ý nghĩa kỹ thuật:** Vì `int.csv` và `isp.csv` chênh lệch thang đo tới ~`10^6` lần, việc chuẩn hóa **Min-Max Scaling về `[0, 1]` độc lập trên từng tập Train** là điều kiện tiên quyết để mô hình LSTM học được hình thái chuỗi thời gian (*temporal pattern*) và chuyển giao trọng số giữa hai miền mà không bị lệch thang đo.

---

## 4. Quy Trình Tiền Xử Lý Dữ Liệu (`ai_engine/proactive/preprocessing.py`)

Cả hai tập `int.csv` và `isp.csv` được nạp qua hàm [`load_traffic_series()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/preprocessing.py#L314-L403) (tự động nhận diện cột thời gian `"Time"` và cột lưu lượng thứ 2, bật `fill_time_gaps=True` và `keep_nan=True`), sau đó đi qua pipeline 4 bước trong [`TrafficDataPreprocessor`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/preprocessing.py#L410-L612) / [`BandwidthDataPreprocessor`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/lstm_model.py#L143-L170):

1. **Bước 1 — Lọc dị biệt bằng MAD (`MADOutlierFilter(n_sigma=3.0)`):**
   * Tính $X_{\text{median}}$ và $\text{MAD} = \text{median}(|X - X_{\text{median}}|)$.
   * Kẹp các điểm nằm ngoài đoạn $[X_{\text{median}} - 3 \cdot \text{MAD},\; X_{\text{median}} + 3 \cdot \text{MAD}]$ về đúng hai ngưỡng biên (giữ nguyên `NaN` nếu có).
2. **Bước 2 — Điền khuyết bằng KNN (`KNNTimeSeriesImputer(n_neighbors=5, context_radius=3)`):**
   * Biến đổi chuỗi 1D thành ma trận ngữ cảnh 2D kích thước $(N, 2 \cdot \text{radius} + 1) = (N, 7)$ gồm 3 bước trước và 3 bước sau tại mỗi thời điểm.
   * Dùng khoảng cách Euclidean có trọng số nghịch đảo khoảng cách (`weights="distance"`) để nội suy giá trị thiếu (trên `int.csv` và `isp.csv` số điểm khuyết là `0`, nhưng `ref_matrix` vẫn được lưu vào `scaler_*.pkl` để phục vụ suy luận).
3. **Bước 3 — Chuẩn hóa Min-Max (`MinMaxScaler(feature_range=(0, 1))`):**
   * Đưa chuỗi sau khi làm sạch về đoạn `[0, 1]`. Khi đánh giá tập Test giữ `clip_bounds=False` để đo sai số thực; khi suy luận thực tế bật `clip_bounds=True`.
4. **Bước 4 — Tạo cửa sổ trượt (`make_windows`) & Chia tập chống Data Leakage:**
   * Với `--preset paper`: `window_size = 10` (`step_size = 10`, tức 50 phút lịch sử) và `horizon = 1` (dự báo 5 phút kế tiếp).
   * Trong [`_prepare_supervised_splits()`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/lstm_model.py#L241-L277): các bộ lọc `MAD`, `KNN` và `MinMaxScaler` **chỉ được `fit()` trên lát cắt dữ liệu thô thuộc tập Train** (`arr[: n_train + window_size + horizon - 1]`), tuyệt đối không chạm vào dữ liệu Validation/Test để tránh rò rỉ dữ liệu (*Data Leakage*).

---

## 5. Phần Huấn Luyện & Học Chuyển Giao Từ `int.csv` và `isp.csv`

### 5.1. Kiến trúc mô hình & Siêu tham số (`ai_engine/proactive/lstm_model.py`)
* **Kiến trúc mạng ([`BandwidthLSTM_Torch`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/lstm_model.py#L100-L136) / `EdgeLSTMModel`):**
  * `LSTM(input_size=1, hidden_size=64, num_layers=2, batch_first=True, dropout=0.2)`
  * `Dropout(0.2)` trên đầu ra timestep cuối cùng `out[:, -1, :]`
  * `Linear(64 → 32)` + `ReLU` $\rightarrow$ `Linear(32 → 1)`
  * Tổng số tham số phân biệt: `52.545` tham số.
* **Hàm mất mát & Tối ưu:** `MSELoss`, `Adam`, kèm `ReduceLROnPlateau(mode="min", factor=0.5, patience=2)`.
* **Bộ siêu tham số `--preset paper`:**
  * `window_size = 10`, `horizon = 1`, `batch_size = 10`, `max_epochs = 50`, `early_stop_patience = 50`.
  * `learning_rate = 0.02` khi huấn luyện trực tiếp (Direct Training); `lr = 1e-4` (mặc định khi bật `--transfer-from` nếu không truyền `--lr`).

### 5.2. Chiến lược chia dữ liệu cho các mốc `10`, `100`, `1.000` và `10.000` cửa sổ
* Tham số `--train-samples` đếm theo **số cửa sổ trượt giám sát** (`n_train`), phần cửa sổ còn lại của chuỗi đầy đủ được chia đôi đều cho `Val` và `Test`:
  * Với `int.csv` (`19.888` điểm $\rightarrow$ `19.878` cửa sổ): `--train-samples 10000` tạo `10.000` Train / `4.939` Val / `4.939` Test (fit preprocessor trên `10.010` điểm thô đầu).
  * Với `isp.csv` (`14.772` điểm $\rightarrow$ `14.762` cửa sổ): `--train-samples 10000` tạo `10.000` Train / `2.381` Val / `2.381` Test (fit preprocessor trên `10.010` điểm thô đầu).
  * Với các mốc mẫu nhỏ `n_train ∈ {10, 100, 1.000}`: số điểm thô dùng để `fit()` preprocessor lần lượt là `20`, `110` và `1.010` điểm (`n_train + 10 + 1 - 1`), phần còn lại dùng để đánh giá Val/Test.

### 5.3. Các kịch bản huấn luyện & lệnh CLI tương ứng

1. **Huấn luyện Model Nguồn (Pre-training trên miền dữ liệu lớn):**
   ```powershell
   # Model nguồn từ int.csv
   & "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
       --data data/proactive/int.csv --path int_source --preset paper --train-samples 10000 --epochs 50

   # Model nguồn từ isp.csv (dùng cho Reverse Transfer)
   & "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
       --data data/proactive/isp.csv --path isp_source --preset paper --train-samples 10000 --epochs 50
   ```
2. **Direct Training Baseline trên `isp.csv` (mốc `10`, `100`, `1.000` cửa sổ):**
   ```powershell
   & "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
       --data data/proactive/isp.csv --path isp_direct_10 --preset paper --train-samples 10 --epochs 50
   # Tương tự cho isp_direct_100 (--train-samples 100) và isp_direct_1000 (--train-samples 1000)
   ```
3. **Forward Transfer Learning (`int.csv` $\rightarrow$ `isp.csv`, mở toàn bộ trọng số với `--no-freeze`):**
   ```powershell
   & "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
       --transfer-from data/proactive/models/lstm_int_source.pt `
       --data data/proactive/isp.csv --path isp_tl_10 --preset paper --train-samples 10 --epochs 50 --no-freeze
   # Tương tự cho isp_tl_100 (--train-samples 100) và isp_tl_1000 (--train-samples 1000)
   ```
4. **Reverse Transfer Learning (`isp.csv` $\rightarrow$ `int.csv`, mở toàn bộ trọng số với `--no-freeze`):**
   ```powershell
   & "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
       --transfer-from data/proactive/models/lstm_isp_source.pt `
       --data data/proactive/int.csv --path int_tl_10 --preset paper --train-samples 10 --epochs 50 --no-freeze
   # Tương tự cho int_tl_100 (--train-samples 100) và int_tl_1000 (--train-samples 1000)
   ```

### 5.4. Kết quả thực nghiệm đã ghi nhận (đối chiếu từ `log2.md` & các checkpoint trên đĩa)

Ngưỡng mục tiêu của hệ thống: `MAPE < 15.0%` và `RMSE (normalized) < 0.06`.

| Thực nghiệm | Loại huấn luyện | Điểm thô `fit` | Cửa sổ Train | MAPE (%) | RMSE (norm) | $R^2$ | Checkpoint đầu ra |
|---|---|---:|---:|---:|---:|---:|---|
| `int_source` | Direct Pre-train (`int.csv`) | `10.010` | `10.000` | `1.48` *(lượt đầu)* / `3.08` *(trên đĩa)* | `0.0131` / `0.0387` | `0.9975` / `0.9780` | [`lstm_int_source.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_int_source.pt) |
| `isp_source` | Direct Pre-train (`isp.csv`) | `10.010` | `10.000` | `2.73` | `0.0190` | `0.9962` | [`lstm_isp_source.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_isp_source.pt) |
| `isp_direct_10` | Direct Baseline | `20` | `10` | `82.27` | `0.9044` | `-1.0915` | [`lstm_isp_direct_10.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_isp_direct_10.pt) |
| `isp_tl_10` | Forward TL (`int → isp`) | `20` | `10` | `22.85` | `0.3141` | `0.7478` | [`lstm_isp_tl_10.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_isp_tl_10.pt) |
| `int_tl_10` | Reverse TL (`isp → int`) | `20` | `10` | `2.86` | `0.1173` | `0.8989` | [`lstm_int_tl_10.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_int_tl_10.pt) |
| `isp_direct_100` | Direct Baseline | `110` | `100` | `11.47` | `0.4365` | `-1.6703` | [`lstm_isp_direct_100.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_isp_direct_100.pt) |
| `isp_tl_100` | Forward TL (`int → isp`) | `110` | `100` | `1.07` | `0.0596` | `0.9502` | [`lstm_isp_tl_100.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_isp_tl_100.pt) |
| `int_tl_100` | Reverse TL (`isp → int`) | `110` | `100` | `0.59` | `0.0408` | `0.9818` | [`lstm_int_tl_100.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_int_tl_100.pt) |
| `isp_direct_1000` | Direct Baseline | `1.010` | `1.000` | `3.49` | `0.0208` | `0.9952` | [`lstm_isp_direct_1000.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_isp_direct_1000.pt) |
| `isp_tl_1000` | Forward TL (`int → isp`) | `1.010` | `1.000` | `4.63` | `0.0377` | `0.9841` | [`lstm_isp_tl_1000.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_isp_tl_1000.pt) |
| `int_tl_1000` | Reverse TL (`isp → int`) | `1.010` | `1.000` | `4.16` | `0.0248` | `0.9930` | [`lstm_int_tl_1000.pt`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_int_tl_1000.pt) |

### 5.5. Nhận xét & Kết luận từ quá trình huấn luyện
1. **Hiệu quả rõ rệt ở chế độ ít mẫu (*Small Sample Size*):**
   * Tại mốc `10` cửa sổ, Direct Training trên `isp.csv` thất bại hoàn toàn (`MAPE = 82.27%`, $R^2 = -1.0915$), trong khi Forward TL (`int → isp`) giảm MAPE xuống `22.85%` và nâng $R^2$ lên `0.7478`.
   * Tại mốc `100` cửa sổ, Direct Training vẫn cho $R^2 = -1.6703$ (`RMSE = 0.4365`), còn cả Forward TL (`MAPE = 1.07%`, `RMSE = 0.0596`, $R^2 = 0.9502$) lẫn Reverse TL (`MAPE = 0.59%`, `RMSE = 0.0408`, $R^2 = 0.9818$) đều **đạt trọn vẹn cả hai ngưỡng mục tiêu** (`MAPE < 15%` và `RMSE < 0.06`).
2. **Khi dữ liệu đích đủ lớn (`1.000` cửa sổ):** Direct Training (`MAPE = 3.49%`, $R^2 = 0.9952$) tự hội tụ tốt và bắt kịp Transfer Learning (`4.63%` với `lr=1e-4`).
3. **Các tệp đầu ra đi kèm:** Mỗi lần huấn luyện sinh ra cặp 2 tệp trong `data/proactive/models/`:
   * `lstm_<path_name>.pt`: trọng số PyTorch `model_state` + metadata (`window_size`, `horizon`, `preset`, `metrics`, `preprocessing_stats`, `transfer_learning`, `source_model`).
   * `scaler_<path_name>.pkl`: trạng thái đầy đủ của `TrafficDataPreprocessor` (ngưỡng `MAD`, `KNNTimeSeriesImputer._ref_matrix`, tham số `MinMaxScaler`) đảm bảo tái lập chính xác bước tiền xử lý khi suy luận mà không rò rỉ dữ liệu.

Dựa trên mã nguồn, kết quả kiểm thử và các tệp model hiện có trong workspace (cập nhật ngày **27/11/2026**), tiến độ thực hiện 4 giai đoạn như sau:

---

### 1. Giai đoạn Tiền xử lý dữ liệu (Data Preprocessing) — **✅ Đã hoàn thành (4/4 bước)**
* **Bước 1 – Lọc nhiễu MAD:** **✅ Đã làm.** Cài đặt lớp `MADOutlierFilter(n_sigma=3.0)` trong [preprocessing.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/preprocessing.py): tính $X_{median}$, $MAD = \text{median}(|X - X_{median}|)$, kẹp outlier về $[X_{median} - n \cdot MAD,\, X_{median} + n \cdot MAD]$, giữ nguyên vị trí `NaN` và bảo vệ trường hợp $MAD \approx 0$.
* **Bước 2 – Điền dữ liệu thiếu KNN:** **✅ Đã làm.** Cài đặt lớp `KNNTimeSeriesImputer(n_neighbors=5, context_radius=3)` trong [preprocessing.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/preprocessing.py): dựng ma trận ngữ cảnh lân cận theo thời gian (7 chiều), điền khuyết bằng `sklearn.impute.KNNImputer(weights="distance")` theo khoảng cách Euclidean (kèm fallback thuần NumPy nan-Euclidean). `load_traffic_series()` cũng đã giữ nguyên `np.nan` khi đọc CSV để KNN xử lý thay vì bỏ qua dòng lỗi.
* **Bước 3 – Min-Max Scaling:** **✅ Đã làm (đã fix Data Leakage).** `TrafficDataPreprocessor` / `BandwidthDataPreprocessor` (`ai_engine/proactive/lstm_model.py`) fit MAD, KNN và Min-Max **chỉ trên lát cắt Train**, lưu trọn bộ trạng thái vào `scaler_*.pkl`, và hỗ trợ `clip_bounds=True` để xử lý tràn biên khi suy luận.
* **Bước 4 – Sliding Window:** **✅ Đã làm.** `make_windows()` hỗ trợ cả **2 chế độ**: `--preset paper` (`step_size=10, horizon=1`) và `--preset sdwan` (`window_size=6, horizon=2`), chia theo thứ tự thời gian không xáo trộn.

---

### 2. Giai đoạn 1: Pre-training trên Miền nguồn — **✅ Đã hoàn thành (cả `int.csv` chuẩn bài báo & dữ liệu mô phỏng SD-WAN)**
* **Kiến trúc & Trainer:** **✅ Đã làm** (`BandwidthLSTM_Torch` / `EdgeLSTMModel` 2 tầng LSTM 64 units + Dense 32 + Dense 1, `MSELoss`, `Adam`) trong [lstm_model.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/lstm_model.py). Hỗ trợ đầy đủ `--preset paper` (`batch_size=10, lr=0.02, epochs=50`) và `--preset sdwan` (`batch_size=64, lr=1e-3, epochs=50`).
* **Trên tập dữ liệu bài báo (`data/proactive/int.csv`):** **✅ Đã hoàn thành.**
  * Đọc thành công `19.888` mẫu từ [int.csv](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/int.csv) (`Train = 10.000`, `Val = 4.939`, `Test = 4.939`), tiền xử lý lọc `538` điểm dị biệt bằng MAD.
  * Huấn luyện xong `50 epochs` (`246.7s`), kết quả Test: **`MAPE = 1.48%`**, **`RMSE = 0.0131`**, **`MAE = 62.0024`**, **`R² = 0.9975`**.
  * Đã lưu model nguồn tại [lstm_int_source.pt](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/lstm_int_source.pt) (`215.503 bytes`) và bộ tiền xử lý tại [scaler_int_source.pkl](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/proactive/models/scaler_int_source.pkl) (`1.192.500 bytes`).
* **Trên dữ liệu mô phỏng SD-WAN (`wan_*.csv`):** **✅ Đã phân tích chi tiết (27/11/2026).** 5 file mô phỏng 7 ngày (10s interval), 60.480 mẫu/file, chứa chu kỳ ngày/đêm rõ nét và backup spike lúc 2:00 AM. Chi tiết:

| Tuyến | Dung lượng | bw_min | bw_max | bw_median | MAD | Outlier(3σ) | Model MAPE | Model R² | Trạng thái |
|---|---|---|---|---|---|---|---|---|---|
| `wan_mpls.csv` | 100 Mbps | 23.10 | 98.67 | 38.89 | 5.662 | 4.756 | 6.34% | 0.8942 | ✅ Đạt chuẩn |
| `wan_inet.csv` | 30 Mbps  | 7.24  | 29.70 | 13.38 | 1.922 | 2.671 | 7.57% | 0.8222 | ✅ Đạt chuẩn |
| `wan_vpn.csv`  | 20 Mbps  | 2.62  | 15.73 | 5.74  | 1.052 | 3.470 | 8.80% | 0.8607 | ✅ Đạt chuẩn |
| `wan_5g.csv`   | 50 Mbps  | 0.50  | 37.22 | 12.36 | 3.142 | 2.182 | 19.56% | 0.6692 | ⚠️ Noise cao |
| `wan_lte.csv`  | 10 Mbps  | 0.10  | 6.73  | 1.96  | 0.608 | 2.391 | 46.50% | 0.5067 | ⚠️ Giá trị nhỏ |

  * **Nhận xét:** `wan_mpls.csv` (100 Mbps backbone) là **tuyến nguồn lý tưởng** — dải rộng, pattern ổn định, model đạt R²=0.89. `wan_5g` và `wan_lte` có noise/outlier cao và giá trị Mbps nhỏ → MAPE bị khuếch đại → **đây là lý do chính cần Transfer Learning từ `lstm_mpls.pt`**. Spike 2AM đầu tiên (~46 Mbps MPLS, ~19 Mbps 5G, ~3.75 Mbps LTE) rõ hơn các ngày tiếp theo do mô phỏng warmup.
  * **Ghi chú scaler:** 5 file `scaler_*.pkl` cũ (532 bytes) dùng pipeline cũ — không có MAD/KNN. Khi fine-tune bằng pipeline mới sẽ ghi đè với `scaler_{name}_tl.pkl` riêng (không làm ảnh hưởng model cũ).

---

### 3. Giai đoạn 2: Transfer & Fine-tuning trên Miền đích — **✅ Đã chạy đủ (15 thực nghiệm)**
* **Đã làm:**
  * Hàm `LSTMTrainer.finetune_from_source()` và `finetune_from_csv()` trong [lstm_model.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/lstm_model.py) đã dùng quy trình tiền xử lý không rò rỉ dữ liệu `_prepare_supervised_splits()`, hỗ trợ cả 2 chiến lược đóng băng (`freeze_base_layer=True` hoặc `--no-freeze` để mở toàn bộ trọng số theo bài báo IEEE Access).
  * Đã có unit test `TestTransferLearning.test_transfer_learning_finetune` trong [test_proactive.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/tests/test_proactive.py) chạy trên chuỗi `sin`/`cos` giả lập.
* Kết quả các lượt chạy và số cửa sổ train thực tế được ghi trong bảng Giai đoạn 2 bên dưới.

---

#### 🗺️ KẾ HOẠCH TRIỂN KHAI GIAI ĐOẠN 2 (Transfer Learning Experiments)

##### A. Thực nghiệm bài báo IEEE Access: `int.csv` ↔ `isp.csv`

Mục tiêu: Tái hiện kết quả bài báo — so sánh MAPE/RMSE/R² giữa Transfer Learning và Direct Training ở 3 mốc mẫu (10, 100, 1.000).

**Bước A1 — Re-train model nguồn `isp` (nếu cần làm Reverse Transfer):**
```powershell
# Train model isp trực tiếp làm nguồn Reverse (isp → int)
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --data data/proactive/isp.csv --path isp_source `
    --preset paper --train-samples 10000 --epochs 50
# Output: data/proactive/models/lstm_isp_source.pt + scaler_isp_source.pkl
```

**Bước A2 — Forward Transfer: `int → isp` (fine-tune ở mốc 10 / 100 / 1.000 mẫu):**
```powershell
# Forward Transfer — 10 mẫu
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --transfer-from data/proactive/models/lstm_int_source.pt `
    --data data/proactive/isp.csv --path isp_tl_10 `
    --preset paper --train-samples 10 --epochs 50 --no-freeze

# Forward Transfer — 100 mẫu
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --transfer-from data/proactive/models/lstm_int_source.pt `
    --data data/proactive/isp.csv --path isp_tl_100 `
    --preset paper --train-samples 100 --epochs 50 --no-freeze

# Forward Transfer — 1000 mẫu
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --transfer-from data/proactive/models/lstm_int_source.pt `
    --data data/proactive/isp.csv --path isp_tl_1000 `
    --preset paper --train-samples 1000 --epochs 50 --no-freeze
# Output: data/proactive/models/lstm_isp_tl_{10,100,1000}.pt
```

**Bước A3 — Direct Training baseline (không transfer, cùng mốc mẫu):**
```powershell
# Direct — 10 mẫu
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --data data/proactive/isp.csv --path isp_direct_10 `
    --preset paper --train-samples 10 --epochs 50

# Direct — 100 mẫu
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --data data/proactive/isp.csv --path isp_direct_100 `
    --preset paper --train-samples 100 --epochs 50

# Direct — 1000 mẫu
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --data data/proactive/isp.csv --path isp_direct_1000 `
    --preset paper --train-samples 1000 --epochs 50
```

**Bước A4 — Reverse Transfer: `isp → int` (nếu có `lstm_isp_source.pt`):**
```powershell
# Reverse Transfer — 10 / 100 / 1000 mẫu (thay --data int.csv)
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --transfer-from data/proactive/models/lstm_isp_source.pt `
    --data data/proactive/int.csv --path int_tl_10 `
    --preset paper --train-samples 10 --epochs 50 --no-freeze
# (tương tự cho 100 và 1000)
```

**Bảng kết quả cần điền sau khi chạy (Template):**

| Thực nghiệm | Mẫu train | MAPE (%) | RMSE | R² | Ghi chú |
|---|---|---|---|---|---|
| Direct `isp` | 10 | — | — | — | Baseline |
| Direct `isp` | 100 | — | — | — | Baseline |
| Direct `isp` | 1.000 | — | — | — | Baseline |
| Transfer `int→isp` | 10 | — | — | — | Forward TL |
| Transfer `int→isp` | 100 | — | — | — | Forward TL |
| Transfer `int→isp` | 1.000 | — | — | — | Forward TL |
| Transfer `isp→int` | 10 | — | — | — | Reverse TL |
| Transfer `isp→int` | 100 | — | — | — | Reverse TL |
| Transfer `isp→int` | 1.000 | — | — | — | Reverse TL |

---

##### B. Thực nghiệm SD-WAN: `mpls → wan_5g` và `mpls → wan_lte`

Mục tiêu: Cải thiện MAPE của `wan_5g` (hiện 19.56%, R²=0.6692) và `wan_lte` (46.50%, R²=0.5067) bằng cách fine-tune từ `lstm_mpls.pt` — tuyến backbone đã đạt R²=0.8942.

> **Lưu ý về pipeline:** `lstm_mpls.pt` được train bằng pipeline cũ (không có MAD+KNN). Trước khi fine-tune cần quyết định:
> - **Phương án 1 (nhanh):** Dùng `lstm_mpls.pt` cũ làm nguồn → fine-tune trực tiếp trên `wan_5g.csv`/`wan_lte.csv` với pipeline MAD+KNN mới.
> - **Phương án 2 (chuẩn):** Re-train lại `lstm_mpls.pt` bằng pipeline MAD+KNN mới trước, sau đó mới fine-tune.
> *Khuyến nghị: Phương án 2 — tránh lệch thang đo giữa scaler nguồn (cũ) và pipeline đích (mới).*

**Bước B1 — Re-train `lstm_mpls.pt` bằng pipeline MAD+KNN mới (Phương án 2 — Khuyến nghị):**
```powershell
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --data data/proactive/wan_mpls.csv --path mpls_v2 `
    --preset sdwan --epochs 50
# Output: lstm_mpls_v2.pt + scaler_mpls_v2.pkl (pipeline MAD+KNN đầy đủ)
```

**Bước B2 — Fine-tune `mpls_v2 → wan_5g.csv` (chiến lược đóng băng LSTM-1):**
```powershell
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --transfer-from data/proactive/models/lstm_mpls_v2.pt `
    --data data/proactive/wan_5g.csv --path 5g_tl `
    --preset sdwan --epochs 20
# Mặc định freeze_base_layer=True: đóng băng LSTM-1, fine-tune LSTM-2 + Dense với lr=1e-4
# Output: lstm_5g_tl.pt + scaler_5g_tl.pkl
```

**Bước B3 — Fine-tune `mpls_v2 → wan_lte.csv`:**
```powershell
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --transfer-from data/proactive/models/lstm_mpls_v2.pt `
    --data data/proactive/wan_lte.csv --path lte_tl `
    --preset sdwan --epochs 20
# Output: lstm_lte_tl.pt + scaler_lte_tl.pkl
```

**Bước B4 — So sánh Direct vs TL cho 5g và lte:**
```powershell
# Direct baseline — 5g (toàn bộ 60.480 mẫu, pipeline mới)
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --data data/proactive/wan_5g.csv --path 5g_direct_v2 --preset sdwan --epochs 50

# Direct baseline — lte
& "C:\Users\theba\AppData\Local\Python\bin\python.exe" -m ai_engine.proactive.lstm_model `
    --data data/proactive/wan_lte.csv --path lte_direct_v2 --preset sdwan --epochs 50
```

**Bảng kết quả SD-WAN (Template):**

| Thực nghiệm | MAPE (%) | RMSE | R² | Epochs | Ghi chú |
|---|---|---|---|---|---|
| Direct `wan_5g` (pipeline cũ) | 19.56% | 0.0723 | 0.6692 | 10 | Baseline cũ |
| Direct `wan_5g` (pipeline mới) | — | — | — | 50 | Baseline mới |
| Transfer `mpls_v2 → wan_5g` | — | — | — | 20 | **TL đích** |
| Direct `wan_lte` (pipeline cũ) | 46.50% | 0.0949 | 0.5067 | 10 | Baseline cũ |
| Direct `wan_lte` (pipeline mới) | — | — | — | 50 | Baseline mới |
| Transfer `mpls_v2 → wan_lte` | — | — | — | 20 | **TL đích** |

---

##### C. Thứ tự ưu tiên thực nghiệm

1. **B1** (re-train `mpls_v2`) → **B2** (5g_tl) → **B3** (lte_tl) — ưu tiên SD-WAN vì cải thiện rõ nhất
2. **A2** (Forward TL `int→isp`, 1000 mẫu) → **A3** (Direct baseline 1000) — xác nhận bài báo
3. **A2** (mốc 100 & 10) + **A3** (mốc 100 & 10) — đầy đủ bảng bài báo
4. **A1** + **A4** (Reverse TL) — optional nếu cần

---

---

#### 📊 Kết quả thực nghiệm Giai đoạn 2

Các mốc 10/100/1.000 là số cửa sổ trượt trong tập Train. Với preset paper (window_size=10, horizon=1), 10 cửa sổ train được tạo từ 20 điểm thô; để giữ thêm ít nhất một cửa sổ Val và Test, chuỗi cần tối thiểu 22 điểm. Các lượt chạy dưới đây dùng CSV đầy đủ và đều tạo đúng số cửa sổ train yêu cầu.

| Thực nghiệm | Train windows | MAPE (%) | RMSE | R² | Epochs tối đa | Trạng thái / model |
|---|---:|---:|---:|---:|---:|---|
| Direct isp source | 10000 | 2.73 | 0.0190 | 0.9962 | 50 | Hoàn tất · data\proactive\models\lstm_isp_source.pt |
| Direct isp 10 | 10 | 82.27 | 0.9044 | -1.0915 | 50 | Hoàn tất · data\proactive\models\lstm_isp_direct_10.pt |
| Transfer int→isp 10 | 10 | 22.85 | 0.3141 | 0.7478 | 50 | Hoàn tất · data\proactive\models\lstm_isp_tl_10.pt |
| Transfer isp→int 10 | 10 | 2.86 | 0.1173 | 0.8989 | 50 | Hoàn tất · data\proactive\models\lstm_int_tl_10.pt |
| Direct isp 100 | 100 | 11.47 | 0.4365 | -1.6703 | 50 | Hoàn tất · data\proactive\models\lstm_isp_direct_100.pt |
| Transfer int→isp 100 | 100 | 1.07 | 0.0596 | 0.9502 | 50 | Hoàn tất · data\proactive\models\lstm_isp_tl_100.pt |
| Transfer isp→int 100 | 100 | 0.59 | 0.0408 | 0.9818 | 50 | Hoàn tất · data\proactive\models\lstm_int_tl_100.pt |
| Direct isp 1000 | 1000 | 3.49 | 0.0208 | 0.9952 | 50 | Hoàn tất · data\proactive\models\lstm_isp_direct_1000.pt |
| Transfer int→isp 1000 | 1000 | 4.63 | 0.0377 | 0.9841 | 50 | Hoàn tất · data\proactive\models\lstm_isp_tl_1000.pt |
| Transfer isp→int 1000 | 1000 | 4.16 | 0.0248 | 0.9930 | 50 | Hoàn tất · data\proactive\models\lstm_int_tl_1000.pt |
| Direct mpls_v2 | 42331 | 6.37 | 0.0956 | 0.8557 | 50 | Hoàn tất · data\proactive\models\lstm_mpls_v2.pt |
| Transfer mpls_v2→5g | 42331 | 19.28 | 0.1365 | 0.6322 | 20 | Hoàn tất · data\proactive\models\lstm_5g_tl.pt |
| Transfer mpls_v2→lte | 42331 | 43.72 | 0.1678 | 0.4686 | 20 | Hoàn tất · data\proactive\models\lstm_lte_tl.pt |
| Direct 5g_v2 | 42331 | 19.48 | 0.1358 | 0.6362 | 50 | Hoàn tất · data\proactive\models\lstm_5g_direct_v2.pt |
| Direct lte_v2 | 42331 | 45.44 | 0.1676 | 0.4695 | 50 | Hoàn tất · data\proactive\models\lstm_lte_direct_v2.pt |

Kết quả: 15/15 lệnh hoàn tất. Model và scaler được lưu trong data/proactive/models. Cột Epochs là giới hạn truyền vào CLI; early stopping dừng một số lượt direct sớm hơn (MPLS v2: 9, 5G direct: 12, LTE direct: 17 epochs).

**Nhận xét:** Forward transfer int→isp cải thiện MAPE rõ ở 10 và 100 cửa sổ so với direct; tại 1.000 cửa sổ, direct tốt hơn về MAPE (3,49% so với 4,63%). Với SD-WAN, kết quả transfer và direct gần nhau nhưng không cho thấy cải thiện nhất quán trên cả MAPE, RMSE và R²: 5G TL có MAPE 19,28% so với direct 19,48%, còn LTE TL có MAPE 43,72% so với direct 45,44% nhưng RMSE/R² gần như không đổi.
### 4. Giai đoạn Suy luận & Giải chuẩn hóa (Inference & Inverse Scaling) — **🟡 Đã hoàn thiện ở module AI (đã sửa lỗi scaler), CHƯA nối vào `SDWANController`**
* **Đã làm:**
  * **Đã sửa lỗi scaler khi inference:** Trong `BandwidthPredictor._run_inference()` ([bandwidth_predictor.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/bandwidth_predictor.py)) đã chuyển từ `scaler.fit_transform(...)` sang `scaler.transform(..., clip_bounds=True)`, khôi phục trạng thái MAD/KNN/MinMax qua `TrafficDataPreprocessor.from_state_dict()`, giải chuẩn hóa `inverse_transform()`, và cắm/xóa cờ `PRE-CONGESTION` tại ngưỡng `> 85%` (xóa khi `< 70%`).
  * `AdmissionControlManager` ([admission_control.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/admission_control.py)) và `ProactiveEngine` ([proactive_engine.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/proactive_engine.py)) đã hoàn chỉnh logic 3 nguyên tắc điều phối.
  * **Kiểm thử tự động:** Toàn bộ **45/45 unit tests PASSED** (`35` tests ở [test_proactive.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/tests/test_proactive.py) + `10` tests ở [test_preprocessing_and_source.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/proactive/tests/test_preprocessing_and_source.py)).
* **Chưa làm:**
  * **Chưa tích hợp Closed-Loop vào Controller:** [sdwan_controller.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdwan/sdwan_controller.py) chưa import hay khởi chạy `ProactiveEngine` để đẩy telemetry thực tế vào vòng lặp điều phối khép kín (hạng mục `P7` trong [roadmap.md](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/roadmap.md#L252) vẫn đang chờ triển khai).

---

**Tóm tắt việc cần làm tiếp theo:**
1. **Giai đoạn 4 (Tích hợp hệ thống):** Kết nối `ProactiveEngine` vào vòng lặp điều khiển của `SDWANController` (`controller/sdwan/sdwan_controller.py`).

# 📑 TÀI LIỆU TOÀN DIỆN VỀ TELEMETRY: CÁC THÀNH CÔNG ĐÃ ĐẠT ĐƯỢC & HƯỚNG DẪN KHẮC PHỤC SỰ CỐ

---

## 1. Những thành quả và tính năng đã hiện thực hóa thành công của hệ thống Telemetry

Hệ thống Telemetry của đồ án đã được thiết kế và hiện thực hóa một cách bài bản, đạt được các kết quả kỹ thuật xuất sắc sau:

### 1.1. Cào dữ liệu 100% từ môi trường mạng Mininet & OVS Kernel thực tế
- **Quét động chính xác toàn bộ thiết bị mạng:** Module [telemetry_exporter.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdn/telemetry_exporter.py) đã vượt qua giai đoạn giả lập số liệu tĩnh. Hệ thống tự động truy vấn trực tiếp từ nhân Linux (`/sys/class/net/`) và phát hiện chính xác **21 OpenFlow switch** đang hoạt động đồng thời trong Mininet (`of_datapath_connected: 21.0`).
- **Bắt kịp trạng thái cổng vật lý tức thì:** Đọc trạng thái liên kết (`carrier`) của từng giao diện mạng (`-eth`). Khi một đường truyền bị ngắt trong Mininet, bộ đếm cổng hỏng (`port_status_down_total`) lập tức nhảy từ `0` lên `1` hoặc `2` mà không có độ trễ.
- **Đo đếm lưu lượng truyền nhận thực tế:** Chỉ số gói tin (`tx_packets`) phản ánh chính xác lưu lượng thật. Khi các trạm gửi gói tin ping hoặc chạy kiểm tra băng thông (iperf), số lượng gói tin gửi đi (`of_messages_sent_total`) tăng trưởng chuẩn xác theo thời gian thực.

### 1.2. Hiện thực hóa chuẩn mô hình Vector Trạng Thái 8 Chiều (8D State Vector)
Module tổng hợp dữ liệu [vector_assembler.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/telemetry/vector_assembler.py) và [collector.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/telemetry/collector.py) đã chuẩn hóa đầu ra theo đúng nghiên cứu lý thuyết:
- Đầy đủ 8 tham số trạng thái cốt lõi: CPU controller (`ccpu`), bộ nhớ thực tế (`cres_mem`), bộ nhớ ảo (`cvirt_mem`), gói tin gửi (`fsent`), lỗi OpenFlow (`ferr`), số switch kết nối (`fconn`), số lần mất kết nối (`fdisc`), và số cổng down (`pdown`).
- Trích xuất tự động **Ngữ cảnh vi mô (Micro Context Metadata)**: Nhận diện chính xác ID của switch gặp sự cố (`target_dpid`), số hiệu cổng bị lỗi (`target_port`) và mã lỗi chi tiết (`error_cookie`), hỗ trợ đắc lực cho khâu phân tích nguyên nhân gốc rễ (RCA).

### 1.3. Cơ chế chịu lỗi đa tầng (Graceful Degradation & Fallback)
- Toàn bộ đường ống thu thập được trang bị cơ chế bảo vệ: Khi Prometheus server bị trễ hoặc ngắt quãng, bộ thu thập không bao giờ bị dừng đột ngột (crash). Thay vào đó, hệ thống tự kích hoạt cơ chế `last_known` (lấy giá trị hợp lệ gần nhất) và tự động gắn cờ chất lượng dữ liệu (`data_quality: OK | STALE | MISSING`).

### 1.4. Tích hợp đồng bộ tự động với 12 Kịch Bản Tiêm Sự Cố (F01–F12)
- Module [fault_log_reader.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/telemetry/fault_log_reader.py) liên kết trực tiếp với bộ điều phối lỗi [fault_injector.py](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/fault_injection/fault_injector.py).
- Tự động gắn nhãn sự cố theo chuẩn (`fault_label`: `PORT_FAULT`, `LINK_FAULT`, `FLOW_ERROR`, `NONE`,...) và tính toán chính xác thời gian duy trì lỗi (`duration_seconds`) theo mốc thời gian chuẩn quốc tế ISO-8601.

### 1.5. Tự động xuất Dataset chuẩn hóa cho Machine Learning & AI Engine
- Sau mỗi chu kỳ quét (mặc định 10 giây), hệ thống tự động ghi bổ sung (append) vào tệp dữ liệu CSV chuẩn 15 cột [data/sdn_telemetry_dataset.csv](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/sdn_telemetry_dataset.csv).
- Tệp dữ liệu này có cấu trúc chuẩn hóa, có thể đưa trực tiếp vào huấn luyện các mô hình Trí tuệ Nhân tạo như Rừng Ngẫu Nhiên (Random Forest), Rừng Cách Ly (Isolation Forest) và Học tăng cường sâu (PPO) mà không cần qua bất kỳ bước làm sạch thủ công nào.
- Đồng thời ghi lưu song song tệp nhật ký dạng dòng JSON (`telemetry_log.jsonl`) để phục vụ lưu vết và kiểm tra chi tiết.

---

---
---
---


# PHÂN HỆ THU THẬP TELEMETRY TRONG MẠNG SD-WAN/SDN TỰ PHỤC HỒI

---

## 1. Phương pháp thu thập dữ liệu (Collection Methodology)

Trong kiến trúc mạng SD-WAN/SDN tự phục hồi, dữ liệu giám sát (Telemetry) đóng vai trò như các "giác quan" của hệ thống, cung cấp cơ sở dữ liệu thời gian thực cho bộ não AI/Machine Learning chẩn đoán sự cố và điều phối lưu lượng. Phân hệ Telemetry được hiện thực hóa dựa trên **phương pháp thu thập kết hợp (Hybrid Dual Scraping Pipeline)** kèm **cơ chế chịu lỗi đa tầng (Graceful Degradation)**:

```
    [Mininet & OVS Kernel / Linux Sysfs]
                    │
                    ▼
     [controller/sdn/telemetry_exporter.py]
      ├── Faucet Exporter (:9302)  ──> CPU / RAM Controller
      ├── Gauge Exporter  (:9303)  ──> Datapath, Port Carrier, OpenFlow stats
      └── Node Exporter   (:9100)  ──> System Health
                    │
         ┌──────────┴──────────────────────────┐
         │ (Chế độ Direct Scraping)             │ (Scrape định kỳ 10s)
         ▼                                     ▼
 [telemetry_collector.py] <───(PromQL)─── [Prometheus TSDB] (:9090)
   (Chế độ Auto Fallback)
         │
         ├── Đọc log sự cố: fault_log_reader.py (F01–F12)
         ├── Trích xuất Micro Context: context_metadata_parser.py
         └── Lắp ráp Vector 8D: vector_assembler.py
         │
         ▼
  [Dataset chuẩn hóa]
   ├── data/sdn_telemetry_dataset.csv (15 thuộc tính)
   └── data/telemetry_log.jsonl
```

### Nguyên lý vận hành chính:
1. **Cào dữ liệu trực tiếp từ nhân Linux & Open vSwitch (Direct Exporter Scraping):**
   - Thay vì chỉ dựa vào các câu hỏi thăm dò (polling) nặng nề từ xa, phân hệ sử dụng các bộ xuất dữ liệu nhẹ (*Exporters*) gắn trực tiếp vào mặt phẳng dữ liệu. Exporter truy vấn trực tiếp vào nhân Linux (`/sys/class/net/*/carrier`, trạng thái cờ `operstate` của các interface veth) và daemon OVS để thu được số liệu sống với độ trễ xấp xỉ bằng $0$.
2. **Thu thập định kỳ theo chu kỳ lấy mẫu cố định (Sampling Interval):**
   - Bộ thu thập trung tâm (`TelemetryCollector`) vận hành với chu kỳ mặc định là **10 giây**. Ở mỗi chu kỳ, hệ thống đo đạc đồng thời tài nguyên mặt phẳng điều khiển (Controller), trạng thái kết nối chuyển mạch (Datapath) và lưu lượng luồng (Flow).
3. **Cơ chế thu thập kép thông minh (Dual-Mode & Auto Fallback):**
   - **Chế độ ưu tiên (`direct`):** Kết nối trực tiếp đến các endpoint HTTP `/metrics` của Exporter để lấy dữ liệu tươi mới tức thì.
   - **Chế độ máy chủ thời gian thực (`prometheus`):** Truy vấn qua PromQL HTTP API (`/api/v1/query`) của Prometheus khi cần phân tích tổng hợp trên chuỗi thời gian (TSDB).
   - **Chế độ suy giảm có kiểm soát (Fallback Hierarchy):** Nếu máy chủ Prometheus gặp hiện tượng trễ chu kỳ hoặc truy vấn rỗng, bộ thu thập tự động chuyển sang đọc giá trị gần nhất còn hợp lệ trong bộ nhớ đệm (`last_known`), hoặc đọc trực tiếp sysfs nhân Linux. Nhờ đó, đường ống thu thập dữ liệu **không bao giờ bị dừng đột ngột (crash)** mà sẽ tự động gắn cờ chất lượng tương ứng (`data_quality`).

---

## 2. Các thành phần của hệ thống Telemetry (System Components)

Hệ thống Telemetry được module hóa thành các khối chức năng chuyên biệt, phối hợp nhịp nhàng từ tầng hạ tầng mạng đến tầng tiền xử lý dữ liệu AI:

### 2.1. Phân hệ Cảm biến & Xuất số liệu (Telemetry Exporters)
- **Module:** [`controller/sdn/telemetry_exporter.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/controller/sdn/telemetry_exporter.py)
- **Cổng `:9303` (Gauge Exporter):** Quét động toàn bộ thiết bị chuyển mạch OpenFlow trong môi trường Mininet. Định lượng số switch đang kết nối (`of_datapath_connected`), đếm số cổng bị ngắt kết nối vật lý (`port_status_down_total`), số thông điệp OpenFlow đã gửi (`of_messages_sent_total`) và số lỗi phát sinh (`of_errors_total`).
- **Cổng `:9302` (Faucet Controller Exporter):** Giám sát mặt phẳng điều khiển, theo dõi thời gian chiếm dụng CPU (`faucet_cpu_seconds_total`) và mức sử dụng bộ nhớ RAM Resident / Virtual (`process_resident_memory_bytes`, `process_virtual_memory_bytes`).
- **Cổng `:9100` (Node Exporter):** Đo đạc tài nguyên phần cứng của máy chủ lưu trữ (Host OS).

### 2.2. Phân hệ Lưu trữ Chuỗi thời gian (Prometheus TSDB)
- **Cấu hình:** [`config/prometheus.yml`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/config/prometheus.yml)
- Đóng vai trò kho dữ liệu chuỗi thời gian tập trung (Time-Series Database), định kỳ 10 giây thu gom toàn bộ chỉ số từ các Exporter và lưu vào cơ sở dữ liệu phục vụ các truy vấn phân tích lịch sử qua PromQL.

### 2.3. Phân hệ Trích xuất, Lắp ráp & Gán nhãn AI (`ai_engine/telemetry/`)
- **Bộ giao tiếp máy chủ ([`prometheus_client.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/telemetry/prometheus_client.py)):** Đóng gói các hàm kết nối HTTP API, xử lý ngoại lệ timeout, cache số liệu `last_known`.
- **Bộ phân tích ngữ cảnh vi mô ([`context_metadata_parser.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/telemetry/context_metadata_parser.py)):** Không chỉ dừng lại ở các số liệu vĩ mô, module này phân tích chi tiết từng datapath để bóc tách thông tin vi mô: switch nào đang bị đứt (`target_dpid`), cổng nào bị hạ (`target_port`), hoặc luồng nào bị lỗi (`error_cookie`), hỗ trợ đắc lực cho phân tích nguyên nhân gốc rễ (RCA).
- **Bộ đồng bộ nhãn sự cố ([`fault_log_reader.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/telemetry/fault_log_reader.py)):** Liên kết trực tiếp với phân hệ tiêm lỗi ([`fault_injector.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/fault_injection/fault_injector.py)), tự động ánh xạ mốc thời gian xảy ra lỗi sang tập nhãn chuẩn ($\phi_t$) và tính toán thời gian lỗi duy trì (`duration_seconds`).
- **Bộ lắp ráp & đánh giá chất lượng Vector ([`vector_assembler.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/telemetry/vector_assembler.py)):** Lắp ráp các tham số thành Vector trạng thái 8 chiều ($s_t \in \mathbb{R}^8$), kiểm tra và khử giá trị sai (`NaN`, `Inf`, âm), xếp hạng mức độ tin cậy của dữ liệu (`OK`, `PARTIAL`, `STALE`, `MISSING`, `INVALID`).
- **Bộ điều phối trung tâm ([`collector.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/ai_engine/telemetry/collector.py) & [`telemetry_collector.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/telemetry_collector.py)):** Kết nối toàn bộ chuỗi mắt xích trên thành một quy trình thu thập khép kín, tự động xuất kết quả ra file dataset CSV và JSONL.

---

## 3. Hệ thống Telemetry trả về cái gì? (Output Data Schema)

Sau mỗi chu kỳ quét (10 giây), hệ thống Telemetry kết xuất một dòng dữ liệu hoàn chỉnh gồm **15 thuộc tính chuẩn hóa**, được phân bổ thành 4 nhóm ngữ nghĩa:

| STT | Tên thuộc tính | Ý nghĩa kỹ thuật | Đơn vị / Định dạng | Nhóm ngữ nghĩa |
| :---: | :--- | :--- | :---: | :--- |
| 1 | `timestamp` | Mốc thời gian thu thập mẫu | ISO-8601 UTC (chuẩn hóa) | Thời gian (Temporal) |
| 2 | `ccpu` | Thời gian xử lý CPU tích lũy của Controller | Giây (Seconds) | **Vector trạng thái 8D ($s_t$)** |
| 3 | `cres_mem` | Bộ nhớ RAM thực tế của Controller (Resident) | Bytes | **Vector trạng thái 8D ($s_t$)** |
| 4 | `cvirt_mem` | Dung lượng bộ nhớ ảo của Controller (Virtual) | Bytes | **Vector trạng thái 8D ($s_t$)** |
| 5 | `fsent` | Tổng số thông điệp OpenFlow đã gửi | Số nguyên (Gói tin) | **Vector trạng thái 8D ($s_t$)** |
| 6 | `ferr` | Tổng số gói tin lỗi OpenFlow phát sinh | Số nguyên (Lỗi) | **Vector trạng thái 8D ($s_t$)** |
| 7 | `fconn` | Số lượng OpenFlow Switch/Datapath đang kết nối sống | Float (Số switch) | **Vector trạng thái 8D ($s_t$)** |
| 8 | `fdisc` | Tổng số lần Datapath bị ngắt kết nối tích lũy | Số nguyên (Lần ngắt) | **Vector trạng thái 8D ($s_t$)** |
| 9 | `pdown` | Tổng số cổng mạng trên toàn bộ switch bị hạ/đứt | Số nguyên (Số cổng) | **Vector trạng thái 8D ($s_t$)** |
| 10 | `fault_label` | Nhãn phân loại sự cố mặt đất (Ground Truth) | Chuỗi phân loại (7 nhãn) | Nhãn sự cố ($\phi_t$) |
| 11 | `duration_seconds` | Thời gian sự cố đã diễn ra kể từ lúc tiêm | Giây (độ chính xác mili-giây) | Ngữ cảnh thời lượng |
| 12 | `target_dpid` | Tên/ID của thiết bị chuyển mạch xảy ra sự cố | Chuỗi (ví dụ: `NT_CORE`) | Ngữ cảnh vi mô (Micro Context) |
| 13 | `target_port` | Số hiệu cổng mạng gặp sự cố | Số nguyên (ví dụ: `1`, `2`, `-1`) | Ngữ cảnh vi mô (Micro Context) |
| 14 | `error_cookie` | Mã định danh luồng OpenFlow xung đột/lỗi | Hex / Chuỗi (ví dụ: `0x10a`) | Ngữ cảnh vi mô (Micro Context) |
| 15 | `data_quality` | Trạng thái bảo đảm chất lượng dữ liệu | `OK` \| `STALE` \| `MISSING` | Đánh giá độ tin cậy |

### Bộ nhãn sự cố 7 lớp chuẩn hóa ($\phi_t \in \{0..6\}$):
1. `NONE` (Mã 0): Hệ thống mạng vận hành ổn định, bình thường.
2. `SOFT_WARNING` (Mã 1): Cảnh báo suy giảm nhẹ (ví dụ: mất láng giềng OSPF - F03).
3. `TEMP_WARNING` (Mã 2): Cảnh báo chất lượng dịch vụ thoáng qua (ví dụ: VoIP Jitter/Spike trễ WAN - F10).
4. `FLOW_ERROR` (Mã 3): Tắc nghẽn băng thông, tràn hàng đợi (ví dụ: WAN Congestion - F09).
5. `PORT_FAULT` (Mã 4): Lỗi cổng truy cập, đứt cáp nhánh (ví dụ: Access Link Down - F01).
6. `LINK_FAULT` (Mã 5): Lỗi đường trục Trunk / WAN (ví dụ: Distribution Link Down - F02).
7. `FAUCET_RELOAD` (Mã 6): Quá tải / Đột biến đa chỉ số / Tái khởi động Controller (F12).

---

## 4. Kết quả thực nghiệm và Demo thực tế (Demonstration Results)

Hệ thống Telemetry đã được thử nghiệm và nghiệm thu thực tế trên môi trường mạng mô phỏng doanh nghiệp phân tán Mininet gồm 21 Switch và Router:

### 4.1. Khi mạng hoạt động ở trạng thái bình thường (Normal State)
Khi không có sự cố, hệ thống quét nhận diện đầy đủ toàn bộ cấu trúc mạng:
```text
[0001] fconn=21.0 pdown=0 ferr=0 fdisc=0 | label=NONE(0.0s) | quality=OK
[0002] fconn=21.0 pdown=0 ferr=0 fdisc=0 | label=NONE(0.0s) | quality=OK
```
- **Nhận xét:** Tham số `fconn` nhận giá trị chính xác là **21.0** (toàn bộ 21 switch đang kết nối tốt), số cổng lỗi `pdown = 0`, không có lỗi luồng (`ferr = 0`), nhãn mạng xác nhận `NONE(0.0s)` với chất lượng `OK`.

### 4.2. Khi tiêm sự cố hạ cổng mạng (Kịch bản F01 - Access Link Down)
Tiến hành tiêm sự cố ngắt cổng kết nối `NT_ACC01-eth1`:
```bash
python3 fault_injection/fault_injector.py -s F01 --duration 30 --action inject
```
Ngay ở chu kỳ thu thập tiếp theo, Telemetry Collector phản ứng tức thì:
```text
[0003] fconn=21.0 pdown=1 ferr=0 fdisc=0 | label=PORT_FAULT(4.5s) | quality=OK
       Target: dpid=NT_ACC01, port=1, cookie=None
[0004] fconn=21.0 pdown=1 ferr=0 fdisc=0 | label=PORT_FAULT(14.5s) | quality=OK
       Target: dpid=NT_ACC01, port=1, cookie=None
```
- **Nhận xét:**
  - `pdown` lập tức nhảy từ `0` lên `1` mà không có độ trễ.
  - Phân hệ trích xuất ngữ cảnh vi mô nhận diện chính xác vị trí đứt: `target_dpid = NT_ACC01` và `target_port = 1`.
  - Nhãn ground truth tự động gán là `PORT_FAULT`, đồng thời bộ đếm thời gian phản ánh chính xác lỗi đã tồn tại được `4.5s` và `14.5s`.

### 4.3. Khi phục hồi sự cố (Recovery State)
Kích hoạt khôi phục cổng mạng:
```bash
python3 fault_injection/fault_injector.py -s F01 --action recover
```
Telemetry lập tức cập nhật:
```text
[0005] fconn=21.0 pdown=0 ferr=0 fdisc=0 | label=NONE(0.0s) | quality=OK
```
- Cột `pdown` trở về `0`, nhãn sự cố quay về `NONE(0.0s)`, chất lượng dữ liệu duy trì `OK`.

### 4.4. Kết quả thu thập tập dữ liệu tự động đủ 7/7 nhãn sự cố
Thông qua kịch bản điều phối tự động [`scripts/collect_dataset_all_labels.py`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/scripts/collect_dataset_all_labels.py), hệ thống đã thực thi tuần tự việc tiêm lỗi – giữ lỗi – cào dữ liệu – khôi phục sạch cho toàn bộ 7 trạng thái mạng:
- **Số lượng mẫu thu thập:** 21 dòng dữ liệu (cân bằng hoàn hảo: 3 dòng/nhãn $\times$ 7 nhãn).
- **Tỉ lệ toàn vẹn:** 100% các dòng dữ liệu đạt `data_quality: OK`, thu thập đầy đủ 8 chỉ số của State Vector và bóc tách đầy đủ các trường `target_dpid`, `target_port`, `error_cookie`.
- **Dữ liệu xuất:** Tệp [`data/sdn_telemetry_dataset.csv`](file:///d:/DaiHoc/Nam4/KhoaLuanTotNghiep/src/wwsl/src/data/sdn_telemetry_dataset.csv) đạt chuẩn cấu trúc đầu vào cho việc huấn luyện các mô hình Machine Learning phát hiện bất thường (Isolation Forest), chẩn đoán nguyên nhân gốc rễ (Random Forest) và tác tử Học tăng cường sâu (PPO Agent) tự phục hồi mạng.
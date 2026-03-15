++++++++++++3

# HNX30 Analytics — README

## Tổng quan
Dự án "HNX30 Analytics" là một ứng dụng phân tích dữ liệu lịch sử nhóm cổ phiếu HNX30, cung cấp:
- Các báo cáo EDA (heatmap, thống kê mô tả),
- Ước lượng CAPM (Beta/Alpha),
- Mô hình dự báo ARIMA cho từng mã,
- Công cụ xây dựng và so sánh danh mục (Low Beta / High Beta / Momentum),
- Tích hợp hỗ trợ phân tích bằng AI (Gemini) — gọi thủ công từ giao diện.

Ứng dụng chính chạy bằng Streamlit (`app.py`) và sử dụng các module nội bộ để tách logic xử lý dữ liệu và tính toán.

---

## Nội dung thư mục (mô tả các file chính)
- `app.py` — Giao diện Streamlit; điều hướng các trang, hiển thị bảng/biểu đồ và nút gọi AI. (Không sửa logic tính toán nếu chỉ cần thay đổi UI.)
- `data.py` — Script thu thập và tiền xử lý dữ liệu lịch sử từ nguồn (CafeF). Chạy để tạo `hnx30_daily_prices.csv` nếu chưa có.
- `data_loader.py` — Hàm đọc dữ liệu, tính lợi suất daily/monthly, EDA và xuất hình ảnh heatmap/trend.
- `financial_analysis.py` — Hàm ước lượng CAPM (Beta), chạy ARIMA và lưu biểu đồ/kết quả.
- `portfolio_manager.py` — Xây dựng danh mục Low/High Beta, Momentum; tính hiệu suất (Sharpe, Max Drawdown) và vẽ growth curve.
- `utils.py` — Hằng số cấu hình (tên file dữ liệu, chỉ số thị trường, đường dẫn output) và hàm tạo thư mục `output_reports`.
- `hnx30_daily_prices.csv` — File dữ liệu giá lịch sử (nếu đã có sẵn).
- `output_reports/` — Thư mục đầu ra (EDA, arima, capm, portfolio). Còn có `output_reports/ai_cache` dùng để lưu cache kết quả AI.
- `backup_data/` — Bản sao/backup dữ liệu (nếu có).

---

## Phụ thuộc (Packages chính)
Các package chính cần cài đặt (ví dụ):
- Python 3.8+
- pandas
- numpy
- matplotlib
- seaborn
- plotly
- statsmodels
- streamlit
- requests

Bạn có thể cài nhanh với pip (tạo virtualenv/conda recommended):

```powershell
pip install pandas numpy matplotlib seaborn plotly statsmodels streamlit requests
```

> Lưu ý: nếu dùng môi trường conda, tạo môi trường mới và cài tương ứng.

---

## Chuẩn bị dữ liệu (nếu bạn chưa có `hnx30_daily_prices.csv`)
1. Mở PowerShell trong thư mục dự án `d:\Cuối kỳ gói 1`.
2. Chạy:

```powershell
& C:/path/to/python.exe data.py
```

Script `data.py` sẽ gọi API (CafeF), tải và tiền xử lý dữ liệu, rồi lưu ra `hnx30_daily_prices.csv`.

## Nếu dữ liệu bị lỗi hoặc API không lấy được dữ liệu về thì trong folder backup_data có dữ liệu dự phòng chỉ cần lấy ra bỏ ngang hàng với app.py là chạy được

---

## Cấu hình AI (Gemini)
- Ứng dụng hỗ trợ gọi Gemini (Google Generative AI) từ giao diện. **Không tự động gọi** — bạn cần bấm nút AI trên từng trang.
- Đặt API key bằng một trong hai cách:
  - Trong app: Sidebar -> **🔑 Cấu hình AI Key** -> dán vào -> `🔒 Khóa & Sử dụng`.
  - Hoặc đặt biến môi trường trước khi chạy Streamlit:

```powershell
$env:GEMINI_API_KEY = 'your_key_here'
```

- Kết quả AI được cache ở `output_reports/ai_cache`. Mỗi khối AI trên giao diện có checkbox **Bỏ cache (Force refresh)** để bỏ cache khi cần.

---

## Chạy ứng dụng Streamlit (local)
1. (Tuỳ chọn) đặt biến môi trường API key như bên trên.
2. Trong PowerShell, vào thư mục dự án:

```powershell
cd 'D:\Cuối kỳ gói 1'
streamlit run app.py
```

3. Mở trình duyệt theo URL được Streamlit báo (mặc định `http://localhost:8501`).

---

## Lưu ý & Troubleshooting nhanh
- Nếu app báo lỗi import module: kiểm tra rằng các file `data_loader.py`, `financial_analysis.py`, `portfolio_manager.py`, `utils.py` nằm trong cùng thư mục và không bị đổi tên.
- Nếu app báo `KHÔNG TÌM THẤY FILE: 'hnx30_daily_prices.csv'`: chạy `data.py` để tạo file hoặc đặt file đúng tên.
- Nếu gặp lỗi AI 429/quota: chờ, kiểm tra billing của key, hoặc dùng chức năng cache (ứng dụng trả về kết quả cache nếu có).
- Nếu cần debug thêm: xem nội dung console/terminal chạy `streamlit` để thấy lỗi trace.

---

## Gợi ý cải tiến (nếu bạn muốn phát triển thêm)
- Thêm page để quản lý cache (list/clear cached prompts).
- Thêm global toggle để bật/tắt mọi tính năng AI (dùng cho demo/offline).
- Thêm tests đơn vị cho các hàm trong `financial_analysis.py` và `portfolio_manager.py`.

---

## Tác giả / Liên hệ
Ứng dụng được phát triển bởi: Nguyễn Hoàng Đức Phú (tên & MSSV được đính kèm trong giao diện). 


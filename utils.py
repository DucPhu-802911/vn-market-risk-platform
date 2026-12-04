# utils.py
import os

# --- HẰNG SỐ CẤU HÌNH ---
DATA_FILE = 'hnx30_daily_prices.csv' # Dùng CSV như code data.py
MARKET_INDEX = 'HNXINDEX' # Xác nhận từ code data.py
DATE_COLUMN = 'date' # Xác nhận tên cột Index từ code data.py
RISK_FREE_RATE_MONTHLY = 0.05 / 12 # Lãi suất phi rủi ro, ví dụ 5% / năm

# --- THƯ MỤC OUTPUT ---
OUTPUT_DIR = 'output_reports'
EDA_OUTPUT_PATH = os.path.join(OUTPUT_DIR, 'eda')
ARIMA_OUTPUT_PATH = os.path.join(OUTPUT_DIR, 'arima')
CAPM_OUTPUT_PATH = os.path.join(OUTPUT_DIR, 'capm')
PORTFOLIO_OUTPUT_PATH = os.path.join(OUTPUT_DIR, 'portfolio')

def setup_directories():
    """Tạo các thư mục output nếu chưa tồn tại (an toàn trên read-only mount như Databricks Git Folder)."""
    paths = [EDA_OUTPUT_PATH, ARIMA_OUTPUT_PATH, CAPM_OUTPUT_PATH, PORTFOLIO_OUTPUT_PATH]
    for path in paths:
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass

# Gọi hàm khi import module
setup_directories()
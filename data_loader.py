# data_loader.py
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns
from utils import MARKET_INDEX, DATA_FILE, DATE_COLUMN, EDA_OUTPUT_PATH

def load_data(file_path=DATA_FILE):
    """Đọc dữ liệu giá hàng ngày từ file CSV và chuẩn hóa."""
    try:
        # Sử dụng pd.read_csv và cột 'date' làm index
        df = pd.read_csv(file_path, index_col=DATE_COLUMN, parse_dates=True)
        
        # Bỏ đi cột tên là 'Unnamed: 0' nếu có
        df = df.loc[:, ~df.columns.str.contains('^Unnamed')]

        print(f"✅ Đã đọc dữ liệu từ {file_path}. Số dòng: {len(df)}")
        
        # Dữ liệu đã được xử lý NaN trong data.py, nhưng vẫn kiểm tra lại
        if df.isnull().values.any():
            print("⚠️ Cảnh báo: Dữ liệu vẫn còn NaN. Tiến hành ffill/bfill lần cuối.")
            df.ffill(inplace=True) 
            df.bfill(inplace=True)
        
        if MARKET_INDEX in df.columns:
            return df
        else:
            print(f"❌ Lỗi: Không tìm thấy cột chỉ số thị trường '{MARKET_INDEX}'.")
            return None
            
    except FileNotFoundError:
        print(f"❌ Lỗi: Không tìm thấy file dữ liệu tại {file_path}")
        return None

def calculate_returns(df_prices):
    """Tính lợi suất logarit hàng ngày và chuyển đổi sang lợi suất hàng tháng."""
    
    # 1. Tính lợi suất logarit hàng ngày (Daily Log Returns)
    df_daily_returns = np.log(df_prices / df_prices.shift(1)).dropna()
    print("✅ Đã tính lợi suất logarit hàng ngày.")
    
    # 2. Tính lợi suất logarit hàng tháng (Monthly Log Returns)
    # Lấy giá trị cuối cùng của mỗi tháng
    df_monthly_returns = df_prices.resample('M').last()
    df_monthly_returns = np.log(df_monthly_returns / df_monthly_returns.shift(1)).dropna()
    print("✅ Đã tính lợi suất logarit hàng tháng.")
    
    return df_daily_returns, df_monthly_returns

def run_eda(df_monthly_returns):
    """
    Thực hiện Phân tích Dữ liệu Khám phá (EDA): 
    Thống kê mô tả và vẽ Heatmap ma trận tương quan.
    """
    print("\n--- 📊 Bắt đầu EDA ---")
    
    # 1. Thống kê mô tả (Descriptive Statistics)
    df_desc = df_monthly_returns.describe().T[['count', 'mean', 'std', 'min', 'max']]
    df_desc['mean'] = df_desc['mean'] * 100  # Chuyển sang %
    df_desc['std'] = df_desc['std'] * 100
    print("\n📈 Thống kê mô tả Lợi suất hàng tháng (%):")
    df_top_returns = df_desc.drop(MARKET_INDEX, errors='ignore').sort_values(by='mean', ascending=False)
    print(df_top_returns.head(10))

    # 2. Heatmap ma trận tương quan
    plt.figure(figsize=(16, 12))
    df_corr_data = df_monthly_returns.drop(columns=[MARKET_INDEX], errors='ignore') 
    sns.heatmap(df_corr_data.corr(), annot=False, cmap='coolwarm', fmt=".2f")
    plt.title('Heatmap Ma trận Tương quan Lợi suất hàng tháng (HNX30)', fontsize=16)
    plt.tight_layout()
    plt.savefig(f"{EDA_OUTPUT_PATH}/heatmap_correlation.png")
    plt.close()
    print(f"✅ Đã lưu Heatmap tương quan tại {EDA_OUTPUT_PATH}/heatmap_correlation.png")
    
    print("--- 🏁 Kết thúc EDA ---")
    if not df_top_returns.empty:
        return df_top_returns.index[0]
    return None

def plot_market_trend(df_prices):
    """Vẽ biểu đồ diễn biến chỉ số thị trường và các mã cổ phiếu."""
    print("📊 Đang vẽ biểu đồ lịch sử giá...")
    plt.figure(figsize=(14, 7))
    
    # Vẽ HNXINDEX (Trục trái)
    ax1 = plt.gca()
    ax1.plot(df_prices.index, df_prices[MARKET_INDEX], label=MARKET_INDEX, color='black', linewidth=2)
    ax1.set_ylabel(f'Điểm số {MARKET_INDEX}', fontsize=12)
    
    # Vẽ bóng mờ cho các cổ phiếu con (để thấy xu hướng chung)
    # Chuẩn hóa về 100 để so sánh (tùy chọn, ở đây vẽ giá gốc đè lên sẽ rối, nên chỉ vẽ Index là đủ đẹp)
    
    plt.title(f'Diễn biến Chỉ số {MARKET_INDEX} (2020 - Nay)', fontsize=16)
    plt.grid(True, alpha=0.3)
    plt.legend(loc='upper left')
    plt.tight_layout()
    plt.savefig(f"{EDA_OUTPUT_PATH}/market_trend.png")
    plt.close()
    print(f"✅ Đã lưu biểu đồ xu hướng thị trường tại {EDA_OUTPUT_PATH}/market_trend.png")
# portfolio_manager.py
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from utils import PORTFOLIO_OUTPUT_PATH, MARKET_INDEX, RISK_FREE_RATE_MONTHLY

def create_portfolios(df_betas, num_assets=5):
    """
    Xây dựng hai danh mục: Ổn định (Low Beta) và Mạo hiểm (High Beta).
    """
    print("\n--- 💼 Bắt đầu Xây dựng Danh mục Beta ---")
    low_beta_assets = df_betas.head(num_assets).index.tolist()
    high_beta_assets = df_betas.tail(num_assets).index.tolist()
    
    weights = np.array([1/num_assets] * num_assets)
    
    print(f"✅ Low Beta: {low_beta_assets}")
    print(f"✅ High Beta: {high_beta_assets}")
    
    return low_beta_assets, weights, high_beta_assets, weights

def create_momentum_portfolio(df_monthly_returns, period=12, top_n=5):
    """
    Xây dựng danh mục Momentum: Chọn top cổ phiếu tăng mạnh nhất trong 12 tháng qua.
    """
    print(f"\n--- 🚀 Bắt đầu Xây dựng Danh mục Momentum ({period} tháng) ---")
    
    # Tính tổng lợi suất trong giai đoạn (Sum log returns = Log(Pt/Po))
    # rolling(12).sum() tính tổng lợi suất 12 tháng trượt
    # iloc[-1] lấy giá trị của tháng cuối cùng (hiện tại) để ranking
    rolling_returns = df_monthly_returns.rolling(window=period).sum().iloc[-1]
    
    # Loại bỏ chỉ số thị trường
    rolling_returns = rolling_returns.drop(MARKET_INDEX, errors='ignore')
    
    # Chọn Top N mã cao nhất
    top_momentum = rolling_returns.sort_values(ascending=False).head(top_n)
    
    assets = top_momentum.index.tolist()
    weights = np.array([1/top_n] * top_n)
    
    print(f"✅ Top {top_n} Momentum: {assets}")
    print(f"   (Mức tăng trưởng: {top_momentum.values})")
    
    return assets, weights

def calculate_portfolio_performance(df_monthly_returns, assets, weights, portfolio_name):
    """Tính lợi suất, độ lệch chuẩn, Sharpe Ratio và Max Drawdown của danh mục."""
    
    # Lợi suất danh mục
    df_port_returns = df_monthly_returns[assets].dot(weights)
    
    # 1. Thống kê hiệu suất cơ bản (Tháng)
    mean_return = df_port_returns.mean() # Lợi suất trung bình tháng
    std_dev = df_port_returns.std() # Độ lệch chuẩn tháng
    
    # 2. Quy đổi sang Năm (Annualized)
    annual_return = mean_return * 12
    annual_std = std_dev * np.sqrt(12)

    # Sharpe Ratio hàng tháng (giả định Rf tháng)
    sharpe_ratio_monthly = (mean_return - RISK_FREE_RATE_MONTHLY) / std_dev
    
    # 3. Maximum Drawdown
    cumulative_returns = np.exp(df_port_returns.cumsum()) # Giá trị tích lũy
    peak = cumulative_returns.expanding(min_periods=1).max()
    drawdown = (cumulative_returns - peak) / peak
    max_drawdown = drawdown.min()
    
    print(f"--- {portfolio_name} ---")
    print(f"Lợi suất Năm (Annualized): {annual_return*100:.2f}%") 
    
    # TRẢ VỀ KẾT QUẢ
    performance = {
        'Tên Danh mục': portfolio_name,
        'Lợi suất TB Tháng': mean_return,
        'Std Dev Tháng': std_dev,
        'Sharpe Ratio': sharpe_ratio_monthly,
        'Max Drawdown': max_drawdown,
        'Cumulative Returns': cumulative_returns,
        'df_monthly_returns': df_monthly_returns,
        
        # 👇👇👇 BỔ SUNG 2 DÒNG NÀY ĐỂ APP.PY ĐỌC ĐƯỢC 👇👇👇
        'Lợi suất Năm': annual_return,
        'Rủi ro Năm': annual_std
        # 👆👆👆 --------------------------------------- 👆👆👆
    }
    
    return performance

def visualize_growth(df_performance_list):
    """Vẽ biểu đồ tăng trưởng."""
    print("📊 Đang vẽ biểu đồ tăng trưởng danh mục...")
    plt.figure(figsize=(14, 8))
    
    for perf in df_performance_list:
        perf['Cumulative Returns'].plot(label=perf['Tên Danh mục'])
        
    market_returns = df_performance_list[0]['df_monthly_returns'][MARKET_INDEX] 
    market_cumulative = np.exp(market_returns.cumsum())
    market_cumulative.plot(label=f'{MARKET_INDEX} (Thị trường)', linestyle='--', color='gray')

    plt.title('Biểu đồ Tăng trưởng Giá trị Tích lũy Danh mục', fontsize=16)
    plt.xlabel('Thời gian')
    plt.ylabel('Giá trị Tích lũy')
    plt.grid(True)
    plt.legend()
    plt.tight_layout()
    plt.savefig(f"{PORTFOLIO_OUTPUT_PATH}/portfolio_cumulative_growth.png")
    plt.close()
    print(f"✅ Đã lưu Biểu đồ tại {PORTFOLIO_OUTPUT_PATH}/portfolio_cumulative_growth.png")
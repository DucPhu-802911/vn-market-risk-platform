# financial_analysis.py
import pandas as pd
import numpy as np
import statsmodels.api as sm
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.stattools import adfuller
import matplotlib.pyplot as plt
from utils import MARKET_INDEX, CAPM_OUTPUT_PATH, ARIMA_OUTPUT_PATH, RISK_FREE_RATE_MONTHLY

def estimate_capm_betas(df_monthly_returns):
    """
    Ước lượng hệ số Beta (β) cho các cổ phiếu HNX30 so với thị trường (MARKET_INDEX) 
    sử dụng mô hình CAPM.
    """
    print("\n--- 📈 Bắt đầu Ước lượng CAPM Beta (β) ---")
    
    # 1. Tính Excess Returns
    Rm_minus_Rf = df_monthly_returns[MARKET_INDEX] - RISK_FREE_RATE_MONTHLY
    
    market_returns = sm.add_constant(Rm_minus_Rf)
    
    beta_results = {}
    
    asset_columns = [col for col in df_monthly_returns.columns if col != MARKET_INDEX]

    for asset in asset_columns:
        Ri_minus_Rf = df_monthly_returns[asset] - RISK_FREE_RATE_MONTHLY
        
        # Thực hiện hồi quy OLS (CAPM Regression)
        model = sm.OLS(Ri_minus_Rf, market_returns, missing='drop')
        results = model.fit()
        
        # Lưu kết quả cần thiết
        beta = results.params.get(MARKET_INDEX, np.nan) 
        alpha = results.params.const 
        
        beta_results[asset] = {
            'Beta': beta,
            'Alpha (Monthly)': alpha,
            'R-squared': results.rsquared,
            'Beta_p_value': results.pvalues.get(MARKET_INDEX, np.nan),
        }

    df_betas = pd.DataFrame.from_dict(beta_results, orient='index')
    df_betas.index.name = 'Mã Cổ Phiếu'
    
    # Lưu bảng Beta
    df_betas.sort_values(by='Beta', inplace=True)
    df_betas.to_csv(f"{CAPM_OUTPUT_PATH}/capm_betas_table.csv")
    print(f"✅ Đã lưu Bảng Beta và R^2 tại {CAPM_OUTPUT_PATH}/capm_betas_table.csv")
    
    print("--- 🏁 Kết thúc Ước lượng CAPM Beta (β) ---")
    return df_betas

def arima_forecast(df_monthly_returns, ticker):
    """
    Dự báo lợi suất tháng kế tiếp cho mã tiêu biểu (ticker) bằng mô hình ARIMA.
    
    Sử dụng ARIMA(1,0,1) cho chuỗi lợi suất dừng làm ví dụ đơn giản.
    """
    print(f"\n--- 🔮 Bắt đầu Dự báo ARIMA cho mã {ticker} ---")
    
    if ticker not in df_monthly_returns.columns:
        print(f"❌ Lỗi: Mã tiêu biểu {ticker} không có trong dữ liệu.")
        return None

    ts_data = df_monthly_returns[ticker].dropna()
    
    # 1. Kiểm định ADF (Kiểm tra tính dừng)
    adf_result = adfuller(ts_data)
    print(f"Kiểm định ADF (p-value): {adf_result[1]:.4f}")
    
    # 2. Xây dựng và Huấn luyện mô hình (Ví dụ: ARIMA(1,0,1))
    try:
        order = (1, 0, 1) # p=1, d=0 (do lợi suất thường là dừng), q=1
        model = ARIMA(ts_data, order=order)
        model_fit = model.fit()
        print(f"✅ Mô hình ARIMA{order} đã huấn luyện thành công.")
    except Exception as e:
        print(f"❌ Lỗi khi huấn luyện ARIMA: {e}")
        return None
        
    # 3. Dự báo (1 bước tiếp theo)
    forecast_result = model_fit.get_forecast(steps=1)
    
    forecast_mean = forecast_result.predicted_mean.iloc[-1]
    confidence_intervals = forecast_result.conf_int().iloc[-1]
    
    print(f"\n🔮 Lợi suất tháng kế tiếp dự báo cho {ticker}: {forecast_mean*100:.4f}%")
    print(f"Khoảng tin cậy 95%: [{confidence_intervals[0]*100:.4f}%, {confidence_intervals[1]*100:.4f}%]")
    
    # 4. Trực quan hóa
    plt.figure(figsize=(12, 6))
    ts_data.plot(label='Lợi suất Thực tế')
    # Thêm điểm dự báo vào trục thời gian (index)
    forecast_index = [ts_data.index[-1] + pd.DateOffset(months=1)]
    plt.plot(forecast_index, [forecast_mean], 'go', markersize=8, label='Dự báo tháng kế tiếp')
    plt.fill_between(forecast_index, 
                     [confidence_intervals[0]], 
                     [confidence_intervals[1]], 
                     color='r', alpha=0.1, label='KTC 95%')
    
    plt.title(f'Dự báo Lợi suất Tháng cho {ticker} bằng ARIMA{order}')
    plt.xlabel('Thời gian')
    plt.ylabel('Lợi suất logarit')
    plt.legend()
    plt.grid(True)
    plt.tight_layout()
    plt.savefig(f"{ARIMA_OUTPUT_PATH}/arima_forecast_{ticker}.png")
    plt.close()
    print(f"✅ Đã lưu Biểu đồ dự báo ARIMA tại {ARIMA_OUTPUT_PATH}/arima_forecast_{ticker}.png")

    print("--- 🏁 Kết thúc Dự báo ARIMA ---")
    return forecast_mean, confidence_intervals
import pandas as pd
import numpy as np
import requests
from datetime import datetime
import time

# === BƯỚC 1: HÀM API CAFEF (PHIÊN BẢN HOÀN CHỈNH) ===
# (Đã nâng cấp chống Timeout và sửa lỗi Duplicate)
def get_price_history_api(symbol: str, start_date: datetime, end_date: datetime):
    """Lấy dữ liệu lịch sử giá từ API CafeF (Đã nâng cấp retry)"""
    all_data = []
    page = 1
    total_pages = 1
    
    while page <= total_pages:
        url = "https://cafef.vn/du-lieu/Ajax/PageNew/DataHistory/PriceHistory.ashx"
        params = {
            "Symbol": symbol,
            "StartDate": start_date.strftime("%Y-%m-%d"),
            "EndDate": end_date.strftime("%Y-%m-%d"),
            "PageIndex": page
        }
        
        # --- Logic tự động thử lại (Retry) ---
        retries = 3 # Cho phép thử lại 3 lần
        data = None # Khởi tạo data
        for attempt in range(retries):
            try:
                response = requests.get(url, params=params, timeout=20) # Vẫn timeout 20s
                response.raise_for_status() # Báo lỗi nếu (4xx, 5xx)
                data = response.json()
                
                # Nếu request thành công, thoát khỏi vòng lặp retry
                break 
                
            except (requests.exceptions.RequestException, requests.exceptions.Timeout) as e:
                # Nếu bị Lỗi Mạng hoặc Timeout
                print(f"*** Lỗi (Timeout/Request) khi tải {symbol} (Trang {page}), thử lại lần {attempt + 1}/{retries}...")
                time.sleep(3) # Chờ 3 giây trước khi thử lại
                
                if attempt == retries - 1: # Nếu đã thử lần cuối mà vẫn lỗi
                    print(f"*** LỖI CUỐI CÙNG: Không thể tải {symbol} (Trang {page}): {e}")
                    return None # Bỏ cuộc mã này
        
        if data is None: # Nếu vòng lặp retry thất bại
             return None

        # --- Kết thúc logic retry ---

        if not data.get("Success", False):
            print(f"Cảnh báo: API CafeF trả về 'Success=False' cho {symbol} trang {page}.")
            break 
        
        records = data["Data"]["Data"]
        if not records and page == 1:
            print(f"Cảnh báo: API CafeF không trả về dữ liệu cho {symbol}.")
            return None

        if page == 1:
            total_count = data["Data"]["TotalCount"]
            if total_count == 0 or len(records) == 0:
                 print(f"Cảnh báo: API CafeF không trả về dữ liệu cho {symbol}.")
                 return None
            total_pages = -(-total_count // len(records)) 
        
        all_data.extend(records)
        page += 1
        time.sleep(0.3) 
    
    if not all_data:
        return None
    
    # --- Phần xử lý DataFrame (Giữ nguyên) ---
    df = pd.DataFrame(all_data)
    df['Ticker'] = symbol.upper()
    
    numeric_columns = ['GiaDieuChinh', 'GiaDongCua', 'KhoiLuongKhopLenh', 
                      'GiaTriKhopLenh', 'GiaMoCua', 'GiaCaoNhat', 'GiaThapNhat']
    for col in numeric_columns:
        df[col] = pd.to_numeric(df[col], errors='coerce')
    
    df = df.sort_values('Ngay', ascending=True).reset_index(drop=True)
    
    df['GiaDongCua'].replace(0, np.nan, inplace=True)
    df['GiaDongCua'] = df['GiaDongCua'].ffill()
    df['GiaDongCua'] = df['GiaDongCua'].bfill()
    df.loc[df['GiaDongCua'].isnull(), 'GiaDongCua'] = df['GiaDieuChinh']
    df.loc[df['GiaDongCua'] == 0, 'GiaDongCua'] = 1 
    df.loc[df['GiaDongCua'].isnull(), 'GiaDongCua'] = 1 
    
    df['adjustment_ratio'] = df['GiaDieuChinh'] / df['GiaDongCua']
    df['open_adj'] = df['GiaMoCua'] * df['adjustment_ratio']
    df['high_adj'] = df['GiaCaoNhat'] * df['adjustment_ratio']
    df['low_adj'] = df['GiaThapNhat'] * df['adjustment_ratio']

    df = df.rename(columns={
        'Ngay': 'date',
        'open_adj': 'open',         
        'high_adj': 'high',         
        'low_adj': 'low',           
        'GiaDieuChinh': 'close',    
        'KhoiLuongKhopLenh': 'volume',
        'Ticker': '<Ticker>'
    })
    
    df['date'] = pd.to_datetime(df['date'], format="%d/%m/%Y")
    df = df.sort_values('date').reset_index(drop=True)
    
    # === SỬA LỖI VALUEERROR (Duplicate labels) ===
    df = df.drop_duplicates(subset=['date'], keep='last')
    
    columns = ['date', 'open', 'high', 'low', 'close', 'volume']
    df = df[columns]
    
    return df.sort_values('date').reset_index(drop=True)

# === BƯỚC 2: SCRIPT CHÍNH ĐỂ TẢI DỮ LIỆU DỰ ÁN ===
if __name__ == "__main__":
    
    # --- DANH SÁCH HNX30 MỚI (CẬP NHẬT TỪ 3 ẢNH MỚI NHẤT) ---
    hnx30_tickers = [
        'BVS', 'CAP', 'CEO', 'DHT', 'DP3', 'DTD', 'DVM', 'DXP', 'HGM', 'HUT',
        'PVB', 'PVC', 'PVI', 'PVS', 'SHS', 'SLS', 'TMB', 'TNG', 'VC3', 'VCS',
        'IDC', 'IDV', 'L14', 'L18', 'LAS', 'LHC', 'MBS', 'NTP', 'PLC', 'PSD'
    ]
    
    # Thêm chỉ số thị trường (CafeF dùng 'HNX-Index')
    all_tickers = hnx30_tickers + ['HNX-Index']
    
    # Mốc thời gian của đề bài
    start_date_dt = datetime(2020, 1, 1)
    end_date_dt = datetime.now()
    
    print(f"Tiến hành tải dữ liệu từ {start_date_dt.date()} đến {end_date_dt.date()}...")
    print(f"Tổng số mã cần tải: {len(all_tickers)}")
    print(f"Danh sách mã HNX30 (đã cập nhật): {hnx30_tickers}")
    
    all_adjusted_prices = {} 

    for ticker in all_tickers:
        df_ticker = get_price_history_api(ticker, start_date_dt, end_date_dt)
        
        if df_ticker is not None and not df_ticker.empty:
            data_close = df_ticker.set_index('date')['close']
            # Đổi tên 'HNX-Index' thành 'HNXINDEX' cho nhất quán
            data_close.name = 'HNXINDEX' if ticker == 'HNX-Index' else ticker
            all_adjusted_prices[data_close.name] = data_close
            print(f"Tải thành công: {ticker} (có {len(df_ticker)} dòng)")
        else:
            print(f"--- Không có dữ liệu cho: {ticker} ---")
            
        time.sleep(1) # Tạm dừng 1 giây giữa các mã

    print("--- Tải dữ liệu hoàn tất ---")

    # --- 3. Ghép & Tiền xử lý ---
    if not all_adjusted_prices:
        print("Lỗi: Không tải được bất kỳ dữ liệu cổ phiếu nào.")
    else:
        # Dòng 146 (Sẽ không còn lỗi duplicate)
        prices_df = pd.DataFrame(all_adjusted_prices) 
        
        prices_df = prices_df.sort_index(ascending=True)
        
        # Xử lý missing data (ffill rồi bfill)
        prices_df = prices_df.ffill()
        prices_df = prices_df.bfill()
        
        # --- 4. Kiểm tra & Lưu file ---
        print("\n--- 5 hàng dữ liệu đầu tiên (Giá đã điều chỉnh hàng ngày) ---")
        print(prices_df.head())
        
        print("\n--- Kiểm tra lại dữ liệu Null (phải bằng 0) ---")
        print(prices_df.isnull().sum())
        
        output_file = "hnx30_daily_prices.csv"
        prices_df.to_csv(output_file)
        
        print(f"\n*** Thành công! Đã lưu dữ liệu thô vào file '{output_file}' ***")
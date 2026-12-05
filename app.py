# app.py - FINAL VERSION
import streamlit as st
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns
import os

# --- IMPORT MODULES (SAFE) ---
try:
    from data_loader import load_data, calculate_returns
    from financial_analysis import estimate_capm_betas
    from portfolio_manager import create_portfolios, create_momentum_portfolio, calculate_portfolio_performance
    from utils import MARKET_INDEX, DATA_FILE
except Exception as e:
    st.error(f"❌ Lỗi Import: Không tìm thấy các file module (.py). Chi tiết: {e}")
    # Dừng app để tránh NameError sau này
    st.stop()

# --- CẤU HÌNH TRANG ---
st.set_page_config(
    page_title="Báo cáo Phân tích HNX30",
    page_icon="📈",
    layout="wide"
)

# --- CẤU HÌNH AI (CHẨN ĐOÁN LỖI) ---
import requests
import json
import hashlib
import os
import streamlit as st

# ⚠️ Dán Key MỚI của bạn vào đây
GEMINI_API_KEY = None 

# Cache directory
CACHE_DIR = os.path.join("output_reports", "ai_cache")
try: os.makedirs(CACHE_DIR, exist_ok=True)
except: CACHE_DIR = None

# Biến toàn cục lưu tên model
if 'valid_model_name' not in st.session_state:
    st.session_state.valid_model_name = None

def find_working_model():
    """Hỏi Google danh sách model (Timeout tăng lên 10s)"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
    try:
        response = requests.get(url, timeout=10) # <--- Tăng lên 10s
        if response.status_code != 200: return None
        
        data = response.json()
        valid_models = [
            m['name'] for m in data.get('models', []) 
            if 'generateContent' in m.get('supportedGenerationMethods', [])
        ]
        
        if not valid_models: return None

        # Ưu tiên Flash -> Pro
        for m in valid_models:
            if 'flash' in m and '1.5' in m: return m
        for m in valid_models:
            if 'gemini-pro' in m: return m
            
        return valid_models[0]
    except:
        return None

def get_ai_insight_auto(prompt, force_refresh: bool = False):
    if not GEMINI_API_KEY: return "⚠️ Chưa nhập API Key."

    # 1. Cache
    cache_file = None
    if CACHE_DIR:
        try:
            key = hashlib.sha256(prompt.encode('utf-8')).hexdigest()
            cache_file = os.path.join(CACHE_DIR, f"{key}.json")
            if (not force_refresh) and os.path.exists(cache_file):
                with open(cache_file, 'r', encoding='utf-8') as f:
                    j = json.load(f)
                    return j.get('response', '') + f"\n\n(⚡ Cache - {j.get('model', 'Unknown')})"
        except: pass

    # 2. Tìm Model (Nếu chưa có)
    if not st.session_state.valid_model_name:
        found_name = find_working_model()
        if found_name:
            st.session_state.valid_model_name = found_name
        else:
            st.session_state.valid_model_name = "models/gemini-1.5-flash" # Fallback cứng

    model_to_use = st.session_state.valid_model_name

    # 3. Gọi API (Timeout tăng lên 60s)
    url = f"https://generativelanguage.googleapis.com/v1beta/{model_to_use}:generateContent?key={GEMINI_API_KEY}"
    headers = {'Content-Type': 'application/json'}
    payload = {"contents": [{"parts": [{"text": prompt}]}]}

    try:
        # --- THAY ĐỔI QUAN TRỌNG Ở ĐÂY: timeout=60 ---
        response = requests.post(url, headers=headers, json=payload, timeout=120)
        
        if response.status_code == 200:
            result = response.json()
            try:
                text = result['candidates'][0]['content']['parts'][0]['text']
                if cache_file:
                    with open(cache_file, 'w', encoding='utf-8') as f:
                        json.dump({'response': text, 'model': model_to_use}, f, ensure_ascii=False)
                return text
            except:
                return "⚠️ AI không trả lời nội dung (Lỗi format)."
        
        elif response.status_code == 429:
            return "⚠️ Google đang quá tải (Rate Limit). Vui lòng đợi 1 phút."
        elif response.status_code == 404:
            # Nếu model dò tìm được mà vẫn lỗi, thử fallback về pro cũ
            if "pro" not in model_to_use:
                 st.session_state.valid_model_name = "models/gemini-pro"
                 return "⚠️ Lỗi model 404. Đang thử chuyển sang model cũ hơn, vui lòng bấm lại lần nữa."
            return f"❌ Lỗi 404 Model '{model_to_use}'."
        else:
            return f"Lỗi API {response.status_code}: {response.text}"

    except Exception as e:
        return f"Lỗi kết nối/Timeout: {e}"

# --- HÀM TẢI DỮ LIỆU ---
def get_data_safe():
    if not os.path.exists(DATA_FILE):
        st.error(f"⚠️ KHÔNG TÌM THẤY FILE: '{DATA_FILE}'. Vui lòng chạy data.py trước!")
        return None
    df = load_data()
    return df

# --- GIAO DIỆN CHÍNH ---
def main():

    # --- 1. KHỞI TẠO TRẠNG THÁI TRANG (Mặc định vào Hướng dẫn) ---
    # Label used for the guide so it renders identically to menu items
    GUIDE_LABEL = "📘 Hướng dẫn sử dụng"
    if 'active_page' not in st.session_state:
        st.session_state.active_page = GUIDE_LABEL # Mặc định vào trang hướng dẫn

    # --- KHỞI TẠO TRẠNG THÁI SESSION (Thêm đoạn này vào đầu hàm main) ---
    # Key mặc định chỉ đọc từ biến môi trường (KHÔNG BAO GIỜ hardcode key trong mã nguồn).
    # Không có key -> giao diện vẫn chạy bình thường, các tính năng AI báo "Chưa nhập API Key".
    DEFAULT_KEY = os.getenv("GEMINI_API_KEY", "").strip()

    if 'user_api_key' not in st.session_state:
        st.session_state.user_api_key = DEFAULT_KEY
    if 'is_key_locked' not in st.session_state:
        st.session_state.is_key_locked = False # Mặc định chưa khóa để người dùng thấy và bấm xác nhận

    # CẬP NHẬT KEY CHO TOÀN BỘ HỆ THỐNG
    # Dòng này cực quan trọng: Nó đưa key từ ô nhập liệu vào biến toàn cục để logic AI cũ của bạn dùng được
    global GEMINI_API_KEY
    GEMINI_API_KEY = st.session_state.user_api_key

    # --- CUSTOM THEME & HEADER ---
    st.markdown("""
    <style>
        /* 1. Ẩn nút tròn radio mặc định */
        section[data-testid="stSidebar"] .stRadio > div[role="radiogroup"] > label > div:first-child {
            display: None !important;
        }
        
        /* 2. Style cho từng khối menu (SỬA CHỖ NÀY ĐỂ TRÀN VIỀN) */
        section[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label {
            background-color: #0e1625 !important;
            padding: 15px 20px !important;
            margin-bottom: 12px !important;
            border-radius: 8px !important;
            border: 1px solid #263042 !important;
            transition: all 0.3s ease;
            
            /* --- DÒNG MỚI THÊM VÀO ĐÂY --- */
            width: 100% !important;             /* Ép chiều rộng chiếm hết sidebar */
            display: flex !important;           /* Dùng Flexbox để căn chỉnh nội dung */
            justify-content: flex-start !important; /* Căn chữ sang trái (hoặc đổi thành center nếu muốn ở giữa) */
            align-items: center !important;
            box-sizing: border-box !important;  /* Đảm bảo padding không làm vỡ khung */
        }

        /* 3. Hiệu ứng khi di chuột vào (Hover) */
        section[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label:hover {
            background-color: #1a2438 !important;
            border-color: #6c5ce7 !important;
            transform: translateX(5px);
            cursor: pointer;
        }

        /* 4. Chỉnh font chữ trong khối */
        section[data-testid="stSidebar"] .stRadio div[role="radiogroup"] label p {
            font-size: 15px !important;
            font-weight: 600 !important;
            color: #d1d5db !important;
            margin: 0 !important; /* Bỏ margin thừa của chữ */
            width: 100%;          /* Để chữ chiếm hết không gian */
        }

        /* 5. Style riêng cho mục ĐANG ĐƯỢC CHỌN (Active) - dành cho các mục KHÔNG PHẢI 'Hướng dẫn' */
        section[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label:not(:first-child):has(input:checked) {
            background: linear-gradient(90deg, #6c5ce7, #5641db) !important;
            border-color: #a29bfe !important;
            color: white !important;
            box-shadow: 0 4px 12px rgba(108, 92, 231, 0.3);
            transform: translateX(5px);
        }

        /* 6. Đổi màu chữ của mục đang chọn (không phải Hướng dẫn) */
        section[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label:not(:first-child):has(input:checked) p {
            color: #ffffff !important;
            font-weight: 700 !important;
        }

        /* 7. Special: Khi mục 'Hướng dẫn' là mục đầu tiên (first-child), cho hiệu ứng gradient khác khi active */
        section[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label:first-child:has(input:checked) {
            background: linear-gradient(90deg, #ff7a18, #af002d) !important; /* orange-red gradient */
            border-color: #ff9f1c !important;
            color: white !important;
            box-shadow: 0 6px 18px rgba(255,122,24,0.22);
            transform: translateX(5px);
        }

        /* 8. Chỉnh chữ cho mục Hướng dẫn (first-child) khi active */
        section[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label:first-child:has(input:checked) p {
            color: #ffffff !important;
            font-weight: 800 !important;
        }

        /* 9. Hover nhẹ cho mục Hướng dẫn để phù hợp với gradient */
        section[data-testid="stSidebar"] .stRadio div[role="radiogroup"] > label:first-child:hover {
            transform: translateX(6px);
            border-color: #ff9f1c !important;
            cursor: pointer;
        }
    </style>
    """, unsafe_allow_html=True)

    # --- SIDEBAR MỚI ---
    with st.sidebar:
        # Logo / Header trang trí
        st.markdown("<div style='text-align: center; margin-bottom: 20px;'>", unsafe_allow_html=True)
        st.markdown("## 📊 HNX30 ANALYTICS")
        st.markdown("</div>", unsafe_allow_html=True)
        # NOTE: 'Hướng dẫn sử dụng' được đưa vào menu radio phía dưới
        st.markdown("---")

         # --- [MỚI] PHẦN QUẢN LÝ API KEY ---
        st.markdown("### 🔑 Cấu hình AI Key")
        
        if not st.session_state.is_key_locked:
            # TRẠNG THÁI 1: CHƯA KHÓA (Cho phép nhập/sửa)
            # Không đổ key từ biến môi trường vào ô nhập (tránh gửi key của server xuống trình duyệt).
            input_key = st.text_input(
                "Nhập Key:",
                value="",
                type="password",
                help="Nhập key Gemini của bạn. Để trống để dùng GEMINI_API_KEY từ biến môi trường (nếu có)."
            )

            if st.button("🔒 Khóa & Sử dụng", type="primary", use_container_width=True):
                st.session_state.user_api_key = input_key.strip() or DEFAULT_KEY
                st.session_state.is_key_locked = True
                st.rerun() # Chạy lại app để áp dụng key mới
        else:
            # TRẠNG THÁI 2: ĐÃ KHÓA (Hiện thông báo đã nhận)
            # Chỉ hiện 4 ký tự cuối để bảo mật
            masked_key = f"•••• •••• {st.session_state.user_api_key[-4:]}" if len(st.session_state.user_api_key) > 4 else "******"
            
            st.success(f"✅ Đã nhận Key: {masked_key}")
            
            if st.button("🔄 Thay đổi Key", use_container_width=True):
                st.session_state.is_key_locked = False
                st.rerun()

        st.markdown("---")

        # --- [SỬA] MENU ĐIỀU HƯỚNG (Có chức năng cập nhật trạng thái) ---
        # Lưu ý: Thêm key và on_change để bắt sự kiện bấm menu
        selected_menu = st.radio(
            "Menu điều hướng",
            [
                GUIDE_LABEL,
                "1. Tổng quan & Dữ liệu",
                "2. Dự báo ARIMA",
                "3. Mô hình CAPM & Beta",
                "4. Quản trị danh mục",
                "5. Mở rộng: Chiến lược Momentum",
                "6. Kết luận & Khuyến nghị",
            ],
            index=0,
            label_visibility="collapsed",
            key="nav_radio", # Đặt key để theo dõi
            # Khi bấm menu -> Cập nhật active_page thành giá trị menu vừa chọn
            on_change=lambda: st.session_state.update(active_page=st.session_state.nav_radio)
        )
        
        # Footer trang trí (Chiếm nốt phần dưới cho đỡ trống)
        st.markdown("---")
        st.markdown(
            """
            <div style='background: linear-gradient(145deg, rgba(255,255,255,0.05), rgba(255,255,255,0.02)); 
                        padding: 15px; 
                        border-radius: 10px; 
                        border: 1px solid rgba(255,255,255,0.08);
                        text-align: center;'>
                <div style='color: #a29bfe; font-size: 12px; font-weight: bold; letter-spacing: 1px; margin-bottom: 8px;'>
                    THỰC HIỆN BỞI
                </div>
                <div style='color: white; font-size: 15px; font-weight: 600; margin-bottom: 4px;'>
                    Nguyễn Hoàng Đức Phú
                </div>
                <div style='color: #9aa4b2; font-size: 13px; font-family: monospace;'>
                    MSSV: K234141669
                </div>
            </div>
            """, 
            unsafe_allow_html=True
        )

    # Header area

    st.markdown('<div class="header">', unsafe_allow_html=True)
    st.markdown(f"<div class='brand'>📈 Báo cáo Phân tích HNX30</div>", unsafe_allow_html=True)
    st.markdown(f"<div class='small' style='color:#9aa4b2;'>Hệ thống dữ liệu lịch sử & phân tích chiến lược tự động</div>", unsafe_allow_html=True)
    st.markdown('</div>', unsafe_allow_html=True)
    st.markdown("---")  # Đường kẻ phân cách nhẹ nhàng

    # 2. Tải dữ liệu & Tính toán (unchanged logic)
    with st.spinner('Đang tải dữ liệu & tính toán...'):
        df_prices = get_data_safe()

    if df_prices is None:
        st.stop()

    try:
        df_daily, df_monthly = calculate_returns(df_prices)
    except Exception as e:
        st.error(f"Lỗi tính toán lợi suất: {e}")
        st.stop()
    
    # --- XÁC ĐỊNH TRANG HIỂN THỊ ---
    # Biến 'page' bây giờ sẽ lấy từ session_state thay vì lấy trực tiếp từ radio
    page = st.session_state.active_page

    # ==================================================
    # === TRANG: HƯỚNG DẪN SỬ DỤNG (Trang chủ) ===
    # ==================================================
    if page == GUIDE_LABEL:
        st.title("👋 Hướng dẫn sử dụng")
        st.markdown("---")

        st.info("""
        Hướng dẫn ngắn và cụ thể để dùng giao diện web này. Mọi thao tác đều thực hiện trong thanh bên và các trang nội dung.
        """)

        st.markdown("### 1) Thanh bên (Sidebar)")
        st.markdown("""
        - **Logo & Menu:** Bấm vào một mục trong menu để mở trang tương ứng.
        - **Cấu hình AI Key:** Trong phần "🔑 Cấu hình AI Key" dán key vào ô "Nhập Key" rồi bấm **🔒 Khóa & Sử dụng** (đã có key nhập sẵn cho bạn sử dụng, nếu hết lượt sử dụng bạn đổi key). Khi đã khóa, nút sẽ chuyển thành thông báo và bạn có thể bấm **Thay đổi Key** để đổi.
        """)

        st.markdown("### 2) Điều hướng (Menu)")
        st.markdown("""
        - Chọn 1 trong các mục: **Tổng quan & Dữ liệu**, **Dự báo ARIMA**, **CAPM & Beta**, **Quản trị danh mục**, **Momentum**, **Kết luận & Khuyến nghị**.
        - Mỗi mục chứa bảng / biểu đồ / điều khiển riêng — chuyển nhanh bằng menu.
        """)

        st.markdown("### 3) Cách tương tác trên mỗi trang (cụ thể)")
        st.markdown("""
        - **Tổng quan & Dữ liệu:** Cuộn bảng giá, xem heatmap và các thống kê. Để chạy AI tổng quan bấm nút **📡 Quét toàn thị trường**.
        - **Dự báo ARIMA:** Chọn mã từ dropdown, bấm **🚀 Phân tích <MÃ>** để hiển thị kiểm định và biểu đồ. Sau đó bấm **🧠 Yêu cầu AI** để nhận phân tích kỹ thuật (nếu muốn, tick "Bỏ cache" để làm mới kết quả).
        - **CAPM & Beta:** Xem bảng Beta/Alpha và biểu đồ định vị; bấm **🧩 Giải mã Ma trận** để AI nhận định.
        - **Quản trị danh mục:** So sánh Low/High Beta, xem biểu đồ tích lũy; bấm **⚖️ So sánh Hiệu quả** để AI so sánh.
        - **Momentum:** Xem Top-5 Momentum, biểu đồ và các chỉ số; bấm **⚡ Phân tích hiệu quả** để AI thẩm định.
        - **Kết luận & Khuyến nghị:** Chọn mã để xem hồ sơ; dùng nút AI tương ứng để lấy bản tóm tắt chiến lược hoặc hồ sơ mã.
        """)

        st.markdown('### 4) Về các nút AI và "Bỏ cache"')
        st.markdown("""
        - AI chỉ chạy khi bạn **bấm nút AI** trên trang (không chạy tự động).
        - Mỗi khối AI có checkbox **Bỏ cache (Force refresh)**: tick nếu bạn muốn gọi AI mới ngay cả khi đã có kết quả cache trước đó.
        - Kết quả AI hiện ngay dưới khối điều khiển sau khi hoàn thành; nếu trả về từ cache sẽ có chú thích rõ ràng.
        - Tránh bấm nút AI nhiều lần liên tiếp — chờ kết quả hiển thị.
        """)

        st.markdown("### 5) Các tính năng hữu ích khác")
        st.markdown("""
        - Bảng chi tiết có thể mở rộng (expander) để xem toàn bộ dữ liệu.
        - Các biểu đồ tương tác: rê chuột để xem giá trị, thu/phóng để quan sát vùng thời gian.
        - Các metric (top header trên các trang) hiển thị số liệu tóm tắt dễ đọc.
        """)

        st.success("👈 Bắt đầu: khóa API trong Sidebar, chọn mục trong Menu, tương tác bằng các dropdown và nút trên trang.")

    # (Các dòng lệnh if page == "1....", if page == "2...." bên dưới GIỮ NGUYÊN)

    # ==================================================
    # === TRANG 1: TỔNG QUAN & DỮ LIỆU ===
    # ==================================================
    if page == "1. Tổng quan & Dữ liệu":
        st.markdown("## 1. Dữ liệu thị trường & Thống kê")
        
        # --- PHẦN 1: BẢNG DỮ LIỆU GIÁ (Full Width) ---
        st.markdown("### 📋 Dữ liệu giá (Cập nhật mới nhất)")
        st.markdown("<div class='card'>", unsafe_allow_html=True)
        # Sắp xếp lại: Ngày mới nhất lên trên (ascending=False) để tiện theo dõi
        st.dataframe(
            df_prices.sort_index(ascending=False).head(10), 
            use_container_width=True,
            height=300 # Giới hạn chiều cao để không chiếm hết màn hình
        )
        st.caption("Hiển thị 10 phiên giao dịch gần nhất.")
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown("---")

        # --- PHẦN 2: THỐNG KÊ MÔ TẢ (Đưa xuống dưới - Full Width) ---
        st.markdown("### 📊 Thống kê hiệu quả (Lợi suất tháng %)")
        st.markdown("<div class='card'>", unsafe_allow_html=True)
        
        # Logic tính toán giữ nguyên
        desc_stats = df_monthly.describe().T
        desc_stats = desc_stats[["count", "mean", "std", "min", "max"]]
        cols_to_pct = ["mean", "std", "min", "max"]
        desc_stats[cols_to_pct] = desc_stats[cols_to_pct] * 100
        desc_stats = desc_stats.sort_values(by='mean', ascending=False)
        
        # Hiển thị bảng to, rõ ràng
        st.dataframe(
            desc_stats.style.format("{:.2f}")
            .background_gradient(cmap='Greens', subset=['mean']) # Xanh cho lợi nhuận cao
            .background_gradient(cmap='Reds', subset=['std']),   # Đỏ cho rủi ro cao
            use_container_width=True
        )
        st.markdown("</div>", unsafe_allow_html=True)

        st.markdown("---")

        # --- PHẦN 3: BIỂU ĐỒ (Giữ nguyên layout chia đôi cho đẹp) ---
        st.markdown("<div class='card'>", unsafe_allow_html=True)
        st.markdown(f"**📈 Xu hướng {MARKET_INDEX} (Interactive)**", unsafe_allow_html=True)
        
        import plotly.graph_objects as go

        # Tạo biểu đồ Xu hướng
        fig_trend = go.Figure()
        fig_trend.add_trace(go.Scatter(
            x=df_prices.index,
            y=df_prices[MARKET_INDEX],
            mode='lines',
            name=MARKET_INDEX,
            line=dict(color='#8c7ae6', width=3), 
            fill='tozeroy',
            fillcolor='rgba(140, 122, 230, 0.15)'
        ))

        fig_trend.update_layout(
            height=450, 
            paper_bgcolor='rgba(0,0,0,0)',   
            plot_bgcolor='rgba(0,0,0,0)',    
            font=dict(color='#d1d5db'),      
            margin=dict(l=0, r=0, t=20, b=0), 
            hovermode="x unified",           
            xaxis=dict(showgrid=False, showline=True, linecolor='#636e72', tickformat="%Y"),
            yaxis=dict(showgrid=True, gridcolor='rgba(99, 110, 114, 0.2)', title="Điểm số", zeroline=False)
        )

        st.plotly_chart(fig_trend, use_container_width=True)
        st.markdown("</div>", unsafe_allow_html=True)

        # --- GẠCH NGANG PHÂN CÁCH ---
        st.markdown("---")

        # --- PHẦN 4: HEATMAP TƯƠNG QUAN (Đưa xuống dưới - Full Width) ---
        st.markdown("<div class='card'>", unsafe_allow_html=True)
        st.markdown("**🔥 Heatmap tương quan**", unsafe_allow_html=True)
        
        import plotly.express as px

        # Tạo biểu đồ Heatmap
        fig_map = px.imshow(
            df_monthly.corr(),
            text_auto=False,          
            aspect="auto",
            color_continuous_scale='RdBu_r', 
            zmin=-1, zmax=1,          
        )

        fig_map.update_layout(
            paper_bgcolor='rgba(0,0,0,0)',  
            plot_bgcolor='rgba(0,0,0,0)',
            font=dict(color='#d1d5db', size=10), 
            margin=dict(t=0, l=0, r=0, b=0),     
            height=700,                          # Tăng chiều cao lên 700 để nhìn rõ tên 30 mã khi xếp dọc
            xaxis=dict(side="bottom"),           
        )
        
        fig_map.update_traces(xgap=1, ygap=1) 
        
        st.plotly_chart(fig_map, use_container_width=True, config={'displayModeBar': False})
        
        st.markdown("</div>", unsafe_allow_html=True)

        # --- [BỔ SUNG] AI PHÂN TÍCH TỔNG QUAN ---
        st.markdown("---")
        st.markdown("### 🤖 AI Đọc vị thị trường (Health check)")

        col_btn_ov, col_chk_ov = st.columns([1, 3])
        with col_chk_ov:
            force_refresh_ov = st.checkbox("Bỏ cache (Force refresh)", key="chk_overview")
        with col_btn_ov:
            btn_overview = st.button("📡 Quét toàn thị trường", type="primary", use_container_width=True, key="btn_ai_overview")

        if btn_overview:
            with st.spinner("AI đang đọc dữ liệu thống kê và tương quan..."):
                # 1. Chuẩn bị dữ liệu thô
                # Thống kê chung
                mean_ret = df_monthly.mean().mean() * 100 # Lợi suất TB toàn thị trường
                avg_vol = df_monthly.std().mean() * 100   # Biến động TB
                
                # Xu hướng Index (Lấy return tháng gần nhất)
                idx_trend = df_monthly[MARKET_INDEX].iloc[-1] * 100
                
                # Tương quan (Lấy giá trị trung bình của ma trận tương quan, bỏ đường chéo 1.0)
                corr_matrix = df_monthly.corr()
                avg_corr = (corr_matrix.sum().sum() - len(corr_matrix)) / (len(corr_matrix)**2 - len(corr_matrix))

                # 2. Prompt
                prompt_ov = f"""
                Đóng vai Chuyên gia Phân tích Dữ liệu Thị trường (Market Data Analyst). Hãy đánh giá sức khỏe nhóm HNX30 dựa trên thống kê:

                - **Lợi suất trung bình toàn nhóm:** {mean_ret:.2f}%/tháng.
                - **Biến động trung bình (Rủi ro):** {avg_vol:.2f}%/tháng.
                - **Xu hướng Index tháng qua:** {idx_trend:.2f}%.
                - **Độ tương quan trung bình:** {avg_corr:.2f} (Thang đo: 0 là rời rạc, 1 là đồng pha hoàn toàn).

                Yêu cầu nhận định (3 ý):
                1. **🌡️ Nhiệt độ thị trường:** Thị trường đang nóng (Tăng trưởng), Lạnh (Suy thoái) hay Đi ngang?
                2. **🔗 Rủi ro hệ thống:** Với độ tương quan {avg_corr:.2f}, nếu thị trường sập thì các mã có sập theo dây chuyền không? (Tương quan cao > 0.5 là rủi ro lan truyền lớn).
                3. **💡 Gợi ý chiến lược:** Giai đoạn này nên đánh lẻ từng mã (Stock picking) hay đánh theo Index?
                """

                # 3. Gọi AI
                res_ov = get_ai_insight_auto(prompt_ov, force_refresh=force_refresh_ov)

                # 4. Hiển thị (Viền màu Xanh Dương - Blue)
                st.markdown(f"""
                <div style='background-color: #0e1625; border: 1px solid #00d2d3; border-radius: 10px; padding: 20px; margin-top: 10px;'>
                    <div style='display: flex; align-items: center; gap: 10px; margin-bottom: 10px;'>
                        <span style='font-size: 20px;'>📡</span>
                        <strong style='color: #00d2d3; font-size: 16px;'>BÁO CÁO SỨC KHỎE THỊ TRƯỜNG</strong>
                    </div>
                    <div style='color: #d1d5db; line-height: 1.6;'>{res_ov}</div>
                </div>
                """, unsafe_allow_html=True)

    # ==================================================
    # === TRANG 2: DỰ BÁO ARIMA (FULL TÍNH NĂNG) ===
    # ==================================================
    elif page == "2. Dự báo ARIMA":
        st.markdown("## 2. Mô hình dự báo ARIMA")
        st.markdown("---")

        tickers = [c for c in df_monthly.columns if c != MARKET_INDEX]

        # --- GIAO DIỆN ĐIỀU KHIỂN MỚI (Cân đối hơn) ---
        st.markdown("<div class='card'>", unsafe_allow_html=True)
        
        # 1. Dòng hướng dẫn (Đưa lên trên cho thoáng)
        st.markdown("#### 🛠️ Cấu hình mô hình")
        st.caption("💡 **Hướng dẫn:** Chọn cổ phiếu bên dưới, hệ thống sẽ tự động kiểm định ADF, vẽ ACF/PACF và dự báo.")

        # 2. Khu vực chọn và nút bấm (Xếp hàng ngang thẳng hàng)
        c1, c2, c3 = st.columns([1, 1, 2]) # C3 để trống làm đệm cho đẹp
        with c1:
            selected_ticker = st.selectbox("Chọn mã cổ phiếu:", tickers, index=0)
        
        with c2:
            st.markdown('<div style="margin-top: 29px;"></div>', unsafe_allow_html=True)
            # --- SỬA: Bấm nút thì lưu trạng thái vào bộ nhớ ---
            if st.button(f"🚀 Phân tích {selected_ticker}", use_container_width=True, type="primary"):
                st.session_state['arima_active_ticker'] = selected_ticker
            
        st.markdown("</div>", unsafe_allow_html=True)
        st.markdown("---")

        if st.session_state.get('arima_active_ticker') == selected_ticker:
            from statsmodels.tsa.stattools import adfuller
            from statsmodels.graphics.tsaplots import plot_acf, plot_pacf
            from statsmodels.tsa.arima.model import ARIMA

            ts_data = df_monthly[selected_ticker].dropna()

            st.markdown("### A. Kiểm định tính dừng (ADF Test)")
            with st.spinner("Đang chạy kiểm định ADF..."):
                adf_result = adfuller(ts_data)
                p_value = adf_result[1]
                test_stat = adf_result[0]

                s1, s2, s3 = st.columns(3)
                s1.metric("ADF Statistic", f"{test_stat:.4f}")
                s2.metric("P-value", f"{p_value:.4f}")
                is_stationary = p_value < 0.05
                status_text = "✅ Chuỗi DỪNG" if is_stationary else "⚠️ Chuỗi KHÔNG DỪNG"
                s3.metric("Kết luận", status_text)

            st.markdown("### B. ACF & PACF (Interactive)")
            
            # Import các thư viện cần thiết
            from statsmodels.tsa.stattools import acf, pacf
            from plotly.subplots import make_subplots
            import plotly.graph_objects as go

            # 1. Tính toán lại giá trị ACF/PACF để vẽ bằng Plotly
            # nlags=20: Lấy 20 độ trễ
            acf_vals = acf(ts_data, nlags=20)
            pacf_vals = pacf(ts_data, nlags=20, method='ywm')
            
            # Tính khoảng tin cậy (Significance limits) ~ 1.96 / sqrt(N)
            conf_limit = 1.96 / np.sqrt(len(ts_data))

            # 2. Tạo khung biểu đồ 2 cột (Subplots)
            fig_corr = make_subplots(
                rows=1, cols=2, 
                subplot_titles=("Autocorrelation (ACF)", "Partial Autocorrelation (PACF)"),
                horizontal_spacing=0.1
            )

            # --- HÀM VẼ STEM PLOT (DẠNG KẸO MÚT) ---
            def add_stem_trace(fig, data, col, color, name):
                # Vẽ các thanh dọc (Stem)
                for i, val in enumerate(data):
                    fig.add_shape(type="line",
                        x0=i, y0=0, x1=i, y1=val,
                        line=dict(color=color, width=2),
                        row=1, col=col
                    )
                # Vẽ các chấm tròn ở đầu (Marker)
                fig.add_trace(go.Scatter(
                    x=list(range(len(data))), y=data,
                    mode='markers',
                    name=name,
                    marker=dict(color=color, size=8, line=dict(width=1, color='white')),
                    showlegend=False
                ), row=1, col=col)
                
                # Vẽ vùng tin cậy (Vùng mờ màu xám xanh)
                fig.add_shape(type="rect",
                    x0=-0.5, x1=len(data)-0.5, 
                    y0=-conf_limit, y1=conf_limit,
                    fillcolor="rgba(24, 220, 255, 0.15)", # Màu xanh băng mờ
                    line=dict(width=0),
                    row=1, col=col, layer="below"
                )

            # 3. Vẽ ACF (Màu Xanh Neon) & PACF (Màu Tím Neon)
            add_stem_trace(fig_corr, acf_vals, 1, '#00d2d3', 'ACF') # Cyan
            add_stem_trace(fig_corr, pacf_vals, 2, '#df24ff', 'PACF') # Purple

            # 4. Tinh chỉnh giao diện chung
            fig_corr.update_layout(
                height=350,
                paper_bgcolor='rgba(0,0,0,0)',
                plot_bgcolor='rgba(0,0,0,0)',
                font=dict(color='#d1d5db'),
                margin=dict(l=0, r=0, t=30, b=0),
                showlegend=False
            )
            # Ẩn lưới thừa, chỉ hiện trục ngang 0
            fig_corr.update_yaxes(showgrid=True, gridcolor='rgba(255,255,255,0.1)', zeroline=True, zerolinecolor='white')
            fig_corr.update_xaxes(showgrid=False)

            st.plotly_chart(fig_corr, use_container_width=True)
            st.info("Hệ thống gợi ý mẫu ARIMA(1,0,1) như mặc định.")

            # --- BẮT ĐẦU CODE BỔ SUNG ---
            st.markdown("### C. Phân tích Phân phối Lợi suất (Distribution)")
            
            from scipy.stats import skew, kurtosis, jarque_bera, norm

            # 1. Tính toán các chỉ số thống kê
            ret_skew = skew(ts_data)
            ret_kurt = kurtosis(ts_data) # Fisher (Normal = 0)
            jb_stat, jb_p = jarque_bera(ts_data)

            # 2. Layout chia cột: Chỉ số bên trái - Biểu đồ bên phải
            col_dist_stats, col_dist_plot = st.columns([1, 2])

            with col_dist_stats:
                st.markdown("#### 📐 Chỉ số hình dạng")
                st.metric(
                    "Độ lệch (Skewness)", 
                    f"{ret_skew:.4f}",
                    help=">0: Lệch phải (Nhiều lãi đột biến). <0: Lệch trái (Nhiều lỗ đột biến)."
                )
                st.metric(
                    "Độ nhọn (Kurtosis)", 
                    f"{ret_kurt:.4f}",
                    help=">0: Đuôi dày (Fat tail) - Rủi ro xuất hiện biến động cực đoan cao hơn bình thường."
                )
                
                # Kiểm định Jarque-Bera
                is_normal = jb_p > 0.05
                jb_text = "✅ Phân phối Chuẩn" if is_normal else "⚠️ Đuôi dày (Fat Tails)"
                st.metric("Kiểm định Normality", jb_text, delta=f"P-val: {jb_p:.4f}", delta_color="normal" if is_normal else "inverse")

            with col_dist_plot:
                # 3. Vẽ biểu đồ Histogram so sánh với đường Chuẩn
                fig_dist = go.Figure()

                # Histogram dữ liệu thực tế
                fig_dist.add_trace(go.Histogram(
                    x=ts_data,
                    histnorm='probability density',
                    name='Thực tế',
                    marker=dict(color='#00d2d3', opacity=0.6),
                    nbinsx=30
                ))

                # Đường cong phân phối chuẩn lý thuyết
                x_axis = np.linspace(ts_data.min(), ts_data.max(), 100)
                y_axis = norm.pdf(x_axis, ts_data.mean(), ts_data.std())
                
                fig_dist.add_trace(go.Scatter(
                    x=x_axis, y=y_axis,
                    mode='lines',
                    name='Lý thuyết (Normal)',
                    line=dict(color='#ff9f43', width=3, dash='dash')
                ))

                fig_dist.update_layout(
                    height=300,
                    margin=dict(l=0, r=0, t=30, b=0),
                    paper_bgcolor='rgba(0,0,0,0)',
                    plot_bgcolor='rgba(0,0,0,0)',
                    font=dict(color='#d1d5db'),
                    xaxis=dict(title="Mức lợi suất", showgrid=False),
                    yaxis=dict(showgrid=True, gridcolor='rgba(255,255,255,0.1)', title="Mật độ"),
                    legend=dict(orientation="h", y=1.1, x=0.5, xanchor='center'),
                    hovermode="x unified"
                )
                st.plotly_chart(fig_dist, use_container_width=True)
            # --- KẾT THÚC CODE BỔ SUNG ---

            st.markdown("### D. Dự báo (ARIMA)")
            with st.spinner("Huấn luyện ARIMA(1,0,1)..."):
                try:
                    model = ARIMA(ts_data, order=(1, 0, 1))
                    model_fit = model.fit()
                    forecast = model_fit.get_forecast(steps=1)
                    pred = forecast.predicted_mean.iloc[-1]
                    conf = forecast.conf_int().iloc[-1]

                    m1, m2, m3 = st.columns(3)
                    m1.metric("Lợi suất Dự báo", f"{pred*100:.2f}%")
                    m2.metric("Kịch bản Xấu (95%)", f"{conf.iloc[0]*100:.2f}%")
                    m3.metric("Kịch bản Tốt (95%)", f"{conf.iloc[1]*100:.2f}%")

                    # --- VẼ BIỂU ĐỒ DỰ BÁO PLOTLY (INTERACTIVE) ---
                    fig_cast = go.Figure()

                    display_data = ts_data.tail(60)

                    # 1. Vẽ Lịch sử
                    fig_cast.add_trace(go.Scatter(
                        x=display_data.index, 
                        y=display_data.values,
                        mode='lines+markers',
                        name='Lịch sử',
                        line=dict(color='#18dcff', width=2),
                        marker=dict(size=5, color='#0b1220', line=dict(width=1.5, color='#18dcff'))
                    ))

                    next_date = ts_data.index[-1] + pd.DateOffset(months=1)

                    # 2. Vẽ Khoảng Tin cậy (Error Bar) - THỰC TẾ TRÊN BIỂU ĐỒ
                    # Ẩn khỏi Legend (showlegend=False) để dùng Legend giả đẹp hơn ở dưới
                    fig_cast.add_trace(go.Scatter(
                        x=[next_date], 
                        y=[pred],
                        mode='markers', 
                        name='Khoảng tin cậy (Thực)',
                        showlegend=False, # Ẩn đi
                        error_y=dict(
                            type='data',
                            array=[conf.iloc[1] - pred],
                            arrayminus=[pred - conf.iloc[0]],
                            color='#ff9ff3', 
                            thickness=4,      # Tăng độ dày nét vẽ (Làm rõ hơn)
                            width=15          # Tăng độ rộng mũ gạch ngang (Caps)
                        ),
                        marker=dict(size=0, opacity=0) # Ẩn chấm tròn
                    ))

                    # 3. Vẽ Legend Giả cho Khoảng tin cậy (Để hiển thị đẹp trong chú thích)
                    # Vẽ một đường thẳng ảo màu hồng để Legend hiện ra ký hiệu đường kẻ rõ ràng
                    fig_cast.add_trace(go.Scatter(
                        x=[None], y=[None], # Không có dữ liệu thật
                        mode='lines',
                        name='Khoảng tin cậy 95%', # Tên hiển thị trong Legend
                        line=dict(color='#ff9ff3', width=4) # Màu hồng, nét dày giống Error Bar
                    ))

                    # 4. Vẽ Điểm Dự báo (Ngôi sao) - Vẽ sau cùng để đè lên trên
                    fig_cast.add_trace(go.Scatter(
                        x=[next_date], 
                        y=[pred],
                        mode='markers',
                        name='Dự báo (Next)',
                        marker=dict(symbol='star', size=20, color='#feca57', line=dict(width=1, color='white'))
                    ))

                    # 5. Trang trí Giao diện
                    fig_cast.update_layout(
                        title=dict(text=f"Dự báo xu hướng tiếp theo: {selected_ticker}", font=dict(color='white', size=15)),
                        height=450,
                        paper_bgcolor='rgba(0,0,0,0)',
                        plot_bgcolor='rgba(0,0,0,0)',
                        font=dict(color='#d1d5db'),
                        hovermode="x unified",
                        xaxis=dict(
                            showgrid=False, 
                            showline=True, linecolor='#636e72',
                            title="Thời gian"
                        ),
                        yaxis=dict(
                            showgrid=True, gridcolor='rgba(99, 110, 114, 0.2)',
                            zeroline=True, zerolinecolor='rgba(255, 255, 255, 0.3)',
                            title="Lợi suất (Log Return)"
                        ),
                        # Legend nằm ngang trên cùng
                        legend=dict(
                            orientation="h", 
                            y=1.1, x=0, 
                            bgcolor='rgba(0,0,0,0)',
                            itemsizing='constant' # Giữ kích thước icon ổn định
                        )
                    )

                    st.plotly_chart(fig_cast, use_container_width=True)
                    
                    # --- [CHANGED] GỌI AI KHI NGƯỜI DÙNG YÊU CẦU (TRÁNH TỰ ĐỘNG) ---
                    st.markdown("---")
                    st.markdown("### 🤖 AI Phân tích xu hướng")

                    # Controls: checkbox to force refresh, and button to run AI
                    ai_col, btn_col = st.columns([3,1])
                    with ai_col:
                        force_refresh_arima = st.checkbox("Bỏ cache (Force refresh)", value=False)
                    with btn_col:
                        run_ai = st.button(f"🧠 Yêu cầu AI cho {selected_ticker}", use_container_width=True)

                    if run_ai:
                        with st.spinner(f"Gemini đang phân tích kỹ thuật và dự báo xu hướng {selected_ticker}..."):
                            # 1. Lấy dữ liệu 5 phiên gần nhất để AI thấy xu hướng hiện tại
                            recent_history = ts_data.tail(5).values
                            recent_str = ", ".join([f"{x:.1f}" for x in recent_history])
                            
                            # 2. Prompt chi tiết chuyên sâu
                            prompt_arima = f"""
                            Đóng vai Chuyên gia Phân tích Kỹ thuật & Định lượng (CMT/CFA). Hãy phân tích kết quả dự báo ARIMA cho cổ phiếu {selected_ticker}:

                            A. DỮ LIỆU ĐẦU VÀO:
                            - **Giá/Lợi suất 5 phiên gần nhất:** [{recent_str}].
                            - **Dự báo tháng tới:** {pred*100:.2f}%.
                            - **Khoảng tin cậy 95%:** Từ {conf.iloc[0]*100:.2f}% đến {conf.iloc[1]*100:.2f}%.

                            B. YÊU CẦU PHÂN TÍCH (Trả lời 3 phần sâu sắc):
                            1. **📉 Phân tích Xu hướng:** Dựa vào dữ liệu quá khứ gần đây và con số dự báo, xu hướng chính là Tăng, Giảm hay Sideway? Mô hình có đang lạc quan quá mức so với thực tế không?
                            2. **⚠️ Đánh giá Rủi ro (Spread):** Khoảng tin cậy trải rộng từ {conf.iloc[0]*100:.2f}% đến {conf.iloc[1]*100:.2f}% (Biên độ {(conf.iloc[1]-conf.iloc[0])*100:.2f}%). Điều này nói lên độ biến động (Volatility) và độ tin cậy của dự báo như thế nào?
                            3. **🎯 Khuyến nghị Trading:** 
                               - Với biên độ rủi ro này, điểm vào lệnh (Entry) nên ở vùng nào để an toàn?
                               - Nên đặt Stoploss chặt hay nới lỏng?
                               - Phù hợp chiến lược "Swing Trading" (lướt sóng) hay "Buy & Hold"?
                            """

                            # Gọi hàm AI
                            ai_reply = get_ai_insight_auto(prompt_arima, force_refresh=force_refresh_arima)
                            
                            # Hiển thị kết quả (Viền vàng cam đặc trưng của Dự báo)
                            st.markdown(f"""
                            <div style='background-color: #0e1625; border: 1px solid #feca57; border-radius: 10px; padding: 20px; margin-top: 10px;'>
                                <div style='display: flex; align-items: center; gap: 10px; margin-bottom: 10px;'>
                                    <span style='font-size: 20px;'>🔮</span>
                                    <strong style='color: #feca57; font-size: 16px;'>PHÂN TÍCH DỰ BÁO & KỸ THUẬT</strong>
                                </div>
                                <div style='color: #d1d5db; line-height: 1.6;'>{ai_reply}</div>
                            </div>
                            """, unsafe_allow_html=True)
                except Exception as e:
                    st.error(f"Lỗi khi chạy mô hình ARIMA: {e}")

    # ==================================================
    # === TRANG 3: CAPM & BETA ===
    # ==================================================
    elif page == "3. Mô hình CAPM & Beta":
        st.markdown("## 3. Kết quả Beta (CAPM)")
        df_betas = estimate_capm_betas(df_monthly)

        left, right = st.columns([1, 2])
        with left:
            st.markdown("#### Top Beta Thấp (Phòng thủ)")
            st.table(df_betas.head(5)[['Beta', 'R-squared']])
            st.markdown("#### Top Beta Cao (Tấn công)")
            st.table(df_betas.tail(5)[['Beta', 'R-squared']].sort_values('Beta', ascending=False))

        with right:
            st.markdown("### 🧩 Ma trận Định vị: Alpha - Beta (Interactive)")
            
            import plotly.graph_objects as go

            # Xác định giới hạn trục để vẽ khung
            beta_min, beta_max = df_betas['Beta'].min() - 0.3, df_betas['Beta'].max() + 0.3
            alpha_min, alpha_max = df_betas['Alpha (Monthly)'].min() - 0.01, df_betas['Alpha (Monthly)'].max() + 0.01

            fig = go.Figure()

            # --- 1. VẼ 4 VÙNG ĐỊNH VỊ (QUADRANTS) ---
            # Vùng 1: PHÒNG THỦ (Góc Trái Trên) - Beta < 1, Alpha > 0 -> Màu Xanh Lá Mờ
            fig.add_shape(type="rect", x0=beta_min, x1=1, y0=0, y1=alpha_max,
                          fillcolor="rgba(46, 204, 113, 0.1)", line=dict(width=0), layer="below")
            
            # Vùng 2: TĂNG TRƯỞNG (Góc Phải Trên) - Beta > 1, Alpha > 0 -> Màu Xanh Dương Mờ
            fig.add_shape(type="rect", x0=1, x1=beta_max, y0=0, y1=alpha_max,
                          fillcolor="rgba(52, 152, 219, 0.1)", line=dict(width=0), layer="below")
            
            # Vùng 3: KÉM HIỆU QUẢ (Góc Phải Dưới) - Beta > 1, Alpha < 0 -> Màu Đỏ Mờ
            fig.add_shape(type="rect", x0=1, x1=beta_max, y0=alpha_min, y1=0,
                          fillcolor="rgba(231, 76, 60, 0.1)", line=dict(width=0), layer="below")
            
            # Vùng 4: CHẬM CHẮC (Góc Trái Dưới) - Beta < 1, Alpha < 0 -> Màu Xám Mờ
            fig.add_shape(type="rect", x0=beta_min, x1=1, y0=alpha_min, y1=0,
                          fillcolor="rgba(149, 165, 166, 0.1)", line=dict(width=0), layer="below")

            # --- 2. VẼ CÁC ĐIỂM CỔ PHIẾU ---
            fig.add_trace(go.Scatter(
                x=df_betas['Beta'],
                y=df_betas['Alpha (Monthly)'],
                mode='markers+text', # Hiện cả chấm và tên
                text=df_betas.index,
                textposition="top center", # Tên nằm trên chấm
                textfont=dict(color='#d1d5db', size=9),
                marker=dict(
                    size=14,
                    color=df_betas['Alpha (Monthly)'], # Tô màu theo Alpha (Càng cao càng sáng)
                    colorscale='Viridis',              # Thang màu Neon: Tím -> Vàng
                    showscale=True,
                    line=dict(width=2, color='white'), # Viền trắng cho nổi
                    colorbar=dict(title="Alpha", thickness=10, x=1.02)
                ),
                hovertemplate="<b>%{text}</b><br>Beta: %{x:.2f}<br>Alpha: %{y:.4f}<extra></extra>"
            ))

            # --- 3. VẼ TRỤC CHIA CẮT (Beta=1, Alpha=0) ---
            fig.add_vline(x=1, line_width=2, line_dash="dash", line_color="rgba(255,255,255,0.5)")
            fig.add_hline(y=0, line_width=2, line_dash="dash", line_color="rgba(255,255,255,0.5)")

            # --- 4. THÊM NHÃN CHÚ THÍCH CHO TỪNG VÙNG ---
            annotations = [
                # Góc Trái Trên: An toàn, Lãi tốt
                dict(x=0.5*(beta_min+1), y=alpha_max*0.9, text="🛡️ PHÒNG THỦ (Alpha+, Beta-)", color="#2ecc71"),
                # Góc Phải Trên: Biến động mạnh, Lãi tốt
                dict(x=0.5*(1+beta_max), y=alpha_max*0.9, text="🚀 TĂNG TRƯỞNG (Alpha+, Beta+)", color="#3498db"),
                # Góc Phải Dưới: Biến động mạnh, Lỗ/Kém -> Rất nguy hiểm
                dict(x=0.5*(1+beta_max), y=alpha_min*0.9, text="⚠️ RỦI RO CAO (Alpha-, Beta+)", color="#e74c3c"),
                # [BỔ SUNG] Góc Trái Dưới: Biến động thấp, Lỗ/Kém -> Chôn vốn/Yếu
                dict(x=0.5*(beta_min+1), y=alpha_min*0.9, text="💤 KÉM HIỆU QUẢ (Alpha-, Beta-)", color="#95a5a6"),
            ]
            for ann in annotations:
                fig.add_annotation(
                    x=ann['x'], y=ann['y'], text=ann['text'],
                    showarrow=False, font=dict(size=11, color=ann['color'], weight="bold"),
                    bgcolor="rgba(0,0,0,0.6)", borderpad=4, borderwidth=0,
                )

            # --- 5. LAYOUT DARK MODE ---
            fig.update_layout(
                height=500,
                paper_bgcolor='rgba(0,0,0,0)',
                plot_bgcolor='rgba(0,0,0,0)',
                font=dict(color='#d1d5db'),
                margin=dict(l=0, r=0, t=0, b=0),
                xaxis=dict(title="Rủi ro hệ thống (Beta)", showgrid=False, zeroline=False),
                yaxis=dict(title="Lợi suất vượt trội (Alpha)", showgrid=False, zeroline=False),
                hovermode='closest'
            )

            st.plotly_chart(fig, use_container_width=True)

        with st.expander("Xem toàn bộ bảng Beta HNX30", expanded=True):
            st.dataframe(
                df_betas.style.format("{:.4f}") # Làm tròn 4 chữ số thập phân cho gọn
                .background_gradient(cmap='Purples', subset=['Beta'])          # Tô màu tím cột Beta
                .background_gradient(cmap='Greens', subset=['Alpha (Monthly)']), # Tô màu xanh cột Alpha
                use_container_width=True,  # <--- QUAN TRỌNG: Lệnh này giúp bảng tràn viền
                height=500                 # Tăng chiều cao để xem được nhiều dòng hơn
            )
        
        st.markdown("---")
        st.markdown("### 📉 Chi tiết Hồi quy Tuyến tính (Regression)")
        
        # Layout: Chọn mã bên trái, Biểu đồ bên phải
        col_reg_sel, col_reg_chart = st.columns([1, 3])
        
        with col_reg_sel:
            st.info("Chọn cổ phiếu để xem đường đặc trưng (SML). Độ dốc của đường này chính là Beta.")
            reg_ticker = st.selectbox("Chọn mã cổ phiếu:", df_betas.index, key="sb_reg_beta")
            
            # Lấy thông số đã tính sẵn
            curr_beta = df_betas.loc[reg_ticker, 'Beta']
            curr_alpha = df_betas.loc[reg_ticker, 'Alpha (Monthly)']
            curr_r2 = df_betas.loc[reg_ticker, 'R-squared']
            
            st.metric("Beta (Độ dốc)", f"{curr_beta:.2f}")
            st.metric("Alpha (Giao điểm)", f"{curr_alpha:.4f}")
            st.metric("R-squared (Độ tin cậy)", f"{curr_r2:.2f}")

        with col_reg_chart:
            # 1. Chuẩn bị dữ liệu
            X = df_monthly[MARKET_INDEX]
            Y = df_monthly[reg_ticker]
            
            # 2. Tạo đường hồi quy (y = mx + c)
            x_range = np.linspace(X.min(), X.max(), 100)
            y_pred = curr_beta * x_range + curr_alpha

            # 3. Vẽ biểu đồ Plotly
            fig_reg = go.Figure()

            # Scatter Plot (Các điểm dữ liệu thực tế)
            fig_reg.add_trace(go.Scatter(
                x=X, y=Y,
                mode='markers',
                name='Thực tế',
                marker=dict(color='#00d2d3', size=8, opacity=0.7, line=dict(width=1, color='white'))
            ))

            # Line Plot (Đường hồi quy)
            fig_reg.add_trace(go.Scatter(
                x=x_range, y=y_pred,
                mode='lines',
                name=f'Hồi quy (Beta={curr_beta:.2f})',
                line=dict(color='#ff9f43', width=3)
            ))

            # Trang trí
            fig_reg.update_layout(
                title=dict(text=f"Hồi quy: {reg_ticker} vs {MARKET_INDEX}", font=dict(color='white', size=15)),
                height=400,
                paper_bgcolor='rgba(0,0,0,0)',
                plot_bgcolor='rgba(0,0,0,0)',
                font=dict(color='#d1d5db'),
                xaxis=dict(title=f"Lợi suất {MARKET_INDEX}", showgrid=False, zeroline=True, zerolinecolor='rgba(255,255,255,0.2)'),
                yaxis=dict(title=f"Lợi suất {reg_ticker}", showgrid=True, gridcolor='rgba(99, 110, 114, 0.2)'),
                hovermode='closest'
            )

            st.plotly_chart(fig_reg, use_container_width=True)

        # --- [BỔ SUNG] AI PHÂN TÍCH CAPM ---
        st.markdown("---")
        st.markdown("### 🤖 AI Phân tích rủi ro & định giá (CAPM)")

        col_btn_capm, col_chk_capm = st.columns([1, 3])
        with col_chk_capm:
            force_refresh_capm = st.checkbox("Bỏ cache (Force refresh)", key="chk_capm")
        with col_btn_capm:
            btn_capm = st.button("🧩 Giải mã Ma trận", type="primary", use_container_width=True, key="btn_ai_capm")

        if btn_capm:
            with st.spinner("AI đang quét ma trận Alpha-Beta..."):
                # 1. Lọc tìm các "ngôi sao" và "tội đồ"
                # Gems: Alpha > 0, Beta < 1 (An toàn, Lãi tốt)
                gems = df_betas[(df_betas['Alpha (Monthly)'] > 0) & (df_betas['Beta'] < 1)].index.tolist()
                gems_str = ", ".join(gems[:5]) if gems else "Không có"

                # Aggressive: Alpha > 0, Beta > 1.2 (Tăng trưởng nóng)
                hot = df_betas[(df_betas['Alpha (Monthly)'] > 0) & (df_betas['Beta'] > 1.2)].index.tolist()
                hot_str = ", ".join(hot[:5]) if hot else "Không có"

                # Beta trung bình
                avg_b = df_betas['Beta'].mean()

                # 2. Prompt
                prompt_capm = f"""
                Đóng vai Chuyên gia Quản trị Rủi ro (Risk Manager). Hãy phân tích cấu trúc rủi ro của nhóm HNX30 dựa trên mô hình CAPM:

                A. DỮ LIỆU PHÂN LOẠI:
                - **Beta trung bình toàn nhóm:** {avg_b:.2f} (So với thị trường là 1.0).
                - **Nhóm "Viên ngọc thô" (Phòng thủ & Hiệu quả - Alpha dương, Beta thấp):** {gems_str}.
                - **Nhóm "Tấn công" (Biến động mạnh - Alpha dương, Beta cao):** {hot_str}.

                B. YÊU CẦU NHẬN ĐỊNH:
                1. **⚖️ Cấu trúc rủi ro:** Nhóm cổ phiếu này nhìn chung là "Hung hăng" (Aggressive) hay "Trầm lắng" so với Index?
                2. **💎 Cơ hội đãi cát tìm vàng:** Nhận xét về nhóm "Viên ngọc thô" ({gems_str}). Tại sao trong bối cảnh thị trường hiện tại nên (hoặc không nên) chú ý nhóm này?
                3. **⚠️ Cảnh báo:** Với những mã có Beta quá cao (>1.5 nếu có), rủi ro kẹp hàng khi thị trường đảo chiều lớn như thế nào?
                """

                # 3. Gọi AI
                res_capm = get_ai_insight_auto(prompt_capm, force_refresh=force_refresh_capm)

                # 4. Hiển thị (Viền màu Cam - Orange để cảnh báo/nổi bật)
                st.markdown(f"""
                <div style='background-color: #0e1625; border: 1px solid #e67e22; border-radius: 10px; padding: 20px; margin-top: 10px;'>
                    <div style='display: flex; align-items: center; gap: 10px; margin-bottom: 10px;'>
                        <span style='font-size: 20px;'>🧩</span>
                        <strong style='color: #e67e22; font-size: 16px;'>GÓC NHÌN CHIẾN LƯỢC CAPM</strong>
                    </div>
                    <div style='color: #d1d5db; line-height: 1.6;'>{res_capm}</div>
                </div>
                """, unsafe_allow_html=True)
            
    # ==================================================
    # === TRANG 4: QUẢN TRỊ DANH MỤC ===
    # ==================================================
    elif page == "4. Quản trị danh mục":
        st.markdown("## 4. Hiệu quả danh mục đầu tư")

        df_betas = estimate_capm_betas(df_monthly)
        l_assets, l_weights, h_assets, h_weights = create_portfolios(df_betas)

        perf_low = calculate_portfolio_performance(df_monthly, l_assets, l_weights, "Low Beta")
        perf_high = calculate_portfolio_performance(df_monthly, h_assets, h_weights, "High Beta")

        st.markdown("### 📊 Bảng so sánh hiệu quả")
        comp_df = pd.DataFrame({
            "Chỉ số": ["Lợi suất Năm (Annualized)", "Rủi ro Năm (Std Dev)", "Sharpe Ratio", "Max Drawdown"],
            "Low Beta (An toàn)": [
                f"{perf_low.get('Lợi suất Năm', 0)*100:.2f}%", 
                f"{perf_low.get('Rủi ro Năm', 0)*100:.2f}%", 
                f"{perf_low['Sharpe Ratio']:.2f}", 
                f"{perf_low['Max Drawdown']*100:.2f}%"
            ],
            "High Beta (Mạo hiểm)": [
                f"{perf_high.get('Lợi suất Năm', 0)*100:.2f}%", 
                f"{perf_high.get('Rủi ro Năm', 0)*100:.2f}%", 
                f"{perf_high['Sharpe Ratio']:.2f}", 
                f"{perf_high['Max Drawdown']*100:.2f}%"
            ]
        })

        st.table(comp_df)

        st.markdown("### 📈 Tăng trưởng tài sản tích lũy")
        
        import plotly.graph_objects as go

        # Chuẩn bị dữ liệu thị trường
        idx_cum = np.exp(df_monthly[MARKET_INDEX].cumsum())

        # Khởi tạo biểu đồ Plotly
        fig = go.Figure()

        # 1. Low Beta (Màu Xanh Neon - An toàn)
        fig.add_trace(go.Scatter(
            x=perf_low['Cumulative Returns'].index,
            y=perf_low['Cumulative Returns'],
            mode='lines',
            name='🛡️ Low Beta',
            line=dict(color='#00ff9d', width=3),  # Xanh mint sáng
            fill='tozeroy',                       # Tô màu vùng dưới
            fillcolor='rgba(0, 255, 157, 0.1)'    # Độ trong suốt thấp để tạo hiệu ứng Glow
        ))

        # 2. High Beta (Màu Đỏ Cam - Rủi ro)
        fig.add_trace(go.Scatter(
            x=perf_high['Cumulative Returns'].index,
            y=perf_high['Cumulative Returns'],
            mode='lines',
            name='🔥 High Beta',
            line=dict(color='#ff4757', width=3),  # Đỏ cam rực
            fill='tozeroy',
            fillcolor='rgba(255, 71, 87, 0.1)'
        ))

        # 3. Thị trường (Màu Xanh Dương - Tham chiếu)
        fig.add_trace(go.Scatter(
            x=idx_cum.index,
            y=idx_cum,
            mode='lines',
            name=f'🏛️ {MARKET_INDEX}',
            line=dict(color='#00d2d3', width=2, dash='dash'), # Nét đứt, màu xanh lơ
            opacity=0.8
        ))

        # Tinh chỉnh giao diện (Layout) sang trọng
        fig.update_layout(
            paper_bgcolor='rgba(0,0,0,0)',   # Nền trong suốt
            plot_bgcolor='rgba(0,0,0,0)',    # Nền biểu đồ trong suốt
            height=450,
            hovermode="x unified",           # Hiệu ứng rê chuột hiển thị tất cả số liệu cùng lúc
            font=dict(color='#d1d5db'),      # Font chữ màu trắng xám
            margin=dict(l=0, r=0, t=30, b=0),
            
            # Trục X (Thời gian)
            xaxis=dict(
                showgrid=False, 
                showline=True, linecolor='#636e72',
                tickformat="%Y"
            ),
            
            # Trục Y (Giá trị)
            yaxis=dict(
                showgrid=True, gridcolor='rgba(99, 110, 114, 0.2)', # Lưới mờ
                zeroline=False,
                title="Giá trị tài sản (Start = 1)"
            ),
            
            # Chú thích (Legend) đưa lên đầu
            legend=dict(
                orientation="h", y=1.1, x=0,
                bgcolor='rgba(0,0,0,0)',
                font=dict(size=12)
            )
        )

        st.plotly_chart(fig, use_container_width=True)

        st.markdown("---")
        st.markdown("### 🤖 AI So sánh & Đánh giá danh mục")

        # Tạo nút bấm và checkbox
        col_btn_port, col_chk_port = st.columns([1, 3])
        with col_chk_port:
            force_refresh_port = st.checkbox("Bỏ cache (Force refresh)", key="chk_port")
        with col_btn_port:
            # Dùng key riêng để không trùng lặp
            btn_port = st.button("⚖️ So sánh Hiệu quả", type="primary", use_container_width=True, key="btn_ai_port")

        if btn_port:
            with st.spinner("AI đang cân đo đong đếm giữa Rủi ro và Lợi nhuận..."):
                # 1. Chuẩn bị dữ liệu so sánh từ các biến đã tính ở trên
                # -- Low Beta (An toàn) --
                low_ret = perf_low['Lợi suất Năm'] * 100
                low_risk = perf_low['Rủi ro Năm'] * 100
                low_sharpe = perf_low['Sharpe Ratio']
                low_dd = perf_low['Max Drawdown'] * 100
                # Lấy 5 mã đại diện để AI biết danh mục gồm gì
                low_stocks = ", ".join(l_assets[:5]) + ("..." if len(l_assets)>5 else "")

                # -- High Beta (Mạo hiểm) --
                high_ret = perf_high['Lợi suất Năm'] * 100
                high_risk = perf_high['Rủi ro Năm'] * 100
                high_sharpe = perf_high['Sharpe Ratio']
                high_dd = perf_high['Max Drawdown'] * 100
                high_stocks = ", ".join(h_assets[:5]) + ("..." if len(h_assets)>5 else "")

                # 2. Prompt chuyên sâu so sánh 2 phe
                prompt_port = f"""
                Đóng vai Chuyên gia Quản lý Quỹ (Portfolio Manager). Hãy so sánh 2 danh mục đầu tư chiến lược trên HNX30:

                A. DANH MỤC PHÒNG THỦ (Low Beta - An toàn):
                - **Mã tiêu biểu:** {low_stocks}
                - **Hiệu quả:** Lợi suất {low_ret:.2f}%/năm | Rủi ro (Vol) {low_risk:.2f}%
                - **Chỉ số:** Sharpe {low_sharpe:.2f} | Max Drawdown {low_dd:.2f}%

                B. DANH MỤC TẤN CÔNG (High Beta - Mạo hiểm):
                - **Mã tiêu biểu:** {high_stocks}
                - **Hiệu quả:** Lợi suất {high_ret:.2f}%/năm | Rủi ro (Vol) {high_risk:.2f}%
                - **Chỉ số:** Sharpe {high_sharpe:.2f} | Max Drawdown {high_dd:.2f}%

                C. YÊU CẦU PHÂN TÍCH (Trả lời 3 ý):
                1. **⚖️ So sánh Sharpe Ratio:** Danh mục nào đang sử dụng rủi ro hiệu quả hơn? Việc chấp nhận rủi ro cao ở High Beta có thực sự mang lại lợi nhuận xứng đáng (Risk-adjusted return) không?
                2. **🛡️ Sức chịu đựng (Drawdown):** Trong những đợt sập thị trường, danh mục nào giúp nhà đầu tư "ngủ ngon" hơn?
                3. **💡 Lời khuyên phân bổ:** Nhà đầu tư cá nhân nên chọn phe nào trong bối cảnh hiện tại? Hay nên kết hợp cả hai (Ví dụ: 70% Low, 30% High)?
                """

                # 3. Gọi API
                res_port = get_ai_insight_auto(prompt_port, force_refresh=force_refresh_port)

                # 4. Hiển thị (Dùng viền màu Xanh Mint đặc trưng của Low Beta cho cảm giác an toàn)
                st.markdown(f"""
                <div style='background-color: #0e1625; border: 1px solid #00b894; border-radius: 10px; padding: 20px; margin-top: 10px;'>
                    <div style='display: flex; align-items: center; gap: 10px; margin-bottom: 10px;'>
                        <span style='font-size: 20px;'>⚖️</span>
                        <strong style='color: #00b894; font-size: 16px;'>BÁO CÁO SO SÁNH CHIẾN LƯỢC</strong>
                    </div>
                    <div style='color: #d1d5db; line-height: 1.6;'>{res_port}</div>
                </div>
                """, unsafe_allow_html=True)

    # === TRANG 5: MOMENTUM (MỚI) ===
    elif page == "5. Mở rộng: Chiến lược Momentum":
        st.markdown("## 5. Chiến lược: Momentum")
        st.markdown("---")

        st.markdown("**Ý tưởng:** Mua những mã có momentum 12 tháng tốt nhất — chọn Top 5.")
        mom_assets, mom_weights = create_momentum_portfolio(df_monthly, period=12, top_n=5)
        st.success(f"🏆 Top 5 Momentum: {', '.join(mom_assets)}")

        p_mom = calculate_portfolio_performance(df_monthly, mom_assets, mom_weights, "Momentum")
        df_betas = estimate_capm_betas(df_monthly)
        l_a, l_w, _, _ = create_portfolios(df_betas)
        p_low = calculate_portfolio_performance(df_monthly, l_a, l_w, "Low Beta")

        c1, c2, c3 = st.columns(3)
        c1.metric("Lợi suất Năm", f"{p_mom['Lợi suất Năm']*100:.2f}%")
        c2.metric("Sharpe Ratio", f"{p_mom['Sharpe Ratio']:.2f}")
        c3.metric("Max Drawdown", f"{p_mom['Max Drawdown']*100:.2f}%")

        st.markdown("### ⚔️ So sánh tích lũy")
        
        import plotly.graph_objects as go
        
        # Chuẩn bị dữ liệu thị trường
        idx_cum = np.exp(df_monthly[MARKET_INDEX].cumsum())

        fig_mom = go.Figure()

        # 1. Momentum (Nhân vật chính - Màu Tím Neon Tương phản cao)
        fig_mom.add_trace(go.Scatter(
            x=p_mom['Cumulative Returns'].index,
            y=p_mom['Cumulative Returns'],
            mode='lines',
            name='🚀 Momentum (Top 5)',
            line=dict(color='#df24ff', width=4),  # Tím Neon đậm, nét dày hơn
            fill='tozeroy',
            fillcolor='rgba(223, 36, 255, 0.15)'  # Glow tím
        ))

        # 2. Low Beta (Màu Xanh - Đối trọng)
        fig_mom.add_trace(go.Scatter(
            x=p_low['Cumulative Returns'].index,
            y=p_low['Cumulative Returns'],
            mode='lines',
            name='🛡️ Low Beta',
            line=dict(color='#00ff9d', width=2.5),
            opacity=0.8
        ))

        # 3. Thị trường (Màu Xanh nhạt - Nền)
        fig_mom.add_trace(go.Scatter(
            x=idx_cum.index,
            y=idx_cum,
            mode='lines',
            name=f'🏛️ {MARKET_INDEX}',
            line=dict(color='#74b9ff', width=2, dash='dot'), # Nét chấm
            opacity=0.7
        ))

        # Layout tương tự nhưng chỉnh lại Title trục Y
        fig_mom.update_layout(
            paper_bgcolor='rgba(0,0,0,0)',
            plot_bgcolor='rgba(0,0,0,0)',
            height=450,
            hovermode="x unified",
            font=dict(color='#d1d5db'),
            margin=dict(l=0, r=0, t=30, b=0),
            xaxis=dict(showgrid=False, showline=True, linecolor='#636e72'),
            yaxis=dict(showgrid=True, gridcolor='rgba(99, 110, 114, 0.2)', title="Tăng trưởng tài sản"),
            legend=dict(orientation="h", y=1.1, x=0, bgcolor='rgba(0,0,0,0)')
        )

        st.plotly_chart(fig_mom, use_container_width=True)

        # --- PHẦN BỔ SUNG: AI PHÂN TÍCH MOMENTUM ---
        st.markdown("---")
        st.markdown("### 🤖 AI Đánh giá chiến lược Momentum")

        # Tạo 2 cột cho nút bấm và checkbox
        col_btn_mom, col_chk_mom = st.columns([1, 3])
        with col_chk_mom:
            force_refresh_mom = st.checkbox("Bỏ cache (Force refresh)", key="chk_mom")
        with col_btn_mom:
            # Dùng key="btn_ai_mom" để tránh trùng lặp với các nút ở trang khác
            btn_mom = st.button("⚡ Phân tích hiệu quả", type="primary", use_container_width=True, key="btn_ai_mom")

        if btn_mom:
            with st.spinner("AI đang soi kỹ Top 5 và viết báo cáo... (Có thể mất 1-2 phút)"):
                # 1. Tính toán hiệu suất cụ thể của Top 5 để gửi cho AI
                # Lấy dữ liệu 12 tháng gần nhất của 5 mã này
                top_5_data = df_monthly[mom_assets].tail(12)
                
                # Tính tổng mức tăng trưởng của từng mã trong 12 tháng qua
                # Công thức: (1 + r1) * (1 + r2)... - 1
                top_5_perf = (1 + top_5_data).prod() - 1
                
                # Tạo chuỗi mô tả: "CEO (+150%), SHS (+80%)..."
                perf_details = ", ".join([f"{ticker} (+{val*100:.1f}%)" for ticker, val in top_5_perf.items()])

                # Chuẩn bị các chỉ số danh mục chung
                mom_ret = p_mom['Lợi suất Năm'] * 100
                mom_sharpe = p_mom['Sharpe Ratio']
                mom_dd = p_mom['Max Drawdown'] * 100
                low_ret = p_low['Lợi suất Năm'] * 100 

                # 2. Tạo Prompt chi tiết hơn (Bổ sung phần "Tại sao chọn?")
                prompt_mom = f"""
                Đóng vai chuyên gia Quants (Đầu tư định lượng). Hãy phân tích chiến lược Momentum trên HNX30:

                A. DỮ LIỆU ĐẦU VÀO:
                - **Danh mục Top 5 được chọn:** {perf_details}. (Đây là mức tăng trưởng 12 tháng qua).
                - **Hiệu quả danh mục:** Lợi suất TB năm {mom_ret:.2f}% (Cao hơn Low Beta là {low_ret:.2f}%).
                - **Rủi ro:** Sharpe {mom_sharpe:.2f}, Max Drawdown {mom_dd:.2f}%.

                B. YÊU CẦU PHÂN TÍCH (Trả lời 3 phần rõ ràng):
                1. **🔍 Giải mã Top 5:** Tại sao thuật toán lại chọn 5 mã này ({', '.join(mom_assets)})? Cơ sở là gì? (Gợi ý: Phân tích dựa trên con số tăng trưởng {perf_details} và câu chuyện ngành của các mã này nếu biết).
                2. **⚖️ Đánh giá Rủi ro vs Lợi nhuận:** Với mức sụt giảm (Drawdown) là {mom_dd:.2f}%, chiến lược này có quá mạo hiểm không?
                3. **💡 Khuyến nghị hành động:** Có nên "đu theo" (Follow trend) 5 mã này ngay bây giờ không? Hay chờ nhịp chỉnh?

                Văn phong chuyên nghiệp, sắc sảo, dựa vào số liệu.
                """

                # 3. Gọi hàm AI
                res_mom = get_ai_insight_auto(prompt_mom, force_refresh=force_refresh_mom)

                # 4. Hiển thị kết quả
                st.markdown(f"""
                <div style='background-color: #0e1625; border: 1px solid #df24ff; border-radius: 10px; padding: 20px; margin-top: 10px;'>
                    <div style='display: flex; align-items: center; gap: 10px; margin-bottom: 10px;'>
                        <span style='font-size: 20px;'>🚀</span>
                        <strong style='color: #df24ff; font-size: 16px;'>PHÂN TÍCH CHIẾN LƯỢC & TOP 5 CỔ PHIẾU</strong>
                    </div>
                    <div style='color: #d1d5db; line-height: 1.6;'>{res_mom}</div>
                </div>
                """, unsafe_allow_html=True)

    # ==================================================
    # === TRANG 6: KẾT LUẬN ===
    elif page == "6. Kết luận & Khuyến nghị":
        st.markdown("## 6. Góc nhìn chuyên gia & Chiến lược (AI Powered)")
        
        # --- PHẦN A: PHÂN TÍCH TOÀN CẢNH THỊ TRƯỜNG (MỚI THÊM) ---
        st.markdown("### 🅰️ Tổng quan Thị trường & Danh mục HNX30")
        st.markdown("<div class='card'>", unsafe_allow_html=True)
        
        # 1. Tính toán số liệu vĩ mô
        betas = estimate_capm_betas(df_monthly)
        
        # Chỉ số Index
        market_idx_val = df_prices[MARKET_INDEX].iloc[-1]
        market_return_ytd = df_prices[MARKET_INDEX].pct_change(periods=252).iloc[-1] * 100 if len(df_prices) > 252 else 0
        market_volatility = df_monthly[MARKET_INDEX].std() * np.sqrt(12) * 100
        
        # Chỉ số trung bình toàn danh mục
        avg_beta = betas['Beta'].mean()
        avg_alpha = betas['Alpha (Monthly)'].mean()
        
        # Hiển thị Metrics thị trường
        m1, m2, m3, m4 = st.columns(4)
        m1.metric(f"Chỉ số {MARKET_INDEX}", f"{market_idx_val:,.0f}", delta=f"{market_return_ytd:.1f}% (1 Năm)")
        m2.metric("Rủi ro TT (Volatility)", f"{market_volatility:.1f}%")
        m3.metric("Beta trung bình HNX30", f"{avg_beta:.2f}")
        m4.metric("Alpha trung bình", f"{avg_alpha:.4f}")
        
        st.markdown("---")
        st.markdown("#### 🧠 AI Nhận định Xu hướng chung")
        
        # Controls cho phần Thị trường
        col_btn_mkt, col_chk_mkt = st.columns([1, 3])
        with col_chk_mkt:
            force_refresh_mkt = st.checkbox("Làm mới phân tích (Bỏ cache)", key="chk_mkt")
        with col_btn_mkt:
            btn_market = st.button("🌪️ Phân tích Vĩ mô", type="primary", use_container_width=True)
            
        if btn_market:
            with st.spinner("AI đang tổng hợp dữ liệu vĩ mô và tâm lý thị trường..."):
                prompt_market = f"""
                Đóng vai Giám đốc Chiến lược Đầu tư (Chief Investment Strategist). Phân tích bức tranh toàn cảnh nhóm HNX30:

                A. DỮ LIỆU THỊ TRƯỜNG:
                - **Biến động thị trường (Volatility):** {market_volatility:.1f}%/năm. (Lưu ý: <15% là thấp/tích lũy, >25% là biến động mạnh/rủi ro).
                - **Beta trung bình toàn danh mục:** {avg_beta:.2f}. (Nếu >1: Thị trường đang hưng phấn/nhạy cảm. Nếu <1: Thị trường đang phòng thủ).
                - **Alpha trung bình:** {avg_alpha:.4f}. (Dương: Các mã đang đánh bại Index. Âm: Index đang bị kéo bởi trụ lớn).

                B. YÊU CẦU NHẬN ĐỊNH (Chi tiết 3 phần):
                1. **🌪️ Trạng thái Thị trường (Market Regime):** Chúng ta đang ở giai đoạn nào? (Tích lũy, Tăng trưởng nóng, hay Suy thoái?). Giải thích dựa trên Volatility và Beta.
                2. **🛡️ Quản trị rủi ro hệ thống:** Với mức biến động này, nhà đầu tư nên phân bổ tỷ trọng Tiền mặt/Cổ phiếu như thế nào? Có nên Full Margin không?
                3. **🏹 Chiến lược dòng tiền:** Dòng tiền thông minh đang tìm kiếm cơ hội ở nhóm nào (Tấn công hay Phòng thủ) dựa trên các chỉ số trên?
                """
                
                res_market = get_ai_insight_auto(prompt_market, force_refresh=force_refresh_mkt)
                
                # Hiển thị kết quả (Viền xanh Cyan)
                st.markdown(f"""
                <div style='background-color: #0f1724; border-left: 5px solid #00d2d3; padding: 15px; border-radius: 5px; margin-top: 10px;'>
                    <strong style='color: #00d2d3; font-size: 16px;'>🌍 BÁO CÁO CHIẾN LƯỢC VĨ MÔ:</strong><br>
                    <div style='color: #d1d5db; margin-top: 8px; line-height: 1.6;'>{res_market}</div>
                </div>
                """, unsafe_allow_html=True)
                
        st.markdown("</div>", unsafe_allow_html=True)
        st.markdown("<br>", unsafe_allow_html=True) # Khoảng cách

        # --- PHẦN B: PHÂN TÍCH CHI TIẾT CỔ PHIẾU (GIỮ NGUYÊN LOGIC CŨ) ---
        st.markdown("### 🅱️ Phân tích Chi tiết Cổ phiếu")
        
        st.markdown("<div class='card'>", unsafe_allow_html=True)
        tk = st.selectbox("Chọn cổ phiếu:", [c for c in df_monthly.columns if c != MARKET_INDEX])
        
        b = betas.loc[tk, 'Beta']; a = betas.loc[tk, 'Alpha (Monthly)']
        v = df_monthly[tk].std()*np.sqrt(12); r = df_monthly[tk].mean()*12
        
        c1,c2,c3,c4 = st.columns(4)
        c1.metric("Beta", f"{b:.2f}"); c2.metric("Alpha", f"{a:.4f}"); c3.metric("Biến động", f"{v*100:.1f}%"); c4.metric("Lợi suất", f"{r*100:.1f}%")
        
        st.markdown("---")
        
        # Controls cho phần Cổ phiếu
        col_btn_stk, col_chk_stk = st.columns([1, 3])
        with col_chk_stk:
            force_refresh_stk = st.checkbox("Làm mới phân tích (Bỏ cache)", key="chk_stk")
        with col_btn_stk:
            btn_stock = st.button(f"🧠 Phân tích {tk}", use_container_width=True)

        if btn_stock:
            with st.spinner(f"Đang lập hồ sơ thẩm định cho {tk}..."):
                prompt_stock = f"""
                Đóng vai Chuyên gia Phân tích Cổ phiếu Cao cấp (Senior Equity Analyst). Hãy lập báo cáo thẩm định nhanh cho mã {tk}:

                A. HỒ SƠ CHỈ SỐ:
                - **Hệ số Beta:** {b:.2f} (Độ nhạy sóng).
                - **Hệ số Alpha:** {a:.4f} (Năng lực cốt lõi/Lợi thế cạnh tranh).
                - **Rủi ro (Biến động):** {v*100:.1f}%.
                - **Hiệu suất (Lợi suất):** {r*100:.1f}%/năm.

                B. NỘI DUNG PHÂN TÍCH (Sâu sắc & Chi tiết):
                1. **🧬 Định vị Cổ phiếu:** Đây là mã "Tăng trưởng" (Growth), "Giá trị" (Value) hay "Đầu cơ" (Speculative)? Tại sao? (Dựa vào Alpha/Beta).
                2. **⚖️ Đánh đổi Rủi ro/Lợi nhuận:** Với mức biến động {v*100:.1f}%, mức lợi suất {r*100:.1f}% có xứng đáng để nắm giữ không? (Risk/Reward ratio).
                3. **💡 Kịch bản hành động:** 
                   - Nếu là NĐT dài hạn: Có nên tích sản không?
                   - Nếu là Trader ngắn hạn: Mã này có đủ "sóng" để lướt không?
                   - Khuyến nghị cụ thể: Mua/Bán/Theo dõi.
                """
                
                res_stock = get_ai_insight_auto(prompt_stock, force_refresh=force_refresh_stk)
                
                # Hiển thị kết quả (Viền tím)
                st.markdown(f"""
                <div style='background-color: #0f1724; border-left: 5px solid #6c5ce7; padding: 15px; border-radius: 5px; margin-top: 10px;'>
                    <strong style='color: #6c5ce7; font-size: 16px;'>📑 HỒ SƠ THẨM ĐỊNH {tk}:</strong><br>
                    <div style='color: #d1d5db; margin-top: 8px; line-height: 1.6;'>{res_stock}</div>
                </div>
                """, unsafe_allow_html=True)
        
        st.markdown("</div>", unsafe_allow_html=True)
if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        st.error(f"Đã xảy ra lỗi không mong muốn: {e}")
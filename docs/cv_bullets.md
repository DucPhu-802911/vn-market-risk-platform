# CV Bullet Pack — `vn-market-risk-platform`

Every figure below is copied from a reproducible artifact. Nothing is rounded up or extrapolated.

| Source | What it proves |
|---|---|
| `docs/validation_report.md` | Walk-forward precision / lift for the scorecard and both baselines, sample sizes, legacy-strategy audit |
| `web/public/data/dashboard_bundle.json` (`meta`, `stress_test`, `pipeline`) | Universe, date range, loan-book size, stress scenario outputs, DQ quarantine counts |
| `.\.venv\Scripts\pytest.exe -v` | Automated test count (**90 passed**) |

> **Honesty guardrails for interviews**
> - The 6-factor scorecard did **not** beat the volatility-only baseline on the walk-forward test (lift **1.95x** vs **2.21x**). Both beat random selection (**1.00x**). Present this as a measured finding, not as a win.
> - Liquidity factors (ADTV, Amihud) are *proxied* (`data_mode: eod_close_proxy`) because the historical file has adjusted closes only.
> - The 2,000-account margin book is **synthetic** (`seed=42`). Do not describe it as real client data.
> - The universe is the 30 *current* HNX30 constituents backfilled to 2020, so survivorship bias applies (disclosed in the validation report).

---

## 1. Data Engineer

### English
- Built an end-to-end Vietnam equity EOD pipeline (CafeF primary → VNDirect fallback → Bronze/Silver/Gold Medallion on Databricks Unity Catalog → static JSON bundle → Render.com) covering **30 HNX30 stocks + HNX-Index** over **1,467 trading days** (2020-01-02 → 2025-11-21), processing **44,010** stock-day observations per run.
- Wrote a guarded live-merge step that appends new EOD sessions to the committed price history. It checks units (VND vs thousand-VND) and overlap continuity per ticker, and appends dates only when the benchmark and ticker coverage gates pass. Tickers that fail are quarantined, so committed history is never rewritten. **90 pytest tests** cover the pipeline, including unit-scaling, quarantine and look-ahead tests.
- Built strictly causal data-quality checks (no backfill; non-positive and missing closes go to a `dq_quarantine` log instead of being imputed). These flagged **15** quarantined observations, shown in a pipeline-health panel.
- Automated the full loop with GitHub Actions: a weekday 16:15 ICT ingest, a Databricks Jobs API trigger, and a commit-back only when content changes, which redeploys Render. A 07:30 ICT morning brief is published as a browsable GitHub Pages archive, and SMTP delivery is skipped cleanly when no secrets are set.

### Tiếng Việt
- Xây dựng pipeline dữ liệu cổ phiếu Việt Nam cuối ngày (CafeF chính → VNDirect dự phòng → kiến trúc Medallion Bronze/Silver/Gold trên Databricks Unity Catalog → JSON tĩnh → Render.com) cho **30 mã HNX30 + HNX-Index** trong **1.467 phiên** (02/01/2020 → 21/11/2025), xử lý **44.010** quan sát mã-ngày mỗi lần chạy.
- Viết bước hợp nhất dữ liệu live có kiểm soát để nối phiên mới vào lịch sử giá đã commit. Bước này kiểm tra đơn vị (VND hay nghìn VND) và tính liên tục của vùng chồng lấn cho từng mã, và chỉ nối ngày khi đạt điều kiện về chỉ số tham chiếu và độ phủ mã. Mã không đạt bị cách ly, nên lịch sử đã commit không bao giờ bị ghi đè. **90 bài kiểm thử pytest** bao phủ pipeline, gồm các test về quy đổi đơn vị, cách ly và look-ahead.
- Xây dựng bộ kiểm tra chất lượng dữ liệu theo nguyên tắc nhân quả (không backfill; giá đóng cửa ≤ 0 hoặc bị thiếu được ghi vào `dq_quarantine` thay vì nội suy). Bộ kiểm tra phát hiện **15** quan sát bị cách ly, hiển thị trên bảng theo dõi pipeline.
- Tự động hóa toàn bộ quy trình bằng GitHub Actions: nạp dữ liệu 16:15 (giờ VN) các ngày trong tuần, kích hoạt job qua Databricks Jobs API, và chỉ commit khi nội dung thay đổi để Render tự triển khai lại. Bản tin sáng 07:30 được xuất bản thành kho lưu trữ trên GitHub Pages; nếu chưa cấu hình SMTP thì bước gửi email được bỏ qua an toàn.

---

## 2. Data Analyst

### English
- Designed a dense, Koyfin-style analytics workspace (React + TypeScript, drag-and-drop grid, `/` command bar). It gives risk teams one view of **30** tickers' risk tiers (current split **A 4 / B 15 / C 6 / D 0 / E 5**), **29** automated risk alerts, sector rollups and a volatility × liquidity heatmap.
- Audited a legacy portfolio module for look-ahead bias and rebuilt it as a strictly causal monthly walk-forward, net of 25 bps costs. Walk-forward low-beta returned a **48.40%** net CAGR, **1.27** Sharpe and **−19.42%** max drawdown, against **4.44%** CAGR for the HNX-Index (survivorship bias disclosed).
- Built a deterministic 07:30 ICT Morning Market Brief with 7 sections (indices, breadth, sectors, turnover, unusual signals, risk alerts). An optional LLM summary passes through a numeric guard: if any number is not traceable to the data, the brief falls back to the template.
- Reported model evaluation as measured: the 6-factor scorecard reached **1.95x** lift over random, while the simpler volatility-only baseline reached **2.21x**. The trade-off is documented rather than overstated.

### Tiếng Việt
- Thiết kế không gian phân tích dày đặc theo phong cách Koyfin (React + TypeScript, lưới kéo-thả, thanh lệnh `/`). Bộ phận rủi ro theo dõi trên một màn hình phân hạng rủi ro của **30** mã (hiện tại **A 4 / B 15 / C 6 / D 0 / E 5**), **29** cảnh báo rủi ro tự động, tổng hợp theo ngành và bản đồ nhiệt biến động × thanh khoản.
- Rà soát module danh mục cũ để tìm sai lệch look-ahead và xây dựng lại thành walk-forward hàng tháng theo nguyên tắc nhân quả, sau phí giao dịch 25 bps. Chiến lược low-beta walk-forward đạt CAGR ròng **48,40%**, Sharpe **1,27**, sụt giảm tối đa **−19,42%**, so với CAGR **4,44%** của HNX-Index (có công bố sai lệch sống sót).
- Xây dựng bản tin thị trường buổi sáng 07:30 tất định gồm 7 phần (chỉ số, độ rộng, ngành, thanh khoản, tín hiệu bất thường, cảnh báo rủi ro). Phần tóm tắt LLM tùy chọn đi qua bộ kiểm tra số liệu: nếu có con số nào không truy được về dữ liệu, bản tin dùng lại template.
- Báo cáo kết quả mô hình đúng như đo được: scorecard 6 yếu tố đạt lift **1,95x** so với chọn ngẫu nhiên, trong khi baseline chỉ dùng biến động 20 ngày đạt **2,21x**. Đánh đổi này được ghi lại trong tài liệu, không bị nói quá.

---

## 3. Quantitative Risk Analyst

### English
- Built a point-in-time margin risk scorecard (0–100). Six factors are weighted from a config file (volatility 20%, inverse ADTV 25%, Amihud 15%, floor-limit streak 20%, 250-day drawdown 10%, 120-day beta 10%). Scores map to tiers A–E with suggested margin ratios of **50 / 40 / 30 / 20 / 0%**, and a unit test enforces zero look-ahead.
- Ran a strict monthly walk-forward over **65** rebalance dates (**1,950** stock-months, **77** bad events, base rate **3.95%**). The scorecard reached **7.69%** precision@top-10% (**1.95x** lift). It was beaten by the volatility-only baseline (**8.72%**, **2.21x**), and both beat random selection (**1.00x**). The result is reported transparently, along with the liquidity-proxy limitation.
- Stress-tested a synthetic margin book of **2,000** accounts (**6,040** positions, **1,574.11 bn VND** collateral, **722.29 bn VND** loans, **45.89%** average LTV; call at 70%, force-sell at 85%). In a replay of the 2022 Vietnam crash (**−36.75%**), **1,146** accounts were margin-called, **773** were force-sold, and the unrecoverable shortfall was **134.51 bn VND**. A Real Estate & Financials floor-lock scenario produced **61** force-sells and a **7.85 bn VND** shortfall.
- Exposed the stress engine through a FastAPI `POST /api/stress-test` endpoint that runs over the full book. The web workbench switches automatically between the live API and an instant client-side engine.

### Tiếng Việt
- Xây dựng scorecard rủi ro ký quỹ theo thời điểm (0–100). Sáu yếu tố có trọng số lấy từ file cấu hình (biến động 20%, nghịch đảo ADTV 25%, Amihud 15%, chuỗi phiên giảm sàn 20%, drawdown 250 phiên 10%, beta 120 phiên 10%). Điểm được ánh xạ sang hạng A–E với tỷ lệ ký quỹ đề xuất **50 / 40 / 30 / 20 / 0%**, và một unit test bảo đảm không có look-ahead.
- Thực hiện kiểm định walk-forward hàng tháng nghiêm ngặt trên **65** kỳ tái cân bằng (**1.950** mã-tháng, **77** sự kiện xấu, tỷ lệ nền **3,95%**). Scorecard đạt precision@top-10% **7,69%** (lift **1,95x**). Baseline chỉ dùng biến động vượt trội hơn (**8,72%**, **2,21x**), và cả hai đều tốt hơn chọn ngẫu nhiên (**1,00x**). Kết quả được báo cáo minh bạch, kèm hạn chế về proxy thanh khoản.
- Kiểm tra sức chịu đựng cho danh mục cho vay ký quỹ giả lập **2.000** tài khoản (**6.040** vị thế, tài sản đảm bảo **1.574,11 tỷ VND**, dư nợ **722,29 tỷ VND**, LTV trung bình **45,89%**; gọi ký quỹ ở 70%, bán giải chấp ở 85%). Khi tái hiện cú sụt giảm 2022 (**−36,75%**), **1.146** tài khoản bị gọi ký quỹ, **773** tài khoản bị bán giải chấp, và thiếu hụt không thu hồi được là **134,51 tỷ VND**. Kịch bản khóa sàn nhóm Bất động sản & Tài chính tạo ra **61** tài khoản bị bán giải chấp và thiếu hụt **7,85 tỷ VND**.
- Cung cấp stress engine qua endpoint FastAPI `POST /api/stress-test`, chạy trên toàn bộ danh mục. Giao diện web tự động chuyển giữa API live và engine tức thời phía client.

# CV Bullet Pack — `vn-market-risk-platform`

Every figure below is copied from a reproducible artifact. Nothing is rounded up or extrapolated. Figures are as of **2026-12-04**; the daily refresh moves the "current" counts (tiers, alerts), while the historical evaluation figures only change when new months complete.

| Source | What it proves |
|---|---|
| `docs/validation_report.md` | Walk-forward precision / lift for the scorecard and both baselines, sample sizes, by-exchange breakdown, legacy-strategy audit, DQ classification |
| `web/public/data/dashboard_bundle.json` (`meta`, `stress_test`, `pipeline`) | Universe, date range, loan-book size, stress scenario outputs, DQ quarantine counts |
| `data/vn_market_ohlcv_audit.json` | Row counts, source mix (CafeF vs VNDirect), cross-source agreement per ticker |
| `.\.venv\Scripts\pytest.exe -v` | Automated test count (**205 passed**) |

> **Honesty guardrails for interviews**
> - The 6-factor scorecard did **not** beat the volatility-only baseline on the walk-forward test (lift **2.12x** vs **2.35x**). Both beat random selection (**1.00x**). Present this as a measured finding, not as a win.
> - The 5,000-account margin book is **synthetic** (`seed=42`). Do not describe it as real client data.
> - The universe is the 100 *current* VN30 / HOSE mid-cap / HNX30 constituents backfilled to 2020, so survivorship bias applies (disclosed in the validation report).
> - The walk-forward Low-Beta CAGR is **not investable**: its most-held names are illiquid (HGM: 53.9% zero-volume sessions). Mention it only together with that caveat.

---

## 1. Data Engineer

### English
- Built an end-to-end Vietnam equity pipeline over real OHLCV for **100 HOSE + HNX stocks + VN-Index / VN30 / HNX-Index**. It covers **1,727 sessions** (2020-01-02 → 2026-12-04, **176,597** rows).
  - Sources: CafeF primary, with VNDirect for cross-checks and gap fill.
  - Layers: Bronze / Silver / Gold Medallion on Databricks Unity Catalog (Serverless, Git-sourced job).
  - Serving: a static JSON bundle on Render.com, cut from 10 MB to **0.58 MB** by lazily loading per-ticker files.
- Wrote an incremental daily refresh that re-fetches a 45-day window and splices it onto stored history.
  - A ticker is spliced only when raw closes agree on the overlap (±0.5%).
  - A dividend, bonus issue or split that re-bases the source history is detected as one constant adjustment factor; the stored `adj_close` is then rescaled so returns stay exact.
  - Inconsistent tickers are not advanced that day; nothing is fabricated.
  - **205 pytest tests** cover the pipeline, including the splice rules, look-ahead, RAG/agents and Gold-vs-web parity.
- Built Silver-layer data-quality checks (OHLC envelope, non-positive prices, exchange price-band audit).
  - **126** CafeF rows failed and were repaired from VNDirect.
  - **416** raw moves beyond the stock's exchange band were classified: **269** corporate-action ex-dates, **142** HNX/UPCoM→HOSE venue transfers and **5** unadjusted outliers. None of them is counted as a fake floor-limit close.
- Automated the full loop with GitHub Actions:
  - A weekday 16:15 ICT refresh that commits back only when content changes, which redeploys Render.
  - A Databricks Jobs API trigger that runs after that commit, so Gold reads exactly the data the website shows.
  - A 07:30 ICT morning brief published as a GitHub Pages archive.
  - A secret scanner as a CI gate for the public repository.

### Tiếng Việt
- Xây dựng pipeline dữ liệu cổ phiếu Việt Nam đầu-cuối trên dữ liệu OHLCV thật của **100 mã HOSE + HNX + VN-Index / VN30 / HNX-Index**, gồm **1.727 phiên** (02/01/2020 → 04/12/2026, **176.597** dòng).
  - Nguồn: CafeF là nguồn chính, VNDirect dùng để đối chiếu và lấp phiên thiếu.
  - Lớp dữ liệu: Medallion Bronze / Silver / Gold trên Databricks Unity Catalog (Serverless, job lấy code từ Git).
  - Phục vụ: JSON tĩnh trên Render.com, giảm từ 10 MB xuống **0,58 MB** nhờ tải dữ liệu từng mã khi cần.
- Viết bước cập nhật hằng ngày theo kiểu tăng dần: tải lại cửa sổ 45 ngày rồi nối vào lịch sử đã lưu.
  - Một mã chỉ được nối khi giá đóng cửa thô khớp nhau trên vùng chồng lấn (±0,5%).
  - Cổ tức, thưởng cổ phiếu hay chia tách làm nguồn điều chỉnh lại lịch sử sẽ được nhận diện qua một hệ số điều chỉnh cố định; khi đó `adj_close` đã lưu được quy đổi lại để lợi suất vẫn chính xác.
  - Mã không nhất quán thì không được cập nhật trong ngày; không có dữ liệu nào bị bịa ra.
  - **205 bài kiểm thử pytest** bao phủ pipeline, gồm quy tắc nối dữ liệu, look-ahead, RAG/agent và việc Gold khớp với dữ liệu web.
- Xây dựng các kiểm tra chất lượng dữ liệu ở lớp Silver (biên OHLC, giá không dương, kiểm toán biên độ giá theo sàn).
  - **126** dòng CafeF bị lỗi và được sửa từ VNDirect.
  - **416** biến động giá thô vượt biên độ sàn được phân loại: **269** ngày giao dịch không hưởng quyền, **142** phiên trước khi chuyển sàn từ HNX/UPCoM sang HOSE và **5** điểm bất thường chưa được điều chỉnh. Không phiên nào trong số đó bị tính nhầm thành phiên giảm sàn.
- Tự động hóa toàn bộ bằng GitHub Actions:
  - Cập nhật lúc 16:15 (giờ VN) các ngày trong tuần; chỉ commit khi nội dung thay đổi, và Render tự triển khai lại.
  - Kích hoạt job Databricks qua Jobs API sau khi commit, để lớp Gold đọc đúng dữ liệu mà website hiển thị.
  - Bản tin sáng 07:30 xuất bản lên GitHub Pages.
  - Bước quét secret là cổng CI cho repo công khai.

---

## 2. Data Analyst

### English
- Designed a dense, Koyfin-style analytics workspace (React + TypeScript, drag-and-drop grid, `/` command bar). It shows real OHLC candlesticks with volume and lets users compare VN-Index, VN30 and HNX-Index against any ticker. Risk teams get one view of **100** tickers, with HOSE/HNX filters:
  - risk tiers, currently **A 26 / B 38 / C 18 / D 1 / E 17**
  - **40** automated alerts, including real volume spikes
  - sector rollups and a volatility × liquidity heatmap
- Audited a legacy portfolio module for look-ahead bias and rebuilt it as a strictly causal monthly walk-forward, net of 25 bps costs. Walk-forward Momentum returned a **18.86%** net CAGR (Sharpe **0.52**, max drawdown **−64.74%**) against **7.86%** for the VN-Index. A liquidity audit showed the Low-Beta variant's apparent edge comes from illiquid stocks.
- Built a deterministic 07:30 ICT Morning Market Brief with 7 sections (indices, breadth with ceiling/floor hits, sectors, traded value, unusual price and volume signals, risk alerts). An optional Gemini summary passes through a numeric guard: if any number is not traceable to the data, the brief falls back to the template. In the latest brief all **11/11** numbers were verified.
- Reported model evaluation as measured: the 6-factor scorecard reached **2.12x** lift over random, while the simpler volatility-only baseline reached **2.35x**. The trade-off is documented rather than overstated.

### Tiếng Việt
- Thiết kế không gian phân tích dày đặc theo phong cách Koyfin (React + TypeScript, lưới kéo-thả, thanh lệnh `/`). Giao diện có biểu đồ nến OHLC thật kèm khối lượng và cho phép so sánh VN-Index, VN30, HNX-Index với bất kỳ mã nào. Bộ phận rủi ro theo dõi **100** mã trên một màn hình, có bộ lọc HOSE/HNX:
  - phân hạng rủi ro, hiện tại **A 26 / B 38 / C 18 / D 1 / E 17**
  - **40** cảnh báo tự động, gồm cả đột biến khối lượng thật
  - tổng hợp theo ngành và bản đồ nhiệt biến động × thanh khoản
- Rà soát module danh mục cũ để tìm sai lệch look-ahead và xây dựng lại thành walk-forward hàng tháng theo nguyên tắc nhân quả, sau phí 25 bps. Chiến lược Momentum walk-forward đạt CAGR ròng **18,86%** (Sharpe **0,52**, sụt giảm tối đa **−64,74%**), so với **7,86%** của VN-Index. Kiểm toán thanh khoản cho thấy lợi thế bề ngoài của chiến lược Low-Beta đến từ các mã kém thanh khoản.
- Xây dựng bản tin thị trường buổi sáng 07:30 tất định gồm 7 phần (chỉ số, độ rộng kèm số mã trần/sàn, ngành, giá trị giao dịch, tín hiệu giá và khối lượng bất thường, cảnh báo rủi ro). Phần tóm tắt Gemini tùy chọn đi qua bộ kiểm tra số liệu: nếu có con số nào không truy được về dữ liệu, bản tin dùng lại template. Bản tin gần nhất xác minh được **11/11** con số.
- Báo cáo kết quả mô hình đúng như đo được: scorecard 6 yếu tố đạt lift **2,12x** so với chọn ngẫu nhiên, trong khi baseline chỉ dùng biến động 20 ngày đạt **2,35x**. Đánh đổi này được ghi lại trong tài liệu, không bị nói quá.

---

## 3. Quantitative Risk Analyst

### English
- Built a point-in-time margin risk scorecard (0–100) on real OHLCV.
  - Six config-weighted factors: volatility 20%, inverse ADTV 25%, Amihud 15%, floor-limit pressure 20%, 250-day drawdown 10%, 120-day beta 10%.
  - Beta is measured against VN-Index for HOSE stocks and against HNX-Index for HNX stocks.
  - Floor-limit closes are detected on the raw price against each exchange's band (±7% on HOSE, ±10% on HNX).
  - Scores map to tiers A–E with suggested margin ratios of **50 / 40 / 30 / 20 / 0%**. A minimum-ADTV rule sends illiquid names to Tier E.
  - Unit tests enforce zero look-ahead.
- Ran a strict monthly walk-forward over **78** rebalance dates (**7,731** stock-months, **224** bad events, base rate **2.90%**).
  - The scorecard reached **6.15%** precision@top-10% (**2.12x** lift).
  - The volatility-only baseline did better (**6.79%**, **2.35x**), and both beat random selection (**1.00x**).
  - Precision by exchange: **6.58%** on HNX, **5.32%** on HOSE.
- Stress-tested a synthetic margin book with exchange-aware floor locks.
  - The book: **5,000** accounts, **15,056** positions, **3,938.98 bn VND** collateral, **1,843.64 bn VND** in loans, **46.81%** average LTV. Margin call at 70%, force-sell at 85%.
  - 2022–2023 crash replay, using each ticker's real worst 20-session drop (average **−36.5%**): **2,547** accounts were margin-called, **1,586** were force-sold, and the unrecoverable shortfall was **264.77 bn VND**.
  - A 3-session Real Estate & Financials floor lock (HOSE **−19.6%**, HNX **−27.1%**) produced **51** force-sells and a **7.93 bn VND** shortfall.
- Exposed the stress engine through a FastAPI `POST /api/stress-test` endpoint that runs over the full book. The web workbench mirrors the server formula on a 400-account sample for instant what-if sliders.

### Tiếng Việt
- Xây dựng scorecard rủi ro ký quỹ theo thời điểm (0–100) trên dữ liệu OHLCV thật.
  - Sáu yếu tố có trọng số lấy từ file cấu hình: biến động 20%, nghịch đảo ADTV 25%, Amihud 15%, áp lực giảm sàn 20%, drawdown 250 phiên 10%, beta 120 phiên 10%.
  - Beta của mã HOSE được tính so với VN-Index, của mã HNX so với HNX-Index.
  - Phiên giảm sàn được xác định trên giá thô theo biên độ của từng sàn (HOSE ±7%, HNX ±10%).
  - Điểm được ánh xạ sang hạng A–E với tỷ lệ ký quỹ đề xuất **50 / 40 / 30 / 20 / 0%**. Quy tắc ADTV tối thiểu đưa mã kém thanh khoản về hạng E.
  - Unit test bảo đảm không có look-ahead.
- Thực hiện kiểm định walk-forward hàng tháng nghiêm ngặt trên **78** kỳ tái cân bằng (**7.731** mã-tháng, **224** sự kiện xấu, tỷ lệ nền **2,90%**).
  - Scorecard đạt precision@top-10% **6,15%** (lift **2,12x**).
  - Baseline chỉ dùng biến động tốt hơn (**6,79%**, **2,35x**), và cả hai đều vượt chọn ngẫu nhiên (**1,00x**).
  - Precision theo sàn: **6,58%** trên HNX, **5,32%** trên HOSE.
- Kiểm tra sức chịu đựng cho danh mục cho vay ký quỹ giả lập, có tính khóa sàn theo biên độ từng sàn.
  - Danh mục: **5.000** tài khoản, **15.056** vị thế, tài sản đảm bảo **3.938,98 tỷ VND**, dư nợ **1.843,64 tỷ VND**, LTV trung bình **46,81%**. Gọi ký quỹ ở 70%, bán giải chấp ở 85%.
  - Tái hiện giai đoạn sụt giảm 2022–2023 bằng mức giảm 20 phiên tệ nhất thực tế của từng mã (trung bình **−36,5%**): **2.547** tài khoản bị gọi ký quỹ, **1.586** tài khoản bị bán giải chấp, thiếu hụt không thu hồi được là **264,77 tỷ VND**.
  - Kịch bản khóa sàn 3 phiên nhóm Bất động sản & Tài chính (HOSE **−19,6%**, HNX **−27,1%**) tạo ra **51** tài khoản bị bán giải chấp và thiếu hụt **7,93 tỷ VND**.
- Cung cấp stress engine qua endpoint FastAPI `POST /api/stress-test`, chạy trên toàn bộ danh mục. Giao diện web dùng cùng công thức trên mẫu 400 tài khoản để thanh trượt phản hồi tức thì.

---

## 4. AI Engineer (LLM / RAG / Agents)

Sources: `docs/rag_eval_report.md` (offline retrieval and live agent evaluation), `data/rag/sources.json`, `rag/`.

> **Honesty guardrails:** the corpus texts are the original promulgated versions, not consolidated with later amendments; the citations say so. On the 31-question set, hybrid retrieval (equal-weight RRF) **lost** to pure vector search, so present the choice of vector search as an evaluation-driven decision. The live agent evaluation covers only 10 questions.

### English
- Built a **RAG pipeline over Vietnamese securities regulations**: the Securities Law 54/2019, Circulars 120/121-2020, margin-trading rules 87/QĐ-UBCK and HOSE/HNX trading rules.
  - **Parsing:** PDF and HTML.
  - **Chunking:** **416** chunks that follow the legal structure (one Điều per chunk, long articles split by khoản) and carry exact citations, such as "87/QĐ-UBCK, Quy chế, Điều 9".
  - **Embedding and search:** `gemini-embedding-001` vectors, served from an in-process **Qdrant** collection inside **FastAPI**.
- Evaluated retrieval offline in CI on **31** labelled VI/EN questions. Dense vectors reached **100% hit@5 / MRR 0.93**, against **71% / 0.61** for BM25 and **87% / 0.73** for equal-weight RRF hybrid. I chose dense retrieval with a BM25 fallback from this evaluation, and did not tune fusion weights on the test set.
- Built **three AI agent runtimes** sharing the same 5 tools (scorecard, top risk, 5,000-account stress test, alerts, regulation RAG) and numeric anti-hallucination guard:
  - **Custom ReAct** (`rag/agent.py`): native Gemini function calling with step/token budgets, structured JSON logs, 10/10 guard pass & tool accuracy on live eval (2.9 s median).
  - **LangChain / LangGraph ReAct** (`rag/langchain_agent.py`): Pydantic `StructuredTool` wrappers inside `create_react_agent` with `ChatGoogleGenerativeAI` (`POST /api/ai/agent`, `engine="langchain"`).
  - **AutoGen 3-Agent Margin Risk Committee** (`rag/autogen_committee.py`): `RoundRobinGroupChat` (`Quant_Risk_Analyst` → `Compliance_Officer` → `Risk_Committee_Chair`) over Gemini's OpenAI-compatible endpoint (`POST /api/ai/committee`).
- Debugged production LLM issues:
  - **Model fallback broke conversations:** Gemini rejected mid-conversation model switches (missing `thought_signature`). Fixed by pinning the model per run and retrying a 429 on the same model.
  - **AutoGen + Gemini OpenAI-compat 400:** Gemini rejected AutoGen's internal `reflect_on_tool_use` turn when `thought_signature` was omitted. Fixed via `reflect_on_tool_use=False`, which also halved LLM calls per committee run (5 → 3).
  - **Guard false positive:** an escaped newline in the JSON dump hid a "200%" from the guard. Fixed with value-level number extraction and a regression test.
- Exposed the same tools through an **MCP server** and shipped a **Dockerfile + docker-compose** (API + Qdrant). The whole stack runs on free tiers.

### Tiếng Việt
- Xây dựng **pipeline RAG trên văn bản pháp luật chứng khoán Việt Nam**: Luật Chứng khoán 54/2019, Thông tư 120/121-2020, Quy chế ký quỹ 87/QĐ-UBCK và quy chế giao dịch HOSE/HNX.
  - **Đọc tài liệu:** PDF và HTML.
  - **Chia đoạn:** **416** đoạn theo cấu trúc pháp lý (mỗi đoạn một Điều, Điều dài thì tách theo khoản), mỗi đoạn có trích dẫn chính xác, ví dụ "87/QĐ-UBCK, Quy chế, Điều 9".
  - **Embedding và tìm kiếm:** vector `gemini-embedding-001`, lưu trên **Qdrant** chạy ngay trong **FastAPI**.
- Đánh giá truy hồi offline trong CI trên **31** câu hỏi Việt/Anh có gán nhãn. Tìm kiếm vector đạt **100% hit@5 / MRR 0,93**, so với **71% / 0,61** của BM25 và **87% / 0,73** của hybrid RRF trọng số đều. Từ kết quả này, tôi chọn tìm kiếm vector, có BM25 dự phòng, và không tinh chỉnh trọng số trên chính tập đánh giá.
- Xây dựng **ba runtime AI agent** dùng chung 5 tool (scorecard, top rủi ro, stress test 5.000 tài khoản, cảnh báo, tra cứu quy định) và bộ kiểm tra số liệu chống bịa:
  - **Custom ReAct** (`rag/agent.py`): function calling trực tiếp trên Gemini, có giới hạn bước/token, log JSON có cấu trúc; đánh giá trực tiếp 10 câu đạt 100% qua bộ kiểm tra, chọn đúng tool và có trích dẫn (độ trễ trung vị 2,9 giây).
  - **LangChain / LangGraph ReAct** (`rag/langchain_agent.py`): bọc 5 tool thành `StructuredTool` (Pydantic) chạy trong `create_react_agent` với `ChatGoogleGenerativeAI` (`POST /api/ai/agent`, `engine="langchain"`).
  - **AutoGen 3-Agent Margin Risk Committee** (`rag/autogen_committee.py`): `RoundRobinGroupChat` gồm `Quant_Risk_Analyst` → `Compliance_Officer` → `Risk_Committee_Chair` qua endpoint tương thích OpenAI của Gemini (`POST /api/ai/committee`).
- Xử lý lỗi LLM khi chạy thật:
  - **Đổi model làm hỏng hội thoại:** Gemini từ chối khi đổi model giữa chừng (thiếu `thought_signature`). Đã sửa bằng cách cố định model trong mỗi lượt chạy và thử lại lỗi 429 trên cùng model.
  - **Lỗi HTTP 400 giữa AutoGen và Gemini OpenAI-compat:** Gemini từ chối lượt `reflect_on_tool_use` nội bộ của AutoGen khi thiếu `thought_signature`. Đã sửa bằng `reflect_on_tool_use=False`, đồng thời giảm số lượt gọi LLM mỗi phiên hội đồng từ 5 xuống 3.
  - **Bộ kiểm tra báo nhầm:** ký tự xuống dòng bị escape trong chuỗi JSON làm bộ kiểm tra không thấy "200%". Đã sửa bằng cách trích số theo từng giá trị, kèm test hồi quy.
- Cung cấp cùng bộ tool qua **MCP server**, kèm **Dockerfile + docker-compose** (API + Qdrant). Toàn bộ chạy trên gói miễn phí.

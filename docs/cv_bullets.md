# CV Bullet Pack — `vn-market-risk-platform`

Every figure below is copied from a reproducible artifact named in each section's source line. Nothing is rounded up or extrapolated. The dashboard, scorecard, stress and legacy-strategy figures in sections 1–3 come from the **2026-12-25** snapshot; the retrieval figures in section 4 from the index built on **2026-12-19** and the live agent evaluation from its **2026-12-06** run; the memo evaluation from the **2026-12-20** run; sections 5–6 from the artifacts committed by **2026-12-20**. Re-running the daily refresh can move these figures slightly, so quote the date with the number.

| Source | What it proves |
|---|---|
| `docs/validation_report.md` | Walk-forward precision / lift for the scorecard and both baselines, sample sizes, by-exchange breakdown, legacy-strategy audit, DQ classification (as of 2026-12-25) |
| `web/public/data/dashboard_bundle.json` (`meta`, `scorecard`, `alerts`, `stress_test`, `pipeline`, `briefs`) | Universe, date range (to 2026-12-25), tier counts, alert count, loan-book size, stress scenario outputs, DQ quarantine counts, guarded brief tokens |
| `data/vn_market_ohlcv_audit.json` | Row counts (178,080 rows, 1,742 sessions through 2026-12-25), source mix (CafeF vs VNDirect), cross-source agreement per ticker |
| `output_reports/briefs/latest_brief.html` | 2026-12-22 morning brief HTML output and numeric-guard token verification (11/11 verified) |
| `docs/validation_report.md` §6, `data/marginability_eval.json` | Marginability forecast: walk-forward metrics, baselines, selected production model |
| `data/full_market_audit.json`, `data/margin_ineligible_lists.csv`, `data/disclosures_audit.json` | Full-market coverage, official list and disclosure counts |
| `docs/rag_eval_report.md` | Retrieval evaluation (35 questions) and daily risk memo evaluation (6 days, offline) |
| `.\.venv\Scripts\pytest.exe --collect-only -q`, `npx playwright test --list` | Automated test count: **1144** Python tests (510 of them desk tests; the PostgreSQL ones need `DESK_TEST_DATABASE_URL`) and **35** Playwright browser tests |

> **Honesty guardrails for interviews**
> - The 6-factor scorecard did **not** beat the volatility-only baseline on the walk-forward test (lift **2.12x** vs **2.35x**). Both beat random selection (**1.00x**). Present this as a measured finding, not as a win.
> - The 5,000-account margin book is **synthetic** (`seed=42`). Do not describe it as real client data.
> - The universe is the 100 *current* VN30 / HOSE mid-cap / HNX30 constituents backfilled to 2020, so survivorship bias applies (disclosed in the validation report).
> - The walk-forward Low-Beta CAGR is **not investable**: its most-held names are illiquid (HGM: **53.5%** zero-volume sessions). Mention it only together with that caveat.
> - The marginability "selected procedure" (nested LR/HGB choice) scores Macro PR-AUC **0.3000**, slightly below a fixed logistic regression (**0.3113**). Its edge is over the rule baselines (**0.0428** / **0.0665**), not over simple ML.
> - The daily risk memo was evaluated **offline only** on 6 days with the deterministic template. The Gemini path is off by default, so there are no live LLM memo numbers.

---

## 1. Data Engineer

### English
- Built an end-to-end Vietnam equity pipeline over real OHLCV for **100 HOSE + HNX stocks + VN-Index / VN30 / HNX-Index**. It covers **1,742 sessions** (2020-01-02 → 2026-12-25, **178,080** rows).
  - Sources: CafeF primary, with VNDirect for cross-checks and gap fill.
  - Layers: Bronze / Silver / Gold Medallion on Databricks Unity Catalog (Serverless, Git-sourced job).
  - Serving: a static JSON bundle on Render.com, cut from 10 MB to **0.65 MiB** (2026-12-22 build) by lazily loading per-ticker files.
- Wrote an incremental daily refresh that re-fetches a 45-day window and splices it onto stored history.
  - A ticker is spliced only when raw closes agree on the overlap (±0.5%).
  - A dividend, bonus issue or split that re-bases the source history is detected as one constant adjustment factor; the stored `adj_close` is then rescaled so returns stay exact.
  - Inconsistent tickers are not advanced that day; nothing is fabricated.
  - The pytest suite (**1144** Python tests across the repo, including **510** desk tests) covers the pipeline, splice rules, look-ahead, RAG/agents and Gold-vs-web parity.
- Built Silver-layer data-quality checks (OHLC envelope, non-positive prices, exchange price-band audit).
  - **171** CafeF rows failed (**169** repaired from VNDirect).
  - **416** sessions beyond the stock's exchange band were classified: **280** corporate-action ex-dates (judged on the adjusted move), **136** HNX/UPCoM→HOSE venue transfers and **0** unadjusted outliers. A raw move alone is never counted as a floor-limit close.
- Automated the full loop with GitHub Actions:
  - A weekday 16:23 ICT refresh (with a 19:37 ICT catch-up run) that commits back only when content changes, which redeploys Render.
  - A Databricks Jobs API trigger that runs after that commit, so Gold reads exactly the data the website shows.
  - A 07:30 ICT morning brief published as a GitHub Pages archive.
  - A secret scanner as a CI gate for the public repository.

### Tiếng Việt
- Xây dựng pipeline dữ liệu cổ phiếu Việt Nam đầu-cuối trên dữ liệu OHLCV thật của **100 mã HOSE + HNX + VN-Index / VN30 / HNX-Index**, gồm **1.742 phiên** (02/01/2020 → 25/12/2026, **178.080** dòng).
  - Nguồn: CafeF là nguồn chính, VNDirect dùng để đối chiếu và lấp phiên thiếu.
  - Lớp dữ liệu: Medallion Bronze / Silver / Gold trên Databricks Unity Catalog (Serverless, job lấy code từ Git).
  - Phục vụ: JSON tĩnh trên Render.com, giảm từ 10 MB xuống **0,65 MiB** (bản dựng 22/12/2026) nhờ tải dữ liệu từng mã khi cần.
- Viết bước cập nhật hằng ngày theo kiểu tăng dần: tải lại cửa sổ 45 ngày rồi nối vào lịch sử đã lưu.
  - Một mã chỉ được nối khi giá đóng cửa thô khớp nhau trên vùng chồng lấn (±0,5%).
  - Cổ tức, thưởng cổ phiếu hay chia tách làm nguồn điều chỉnh lại lịch sử sẽ được nhận diện qua một hệ số điều chỉnh cố định; khi đó `adj_close` đã lưu được quy đổi lại để lợi suất vẫn chính xác.
  - Mã không nhất quán thì không được cập nhật trong ngày; không có dữ liệu nào bị bịa ra.
  - Bộ kiểm thử pytest (**1144** test Python toàn repo, gồm **510** test cho bàn rủi ro) bao phủ pipeline, quy tắc nối dữ liệu, look-ahead, RAG/agent và việc Gold khớp với dữ liệu web.
- Xây dựng các kiểm tra chất lượng dữ liệu ở lớp Silver (biên OHLC, giá không dương, kiểm toán biên độ giá theo sàn).
  - **171** dòng CafeF bị lỗi (**169** dòng được sửa từ VNDirect).
  - **416** phiên vượt biên độ sàn được phân loại: **280** ngày giao dịch không hưởng quyền (xét theo biến động giá điều chỉnh), **136** phiên trước khi chuyển sàn từ HNX/UPCoM sang HOSE và **0** điểm bất thường chưa được điều chỉnh. Riêng biến động giá thô không bao giờ bị tính là phiên giảm sàn.
- Tự động hóa toàn bộ bằng GitHub Actions:
  - Cập nhật lúc 16:23 (giờ VN, chạy bù lúc 19:37) các ngày trong tuần; chỉ commit khi nội dung thay đổi, và Render tự triển khai lại.
  - Kích hoạt job Databricks qua Jobs API sau khi commit, để lớp Gold đọc đúng dữ liệu mà website hiển thị.
  - Bản tin sáng 07:30 xuất bản lên GitHub Pages.
  - Bước quét secret là cổng CI cho repo công khai.

---

## 2. Data Analyst

### English
- Designed a risk workspace that opens with the decisions to make (React + TypeScript, drag-and-drop grid, `/` command bar). It shows real OHLC candlesticks with volume and lets users compare VN-Index, VN30 and HNX-Index against any ticker. Risk teams get one view of **100** tickers, with HOSE/HNX filters:
  - risk tiers (as of 2026-12-25): **A 25 / B 38 / C 18 / D 0 / E 19**
  - **45** automated alerts over the last 10 sessions, including real volume spikes
  - sector rollups and a volatility × liquidity heatmap
- Audited a legacy portfolio module for look-ahead bias and rebuilt it as a strictly causal monthly walk-forward, net of 25 bps costs. Walk-forward Momentum returned a **20.31%** net CAGR (Sharpe **0.56**, max drawdown **−64.18%**) against **6.96%** for the VN-Index. A liquidity audit showed the Low-Beta variant's apparent edge comes from illiquid stocks.
- Built a deterministic 07:30 ICT Morning Market Brief with 7 sections (indices, breadth with ceiling/floor hits, sectors, traded value, unusual price and volume signals, risk alerts). An optional Gemini summary passes through a numeric guard: if any number is not traceable to the data, the brief falls back to the template. In the latest brief (2026-12-22) all **11/11** numbers were verified.
- Reported model evaluation as measured: the 6-factor scorecard reached **2.12x** lift over random, while the simpler volatility-only baseline reached **2.35x**. The trade-off is documented rather than overstated.

### Tiếng Việt
- Thiết kế không gian làm việc mở đầu bằng các quyết định cần xử lý (React + TypeScript, lưới kéo-thả, thanh lệnh `/`). Giao diện có biểu đồ nến OHLC thật kèm khối lượng và cho phép so sánh VN-Index, VN30, HNX-Index với bất kỳ mã nào. Bộ phận rủi ro theo dõi **100** mã trên một màn hình, có bộ lọc HOSE/HNX:
  - phân hạng rủi ro (tại 25/12/2026): **A 25 / B 38 / C 18 / D 0 / E 19**
  - **45** cảnh báo tự động trong 10 phiên gần nhất, gồm cả đột biến khối lượng thật
  - tổng hợp theo ngành và bản đồ nhiệt biến động × thanh khoản
- Rà soát module danh mục cũ để tìm sai lệch look-ahead và xây dựng lại thành walk-forward hàng tháng theo nguyên tắc nhân quả, sau phí 25 bps. Chiến lược Momentum walk-forward đạt CAGR ròng **20,31%** (Sharpe **0,56**, sụt giảm tối đa **−64,18%**), so với **6,96%** của VN-Index. Kiểm toán thanh khoản cho thấy lợi thế bề ngoài của chiến lược Low-Beta đến từ các mã kém thanh khoản.
- Xây dựng bản tin thị trường buổi sáng 07:30 tất định gồm 7 phần (chỉ số, độ rộng kèm số mã trần/sàn, ngành, giá trị giao dịch, tín hiệu giá và khối lượng bất thường, cảnh báo rủi ro). Phần tóm tắt Gemini tùy chọn đi qua bộ kiểm tra số liệu: nếu có con số nào không truy được về dữ liệu, bản tin dùng lại template. Bản tin gần nhất (22/12/2026) xác minh được **11/11** con số.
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
  - Precision by exchange: **6.56%** on HNX, **5.34%** on HOSE.
- Stress-tested a synthetic margin book with exchange-aware floor locks (as of 2026-12-25).
  - The book: **5,000** accounts, **15,073** positions, **3,983.45 bn VND** collateral, **1,870.97 bn VND** in loans, **46.97%** average LTV. Margin call at 70%, force-sell at 85%.
  - 2022–2023 crash replay, using each ticker's real worst 20-session drop (average **−36.5%**): **2,551** accounts were margin-called, **1,605** were force-sold, and the unrecoverable shortfall was **272.39 bn VND**. On a CV say "about 2,500 of 5,000 simulated accounts": the book is rebuilt at each day's prices, and the count ran from 2,489 to 2,551 between 18 and 25 December.
  - A 3-session Real Estate & Financials floor lock (HOSE **−19.6%**, HNX **−27.1%**) produced **49** force-sells and a **6.07 bn VND** shortfall.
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
  - Precision theo sàn: **6,56%** trên HNX, **5,34%** trên HOSE.
- Kiểm tra sức chịu đựng cho danh mục cho vay ký quỹ giả lập, có tính khóa sàn theo biên độ từng sàn (tại 25/12/2026).
  - Danh mục: **5.000** tài khoản, **15.073** vị thế, tài sản đảm bảo **3.983,45 tỷ VND**, dư nợ **1.870,97 tỷ VND**, LTV trung bình **46,97%**. Gọi ký quỹ ở 70%, bán giải chấp ở 85%.
  - Tái hiện giai đoạn sụt giảm 2022–2023 bằng mức giảm 20 phiên tệ nhất thực tế của từng mã (trung bình **−36,5%**): **2.551** tài khoản bị gọi ký quỹ, **1.605** tài khoản bị bán giải chấp, thiếu hụt không thu hồi được là **272,39 tỷ VND**. Khi viết CV nên ghi "khoảng 2.500 trên 5.000 tài khoản mô phỏng": danh mục được dựng lại theo giá mỗi ngày, và con số này dao động từ 2.489 đến 2.551 trong các ngày 18–25/12.
  - Kịch bản khóa sàn 3 phiên nhóm Bất động sản & Tài chính (HOSE **−19,6%**, HNX **−27,1%**) tạo ra **49** tài khoản bị bán giải chấp và thiếu hụt **6,07 tỷ VND**.
- Cung cấp stress engine qua endpoint FastAPI `POST /api/stress-test`, chạy trên toàn bộ danh mục. Giao diện web dùng cùng công thức trên mẫu 400 tài khoản để thanh trượt phản hồi tức thì.

---

## 4. AI Engineer (LLM / RAG / Agents)

Sources: `docs/rag_eval_report.md` (offline retrieval and live agent evaluation), `data/rag/sources.json`, `rag/`.

> **Honesty guardrails:** the corpus texts are the original promulgated versions, not consolidated with later amendments; the citations say so. On the 35-question set, hybrid retrieval (equal-weight RRF) **lost** to pure vector search, so present the choice of vector search as an evaluation-driven decision. The live agent evaluation covers only 10 questions.

### English
- Built a **RAG pipeline over Vietnamese securities regulations**: **10** regulation documents (the Securities Law 54/2019; Circulars 120/121-2020, 96/2020 and 68/2024; margin-trading rules 87/QĐ-UBCK and amendment 1205/QĐ-UBCK; HOSE/HNX trading rules) plus 4 internal methodology documents.
  - **Parsing:** PDF and HTML.
  - **Chunking:** **622** chunks that follow the legal structure (one Điều per chunk, long articles split by khoản) and carry exact citations, such as "87/QĐ-UBCK, Quy chế, Điều 9".
  - **Embedding and search:** `gemini-embedding-001` vectors, served from an in-process **Qdrant** collection inside **FastAPI**.
- Evaluated retrieval offline in CI on **35** labelled VI/EN questions. Dense vectors reached **100% hit@5 / MRR 0.938**, against **74.3% / 0.679** for BM25 and **91.4% / 0.771** for equal-weight RRF hybrid. I chose dense retrieval with a BM25 fallback from this evaluation, and did not tune fusion weights on the test set.
- Built **three AI agent runtimes** sharing the same 7 tools (market, scorecard, top risk, 5,000-account stress test, alerts, Risk Desk, regulation RAG) and numeric anti-hallucination guard:
  - **Custom ReAct** (`rag/agent.py`): native Gemini function calling with step/token budgets, structured JSON logs. Live eval on 10 questions (run 2026-12-06, before the current index): 10/10 guard pass and tool choice, 6/6 regulation questions cited, 2.9 s median.
  - **LangChain / LangGraph ReAct** (`rag/langchain_agent.py`): Pydantic `StructuredTool` wrappers in a LangGraph `StateGraph` + `ToolNode` + `tools_condition` ReAct loop with `ChatGoogleGenerativeAI` (`POST /api/ai/agent`, `engine="langchain"`).
  - **AutoGen 3-Agent Margin Risk Committee** (`rag/autogen_committee.py`): `RoundRobinGroupChat` (`Quant_Risk_Analyst` → `Compliance_Officer` → `Risk_Committee_Chair`) over Gemini's OpenAI-compatible endpoint (`POST /api/ai/committee`).
- Debugged production LLM issues:
  - **Model fallback broke conversations:** Gemini rejected mid-conversation model switches (missing `thought_signature`). Fixed by pinning the model per run and retrying a 429 on the same model.
  - **AutoGen + Gemini OpenAI-compat 400:** Gemini rejected AutoGen's internal `reflect_on_tool_use` turn when `thought_signature` was omitted. Fixed via `reflect_on_tool_use=False`, which also cut LLM calls per committee run from 5 to 3 (40%).
  - **Guard false positive:** an escaped newline in the JSON dump hid a "200%" from the guard. Fixed with value-level number extraction and a regression test.
- Exposed the same tools through an **MCP server** and shipped a **Dockerfile + docker-compose** (API + Qdrant). The whole stack runs on free tiers.
- Built a **grounded daily risk memo** for the margin desk (`risk/desk/memo.py`): 5 fixed Vietnamese sections built only from the session's point-in-time facts, citing regulation passages retrieved from the corpus.
  - A deterministic template writes the memo by default; an optional Gemini draft must pass the same numeric-grounding and citation guards or falls back to the template.
  - Maker edits are restricted to deleting or reordering generated items and adding labelled notes without figures or risk claims, so a human edit cannot change a reported number. A checker approves the memo.
  - Offline evaluation on **6** real sessions. List and disclosure facts are recomputed independently from the committed CSVs; call counts are recounted on the same synthetic book; model scores were withheld on all 6 days. Results: **100%** numeric grounding, **100%** citation precision (cited references are regulation documents), **100%** fact recall, **0** PII leaks, **60%** expected-regulation recall, median build **125 ms** (`docs/rag_eval_report.md`).

### Tiếng Việt
- Xây dựng **pipeline RAG trên văn bản pháp luật chứng khoán Việt Nam**: **10** văn bản (Luật Chứng khoán 54/2019; Thông tư 120/121-2020, 96/2020 và 68/2024; Quy chế ký quỹ 87/QĐ-UBCK và Quyết định sửa đổi 1205/QĐ-UBCK; quy chế giao dịch HOSE/HNX) cùng 4 tài liệu phương pháp nội bộ.
  - **Đọc tài liệu:** PDF và HTML.
  - **Chia đoạn:** **622** đoạn theo cấu trúc pháp lý (mỗi đoạn một Điều, Điều dài thì tách theo khoản), mỗi đoạn có trích dẫn chính xác, ví dụ "87/QĐ-UBCK, Quy chế, Điều 9".
  - **Embedding và tìm kiếm:** vector `gemini-embedding-001`, lưu trên **Qdrant** chạy ngay trong **FastAPI**.
- Đánh giá truy hồi offline trong CI trên **35** câu hỏi Việt/Anh có gán nhãn. Tìm kiếm vector đạt **100% hit@5 / MRR 0,938**, so với **74.3% / 0.679** của BM25 và **91.4% / 0.771** của hybrid RRF trọng số đều. Từ kết quả này, tôi chọn tìm kiếm vector, có BM25 dự phòng, và không tinh chỉnh trọng số trên chính tập đánh giá.
- Xây dựng **ba runtime AI agent** dùng chung 5 tool (scorecard, top rủi ro, stress test 5.000 tài khoản, cảnh báo, tra cứu quy định) và bộ kiểm tra số liệu chống bịa:
  - **Custom ReAct** (`rag/agent.py`): function calling trực tiếp trên Gemini, có giới hạn bước/token, log JSON có cấu trúc. Đánh giá trực tiếp 10 câu (chạy ngày 06/12/2026, trước khi có chỉ mục hiện tại): 10/10 câu qua bộ kiểm tra số liệu và chọn đúng tool, 6/6 câu hỏi về quy định có trích dẫn, độ trễ trung vị 2,9 giây.
  - **LangChain / LangGraph ReAct** (`rag/langchain_agent.py`): bọc 5 tool thành `StructuredTool` (Pydantic) chạy trong vòng lặp ReAct LangGraph (`StateGraph` + `ToolNode` + `tools_condition`) với `ChatGoogleGenerativeAI` (`POST /api/ai/agent`, `engine="langchain"`).
  - **AutoGen 3-Agent Margin Risk Committee** (`rag/autogen_committee.py`): `RoundRobinGroupChat` gồm `Quant_Risk_Analyst` → `Compliance_Officer` → `Risk_Committee_Chair` qua endpoint tương thích OpenAI của Gemini (`POST /api/ai/committee`).
- Xử lý lỗi LLM khi chạy thật:
  - **Đổi model làm hỏng hội thoại:** Gemini từ chối khi đổi model giữa chừng (thiếu `thought_signature`). Đã sửa bằng cách cố định model trong mỗi lượt chạy và thử lại lỗi 429 trên cùng model.
  - **Lỗi HTTP 400 giữa AutoGen và Gemini OpenAI-compat:** Gemini từ chối lượt `reflect_on_tool_use` nội bộ của AutoGen khi thiếu `thought_signature`. Đã sửa bằng `reflect_on_tool_use=False`, đồng thời giảm số lượt gọi LLM mỗi phiên hội đồng từ 5 xuống 3 (40%).
  - **Bộ kiểm tra báo nhầm:** ký tự xuống dòng bị escape trong chuỗi JSON làm bộ kiểm tra không thấy "200%". Đã sửa bằng cách trích số theo từng giá trị, kèm test hồi quy.
- Cung cấp cùng bộ tool qua **MCP server**, kèm **Dockerfile + docker-compose** (API + Qdrant). Toàn bộ chạy trên gói miễn phí.
- Xây dựng **memo rủi ro hằng ngày có kiểm chứng** cho bàn ký quỹ (`risk/desk/memo.py`): 5 phần tiếng Việt cố định, chỉ dựng từ dữ liệu của phiên tại thời điểm đó, trích dẫn các đoạn quy định truy hồi từ corpus.
  - Mặc định memo do template tất định viết; bản nháp Gemini (tùy chọn) phải qua cùng bộ kiểm tra số liệu và trích dẫn, nếu không sẽ quay về template.
  - Người lập (maker) chỉ được xóa hoặc đổi thứ tự các mục hệ thống sinh ra và thêm ghi chú có nhãn, không chứa số liệu hay nhận định rủi ro, nên chỉnh sửa của người không thể làm sai số đã báo cáo. Người kiểm soát (checker) duyệt memo.
  - Đánh giá offline trên **6** phiên thật. Dữ kiện về danh sách và công bố thông tin được tính lại độc lập từ các file CSV đã commit; số tài khoản cần gọi ký quỹ được đếm lại trên cùng sổ cho vay giả lập; điểm mô hình bị giữ lại ở cả 6 ngày. Kết quả: **100%** số liệu có căn cứ, **100%** độ chính xác trích dẫn (tài liệu được trích là văn bản quy định), **100%** độ bao phủ dữ kiện, **0** rò rỉ thông tin cá nhân, **60%** độ bao phủ văn bản quy định kỳ vọng, thời gian dựng trung vị **125 ms** (`docs/rag_eval_report.md`).

---

## 5. Data Scientist (marginability forecast)

Sources: `docs/validation_report.md` section 6, `data/marginability_eval.json`, `data/full_market_audit.json`, `data/margin_ineligible_lists.csv`.

> **Honesty guardrails:** the nested model-selection procedure is slightly below a fixed logistic regression (Macro PR-AUC **0.3000** vs **0.3113**). Present the result as "ML clearly beats rule baselines; the family choice adds little". **7** of 38 primary folds have fewer than 3 positives and are excluded from macro averages, all on HNX. The universe is the **711** currently listed stocks plus **15** verified delisted tickers, so older delisted or UPCoM-migrated names are missing (survivorship); **10** stocks that left before the next list are excluded rather than labelled 0. HOSE list history starts in 2022Q1.

### English
- Built a model forecasting which currently marginable HOSE/HNX stocks the exchanges will **newly add to the next quarterly non-marginable list**.
  - Ground truth comes only from official exchange lists: **4,643** list rows announced 2018-01-05 → 2026-12-02, each with its source URL.
  - Features, each taken only as known at the decision date: full-market OHLCV (**711** tickers, **1,136,609** rows), disclosure events, financial statements by publication date, listing age and the stock's history on past lists.
- Designed a walk-forward evaluation that cannot see future labels.
  - A training row is usable at fold `t` only if its decision date is before `t` **and** its next list was announced by `t`.
  - The model family (logistic regression vs HistGradientBoosting) and HGB hyper-parameters are chosen by a nested chronological split inside each fold's training window.
  - Scale: **38** folds (31 included), **10,645** stock-quarters, **328** positives (base rate **3.08%**).
- Results with a review budget of 20 names per exchange per quarter:
  - Precision@20 **21.29%** (**6.02x** lift over the **3.54%** base rate of the 31 included folds), recall@20 **42.51%**, Macro PR-AUC **0.3000**.
  - Rule baselines: Macro PR-AUC **0.0428** (current tier rule) and **0.0665** (published-rule proxy).
  - The secondary task (which ineligible stocks will be removed) reaches Macro PR-AUC **0.4411** versus **0.2065 / 0.2340** for the rule baselines.
- Shipped logistic regression, chosen by the same nested rule on the latest matured window (Brier score breaks ties), as a **5.0 KB** artifact.
  - Scoring is withheld (not guessed) when the model's training labels were announced after the scoring date, or when its training window is inconsistent.
  - The evaluation report and the model carry a shared training-run id, so the web panel never shows metrics from a different model.

### Tiếng Việt
- Xây dựng mô hình dự báo những mã HOSE/HNX đang được cho vay ký quỹ sẽ bị Sở **đưa vào danh sách không đủ điều kiện ký quỹ kỳ tới**.
  - Nhãn chỉ lấy từ danh sách chính thức của Sở: **4.643** dòng công bố từ 05/01/2018 đến 02/12/2026, mỗi dòng kèm đường dẫn nguồn.
  - Đặc trưng, chỉ lấy dữ liệu đã biết tại ngày quyết định: OHLCV toàn thị trường (**711** mã, **1.136.609** dòng), sự kiện công bố thông tin, báo cáo tài chính theo ngày công bố, tuổi niêm yết và lịch sử của mã trên các danh sách trước.
- Thiết kế đánh giá walk-forward không thể nhìn thấy nhãn tương lai.
  - Một dòng huấn luyện chỉ được dùng ở fold `t` nếu ngày quyết định trước `t` **và** danh sách kỳ sau đã công bố trước hoặc đúng `t`.
  - Họ mô hình (hồi quy logistic hay HistGradientBoosting) và siêu tham số HGB được chọn bằng một phép chia theo thời gian lồng bên trong cửa sổ huấn luyện của từng fold.
  - Quy mô: **38** fold (31 fold được tính), **10.645** cặp mã-quý, **328** mẫu dương (tỷ lệ gốc **3,08%**).
- Kết quả với ngân sách rà soát 20 mã mỗi sàn mỗi quý:
  - Precision@20 **21,29%** (gấp **6,02** lần tỷ lệ gốc **3,54%** của 31 fold được tính), recall@20 **42,51%**, Macro PR-AUC **0,3000**.
  - Các baseline theo luật: Macro PR-AUC **0,0428** (quy tắc phân hạng hiện tại) và **0,0665** (mô phỏng tiêu chí công bố).
  - Bài toán phụ (mã nào sẽ được đưa ra khỏi danh sách) đạt Macro PR-AUC **0,4411**, so với **0,2065 / 0,2340** của các baseline theo luật.
- Triển khai hồi quy logistic, được chọn theo đúng quy tắc lồng nhau trên cửa sổ dữ liệu mới nhất đã đủ nhãn (điểm Brier quyết định khi kết quả sát nhau), thành file mô hình **5,0 KB**.
  - Hệ thống không chấm điểm (thay vì đoán) khi nhãn huấn luyện của mô hình được công bố sau ngày chấm, hoặc khi cửa sổ huấn luyện không nhất quán.
  - Báo cáo đánh giá và mô hình dùng chung một mã lượt huấn luyện, nên giao diện không bao giờ hiển thị số liệu của một mô hình khác.

---

## 6. Backend Engineer (maker/checker risk desk)

Sources: `supabase/migrations/2026121*.sql` and `2026122*.sql`, `api/desk_routes.py`, `api/desk_auth.py`, `docs/desk_workflow.md`, `config/desk_workflow.yml`.

> **Honesty guardrails:** the account book behind the call list is **synthetic** (same generator as the stress test). The desk is a working demo with a public sandbox, not a system used by a real securities firm. The export format is the project's own documented schema; no vendor core-system format is claimed.

### English
- Built a daily **margin-list risk desk** on Supabase Postgres and FastAPI.
  - Each evening the pipeline proposes `remove` / `cut ratio` / `restore` per ticker from model probability, tier rules and disclosures.
  - For a ticker on the latest official list the proposal is 0% and a positive ratio cannot be approved; the call list keeps the current policy's ratio until the batch is approved.
  - The account early-warning call list uses the current policy: the bootstrap v1 at first, then the latest checker-approved version, never a pending draft.
- Implemented a **maker → checker** workflow in **19** tables and **32** `desk_*` SQL functions across 7 migrations.
  - Row-level security is on for every table, and state changes go only through `SECURITY DEFINER` functions owned by a dedicated role.
  - Every mutation carries an idempotency key; edits of existing records (decisions, batch review, memo edits) also carry an expected revision, and a stale write is rejected with 409 instead of overwriting.
  - Every transition writes to an append-only audit log.
  - Approved policy changes export as CSV + JSON with a SHA-256 checksum.
- Made the public demo safe: visitors act inside a sandbox workspace rebuilt nightly from the system's state, with per-user rate limits enforced in Postgres. The system workspace is never writable from the browser.
- Applied and verified the migrations on the live Supabase project, and tested the SQL on PostgreSQL 16 in CI. The suite has **1144** Python tests (508 for the desk) and **35** Playwright tests.

### Tiếng Việt
- Xây dựng **bàn rủi ro danh mục ký quỹ** hằng ngày trên Supabase Postgres và FastAPI.
  - Mỗi tối pipeline đề xuất `loại bỏ` / `hạ tỷ lệ` / `khôi phục` cho từng mã, dựa trên xác suất mô hình, quy tắc phân hạng và thông tin công bố.
  - Với mã nằm trong danh sách chính thức mới nhất của Sở, đề xuất luôn là 0% và không thể duyệt tỷ lệ dương; danh sách gọi ký quỹ vẫn dùng tỷ lệ của chính sách hiện hành cho tới khi batch được duyệt.
  - Danh sách tài khoản cần gọi ký quỹ dùng chính sách hiện hành: ban đầu là bản khởi tạo v1, sau đó là phiên bản checker duyệt gần nhất, không bao giờ là bản nháp.
- Triển khai quy trình **maker → checker** với **19** bảng và **32** hàm SQL `desk_*` qua 7 migration.
  - Bật bảo mật theo dòng (RLS) cho mọi bảng; mọi thay đổi trạng thái chỉ đi qua các hàm `SECURITY DEFINER` thuộc một role riêng.
  - Mỗi thao tác ghi đều có khóa idempotency; các thao tác sửa bản ghi đã có (quyết định, duyệt batch, sửa memo) còn kèm số revision kỳ vọng, và thao tác dựa trên dữ liệu cũ bị từ chối (409) thay vì ghi đè.
  - Mọi chuyển trạng thái được ghi vào nhật ký kiểm toán chỉ-thêm.
  - Thay đổi chính sách đã duyệt được xuất ra CSV + JSON kèm checksum SHA-256.
- Bảo đảm bản demo công khai an toàn: khách thao tác trong một workspace sandbox được dựng lại mỗi đêm từ trạng thái hệ thống, có giới hạn tần suất theo người dùng ngay trong Postgres. Workspace hệ thống không bao giờ ghi được từ trình duyệt.
- Áp dụng và kiểm tra các migration trên project Supabase thật; SQL được kiểm thử trên PostgreSQL 16 trong CI. Bộ kiểm thử gồm **1144** test Python (508 test cho bàn rủi ro) và **35** test Playwright.

# Key figures before the redesign

Captured 2026-12-23 from commit `7aa626e`, run locally with the live API as a read-only visitor.

- Bundle: as of 2026-12-22, `data_mode: ohlcv_live`, build `gha-51115333375`, 100 tickers (HOSE 70, HNX 30), shown as fresh.
- Risk Desk: live API, policy v2, proposals as of 2026-12-21. This data changes daily and cannot be reproduced later.
- All non-GET requests were blocked during capture, so Stress Test shows its browser engine and the bundle presets, not the server engine.
- Demo passwords printed on the Risk Desk page are replaced with "(hidden)" in the images and text.
- `screen-text-1440.json` holds the full text of each screen at 1440px, for comparing after the redesign with the same bundle.

| Screen | Figures |
|---|---|
| Today's Risk | VN-Index 1,619.59 (+0.06%); VN30 1,712.07 (+0.18%); HNX-Index 244.24 (+2.33%); VN100 Equal-Wt 349.29 (+0.22%); 44 up, 38 down, 18 flat; ceiling 3, floor 0; average risk 50.5; tiers A 25, B 39, C 17, D 0, E 19; "40 active" alerts; brief says "5 Risk Alerts"; broker loans 183.04T VND (2026Q3, 16/16) |
| Scorecard | 100 of 100; top L14 87.8 (E, 0%), DVM 87.3, HGM 85.0 |
| Alerts | 40 over 5 sessions (16 to 22 Dec), 16 tickers; critical 1, high 22, medium 17; 7 dated 22 Dec: DXP, VIX, BID downgrades, L14 score, FTS, BSI, PVI volume |
| Stress Test | 5,000 accounts, collateral 3,988.4B, loans 1,871.9B, average LTV 46.9%; calls / force-sell / shortfall: market -10% 758 / 0 / 0.00B; floor lock 950 / 55 / 6.52B; 2022-2023 replay 2,544 / 1,543 / 254.39B |
| Loan Book Upload | No figures until a file is uploaded |
| Risk Desk | 711 proposals: 709 no change, 2 cuts (FIT and DCL, 30% to 20%); 3 approved (PTI, PSW, PGD); 1 batch, approved |
| Call List | Recomputing for policy v2 (HTTP 202), no rows |
| Desk Audit | 9 events, 2 policies, 0 exports |
| Risk Memo | See text file |
| Marginability | Top 50 listed; FIT 62.2%, DCL 62.0%; base rate 3.08% |
| Morning Brief | 5 issues; 22 Dec: VN-Index +0.06%, breadth 44/38, 5 risk alerts |
| Validation | Scorecard precision 6.15%, recall 21.33%, 48 of 225 caught; volatility only 6.79%, 23.56%, 53; random 2.91%, 10.09%, 23 |
| Pipeline | 5 steps, 100.0% success, 177,833 rows, 129 quarantined, 127 repaired |
| AI Risk Analyst | As of 2026-12-22, 100 tickers in scope |
| Ticker detail, DXP | Close 11.50, score 55.7, tier E (was B), margin 0%, ADTV 2.2B, 11.61 days to liquidate; contributions 10.6, 21.0, 12.3, 8.4, 1.0, 2.4 |

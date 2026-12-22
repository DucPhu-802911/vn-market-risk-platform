# Product

<!-- impeccable:product-schema 1 -->

Source: the owner's redesign brief (2026-12), the repository, and the running app. Items marked *(inferred)* were not stated by the owner and need confirming.

## Platform

web

## Users

- **Primary: risk officer at a securities company.** Opens the app between 7:30 and 9:00 on a large screen and must decide which tickers to reduce or stop margin lending on today.
- **Second: head of risk.** Approves or rejects proposals and must be able to explain each decision to an auditor.
- **Special viewer: recruiter.** Opens the public demo for about two minutes and may not know the stock market.

## Product Purpose

A working screen for the risk department of a Vietnamese securities company. It scores 100 HOSE and HNX tickers after each close, suggests a margin ratio per ticker, tests a simulated loan book, and takes ratio changes through a maker and checker workflow. It succeeds when someone who has never seen Today's Risk can say within five seconds which tickers need action.

## Positioning

Every suggested ratio comes with the factors behind it and point-in-time back-testing, including where the scorecard loses to a simpler method.

## Operating Context

- Data is end of day. The morning screen shows the previous close.
- Two ratio sources exist and can differ: the scorecard ranks the 100 tickers in the bundle; the Risk Desk ranks the full HOSE and HNX market and holds the approved policy.
- The Risk Desk reads a live API on free hosting that can be asleep. Everything else loads from a static bundle.
- Command bar on `/` or Ctrl+K, function codes, a draggable panel grid, light and dark themes.

## Capabilities and Constraints

- React, Vite, lightweight-charts and react-grid-layout stay. No large UI library without asking. Keep the TradingView attribution.
- The redesign changes `web/` only: no change to calculations, API, database, figures or rounding.
- The maker cannot approve their own proposal, and an override needs a reason.
- Playwright hooks stay: `.topbar`, `.sidebar button[title="Risk Desk [DESK]"]`, `data-panel-id` of `proposals`, `calls`, `audit`.
- The interface stays in English in this round.
- Terms: tier A to E, risk score 0 to 100, margin ratio 50, 40, 30, 20 or 0%.
- Undecided: which ratio source leads Today's Risk when scorecard and desk policy disagree.

## Brand Commitments

- Name: VN Market Risk.
- Should feel precise, focused and professional, dense but ordered.
- Must not feel like a wall of spreadsheets, a glossy landing page, or a copy of Koyfin or Bloomberg.

## Evidence on Hand

- `web/public/data/dashboard_bundle.json` and `web/public/data/tickers/`: real market data.
- `docs/validation_report.md`: back-test results. The scorecard caught 48 bad events and volatility alone caught 53.
- The loan book is simulated. There are no customers, testimonials or real loan data; do not imply any.

## Product Principles

1. Today's decision comes first; market context comes after it.
2. Every figure shows its date, and simulated data says so.
3. Unfavourable results stay visible.
4. A suggestion is never shown as an approved change.
5. A term a newcomer would not know is explained where it appears.

## Accessibility & Inclusion

WCAG AA contrast in both themes, full keyboard use, no text under 12px (chart axis labels 11px), and tiers always carry their letter. At 390px, today's actions, alerts and a ticker's detail must be readable.

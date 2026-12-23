# Design system

React, no UI library. The look comes from `docs/ui-proposals/chosen/`; Today's Risk (`src/views/TodayRiskView.tsx`) is the reference for how the parts go together.

## Styles

| File | Holds |
|---|---|
| `src/styles/tokens.css` | Every colour, type size, space and radius, light and dark. The only file with hex values. |
| `src/styles/ui.css` | Shared components. |
| `src/styles/shell.css` | Rail, top bar, bottom bar, search palette. |
| `src/styles/screens/<screen>.css` | One file per screen, plus `common` for the page stack, panel pairs, filter row and grouped tables. |
| `src/styles/koyfin.css` | Classes the desk screens still use. Remove a block when its last user goes. |

**Tokens**
- Surfaces `--bg --surface --surface-2 --surface-3 --surface-hover --surface-selected`, lines `--line --line-soft --line-strong`, text `--ink --ink-2 --ink-3`.
- `--accent*` is for actions, selection and focus only. `--accent-text` is for links.
- Three separate meanings: `--up`/`--down` price direction, `--tier-a` to `--tier-e` risk level, `--ok/warn/danger/info/neutral-{bg,ink,line}` status.
- `--change` marks a lowered ratio.
- Charts: `--series-1` to `-6` (with `-bg` for labels), `--candle-up/down`, `--chart-*`.
- Type is Reddit Sans, self-hosted (OFL, `src/assets/fonts`): `--fs-page --fs-lead --fs-title --fs-strong --fs-data --fs-small --fs-note --fs-min`. Sizes drop one step at 1500px and again below 900px.
- Old names (`--panel-bg`, `--text-muted`, `--font-mono`) are aliases for old screens. Do not use them in new code.

## Components (`src/components/ui`, import from `../components/ui`)

| Component | Use |
|---|---|
| `PageHeader` | First thing on a screen: `title`, `crumbs`, `actions`. Replaces the plain title the shell adds. |
| `Panel` | Box with title, `info`, `meta`, `actions`, `footer`, maximise. `level="primary"` once per screen, `supporting` for the rest. `pad` for text, none for tables. |
| `Tabs` | Views of one thing. Give the content `role="tabpanel"` and `id="<id>-panel"`. |
| `Segmented` | Short choice that filters or rescales what is below. `block` fills the width. |
| `Table`, `rowAction()` | Table; cells `num` or `mid`. Spread `rowAction(open, label, selected)` on a clickable `<tr>`. |
| `StatusLabel` | State in words, `tone` ok, warn, danger, info or neutral. |
| `TierBadge` | Risk level A to E, size `s`, `m`, `l`. |
| `RatioChange` | `30% → 20%`. |
| `Button`, `IconButton` | `primary` once per panel, `secondary`, `danger`, `ghost`, `link`; `busy`. An `IconButton` needs `label`. |
| `Field` + `Input`, `Textarea`, `Select`, `SearchInput` | `Field` ties label, hint and error to the control. |
| `Choice`, `Slider` | Radio or checkbox with label; range with its value shown. |
| `InfoTip`, `Term` | (i) next to a title; a word with a one-sentence meaning. |
| `Drawer` | Side panel. `modal={false}` keeps the page usable, for reviewing a row beside its table. |
| `Menu`, `MenuItem` | Pop-up list of actions. |
| `Notice` | One-line message above content: stale data, failed refresh. |
| `StateBlock` | Panel without data: `empty`, `waiting` (server asleep or HTTP 202), `error` with `onRetry`. |
| `Skeleton` | First load of a table. |
| `Bar`, `SplitBar`, `StatStrip`, `Swatch` | One value on a track (`max` required), parts of a whole, line of figures, chart key. |
| `TradingViewCredit` | Required next to every chart that uses `chartOptions()`. |

**Helpers**
- `utils/chartTheme.ts`: `chartOptions()`, `candleOptions()`, `seriesColor(i)` for the canvas, `seriesVar(i)` for HTML. Apply again when the theme changes.
- `utils/display.ts`: dates, true minus sign, plurals. `utils/useMediaQuery.ts`: `PHONE`, below 900px.
- `components/DataStatus.tsx`: `useTopBarStatus('Live API')` changes the top bar label while a screen is open. Stale data always wins.
- `utils/deskOverview.ts`: read-only summary of proposals. Call `markDeskOverviewDirty()` after a desk write.
- `components/GridPanel.tsx`: `Panel` for the old Risk Desk grid.

Also use `components/StaleNotice` at the top of a screen whose prices may be old, and `utils/route.ts` (`navigate`, `useQueryParam`) so that
screens, tickers and filters keep their address. Charts read `utils/chartTheme.ts`.

## Rules

1. Every number, date and label comes from the bundle or the API. Keep the rounding.
2. Source mode, stale and synthetic labels, and the TradingView credit stay visible.
3. A tier always shows its letter. Colour never carries a meaning alone. A rising risk score is never green.
4. Bars that are compared share one `max`, and the panel's `info` says what it is.
5. Data at 13px or more, other text 12px or more. Contrast AA in both themes. No capitals with letter spacing.
6. Function codes (`DESK`, `SCR`) appear in tooltips and the palette only.
7. No hex in `.tsx`, and no inline `style` except for values computed from data.
8. Below 900px, use a list or stacked rows, not a table that scrolls sideways.
9. Tests rely on `.topbar`, `.sidebar button[title="Risk Desk [DESK]"]` and `data-panel-id`. Keep them.

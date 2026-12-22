"""Builds the two static Today's Risk mocks from web/public/data/dashboard_bundle.json.

Run from anywhere: python docs/ui-proposals/build_mocks.py
No number is typed by hand except DESK, read once from the public read-only desk API (see its note).
"""
import html, json, pathlib, re
from decimal import Decimal, ROUND_HALF_UP

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
B = json.loads((ROOT / "web/public/data/dashboard_bundle.json").read_text(encoding="utf8"))
M, SC, AL = B["meta"], B["scorecard"], B["alerts"]
ROW = {r["ticker"]: r for r in SC}
LOAN = {r["ticker"]: r for r in B["stress_test"]["loan_book_by_ticker"]}
RATIO = {"A": 50, "B": 40, "C": 30, "D": 20, "E": 0}
for r in SC:
    assert RATIO[r["risk_tier"]] == r["suggested_margin_ratio"], r["ticker"]

# Ratio in the approved desk policy: GET /api/desk/workspaces/{id}/proposals, read 2026-12-23, as_of 2026-12-21.
DESK = {"DXP": 0, "VIX": 50, "BID": 50}
DESK_NOTE = "policy v2, data of 21 Dec"
# All three proposals there have action "no_change", so VIX and BID stay at 50% unless a maker overrides.

e = html.escape
def fx(x, d=1):  # same rounding as JavaScript toFixed, which the app uses
    return str(Decimal(float(x)).quantize(Decimal(1).scaleb(-d), ROUND_HALF_UP))
def bn(x):  # same rounding as the app's traded-value text ("ADTV 2.2B")
    return str(Decimal(str(x)).quantize(Decimal("0.1"), ROUND_HALF_UP))
def nth(n):
    n = int(n); return f"{n}{'th' if 10 <= n % 100 <= 20 else {1:'st',2:'nd',3:'rd'}.get(n % 10,'th')}"
sessions = [p["time"] for p in B["price_series"]["VNINDEX"]]
PREV = sessions[-6]
MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
def day(s, y=False):
    a = s.split("-"); return f"{int(a[2])} {MON[int(a[1])-1]}" + (f" {a[0]}" if y else "")

cuts, raises = [], []
for r in SC:
    old, new = RATIO[r["prev_tier_5d"]], r["suggested_margin_ratio"]
    if new < old: cuts.append((r, old, new))
    if new > old: raises.append((r, old, new))
cuts.sort(key=lambda c: (c[2], -(c[1] - c[2]), -c[0]["risk_score"]))
raises.sort(key=lambda c: -(c[2] - c[1]))
today = [a for a in AL if a["date"] == M["as_of_date"]]
dg = {a["ticker"]: a for a in today if a["alert_type"] == "TIER_DOWNGRADE"}
assert {c[0]["ticker"] for c in cuts} == set(dg)
for r, old, new in cuts:
    assert re.search(rf"{old}% -> {new}%", dg[r["ticker"]]["title"])
stop = [c for c in cuts if c[2] == 0]; reduce_ = [c for c in cuts if c[2] > 0]
held = sorted([r for r in SC if r["suggested_margin_ratio"] == 0 and r["prev_tier_5d"] == "E"], key=lambda r: -r["risk_score"])
other = [a for a in today if a["alert_type"] != "TIER_DOWNGRADE"]
flag = {t: sorted({a["date"] for a in AL if a["ticker"] == t and a["alert_type"] == "TIER_DOWNGRADE"}) for t in dg}
alert_days = sorted({a["date"] for a in AL})

def g(x): return f"{x:.2f}".rstrip("0").rstrip(".") if x != int(x) else f"{x:.1f}"
def pct(x, d=2):
    c = "up" if x > 0 else "down" if x < 0 else "flat"
    return f'<span class="n {c}">{"+" if x > 0 else "−" if x < 0 else ""}{abs(x):.{d}f}%</span>'
def tier(t): return f'<span class="tier t{t}" title="Risk tier {t}: suggested margin ratio {RATIO[t]}%">{t}</span>'
def tip(word, text): return f'<span class="tip" tabindex="0">{word}<span role="tooltip">{e(text)}</span></span>'
TIPS = {
  "score": "0 to 100, higher is riskier. Built from six factors: volatility, trading value, price impact, floor-price days, drawdown and beta.",
  "ratio": "Share of a stock's value the broker is willing to lend against. 0% means no margin lending.",
  "tier": "A is safest, E is riskiest. Each tier has one suggested margin ratio: A 50%, B 40%, C 30%, D 20%, E 0%.",
  "desk": "The ratio in the last policy approved on the Risk Desk. It ranks the full HOSE and HNX market, not only these 100 tickers, so it can differ from the scorecard.",
  "sim": "A generated book of 5,000 accounts, not real customers. It never holds tickers that are at 0%.",
}
def why(r):
    t = r["ticker"]; a = dg[t]
    if r["risk_tier"] == "E" and r["risk_score"] <= 85:
        return (f"Too thinly traded: {bn(r['adtv_20d_bn_vnd'])} bn VND a day, below the minimum for margin lending.",
                f"The risk score did not cause this. It fell from {g(r['prev_risk_score_5d'])} to {g(r['risk_score'])}, which on its own is still tier {r['prev_tier_5d']}.")
    k = max(("vol_20d", "beta_120d", "max_drawdown_250d", "adtv_20d_inv", "amihud_20d"), key=lambda k: r["pct_ranks"][k])
    nm = {"beta_120d": f"beta {r['beta_120d']}", "vol_20d": f"volatility {r['vol_20d']:.1f}%", "max_drawdown_250d": f"drawdown {fx(abs(r['max_drawdown_250d']))}%"}[k]
    return (f"Risk score rose from {g(r['prev_risk_score_5d'])} to {g(r['risk_score'])}. Tier {r['prev_tier_5d']} ends at {a['threshold']:.0f}.",
            f"Its highest-ranked factor is {nm}, {nth(r['pct_ranks'][k])} percentile among the 100 tickers.")
def since(t):
    d = flag[t]
    return f"Flagged {len(d)} of last {len(alert_days)} sessions"
def alert_text(a):
    if a["alert_type"] == "VOLUME_SPIKE": return f"Volume {a['value']:.1f}× its 20-day average"
    if a["alert_type"] == "SCORE_SPIKE_5D": return f"Risk score up {a['value']:.1f} points in 5 sessions, now {fx(ROW[a['ticker']]['risk_score'])}"
    return a["title"]

# ---------- shared blocks ----------
NAV = [("Monitor", [("RISK", "Today's Risk"), ("SCR", "Risk Scorecard"), ("ALRT", "Risk Alerts"), ("MLST", "Marginability")]),
       ("Simulate", [("STRS", "Stress Test"), ("BOOK", "Loan Book Upload")]),
       ("Approve", [("DESK", "Risk Desk"), ("CALL", "Call List"), ("MEMO", "Risk Memo"), ("AUDIT", "Desk Audit")]),
       ("System", [("BRF", "Morning Brief"), ("VAL", "Validation"), ("PIPE", "Pipeline Health"), ("AI", "AI Risk Analyst")])]
def nav():
    o = ""
    for grp, items in NAV:
        o += f'<div class="navgrp"><h2>{grp}</h2>'
        for c, l in items:
            cnt = f'<span class="cnt" title="{len(today)} alerts dated {day(M["as_of_date"])}">{len(today)} today</span>' if c == "ALRT" else ""
            cur = ' aria-current="page"' if c == "RISK" else ""
            o += f'<button type="button" title="{l} [{c}]"{cur}><span>{l}</span>{cnt}</button>'
        o += "</div>"
    return o + '<div class="navgrp look"><h2>Look up a ticker</h2><button type="button" class="pick"><span>SHS, tier B, score 48</span><svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.5"><path d="m2.5 4.5 3.5 3.5 3.5-3.5"/></svg></button></div>'
ICON = lambda d: f'<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{d}</svg>'
def topbar():
    return f'''<header class="topbar"><button type="button" class="ib menu" aria-label="Open menu">{ICON('<path d="M2 4h12M2 8h12M2 12h12"/>')}</button>
<strong class="brand">VN Market Risk</strong>
<button type="button" class="search">{ICON('<circle cx="7" cy="7" r="4.2"/><path d="m10.2 10.2 3.3 3.3"/>')}<span>Find a ticker, sector or screen</span><kbd>/</kbd></button>
<div class="fresh" title="{e(M['data_mode_note'])}"><b>Close of {day(M['as_of_date'], True)}</b><span class="ok">Up to date</span><span class="mode">Live OHLCV</span><span class="uni">{M['total_tickers']} tickers, HOSE and HNX</span></div>
<div class="tools"><button type="button" class="ib">{ICON('<rect x="2" y="2.5" width="12" height="11" rx="1"/><path d="M8 2.5v11M2 8h6"/>')}<span>Layout</span></button><button type="button" class="ib" id="theme">{ICON('<path d="M13 9.6A5.6 5.6 0 0 1 6.4 3 5.6 5.6 0 1 0 13 9.6Z"/>')}<span>Theme</span></button></div></header>'''

def indices():
    o = '<table><thead><tr><th>Index</th><th class="r">Close</th><th class="r">1 day</th><th class="r">5 days</th><th class="r">Year to date</th></tr></thead><tbody>'
    for i in B["market_overview"]["indices"]:
        o += f'<tr><td>{e(i["name"])}</td><td class="r n">{i["close"]:,.2f}</td><td class="r">{pct(i["change_1d_pct"])}</td><td class="r">{pct(i["change_5d_pct"])}</td><td class="r">{pct(i["change_ytd_pct"])}</td></tr>'
    b = B["market_overview"]["breadth"]
    return o + f'</tbody></table><p class="foot"><span class="n">{b["advances"]}</span> tickers up, <span class="n">{b["declines"]}</span> down, <span class="n">{b["unchanged"]}</span> unchanged. <span class="n">{b["ceiling_count"]}</span> closed at the ceiling price, <span class="n">{b["floor_count"]}</span> at the floor.</p>'
def sectors(n=9):
    o = '<table><thead><tr><th>Sector</th><th class="r">Tickers</th><th class="r">1 day</th><th class="r">5 days</th><th class="r">Avg score</th><th>Riskiest</th></tr></thead><tbody>'
    for s in B["sectors"][:n]:
        o += f'<tr><td>{e(s["sector"])}</td><td class="r n">{s["ticker_count"]}</td><td class="r">{pct(s["change_1d_pct"])}</td><td class="r">{pct(s["change_5d_pct"])}</td><td class="r n">{fx(s["avg_risk_score"])}</td><td><a href="#">{s["top_risk_ticker"]}</a></td></tr>'
    return o + "</tbody></table>"
SCN = {"market_shock_10": ("Whole market falls 10%", "over 3 sessions"), "re_fin_floor_lock": ("Real estate and financials locked at floor", "3 sessions with no buyers"), "vn_crash_2022_2023": ("2022–2023 crash replayed", "each ticker's worst 20 sessions")}
def stress():
    o = '<table><thead><tr><th>Scenario</th><th class="r">Margin calls</th><th class="r">Forced sales</th><th class="r">Loss, bn VND</th></tr></thead><tbody>'
    for s in B["stress_test"]["scenarios"]:
        a, b = SCN[s["id"]]
        o += f'<tr><td>{a}<small>{b}</small></td><td class="r n">{s["accounts_called"]:,}</td><td class="r n">{s["accounts_force_sell"]:,}</td><td class="r n">{s["shortfall_bn_vnd"]:,.2f}</td></tr>'
    k = B["stress_test"]["book_summary"]
    return o + f'</tbody></table><p class="foot">Simulated book: {k["total_accounts"]:,} accounts, {k["total_loan_bn_vnd"]:,.1f} bn VND lent, average loan-to-value {k["avg_ltv_pct"]:.1f}%.</p>'
def raise_table():
    o = '<table><thead><tr><th>Ticker</th><th>Tier</th><th class="r">Ratio</th><th>Check first</th></tr></thead><tbody>'
    for r, old, new in raises:
        d = r["risk_score"] - r["prev_risk_score_5d"]
        note = f"Score {'rose' if d > 0 else 'fell'} {g(r['prev_risk_score_5d'])} to {g(r['risk_score'])}"
        o += f'<tr><td><a href="#">{r["ticker"]}</a></td><td class="nw">{tier(r["prev_tier_5d"])} → {tier(r["risk_tier"])}</td><td class="r n nw">{old}% → {new}%</td><td>{note}</td></tr>'
    return o + "</tbody></table>"
def others():
    o = '<table><thead><tr><th>Ticker</th><th>What happened</th><th class="r">Ratio now</th></tr></thead><tbody>'
    for a in other:
        o += f'<tr><td><a href="#">{a["ticker"]}</a></td><td>{alert_text(a)}</td><td class="r n">{ROW[a["ticker"]]["suggested_margin_ratio"]}%</td></tr>'
    return o + "</tbody></table>"
MORE_BRIEF = B["briefs"][0]["headline"].split(" | ")
hm = max((c for c in B["factor_heatmap"]["cells"] if c["count"]), key=lambda c: c["avg_risk_score"])
BD = B["broker_margin_debt"]
def more(chart):
    rows = [("Morning brief", f"{MORE_BRIEF[0]}, breadth {MORE_BRIEF[1].split()[1]}. The brief lists the first 5 of today's {len(today)} alerts."),
            ("Volatility and liquidity map", f"Riskiest group: high volatility, low liquidity. {hm['count']} tickers, average score {hm['avg_risk_score']:.0f}."),
            ("Loans at listed brokers", f"{BD['latest_total_tn_vnd']} tn VND in {BD['latest_quarter']}, {BD['reported_label']}. Field “Các khoản cho vay”, margin plus advances.")]
    if chart: rows.insert(0, ("Performance chart", "Compare indices and tickers over 1 month to 5 years. Charts by TradingView."))
    return '<section class="more" aria-label="Closed panels">' + "".join(f'<details><summary><b>{a}</b><span>{b}</span></summary><p>Opens in place in the real app, and can be pinned back to the page from Layout.</p></details>' for a, b in rows) + "</section>"
v = {s["model"].split(":")[0]: s for s in B["validation"]["summary"]}
s0, s1 = B["validation"]["summary"][0], B["validation"]["summary"][1]
HONEST = f'The scorecard is a screening aid. In back-testing it caught {s0["bad_events_caught"]} bad events; ranking by volatility alone caught {s1["bad_events_caught"]}. <a href="#">See Validation</a>'
def path(vals, w, h, lo, hi): return "M" + "L".join(f"{i*w/(len(vals)-1):.1f},{h-(x-lo)/(hi-lo)*h:.1f}" for i, x in enumerate(vals))

def page(name, css, font, body, js=""):
    return f'''<!doctype html><html lang="en" data-theme="{'light' if name=='a' else 'dark'}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Today's Risk, direction {name.upper()}</title>
<link rel="stylesheet" href="../fonts/{font}.css"><style>{(HERE/'base.css').read_text(encoding='utf8')}{css}</style></head><body>{topbar()}<div class="shell"><nav class="sidebar" aria-label="Screens">{nav()}</nav><main>{body}</main></div>
<script>const q=new URLSearchParams(location.search).get('theme');if(q)document.documentElement.dataset.theme=q;document.getElementById('theme').onclick=()=>{{const d=document.documentElement;d.dataset.theme=d.dataset.theme==='dark'?'light':'dark'}};{js}</script></body></html>'''

names = lambda cs: (", ".join(c[0]["ticker"] for c in cs[:-1]) + " and " if len(cs) > 1 else "") + cs[-1][0]["ticker"]
CMP = f"Scorecard at the close of {day(M['as_of_date'])}, compared with 5 sessions earlier ({day(PREV)})."

# ---------- A: decision sheet ----------
def a_rows():
    o = ""
    for r, old, new in cuts:
        t = r["ticker"]; l = LOAN[t]; w1, w2 = why(r)
        loan = f'<b class="n">{l["loan_bn_vnd"]:.2f} bn VND</b><small>{l["accounts_holding"]} simulated accounts</small>' if l["accounts_holding"] else "<b>None</b><small>0% tickers are not in the simulated book</small>"
        same = DESK[t] == new
        o += f'''<tr><td class="act"><b class="{'stop' if new==0 else ''}">{'Stop lending' if new==0 else 'Reduce'}</b><small>{since(t)}</small></td>
<td class="tk"><a href="#">{t}</a><small>{e(r["company_name"].replace("Bank for Investment and Development of Vietnam","BIDV"))}, {r["exchange"]}</small></td>
<td class="ratio"><span class="n"><s>{old}%</s> → <b>{new}%</b></span></td><td class="trs">{tier(r["prev_tier_5d"])} → {tier(r["risk_tier"])}</td>
<td class="why"><span>{w1}</span><small>{w2}</small></td><td class="ln" data-l="Loans on it">{loan}</td><td class="dk" data-l="Desk policy"><b class="n">{DESK[t]}%</b><small>{'Already at 0%' if same else 'No change proposed'}</small></td></tr>'''
    return o
def idx_chart():
    ps = B["price_series"]; n = 250; W, H = 560, 170
    ser = [(c, [100*(p["value"]/ps[c][-n]["value"]-1) for p in ps[c][-n:]]) for c in ("VNINDEX", "HNXINDEX")]
    lo = min(min(s) for _, s in ser) - 2; hi = max(max(s) for _, s in ser) + 2
    y = lambda x: H - (x-lo)/(hi-lo)*H
    grid = "".join(f'<line x1="0" x2="{W}" y1="{y(t):.1f}" y2="{y(t):.1f}" class="{"zero" if t==0 else "grid"}"/><text x="{W+6}" y="{y(t)+4:.1f}">{"+" if t>0 else "−" if t<0 else ""}{abs(t)}%</text>' for t in range(-40, 80, 20) if lo < t < hi)
    dates = [p["time"] for p in ps["VNINDEX"][-n:]]
    xs = "".join(f'<text x="{i*W/(n-1):.0f}" y="{H+18}">{MON[int(d[5:7])-1]}</text>' for i, d in enumerate(dates) if i and d[5:7] != dates[i-1][5:7] and int(d[5:7]) % 2 == 1 and i < n-12)
    lines = "".join(f'<path d="{path(s, W, H, lo, hi)}" class="s{i}"/>' for i, (_, s) in enumerate(ser))
    leg = "".join(f'<span><i class="k{i}"></i>{ {"VNINDEX":"VN-Index","HNXINDEX":"HNX-Index"}[c]} {pct(s[-1])}</span>' for i, (c, s) in enumerate(ser))
    return f'<div class="legend">{leg}<span class="mut">last {n} sessions</span></div><svg class="chart" viewBox="0 -4 {W+44} {H+28}" role="img" aria-label="VN-Index and HNX-Index change over {n} sessions">{grid}{lines}{xs}</svg><p class="foot">Charts by TradingView</p>'
bodyA = f'''<section class="sheet" data-panel-id="today_actions"><header><h1>Lower the margin ratio on {len(cuts)} tickers today: <span>{"stop lending on "+names(stop) if stop else ""}, reduce {names(reduce_)}</span></h1><p>{CMP} {len(SC)-len(cuts)-len(raises)} of {len(SC)} tickers did not change.</p></header>
<table class="dec"><thead><tr><th>Action</th><th>Ticker</th><th>{tip("Margin ratio",TIPS["ratio"])}</th><th>{tip("Tier",TIPS["tier"])}</th><th>Why</th><th>{tip("Loans on it",TIPS["sim"])}</th><th>{tip("Desk policy",TIPS["desk"])}</th></tr></thead><tbody>{a_rows()}</tbody></table>
<footer><span>The Risk Desk ({DESK_NOTE}) ranks the whole market, so it can disagree with this scorecard. Ratios only change there, once a checker approves.</span><button type="button" class="primary">Open Risk Desk</button></footer></section>
<div class="colA"><div class="three">
<section class="panel"><h2>Watch, no ratio change <em>{len(other)} other alerts today</em></h2>{others()}<p class="foot"><a href="#">All alerts</a>: {len(today)} today, {len(AL)} over the last {len(alert_days)} sessions.</p></section>
<section class="panel"><h2>Keep at 0% <em>{len(held)} tickers, no change</em></h2><ul class="held">{"".join(f'<li><a href="#">{r["ticker"]}</a> <span class="n">{fx(r["risk_score"])}</span></li>' for r in held)}</ul><p class="foot">Number is the {tip("risk score",TIPS["score"])}. Most are here because they trade too little.</p></section>
<section class="panel"><h2>Could be raised <em>{len(raises)} tickers</em></h2>{raise_table()}</section></div>
<div class="mkt"><div><section class="panel q"><h2>Market <em>context for the decisions above</em></h2>{indices()}</section>
<section class="panel q"><h2>Sectors <em>by average risk score</em></h2>{sectors()}</section></div>
<div><section class="panel q idx"><h2>Index performance</h2>{idx_chart()}</section>
<section class="panel q"><h2>If the market falls <em>simulated accounts</em></h2>{stress()}</section></div></div></div>
{more(False)}<p class="honest">{HONEST}</p>'''

# ---------- B: margin ladder ----------
LANES = "ABCDE"
def moves():
    o = ""
    for i, (r, old, new) in enumerate(cuts + raises):
        a, b = LANES.index(r["prev_tier_5d"]), LANES.index(r["risk_tier"]); lo, hi = min(a, b), max(a, b); down = new < old
        t = r["ticker"]; pos = f"--a:{a};--b:{b};--lo:{lo};--span:{hi-lo}"
        o += f'''<button type="button" class="mv {'cut' if down else 'lift'}" data-t="{t}" style="{pos}" aria-pressed="{'true' if i==0 else 'false'}" aria-label="{t} from {old}% to {new}%"><i class="line {'rt' if down else 'lt'}"></i><i class="from"></i><b class="to t{r['risk_tier']}">{t}</b><span class="n">{old}% → {new}%</span></button>'''
        if i == len(cuts)-1: o += f'<p class="sep">Could be raised, if you agree</p>'
    return o
watch = {a["ticker"] for a in other}
def lanes():
    o = ""
    for t in LANES:
        rs = sorted([r for r in SC if r["risk_tier"] == t], key=lambda r: -r["risk_score"])
        mv = {c[0]["ticker"] for c in cuts}
        LIM = 16
        shown = rs if len(rs) <= LIM + 4 else [r for i, r in enumerate(rs) if i < LIM - sum(x["ticker"] in mv for x in rs[LIM:]) or r["ticker"] in mv]
        rest = f'<li class="rest"><a href="#">{len(rs)-len(shown)} more</a></li>' if len(shown) < len(rs) else ""
        items = "".join(f'<li class="{"mvd" if r["ticker"] in mv else ""}{" w" if r["ticker"] in watch else ""}"><a href="#">{r["ticker"]}</a><span class="n">{fx(r["risk_score"],0)}</span></li>' for r in shown) + rest
        o += f'<div class="lane" data-c="{t}"><details {"open" if t!="X" else ""}><summary data-c="{t}">{len(rs)} tickers</summary><ul>{items or "<li class=none>None today</li>"}</ul></details></div>'
    return o
FN = {"adtv_20d_inv": "Low trading value", "vol_20d": "Volatility", "floor_streak": "Floor-price days", "amihud_20d": "Price impact", "max_drawdown_250d": "Drawdown", "beta_120d": "Beta"}
def raw(r, k): return {"adtv_20d_inv": f"{bn(r['adtv_20d_bn_vnd'])} bn/day", "vol_20d": f"{r['vol_20d']:.1f}%", "floor_streak": f"{r['floor_days_60d']} in 60 days", "amihud_20d": f"{r['amihud_20d']:.3f}", "max_drawdown_250d": f"−{fx(abs(r['max_drawdown_250d']))}%", "beta_120d": f"{r['beta_120d']:.2f}"}[k]
def hist(r):
    d = json.loads((ROOT / f"web/public/data/tickers/{r['ticker']}.json").read_text(encoding="utf8"))["risk_history"][-60:]
    s = [p["risk_score"] for p in d]; W, H = 330, 104; lims = [40, 60, 75, 85]
    lo, hi = min(s) - 6, max(s) + 6
    near = min(lims, key=lambda x: abs(x - s[-1])); lo, hi = min(lo, near - 4), max(hi, near + 4); y = lambda x: H-(x-lo)/(hi-lo)*H
    nm = {40: "A", 60: "B", 75: "C", 85: "D"}
    L = "".join(f'<line x1="0" x2="{W}" y1="{y(x):.1f}" y2="{y(x):.1f}" class="lim"/>' for x in lims if lo < x < hi)
    cap = ", ".join(f"tier {nm[x]} ends at {x}" for x in reversed(lims) if lo < x < hi)
    return f'<h3>Risk score, last 60 sessions <em>dashed: {cap}</em></h3><svg class="chart" viewBox="0 -8 {W+44} {H+30}" role="img" aria-label="Risk score, last 60 sessions, now {s[-1]}">{L}<path d="{path(s,W,H,lo,hi)}" class="s0"/><circle cx="{W}" cy="{y(s[-1]):.1f}" r="4" class="dot"/><text x="{W+9}" y="{y(s[-1])+4:.1f}" class="end">{s[-1]:.1f}</text><text x="0" y="{H+18}">{day(d[0]["time"])}</text><text x="{W}" y="{H+18}" text-anchor="end">{day(d[-1]["time"])}</text></svg>'
def cases():
    o = ""
    for i, (r, old, new) in enumerate(cuts + raises):
        t = r["ticker"]; l = LOAN[t]; down = new < old
        if down: w1, w2 = why(r)
        else:
            w1 = f"Risk score {'rose' if r['risk_score']>r['prev_risk_score_5d'] else 'fell'} from {g(r['prev_risk_score_5d'])} to {g(r['risk_score'])}."
            w2 = "The tier improved because it now trades enough to qualify, not because risk fell." if r["prev_tier_5d"] == "E" and r["risk_score"] > r["prev_risk_score_5d"] else "This is a suggestion only. Nothing needs to be done today."
        cs = sorted(((k, r["pct_ranks"][k] * M["weights"][k]) for k in FN), key=lambda x: -x[1])
        f = "".join(f'<tr><td>{FN[k]}</td><td class="r n">{raw(r,k)}</td><td class="bar"><i style="width:{c/25*100:.0f}%"></i></td><td class="r n">{c:.1f}</td></tr>' for k, c in cs)
        facts = f'<div><dt>{tip("Desk policy",TIPS["desk"])}</dt><dd><b class="n">{DESK[t]}%</b> {"already" if DESK[t]==new else "with no change proposed"}</dd></div>' if t in DESK else ""
        facts += f'<div><dt>{tip("Simulated loans",TIPS["sim"])}</dt><dd>' + (f'<b class="n">{l["loan_bn_vnd"]:.2f} bn VND</b> in {l["accounts_holding"]} accounts' if l["accounts_holding"] else "None, 0% tickers are not held") + "</dd></div>"
        if down: facts += f"<div><dt>Alert history</dt><dd>{since(t)}</dd></div>"
        o += f'''<article class="case" data-t="{t}" {'' if i==0 else 'hidden'}><header><h2>{t} <span>{e(r["company_name"].replace("Vietnam Export Import Commercial Joint Stock Bank (Eximbank)","Eximbank").replace("Bank for Investment and Development of Vietnam","BIDV"))}, {r["exchange"]}</span></h2><p class="mvtx">{tier(r["prev_tier_5d"])} <span class="n">{old}%</span> → {tier(r["risk_tier"])} <b class="n">{new}%</b></p></header>
<p class="lead">{w1}</p><p class="sub">{w2}</p>
{hist(r)}<h3>What makes up the score of {fx(r["risk_score"])}</h3><table class="fac"><tbody>{f}</tbody></table><dl>{facts}</dl><footer><button type="button" class="primary">{"Review in Risk Desk" if down else "Open ticker page"}</button><a href="#">{"Open ticker page" if down else ""}</a></footer></article>'''
    return o
heads = "".join(f'<div class="lh"><b class="n">{RATIO[t]}%</b><span>{tier(t)} {["Low risk","Moderate","Elevated","High risk","No margin"][i]}</span></div>' for i, t in enumerate(LANES))
bodyB = f'''<div class="work"><section class="ladder" data-panel-id="today_actions"><header><h1>{"Stop lending on "+names(stop) if stop else ""}. {"Reduce "+names(reduce_)+f" to {reduce_[0][2]}%" if reduce_ else ""}.</h1><p>{len(cuts)} of {len(SC)} tickers need a lower {tip("margin ratio",TIPS["ratio"])}. {CMP}</p></header>
<div class="heads">{heads}</div><div class="moves">{moves()}</div><div class="lanes">{lanes()}</div>
<p class="foot">Number beside a ticker is its {tip("risk score",TIPS["score"])}. Underlined tickers have a volume or score alert today: {", ".join(a["ticker"] for a in other)}. <a href="#">{len(today)} alerts today, {len(AL)} over {len(alert_days)} sessions</a></p></section>
<aside class="caseb" aria-label="Why this ticker">{cases()}</aside></div>
<div class="band"><section class="q"><h2>Market</h2>{indices()}</section><section class="q"><h2>Sectors <em>by average risk score</em></h2>{sectors()}</section><section class="q"><h2>If the market falls <em>simulated accounts</em></h2>{stress()}</section></div>
{more(True)}<p class="honest">{HONEST}</p>'''
JSB = "document.querySelectorAll('.mv').forEach(b=>b.onclick=()=>{document.querySelectorAll('.mv').forEach(x=>x.setAttribute('aria-pressed',x===b));document.querySelectorAll('.case').forEach(c=>c.hidden=c.dataset.t!==b.dataset.t)});if(innerWidth<700)document.querySelectorAll('.lane details').forEach(d=>d.open=false);"

(HERE / "direction-a/index.html").write_text(page("a", (HERE/"a.css").read_text(encoding="utf8"), "source-sans-3", bodyA), encoding="utf8")
(HERE / "direction-b/index.html").write_text(page("b", (HERE/"b.css").read_text(encoding="utf8"), "archivo", bodyB, JSB), encoding="utf8")
print("cuts", [(c[0]["ticker"], c[1], c[2]) for c in cuts], "raises", [(c[0]["ticker"], c[1], c[2]) for c in raises], "held", len(held), "other", len(other), "prev", PREV)

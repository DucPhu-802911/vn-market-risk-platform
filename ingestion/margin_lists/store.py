"""Point-in-time non-marginable securities list store and classification helpers.

Schema (`data/margin_ineligible_lists.csv`):
  announce_date, effective_date, exchange, ticker, list_type,
  reason_code, reason_text, source_url, fetched_at, parse_method

Point-in-time invariant:
  `announce_date` is the sole visibility key — a list or ad-hoc notice is unknown
  strictly before its `announce_date`, regardless of `effective_date`.
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any
import unicodedata

import pandas as pd
import yaml

from ingestion.margin_lists.ocr_text import restore_accents
from risk.venues import active_venue_changes

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CONFIG_PATH = _REPO_ROOT / "config" / "data_sources.yml"
DEFAULT_LISTS_PATH = _REPO_ROOT / "data" / "margin_ineligible_lists.csv"

MARGIN_LIST_COLUMNS: list[str] = [
    "announce_date",
    "effective_date",
    "exchange",
    "ticker",
    "list_type",
    "reason_code",
    "reason_text",
    "source_url",
    "fetched_at",
    "parse_method",
]

VALID_LIST_TYPES: tuple[str, ...] = ("full_list", "addition", "removal")
VALID_PARSE_METHODS: tuple[str, ...] = ("xlsx", "xls", "json", "pdf_text", "ocr")


def load_data_sources_config(config_path: Path | str | None = None) -> dict[str, Any]:
    """Load `config/data_sources.yml` (or a custom path for testing)."""
    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in {path}, got {type(data).__name__}")
    return data


def _normalize_text(text: str | None) -> str:
    return unicodedata.normalize("NFC", text or "").strip()


def classify_reason(text: str) -> str:
    """Standardize Vietnamese exchange ineligibility reason text into pipe-separated reason_code(s)."""
    t = _normalize_text(text).lower()
    codes: list[str] = []
    if "đình chỉ" in t or "tạm ngừng" in t or "tạm ngưng" in t:
        codes.append("suspension")
    if "hủy niêm yết" in t or "huỷ niêm yết" in t or "hủy bỏ niêm yết" in t or "huỷ bỏ niêm yết" in t:
        codes.append("delisting_risk")
    if "hạn chế giao dịch" in t:
        codes.append("restriction")
    if "kiểm soát" in t:
        codes.append("control")
    if "cảnh báo" in t:
        codes.append("warning")
    if "lợi nhuận sau thuế" in t or "lnst" in t or "số âm" in t:
        codes.append("loss_after_tax")
    if "ý kiến" in t or "kết luận soát xét" in t or "kiểm toán" in t:
        if "chậm" not in t and "số âm" not in t:
            codes.append("audit_opinion")
    if "chậm công bố" in t or "chậm nộp" in t:
        codes.append("late_filing")
    if "pháp luật thuế" in t or "vi phạm thuế" in t or "cơ quan thuế" in t:
        codes.append("tax_violation")
    if "dưới 06 tháng" in t or "dưới 6 tháng" in t or "niêm yết dưới" in t:
        codes.append("listing_lt_6m")
    if "chưa đủ thời gian 06 tháng" in t or "chưa đủ thời gian 6 tháng" in t:
        codes.append("cooling_off_6m")
    if "nav" in t or "mệnh giá" in t or "chứng chỉ quỹ" in t:
        codes.append("fund_nav_below_par")
    if not codes:
        return "other"
    seen: set[str] = set()
    uniq = [c for c in codes if not (c in seen or seen.add(c))]
    return "|".join(uniq)


def classify_notice(
    rows: list[str],
    prev_full: set[str],
    *,
    title: str = "",
    config_path: Path | str | None = None,
) -> str:
    """Classify a notice as 'full_list', 'addition', or 'removal' from content first (Review Focus 2).

    If overlap with `prev_full` is at least `margin_lists.full_list_overlap_min` from
    `config/data_sources.yml`, returns `'full_list'` regardless of notice title wording.
    """
    cfg = load_data_sources_config(config_path)
    ml_cfg = cfg.get("margin_lists") or {}
    if "full_list_overlap_min" not in ml_cfg:
        raise KeyError("Missing required config key: margin_lists.full_list_overlap_min")
    overlap_min = float(ml_cfg["full_list_overlap_min"])
    min_full_list_size = int(ml_cfg.get("min_full_list_size", 20))

    tickers = {str(t).strip().upper() for t in rows if str(t).strip()}
    prev = {str(t).strip().upper() for t in prev_full if str(t).strip()}

    # Content-first check overrides mislabelled titles (e.g. "bổ sung" attaching full quarterly list)
    if prev:
        shared = len(tickers & prev)
        overlap_prev = shared / len(prev)
        if overlap_prev >= overlap_min:
            return "full_list"
        # Also recognize a shrinking full list (e.g. across a missing quarter) when the list
        # retains >= overlap_min of prev's size, meets min_full_list_size, and >= overlap_min
        # of its own tickers came from prev_full.
        if (
            tickers
            and len(tickers) >= min_full_list_size
            and (len(tickers) / len(prev)) >= overlap_min
            and (shared / len(tickers)) >= overlap_min
        ):
            return "full_list"
    elif len(tickers) >= min_full_list_size:
        return "full_list"

    # Ad-hoc notice: distinguish removal vs addition
    tl = _normalize_text(title).lower()
    if tl:
        if any(kw in tl for kw in ("ra khỏi", "đưa ra", "loại khỏi", "rút khỏi", "removal")):
            return "removal"
        if any(kw in tl for kw in ("bổ sung", "đưa vào", "thêm vào", "addition")):
            return "addition"

    if tickers and prev and tickers.issubset(prev):
        return "removal"
    return "addition"


def _to_date(value: date | datetime | pd.Timestamp | str) -> date:
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip()[:10])


def carried_after_venue_change(
    lists: pd.DataFrame, as_of: date, barred: dict[str, set[str]]
) -> dict[tuple[str, str], set[str]]:
    """``(old exchange, new exchange) -> tickers`` whose old bar still holds at ``as_of``.

    After an exchange hands its stocks over (`config/venue_changes.yml`), its last list stays in force for each
    name until the new exchange's lists cover it: a row for that name, or a full list that has taken the moved
    names over. A full list shows that by naming at least `margin_lists.full_list_overlap_min` of them; the daily
    snapshot of an exchange that has not reviewed them yet must not lift their bar.
    ``lists`` holds the visible rows (``_ann_date``, ``_exchange``, ``_ticker``, ``_list_type``), ``barred`` the
    names on each exchange's own list.
    """
    out: dict[tuple[str, str], set[str]] = {}
    for change in active_venue_changes(as_of):
        old, new = change.from_exchange, change.to_exchange
        names = barred.get(old, set())
        rows = lists.loc[(lists["_exchange"] == new) & (lists["_ann_date"] > change.last_session)]
        decided = set(rows["_ticker"])
        if names:
            overlap_min = float(load_data_sources_config()["margin_lists"]["full_list_overlap_min"])
            for _, full in rows.loc[rows["_list_type"] == "full_list"].groupby("_ann_date"):
                if len(names & set(full["_ticker"])) >= overlap_min * len(names):
                    decided |= names
        out[(old, new)] = names - decided
    return out


def ineligible_at(
    lists: pd.DataFrame,
    as_of: date,
    exchange: str | None = None,
) -> set[str]:
    """Return the set of tickers known to be non-marginable as of `as_of` (strictly `announce_date <= as_of`).

    For each exchange, starts from the latest `full_list` with `announce_date <= as_of`, then
    applies subsequent `addition` and `removal` rows (`announce_date >= latest_full_date` and
    `announce_date <= as_of`) in chronological order. Names moved to another exchange stay barred there by their
    old list until it is superseded (`carried_after_venue_change`); the old exchange then bars nobody.
    """
    if lists is None or lists.empty:
        return set()

    as_of_date = _to_date(as_of)

    df = lists.copy()
    df["_orig_idx"] = range(len(df))
    parsed_dates = pd.to_datetime(df["announce_date"], errors="coerce")
    df = df.loc[parsed_dates.notna()].copy()
    if df.empty:
        return set()

    df["_ann_date"] = parsed_dates.loc[df.index].dt.date
    df = df.loc[df["_ann_date"] <= as_of_date].copy()
    if df.empty:
        return set()

    df["_exchange"] = df["exchange"].astype(str).str.strip().str.upper()
    df["_ticker"] = df["ticker"].astype(str).str.strip().str.upper()
    df["_list_type"] = df["list_type"].astype(str).str.strip().str.lower()

    target_ex = exchange.strip().upper() if exchange is not None else None
    if target_ex is not None and not active_venue_changes(as_of_date):
        df = df.loc[df["_exchange"] == target_ex]
        if df.empty:
            return set()

    result: dict[str, set[str]] = {}
    for ex, grp in df.groupby("_exchange", sort=False):
        grp_sorted = grp.sort_values(["_ann_date", "_orig_idx"], kind="mergesort")
        full_rows = grp_sorted.loc[grp_sorted["_list_type"] == "full_list"]

        if not full_rows.empty:
            latest_full_date = full_rows["_ann_date"].max()
            current = set(full_rows.loc[full_rows["_ann_date"] == latest_full_date, "_ticker"])
            deltas = grp_sorted.loc[
                (grp_sorted["_list_type"].isin(("addition", "removal")))
                & (grp_sorted["_ann_date"] >= latest_full_date)
            ]
        else:
            current = set()
            deltas = grp_sorted.loc[grp_sorted["_list_type"].isin(("addition", "removal"))]

        for _, row in deltas.iterrows():
            tk = row["_ticker"]
            if not tk:
                continue
            if row["_list_type"] == "addition":
                current.add(tk)
            elif row["_list_type"] == "removal":
                current.discard(tk)

        result[str(ex)] = current

    for (old, new), names in carried_after_venue_change(df, as_of_date, result).items():
        result[new] = result.get(new, set()) | names
        result[old] = set()
    if target_ex is not None:
        return result.get(target_ex, set())
    return set().union(*result.values())


def normalize_lists_df(df: pd.DataFrame) -> pd.DataFrame:
    """Validate and normalize a margin-ineligible DataFrame to the canonical Task 1 schema."""
    if df is None or df.empty:
        return pd.DataFrame(columns=MARGIN_LIST_COLUMNS)

    missing = [c for c in MARGIN_LIST_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required margin list columns: {missing}")

    out = df[MARGIN_LIST_COLUMNS].copy()
    for col in MARGIN_LIST_COLUMNS:
        out[col] = out[col].fillna("").astype(str).map(_normalize_text)

    out["exchange"] = out["exchange"].str.upper()
    out["ticker"] = out["ticker"].str.upper()
    out["list_type"] = out["list_type"].str.lower()
    out["parse_method"] = out["parse_method"].str.lower()

    bad_types = set(out["list_type"]) - set(VALID_LIST_TYPES)
    if bad_types:
        raise ValueError(f"Invalid list_type values: {sorted(bad_types)}")

    bad_methods = set(out["parse_method"]) - set(VALID_PARSE_METHODS)
    if bad_methods:
        raise ValueError(f"Invalid parse_method values: {sorted(bad_methods)}")

    # The reason code is read from the text, so a lost accent would also file the row under the wrong reason.
    ocr = out["parse_method"] == "ocr"
    if ocr.any():
        out.loc[ocr, "reason_text"] = out.loc[ocr, "reason_text"].map(restore_accents)
        out.loc[ocr, "reason_code"] = out.loc[ocr, "reason_text"].map(classify_reason)

    out = out.loc[out["ticker"] != ""].copy()
    out = out.drop_duplicates(
        subset=["announce_date", "exchange", "ticker", "list_type"],
        keep="last",
    )
    out = out.sort_values(
        ["exchange", "announce_date", "list_type", "ticker"],
        kind="mergesort",
    ).reset_index(drop=True)
    return out


def save_lists(df: pd.DataFrame, path: Path | str = DEFAULT_LISTS_PATH) -> Path:
    """Normalize and write the margin-ineligible list dataset to CSV."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    clean = normalize_lists_df(df)
    clean.to_csv(target, index=False)
    return target


def load_lists(path: Path | str = DEFAULT_LISTS_PATH) -> pd.DataFrame:
    """Load the margin-ineligible list CSV into a normalized DataFrame."""
    target = Path(path)
    if not target.exists():
        return pd.DataFrame(columns=MARGIN_LIST_COLUMNS)
    df = pd.read_csv(target, dtype=str).fillna("")
    return normalize_lists_df(df)

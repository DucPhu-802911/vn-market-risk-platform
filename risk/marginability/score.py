"""Point-in-time daily marginability scorer and dashboard bundle serializer (Phase 2 Task 4).

Strict invariants:
  - Uses strictly data dated `<= as_of` across OHLCV, disclosures, financials, and official lists
    by delegating feature construction to `risk.marginability.features.build_features`.
  - Excludes every stock already on the official non-marginable list at `as_of`
    (`ingestion.margin_lists.store.ineligible_at(..., as_of=as_of)`), as well as non-common
    securities and stocks listed `< min_listing_days` (180 days).
  - 100% deterministic & reproducible predictions and per-ticker `top_reasons` attributions
    computed directly against the trained model artifact (`models/marginability.joblib`).
  - All thresholds and counts (`top_n_scores`, `top_reasons_count`, `data_mode`) come from
    `config/marginability_model.yml`.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
import json
import re
from pathlib import Path
import sys
from typing import Any

import joblib
import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.full_market import (  # noqa: E402
    DEFAULT_UNIVERSE_HISTORY_PATH,
    load_universe_history,
)
from ingestion.margin_lists.store import (  # noqa: E402
    DEFAULT_LISTS_PATH,
    ineligible_at,
    load_lists,
)
from risk.marginability import load_marginability_config  # noqa: E402
from risk.marginability.features import build_features  # noqa: E402
from risk.marginability.labels import (  # noqa: E402
    DEFAULT_DELISTED_PATH,
    _is_common_stock,
    _prepare_delisted_map,
    _prepare_universe_records,
)
from risk.marginability.train import MODEL_DISPLAY_NAMES  # noqa: E402
from risk.marginability.train import (  # noqa: E402
    DEFAULT_EVAL_PATH,
    DEFAULT_MODEL_PATH,
    MODEL_NAMES,
    prepare_feature_matrix,
)

SCORE_COLUMNS: list[str] = ["ticker", "exchange", "p_ineligible_next", "top_reasons"]


def _to_date(value: date | datetime | pd.Timestamp | str) -> date:
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip()[:10])


def load_model_bundle(model_path: Path | str = DEFAULT_MODEL_PATH) -> dict[str, Any]:
    """Load the serialized marginability model bundle from joblib."""
    loaded = joblib.load(Path(model_path))
    if not isinstance(loaded, dict) or "model" not in loaded or "feature_names" not in loaded:
        raise ValueError(f"Invalid marginability model bundle at {model_path}")
    return loaded


def _build_active_common_universe(
    as_of: date,
    lists: pd.DataFrame,
    universe_history: pd.DataFrame,
    delisted: pd.DataFrame | None,
    cfg: Mapping[str, Any],
) -> tuple[pd.DataFrame, set[tuple[str, str]]]:
    """Return all active HOSE/HNX common stocks at `as_of` plus the subset eligible to be scored.

    Builds the same active common-stock universe per exchange as `build_labels` (including
    currently-ineligible and `< min_listing_days` stocks) so cross-sectional percentile features
    (`risk_score`, `risk_tier_ord`) computed in `build_features` match training identically.
    Ineligible and too-recently-listed tickers are filtered out after feature construction.
    """
    label_cfg = cfg.get("labels") or {}
    exchanges = [str(e).strip().upper() for e in (label_cfg.get("exchanges") or ("HOSE", "HNX"))]
    min_listing_days = int(label_cfg.get("min_listing_days", 180))

    uni_records = _prepare_universe_records(universe_history)
    delisted_map = _prepare_delisted_map(delisted)
    rows: list[dict[str, Any]] = []
    eligible_keys: set[tuple[str, str]] = set()

    for ex in exchanges:
        # Strict point-in-time official ineligible set (announce_date <= as_of)
        on_list = ineligible_at(lists, as_of=as_of, exchange=ex)

        active: dict[str, date | None] = {}
        for rec_ex, tk, vf, vt, since in uni_records:
            if rec_ex != ex:
                continue
            if vf is not None and vf > as_of:
                continue
            if vt is not None and vt < as_of:
                continue
            prev_vf = active.get(tk)
            if tk not in active or (since is not None and (prev_vf is None or since > prev_vf)):
                active[tk] = since

        for (dl_ex, tk), info in delisted_map.items():
            if dl_ex and dl_ex != ex:
                continue
            dl_date = info["delisting_date"]
            dl_vf = info["valid_from"]
            if dl_vf is not None and dl_vf > as_of:
                continue
            if dl_date is not None and dl_date < as_of:
                continue
            if tk not in active:
                active[tk] = dl_vf

        for tk in sorted(active):
            if not _is_common_stock(tk, label_cfg):
                continue
            rows.append({"as_of": as_of, "exchange": ex, "ticker": tk})
            vf = active[tk]
            if tk in on_list:
                continue
            if vf is not None and (as_of - vf).days < min_listing_days:
                continue
            eligible_keys.add((ex, tk))

    if not rows:
        return pd.DataFrame(columns=["as_of", "exchange", "ticker"]), eligible_keys
    return pd.DataFrame(rows, columns=["as_of", "exchange", "ticker"]), eligible_keys


def _compute_occlusion_reasons(
    model: Any,
    X: pd.DataFrame,
    base_probs: np.ndarray,
    feature_names: list[str],
    feature_medians: Mapping[str, float],
    *,
    top_reasons_count: int,
) -> list[list[dict[str, Any]]]:
    """Compute deterministic per-ticker marginal feature contributions via median-baseline occlusion.

    For each ticker `i` and feature `j`, replaces `X[i, j]` with training median `m_j` and computes
    `contribution = P(y=1 | x_i) - P(y=1 | x_i with j := m_j)`. Positive contribution means feature
    `j` raises predicted ineligibility risk relative to a typical stock.
    """
    n_rows = len(X)
    n_feats = len(feature_names)
    if n_rows == 0 or n_feats == 0 or top_reasons_count <= 0:
        return [[] for _ in range(n_rows)]

    X_arr = X[feature_names].to_numpy(dtype=float, copy=True)
    medians = np.array([float(feature_medians.get(f, 0.0)) for f in feature_names], dtype=float)

    # Identify features that vary from their training median for at least one row
    active_feat_indices = [
        j for j in range(n_feats)
        if np.any(np.isfinite(X_arr[:, j]) & (X_arr[:, j] != medians[j]))
        or np.any(~np.isfinite(X_arr[:, j]))
    ]
    if not active_feat_indices:
        return [[] for _ in range(n_rows)]

    # Single batched predict_proba across all (feature_j, row_i) perturbations for speed
    blocks = []
    for j in active_feat_indices:
        blk = X_arr.copy()
        blk[:, j] = medians[j]
        blocks.append(blk)
    X_pert_df = pd.DataFrame(np.vstack(blocks), columns=feature_names)
    pert_probs = model.predict_proba(X_pert_df)[:, 1].reshape(len(active_feat_indices), n_rows)

    # contrib_mat[i, k] = base_probs[i] - pert_probs[k, i]
    contrib_mat = base_probs[None, :] - pert_probs  # shape (len(active_feat_indices), n_rows)

    reasons_out: list[list[dict[str, Any]]] = []
    for i in range(n_rows):
        pairs = [
            (feature_names[j], float(contrib_mat[k, i]))
            for k, j in enumerate(active_feat_indices)
        ]
        # Prefer non-zero contributions; tie-break alphabetically by feature name for determinism
        nonzero = [p for p in pairs if abs(p[1]) > 1e-9]
        ranked = sorted(nonzero or pairs, key=lambda item: (-abs(item[1]), item[0]))
        top_items = [
            {"feature": feat, "contribution": round(val, 6)}
            for feat, val in ranked[:top_reasons_count]
        ]
        reasons_out.append(top_items)
    return reasons_out



def _training_window_gap(bundle: Mapping[str, Any], as_of_d: date) -> str | None:
    """Why a model may not score `as_of_d`, or None.

    The model may only be used once everything it learned was known: its observation window must be
    ordered (min <= max), every label it learned was announced after the last observation and by
    as_of, i.e. trained_as_of_min <= trained_as_of_max < trained_max_next_announce_date <= as_of.
    """
    label_cutoff = _strict_iso_date(bundle.get("trained_max_next_announce_date"))
    if label_cutoff is None:
        return "label-cutoff-unknown"
    if label_cutoff > as_of_d:
        return f"label-cutoff-{label_cutoff.isoformat()}-after-as-of"
    t_min = _strict_iso_date(bundle.get("trained_as_of_min"))
    t_max = _strict_iso_date(bundle.get("trained_as_of_max"))
    if t_min is None or t_max is None:
        return "training-window-unknown"
    if not (t_min <= t_max < label_cutoff):
        return "training-window-inconsistent"
    return None


def score_today(
    as_of: date | datetime | pd.Timestamp | str,
    *,
    model_bundle: Mapping[str, Any] | None = None,
    model_path: Path | str = DEFAULT_MODEL_PATH,
    ohlcv: pd.DataFrame | None = None,
    delisted_ohlcv: pd.DataFrame | None = None,
    benchmark_ohlcv: pd.DataFrame | None = None,
    events: pd.DataFrame | None = None,
    financials: pd.DataFrame | None = None,
    lists: pd.DataFrame | None = None,
    universe_history: pd.DataFrame | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> pd.DataFrame:
    """Score all currently-eligible HOSE/HNX common stocks as of `as_of` for `p_ineligible_next`.

    Returns a DataFrame with columns `ticker, exchange, p_ineligible_next, top_reasons` sorted
    descending by `p_ineligible_next` (tie-break ascending `ticker`).
    """
    as_of_d = _to_date(as_of)
    model_cfg = dict(cfg) if cfg is not None else load_marginability_config()
    scoring_cfg = model_cfg.get("scoring") or {}
    top_reasons_count = int(scoring_cfg.get("top_reasons_count", 5))

    bundle = dict(model_bundle) if model_bundle is not None else load_model_bundle(model_path)
    # Point in time for every caller (dashboard, EOD proposals, replays): a model that learned from a
    # label announced after as_of (or whose label cutoff is unknown) never scores that session.
    window_gap = _training_window_gap(bundle, as_of_d)
    if window_gap is not None:
        withheld = pd.DataFrame(columns=SCORE_COLUMNS)
        withheld.attrs["withheld_reason"] = window_gap
        return withheld
    model = bundle["model"]
    feature_names = list(bundle["feature_names"])
    feature_medians = dict(bundle.get("feature_medians") or {})

    lists_df = lists if lists is not None else load_lists(DEFAULT_LISTS_PATH)
    uni_df = (
        universe_history
        if universe_history is not None
        else load_universe_history(DEFAULT_UNIVERSE_HISTORY_PATH)
    )

    delisted_for_uni = (
        delisted_ohlcv
        if delisted_ohlcv is not None
        else (pd.read_csv(DEFAULT_DELISTED_PATH) if DEFAULT_DELISTED_PATH.exists() else pd.DataFrame())
    )
    active_universe, eligible_keys = _build_active_common_universe(
        as_of_d, lists_df, uni_df, delisted_for_uni, model_cfg
    )
    if active_universe.empty or not eligible_keys:
        return pd.DataFrame(columns=SCORE_COLUMNS)

    feats_all = build_features(
        active_universe,
        ohlcv=ohlcv,
        delisted_ohlcv=delisted_ohlcv,
        benchmark_ohlcv=benchmark_ohlcv,
        events=events,
        financials=financials,
        lists=lists_df,
        universe_history=uni_df,
        cfg=model_cfg,
    )
    if feats_all.empty:
        return pd.DataFrame(columns=SCORE_COLUMNS)

    elig_mask = [
        (str(ex), str(tk)) in eligible_keys
        for ex, tk in zip(feats_all["exchange"], feats_all["ticker"])
    ]
    feats = feats_all.loc[elig_mask].reset_index(drop=True)
    if feats.empty:
        return pd.DataFrame(columns=SCORE_COLUMNS)

    X, _ = prepare_feature_matrix(feats, model_cfg, feature_names=feature_names)
    probs = np.clip(model.predict_proba(X)[:, 1].astype(float), 0.0, 1.0)
    reasons = _compute_occlusion_reasons(
        model,
        X,
        probs,
        feature_names,
        feature_medians,
        top_reasons_count=top_reasons_count,
    )

    out = pd.DataFrame(
        {
            "ticker": feats["ticker"].astype(str).tolist(),
            "exchange": feats["exchange"].astype(str).tolist(),
            "p_ineligible_next": [round(float(p), 6) for p in probs],
            "top_reasons": reasons,
        },
        columns=SCORE_COLUMNS,
    )
    out = (
        out.sort_values(["p_ineligible_next", "ticker"], ascending=[False, True], kind="mergesort")
        .reset_index(drop=True)
    )
    return out


def _compact_eval_summary(
    eval_payload: Mapping[str, Any] | None,
    model_bundle: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build compact, honest `eval_summary` dict for `dashboard_bundle.json`."""
    if not eval_payload or "primary" not in eval_payload:
        return {}
    primary = eval_payload["primary"]
    summ = primary.get("summary") or {}
    by_ex_raw = primary.get("by_exchange") or {}
    art = eval_payload.get("model_artifact") or {}
    sel = eval_payload.get("model_selection")
    bnd = model_bundle or {}

    def _compact_models(models_map: Mapping[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for m_name in MODEL_NAMES:
            if m_name not in models_map:
                continue
            ms = models_map[m_name]
            rows.append(
                {
                    "model": m_name,
                    "display_name": ms.get("display_name", m_name),
                    "macro_pr_auc": ms.get("macro_pr_auc"),
                    "pooled_pr_auc": ms.get("pooled_pr_auc"),
                    "macro_roc_auc": ms.get("macro_roc_auc"),
                    "pooled_roc_auc": ms.get("pooled_roc_auc"),
                    "macro_precision_at_k": ms.get("macro_precision_at_k"),
                    "macro_recall_at_k": ms.get("macro_recall_at_k"),
                    "lift_precision_at_k_vs_base": ms.get("lift_precision_at_k_vs_base"),
                    "pooled_brier_score": ms.get("pooled_brier_score"),
                }
            )
        return rows

    by_exchange: dict[str, dict[str, Any]] = {}
    for ex, es in sorted(by_ex_raw.items()):
        ex_entry: dict[str, Any] = {
            "folds_evaluated": es.get("folds_evaluated", 0),
            "folds_included": es.get("folds_included", 0),
            "folds_excluded_lt_min_positives": es.get("folds_excluded_lt_min_positives", 0),
            "test_rows": es.get("test_rows", 0),
            "test_positives": es.get("test_positives", 0),
            "base_rate": es.get("base_rate", 0.0),
            "models": _compact_models(es.get("models") or {}),
        }
        if es.get("selected_family_counts"):
            ex_entry["selected_family_counts"] = dict(es["selected_family_counts"])
        if es.get("selected_family_counts_included"):
            ex_entry["selected_family_counts_included"] = dict(es["selected_family_counts_included"])
        by_exchange[str(ex)] = ex_entry

    selected_model = (
        # The scoring model's own family first (the evaluation was verified to be of this model).
        bnd.get("model_type")
        or (sel.get("selected_model") if isinstance(sel, Mapping) else None)
        or art.get("model_type")
        or "hist_gradient_boosting"
    )
    prob_cal = (
        art["probability_calibrated"]
        if "probability_calibrated" in art
        else bnd.get("probability_calibrated", True)
    )
    cal_method = art.get("calibration_method") or bnd.get("calibration_method") or "native_log_loss"
    score_sem = (
        art.get("score_semantics")
        or bnd.get("score_semantics")
        or ("calibrated_probability" if prob_cal else "uncalibrated_score")
    )

    out: dict[str, Any] = {
        "target": primary.get("target", "newly_added_next"),
        "config_hash": eval_payload.get("config_hash", ""),
        "label_maturity_rule": eval_payload.get(
            "label_maturity_rule",
            "row.as_of < fold_as_of AND row.next_list_announce_date <= fold_as_of",
        ),
        "selected_model": str(selected_model),
        "probability_calibrated": bool(prob_cal),
        "calibration_method": str(cal_method),
        "score_semantics": str(score_sem),
        "review_budget_top_k": summ.get("review_budget_top_k", 20),
        "folds_evaluated": summ.get("folds_evaluated", 0),
        "folds_included": summ.get("folds_included", 0),
        "folds_excluded_lt_min_positives": summ.get("folds_excluded_lt_min_positives", 0),
        "test_rows": summ.get("test_rows", 0),
        "test_positives": summ.get("test_positives", 0),
        "base_rate": summ.get("base_rate", 0.0),
        "included_base_rate": summ.get("included_base_rate", 0.0),
        "models": _compact_models(summ.get("models") or {}),
        "by_exchange": by_exchange,
    }
    if summ.get("selected_family_counts"):
        out["selected_family_counts"] = dict(summ["selected_family_counts"])
    if summ.get("selected_family_counts_included"):
        out["selected_family_counts_included"] = dict(summ["selected_family_counts_included"])
    if isinstance(sel, Mapping):
        sel_out: dict[str, Any] = {
            "selected_model": sel.get("selected_model"),
            # Named from the verified scoring model, never copied from the evaluation file.
            "selected_display_name": MODEL_DISPLAY_NAMES.get(str(selected_model), str(selected_model)),
            "decided_by": sel.get("decided_by"),
            "primary_metric": sel.get("primary_metric"),
            "tie_band": sel.get("tie_band"),
            "tie_breaker_metric": sel.get("tie_breaker_metric"),
            "primary_margin": sel.get("primary_margin"),
            "within_tie_band": list(sel.get("within_tie_band") or []),
        }
        if sel.get("selection_scope"):
            sel_out["selection_scope"] = sel.get("selection_scope")
        if isinstance(sel.get("inner_split"), Mapping):
            sel_out["inner_split"] = dict(sel["inner_split"])
        if isinstance(sel.get("walk_forward_fold_counts"), Mapping):
            sel_out["walk_forward_fold_counts"] = dict(sel["walk_forward_fold_counts"])
        if isinstance(sel.get("walk_forward_included_fold_counts"), Mapping):
            sel_out["walk_forward_included_fold_counts"] = dict(sel["walk_forward_included_fold_counts"])
        out["model_selection"] = sel_out

    secondary = eval_payload.get("secondary")
    if isinstance(secondary, Mapping) and (secondary.get("summary") or {}).get("folds_evaluated", 0) > 0:
        ss = secondary["summary"]
        out["secondary_removed_next"] = {
            "folds_evaluated": ss.get("folds_evaluated", 0),
            "folds_included": ss.get("folds_included", 0),
            "folds_excluded_lt_min_positives": ss.get("folds_excluded_lt_min_positives", 0),
            "test_rows": ss.get("test_rows", 0),
            "test_positives": ss.get("test_positives", 0),
            "base_rate": ss.get("base_rate", 0.0),
            "models": _compact_models(ss.get("models") or {}),
        }
    return out


def _strict_iso_date(raw: Any) -> date | None:
    """A whole YYYY-MM-DD string (as train.py writes it) or None."""
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


# Everything train.py writes to BOTH the model bundle and the evaluation's model_artifact: together
# they identify the training run (model family, calibration and hyper-parameters included, so two
# families trained on the same data and config never share an evaluation).
_FINGERPRINT_KEYS = (
    "config_hash",
    "model_type",
    "model_version",
    "probability_calibrated",
    "calibration_method",
    "score_semantics",
    "selected_params",
    "trained_on_rows",
    "trained_on_positives",
    "trained_base_rate",
    "trained_as_of_min",
    "trained_as_of_max",
    "trained_max_next_announce_date",
)
# train.py writes one id per training run to both artifacts; an evaluation without it (older
# artifacts) or with another run's id is never shown for this model.
_RUN_ID_RE = re.compile(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}")  # uuid4().hex, as train.py writes


def _fingerprint_gap(eval_payload: Mapping[str, Any], art: Mapping[str, Any], bundle: Mapping[str, Any]) -> str | None:
    mismatch = "evaluation does not belong to this model (training fingerprint mismatch)"
    for key in _FINGERPRINT_KEYS:
        model_val, eval_val = bundle.get(key), art.get(key)
        if model_val is None or eval_val is None or model_val != eval_val:
            return mismatch
    # The run-level config hash is checked on its own: a conflicting top-level hash is never masked
    # by a matching model_artifact one.
    if eval_payload.get("config_hash") != bundle.get("config_hash"):
        return mismatch
    # Every other level that names the model must name THIS model (the MLST panel reads them).
    if eval_payload.get("model_version") != bundle.get("model_version"):
        return mismatch
    selection = eval_payload.get("model_selection")
    if isinstance(selection, Mapping) and selection.get("selected_model") not in (None, bundle.get("model_type")):
        return mismatch
    names = bundle.get("feature_names")
    if not isinstance(names, (list, tuple)) or art.get("feature_count") != len(names):
        return mismatch
    run_id = bundle.get("training_run_id")
    if not isinstance(run_id, str) or not _RUN_ID_RE.fullmatch(run_id) or art.get("training_run_id") != run_id:
        return mismatch
    return None


def _inner_split_gap(inner: Mapping[str, Any], art: Mapping[str, Any]) -> str | None:
    """The inner selection split shown on MLST: valid dates, in order, inside the verified training window."""
    cutoff = _strict_iso_date(inner.get("inner_cutoff"))
    train_max = _strict_iso_date(inner.get("inner_train_max_as_of"))
    train_labels = _strict_iso_date(inner.get("inner_train_max_next_announce_date"))
    outer_max = _strict_iso_date(inner.get("outer_train_as_of_max"))
    window_max = _strict_iso_date(art.get("trained_as_of_max"))
    window_min = _strict_iso_date(art.get("trained_as_of_min"))
    outer_min = _strict_iso_date(inner.get("outer_train_as_of_min"))
    raw_val = inner.get("inner_val_dates")
    val = [_strict_iso_date(d) for d in raw_val] if isinstance(raw_val, list) and raw_val else [None]
    if None in (cutoff, train_max, train_labels, outer_max, window_max, window_min, outer_min) or None in val:
        return "inner split dates invalid"
    if not (window_min <= outer_min <= train_max < train_labels <= cutoff and outer_max <= window_max
            and all(cutoff <= d <= outer_max for d in val)
            and all(a < b for a, b in zip(val, val[1:]))):
        return "inner split dates out of order"
    return None


def _fold_set_gap(part: str, block: Mapping[str, Any], folds: list[Any]) -> str | None:
    """Every fold behind the published statistics must be present exactly once, with its dates in order
    (training labels <= decision date < its label announcement)."""
    keys: list[tuple[str, str]] = []
    for f in folds:
        ex, ao = f.get("exchange"), f.get("as_of")
        if not isinstance(ex, str) or not ex or not isinstance(ao, str):
            return f"{part} folds duplicated or unidentified"
        decided, announced = _strict_iso_date(ao), _strict_iso_date(f.get("next_list_announce_date"))
        trained = _strict_iso_date(f.get("train_max_next_announce_date"))
        train_rows_max = _strict_iso_date(f.get("train_max_as_of"))
        raw_selected = f.get("selection_inner_cutoff")
        selected = _strict_iso_date(raw_selected)
        # train.py writes an empty cutoff when the training window was too short for an inner split and
        # the configured fallback family was used: nothing was selected on data, the other dates still count.
        no_selection = raw_selected == "" and f.get("selection_decided_by") == "fallback_insufficient_inner_split"
        if (decided is None or announced is None or trained is None or train_rows_max is None
                or (selected is None and not no_selection)
                or not (train_rows_max < trained <= decided < announced)
                or (selected is not None and selected > train_rows_max)):
            return f"{part} fold dates invalid or out of order"
        keys.append((ex, ao))
    if len(set(keys)) != len(keys):
        return f"{part} folds duplicated or unidentified"
    summary = block.get("summary")
    if not isinstance(summary, Mapping) or summary.get("folds_evaluated") != len(keys):
        return f"{part} fold count does not match its summary"
    by_ex = block.get("by_exchange")
    if not isinstance(by_ex, Mapping) or not by_ex:
        return f"{part} per-exchange statistics missing"
    if by_ex:
        counts: dict[Any, int] = {}
        for ex, _ in keys:
            counts[ex] = counts.get(ex, 0) + 1
        for ex, stats in by_ex.items():
            if not isinstance(stats, Mapping) or stats.get("folds_evaluated") != counts.pop(ex, 0):
                return f"{part} fold count does not match the {ex} statistics"
        if counts:
            return f"{part} folds of an exchange without statistics"
    return None


def _eval_point_in_time_gap(eval_payload: Mapping[str, Any] | None, bundle: Mapping[str, Any], as_of: date) -> str | None:
    """Why the evaluation file cannot be shown for ``as_of`` (None when it can).

    The file must describe THIS model (same training fingerprint) and every label it used (final
    training, inner selection split, each primary/secondary walk-forward fold) must have been
    announced by ``as_of``; anything missing or malformed withholds it.
    """
    if not eval_payload:
        return None  # nothing to publish anyway
    art = eval_payload.get("model_artifact")
    if not isinstance(art, Mapping):
        return "evaluation does not belong to this model (training fingerprint mismatch)"
    gap = _fingerprint_gap(eval_payload, art, bundle)
    if gap:
        return gap
    dates: list[Any] = [art.get("trained_max_next_announce_date")]
    selection = eval_payload.get("model_selection")
    if selection is not None and not isinstance(selection, Mapping):
        return "model selection malformed"
    inner = (selection or {}).get("inner_split")
    if inner is not None and not isinstance(inner, Mapping):
        return "inner split malformed"
    if inner and inner.get("available"):
        gap = _inner_split_gap(inner, art)
        if gap:
            return gap
        dates.append(inner.get("inner_train_max_next_announce_date"))
    for part in ("primary", "secondary"):
        block = eval_payload.get(part)
        if block is None:
            continue
        folds = block.get("folds") if isinstance(block, Mapping) else None
        if part == "secondary" and folds == []:
            # Every secondary fold was a warm-up: nothing of it is published (_compact_eval_summary), so it
            # cannot hide the primary evaluation. A summary that claims folds means they were lost.
            summary = block.get("summary")
            if isinstance(summary, Mapping) and summary.get("folds_evaluated") == 0:
                continue
        if not isinstance(folds, list) or not folds:
            return f"{part} folds missing"
        for fold in folds:
            if not isinstance(fold, Mapping):
                return f"{part} fold malformed"
            dates.append(fold.get("next_list_announce_date"))
            dates.append(fold.get("train_max_next_announce_date"))
        gap = _fold_set_gap(part, block, folds)
        if gap:
            return gap
    parsed = [_strict_iso_date(d) for d in dates]
    if any(d is None for d in parsed):
        return "label announcement date unknown"
    latest = max(parsed)
    if latest > as_of:
        return f"labels announced up to {latest.isoformat()}, after as_of"
    return None


def build_marginability_bundle_payload(
    as_of: date | datetime | pd.Timestamp | str,
    *,
    model_bundle: Mapping[str, Any] | None = None,
    model_path: Path | str = DEFAULT_MODEL_PATH,
    eval_payload: Mapping[str, Any] | None = None,
    eval_path: Path | str = DEFAULT_EVAL_PATH,
    ohlcv: pd.DataFrame | None = None,
    delisted_ohlcv: pd.DataFrame | None = None,
    benchmark_ohlcv: pd.DataFrame | None = None,
    events: pd.DataFrame | None = None,
    financials: pd.DataFrame | None = None,
    lists: pd.DataFrame | None = None,
    universe_history: pd.DataFrame | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the `marginability` key payload for `web/public/data/dashboard_bundle.json`.

    Schema:
      `{as_of, model_version, eval_summary, scores_top: [...top N by p], data_mode}`
    """
    as_of_d = _to_date(as_of)
    model_cfg = dict(cfg) if cfg is not None else load_marginability_config()
    scoring_cfg = model_cfg.get("scoring") or {}
    top_n = int(scoring_cfg.get("top_n_scores", 50))
    data_mode = str(scoring_cfg.get("data_mode", "full_market_live"))

    bundle = dict(model_bundle) if model_bundle is not None else load_model_bundle(model_path)
    model_version = str(bundle.get("model_version", model_cfg.get("model_version", "0.1.0")))

    # Point-in-time: a model whose training labels were announced after as_of (or whose label
    # cutoff is unknown) must not score or describe that session; publish an explicit gap instead.
    label_cutoff = _strict_iso_date(bundle.get("trained_max_next_announce_date"))
    window_gap = _training_window_gap(bundle, as_of_d)
    if window_gap is not None:
        return {
            "as_of": as_of_d.isoformat(),
            "model_version": model_version,
            "eval_summary": {},
            "scores_top": [],
            "data_mode": data_mode,
            "unavailable_reason": (
                "model label cutoff unknown"
                if label_cutoff is None
                else f"model trained on labels announced up to {label_cutoff.isoformat()}, after as_of"
                if label_cutoff > as_of_d
                else f"model training window invalid ({window_gap})"
            ),
        }
    if eval_payload is None:
        ep = Path(eval_path)
        eval_payload = json.loads(ep.read_text(encoding="utf-8")) if ep.exists() else {}
    # The evaluation file is a separate artifact: publish it only if it belongs to this model and its
    # own labels were announced by as_of; otherwise the metrics would describe the future.
    eval_unavailable_reason = _eval_point_in_time_gap(eval_payload, bundle, as_of_d)
    if eval_unavailable_reason:
        eval_payload = {}

    scores_df = score_today(
        as_of_d,
        model_bundle=bundle,
        ohlcv=ohlcv,
        delisted_ohlcv=delisted_ohlcv,
        benchmark_ohlcv=benchmark_ohlcv,
        events=events,
        financials=financials,
        lists=lists,
        universe_history=universe_history,
        cfg=model_cfg,
    )

    top_df = scores_df.head(top_n)
    scores_top = [
        {
            "ticker": str(r["ticker"]),
            "exchange": str(r["exchange"]),
            "p_ineligible_next": round(float(r["p_ineligible_next"]), 6),
            "top_reasons": list(r["top_reasons"]),
        }
        for _, r in top_df.iterrows()
    ]

    return {
        "as_of": as_of_d.isoformat(),
        "model_version": model_version,
        "eval_summary": _compact_eval_summary(eval_payload, model_bundle=bundle),
        "scores_top": scores_top,
        "data_mode": data_mode,
        **({"unavailable_reason": f"evaluation withheld: {eval_unavailable_reason}"} if eval_unavailable_reason else {}),
    }

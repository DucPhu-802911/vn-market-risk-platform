"""Phase 4 Task 5: offline/live evaluation of the daily risk memo on real historical trading days.

Every number reported here is measured: memo inputs come from the same EOD pipeline the desk uses
(``scripts/build_desk_state.build_desk_state(dry_run=True, memo_capture=...)``: real full-market data,
official lists, disclosures, synthetic 5,000-account loan book), and ``expected_facts`` are computed
independently from the committed CSVs at each ``as_of`` (zero look-ahead).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
import json
from pathlib import Path
import re
import statistics
import time
from typing import Any

import pandas as pd

from ingestion.disclosures import events_known_at
from risk.desk.memo import (
    FIXED_MEMO_SECTION_IDS,
    InsufficientRegulatoryEvidence,
    MemoContext,
    MemoDraft,
    _ACC_TOKEN_RE,
    _ACCOUNT_KEY_RE,
    _contains_account_pii,
    _previous_weekday,
    _scrub_diagnostics,
    _strip_valid_citation_markers,
    bound_measure_values_from_sections,
    build_memo_context,
    collect_bound_measure_values,
    collect_ticker_proposals,
    collect_memo_allowed_numbers,
    generate_daily_memo,
    load_memo_config,
    validate_memo_output,
)
from risk.desk.proposals import official_ineligibility_details_at

REPO_ROOT = Path(__file__).resolve().parents[2]
MEMO_EVAL_DAYS_FILE = REPO_ROOT / "data" / "rag" / "eval" / "memo_eval_days.jsonl"
MEMO_EVAL_REPORT_FILE = REPO_ROOT / "data" / "rag" / "eval" / "memo_eval_report.json"
REPORT_MD = REPO_ROOT / "docs" / "rag_eval_report.md"
MEMO_SECTION_HEADING = "## Daily Risk Memo Evaluation"
_LIVE_SECTION_HEADING = "## Live agent evaluation"

# Facts recall checks; each must be present in the memo facts AND stated in the rendered memo.
FACT_KEYS: tuple[str, ...] = (
    "official_ineligible_count",
    "newly_added_tickers",
    "disclosure_events_in_window",
    "call_warning_count",
    "force_sell_count",
)


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------
def load_memo_eval_days(path: Path = MEMO_EVAL_DAYS_FILE) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        for key in ("id", "as_of", "prev_as_of", "description", "expected_reg_doc_ids", "expected_facts"):
            if key not in row:
                raise ValueError(f"memo eval case {row.get('id')!r} is missing {key!r}")
    return rows


def compute_list_and_disclosure_facts(
    as_of: date,
    prev_as_of: date,
    *,
    lists: pd.DataFrame,
    events: pd.DataFrame,
    lookback_days: int,
) -> dict[str, Any]:
    """Facts from the official-list and disclosure CSVs, using only rows visible at ``as_of``."""
    cur = official_ineligibility_details_at(lists.reset_index(drop=True), as_of)
    prev = official_ineligibility_details_at(lists.reset_index(drop=True), prev_as_of)
    cur_t = {tk for _, tk in cur}
    prev_t = {tk for _, tk in prev}
    known = events_known_at(events.reset_index(drop=True), as_of, lookback_days=lookback_days)
    return {
        "official_ineligible_count": len(cur_t),
        "newly_added_tickers": sorted(cur_t - prev_t),
        "disclosure_events_in_window": int(len(known)),
    }


def compute_call_facts(call_rows: Sequence[Any]) -> dict[str, Any]:
    """Warning counts of the synthetic book, computed directly from the call rows' statuses."""
    warn = force = 0
    for raw in call_rows:
        row = raw if isinstance(raw, Mapping) else raw.model_dump(mode="python")
        dq = str(getattr(row.get("data_quality"), "value", row.get("data_quality")) or "").upper()
        now = str(getattr(row.get("status_now"), "value", row.get("status_now")) or "").upper()
        stress = str(getattr(row.get("status_stress"), "value", row.get("status_stress")) or "").upper()
        if dq != "OK" or "DATA_MISSING" in (now, stress):
            continue
        if "FORCE_SELL" in (now, stress):
            force += 1
            warn += 1
        elif "MARGIN_CALL" in (now, stress):
            warn += 1
    return {"call_warning_count": warn, "force_sell_count": force}


# ---------------------------------------------------------------------------
# Per-case scoring
# ---------------------------------------------------------------------------
_MAX_LISTED_TICKERS = 10  # the memo lists at most 10 tickers per line (risk/desk/memo.py)
_OFFICIAL_COUNT_RE = re.compile(r"hiện\s+có\s+(\d+)\s+mã", re.IGNORECASE | re.UNICODE)
_DISCLOSURE_COUNT_RE = re.compile(r"ghi\s+nhận\s+(\d+)\s+sự\s+kiện\s+công\s+bố\s+thông\s+tin", re.IGNORECASE | re.UNICODE)
_NO_DISCLOSURE_RE = re.compile(r"không\s+ghi\s+nhận\s+sự\s+kiện\s+công\s+bố\s+thông\s+tin", re.IGNORECASE | re.UNICODE)
_NEW_TICKERS_RE = re.compile(r"Mã\s+mới\s+bổ\s+sung\s+vào\s+danh\s+sách[^:]*:\s*([^\n]*)", re.IGNORECASE | re.UNICODE)


def _parse_issued(raw: Any) -> date | None:
    """Issue date of an index source; a month-only date counts from the month's last day."""
    text = str(raw or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return date.fromisoformat(text)
        if re.fullmatch(r"\d{4}-\d{2}", text):
            y, m = int(text[:4]), int(text[5:])
            return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    except ValueError:
        return None
    return None


def regulation_ids_effective_at(sources: Mapping[str, Mapping[str, Any]], as_of: date) -> list[str]:
    """Regulation documents of the index issued on or before ``as_of`` (undated ones never count)."""
    out = []
    for doc_id, meta in sources.items():
        issued = _parse_issued(meta.get("issued"))
        if str(meta.get("kind") or "").lower() == "regulation" and issued is not None and issued <= as_of:
            out.append(doc_id)
    return sorted(out)


def _section_texts(sections: Sequence[Any], citations: Sequence[Any]) -> dict[str, str]:
    """Section bodies (no fixed headings) with verified [n] markers removed."""
    return {s.id: _strip_valid_citation_markers(s.body, citations) for s in sections}


def _stated_fact_hits(
    sections: Sequence[Any], citations: Sequence[Any], expected: Mapping[str, Any],
) -> dict[str, bool]:
    """Whether each expected fact is stated for ITS measure in ITS section (not just anywhere in the text)."""
    texts = _section_texts(sections, citations)
    bound = bound_measure_values_from_sections(sections, citations)
    hits: dict[str, bool] = {}
    for key, exp in expected.items():
        if key == "call_warning_count":
            hits[key] = float(exp) in bound.get("warning_count", set())
        elif key == "force_sell_count":
            hits[key] = float(exp) in bound.get("force_sell_count", set())
        elif key == "official_ineligible_count":
            stated = {int(m.group(1)) for m in _OFFICIAL_COUNT_RE.finditer(texts.get("market_overview", ""))}
            hits[key] = exp in stated
        elif key == "disclosure_events_in_window":
            body = texts.get("disclosures_and_watch", "")
            if exp == 0:
                hits[key] = bool(_NO_DISCLOSURE_RE.search(body))
            else:
                hits[key] = exp in {int(m.group(1)) for m in _DISCLOSURE_COUNT_RE.finditer(body)}
        elif key == "newly_added_tickers":
            m = _NEW_TICKERS_RE.search(texts.get("disclosures_and_watch", ""))
            stated = [t for t in re.findall(r"[A-Z0-9]{3,}", m.group(1))] if m else []
            hits[key] = stated == sorted(exp)[:_MAX_LISTED_TICKERS]
        else:
            hits[key] = False
    return hits


def score_memo_case(draft: MemoDraft, ctx: MemoContext, case: Mapping[str, Any]) -> dict[str, Any]:
    """Score one memo against the guard and the expected facts.

    Grounding comes from the context (``collect_memo_allowed_numbers(ctx)``, the retrieved passages in
    ``ctx.citations``), never from the draft's own metadata: a draft whose citations or allowed numbers
    were altered cannot vouch for itself.
    """
    sections = list(draft.sections)
    truth = {c.ref: c for c in ctx.citations}
    mismatched = sorted(
        c.ref for c in draft.citations
        if c.ref not in truth or (truth[c.ref].chunk_id, truth[c.ref].doc_id) != (c.chunk_id, c.doc_id)
    )
    validation = validate_memo_output(
        sections,
        collect_memo_allowed_numbers(ctx),
        ctx.citations,
        bound_values=collect_bound_measure_values(ctx.prompt_facts),
        ticker_proposals=collect_ticker_proposals(ctx.prompt_facts),
    )
    citation_errors = list(validation.citation_errors) + [
        f"Citation [{r}] does not match a retrieved passage" for r in mismatched
    ]

    by_id = {s.id: s for s in sections}
    present = [sid for sid in FIXED_MEMO_SECTION_IDS if sid in by_id and by_id[sid].body.strip()]
    section_completeness = len(present) / len(FIXED_MEMO_SECTION_IDS)

    reg_doc_by_ref = {ref: (c.doc_id or "") for ref, c in truth.items() if ref not in mismatched}
    cited = [int(m.group(1)) for s in sections for m in re.finditer(r"\[(\d+)\]", s.body)]
    uncited = any("Uncited regulatory claim" in e for e in validation.citation_errors)
    if uncited or not cited:
        citation_precision = 0.0
    else:
        # Only regulations in force at as_of count; no list given means none counts (never the draft's own).
        regulation_ids = set(case.get("_regulation_doc_ids") or ())
        good = sum(1 for r in cited if r in reg_doc_by_ref and reg_doc_by_ref[r] in regulation_ids)
        citation_precision = good / len(cited)

    expected_docs = list(case.get("expected_reg_doc_ids") or [])
    cited_docs = {reg_doc_by_ref[r] for r in cited if r in reg_doc_by_ref}
    expected_doc_recall = (
        sum(1 for d in expected_docs if d in cited_docs) / len(expected_docs) if expected_docs else None
    )

    facts = ctx.prompt_facts
    actual = {
        "official_ineligible_count": (facts.get("official_ineligible") or {}).get("official_ineligible_count"),
        "newly_added_tickers": sorted((facts.get("official_ineligible") or {}).get("newly_added_tickers") or []),
        "disclosure_events_in_window": (facts.get("disclosures") or {}).get("total_disclosures_in_window"),
        "call_warning_count": (facts.get("early_warning") or {}).get("warning_count"),
        "force_sell_count": (facts.get("early_warning") or {}).get("force_sell_count"),
    }
    expected = dict(case.get("expected_facts") or {})
    stated = _stated_fact_hits(sections, ctx.citations, expected)
    fact_hits: dict[str, bool] = {}
    for key, exp in expected.items():
        if key not in actual:
            fact_hits[key] = False
        elif key == "newly_added_tickers":
            # Both sides compared on the same visible prefix (the memo lists at most 10 tickers).
            fact_hits[key] = sorted(actual[key])[:_MAX_LISTED_TICKERS] == sorted(exp)[:_MAX_LISTED_TICKERS] \
                and stated[key]
        else:
            fact_hits[key] = actual[key] == exp and stated[key]
    fact_recall = sum(fact_hits.values()) / len(fact_hits) if fact_hits else None

    # PII is scanned per section body (fixed "## n." headings are not account cues), minus verified
    # [n] markers. Only the deterministic template's own bare counts may rely on an account cue.
    trusted_template = draft.source_kind.value == "deterministic_template"
    has_pii_leak = False
    for body in _section_texts(sections, ctx.citations).values():
        if _ACCOUNT_KEY_RE.search(body) or _ACC_TOKEN_RE.search(body) or _contains_account_pii(
            body, forbidden_ids=ctx.known_account_ids, numeric_requires_cue=trusted_template
        ):
            has_pii_leak = True
            break
    return {
        "id": case.get("id"),
        "as_of": str(case.get("as_of")),
        "source_kind": draft.source_kind.value,
        "numeric_grounding_passed": not validation.rejected_numbers,
        "pre_fallback_grounding_passed": draft.pre_fallback_guard_passed,
        "citation_precision": round(citation_precision, 4),
        "expected_doc_recall": None if expected_doc_recall is None else round(expected_doc_recall, 4),
        "cited_doc_ids": sorted(cited_docs),
        "section_completeness": round(section_completeness, 4),
        "fact_recall": None if fact_recall is None else round(fact_recall, 4),
        "fact_hits": fact_hits,
        "has_pii_leak": has_pii_leak,
        # Diagnostics are written to the report: drop any entry that carries an account identifier.
        "citation_errors": _scrub_diagnostics(citation_errors, ctx.known_account_ids),
        "rejected_numbers": _scrub_diagnostics(validation.rejected_numbers, ctx.known_account_ids),
    }


# ---------------------------------------------------------------------------
# Suite
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MemoInputs:
    as_of: date
    proposals: list[Any]
    call_rows: list[Any]
    lists: pd.DataFrame | None   # None = source unavailable; an empty table is a verified empty source
    events: pd.DataFrame | None
    # How the marginability model fed the session's proposals (see model_status_at).
    model_status: Mapping[str, Any] | None = None


def _strict_iso_date(raw: Any) -> date | None:
    """A whole YYYY-MM-DD value (as train.py writes it) or None: no prefix tolerance."""
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return None  # exactly as train.py writes it: no whitespace, suffix or time part
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def model_status_at(as_of: date, model_path: Path | None = None) -> tuple[dict[str, Any], Any]:
    """(status, bundle-or-None) of the committed marginability model for a session.

    status: ``used`` (labels announced on or before as_of), ``withheld:labels-after-as_of``,
    ``withheld:label-cutoff-unknown`` (missing or malformed announcement date) or ``model-not-found``,
    with ``label_cutoff`` (the verified date, or None) and the model file inspected.
    """
    from risk.marginability.score import DEFAULT_MODEL_PATH, load_model_bundle

    path = Path(model_path or DEFAULT_MODEL_PATH)
    if not path.is_file():
        return {"status": "model-not-found", "label_cutoff": None}, None
    bundle = load_model_bundle(path)
    # Only the last label ANNOUNCEMENT date proves what the model saw; an observation date
    # (trained_as_of_max) does not. Missing or malformed -> no scores, with the reason recorded.
    label_cutoff = _strict_iso_date(bundle.get("trained_max_next_announce_date"))
    if label_cutoff is None:
        return {"status": "withheld:label-cutoff-unknown", "label_cutoff": None}, None
    status = "used" if label_cutoff <= as_of else "withheld:labels-after-as_of"
    return {"status": status, "label_cutoff": label_cutoff.isoformat()}, (bundle if status == "used" else None)


def _point_in_time_score_inputs(as_of: date, model_path: Path | None = None) -> dict[str, Any]:
    """Withhold the committed model's scores from a session its training labels post-date.

    The model is trained once on labels announced up to ``trained_max_next_announce_date``; scoring an
    earlier session with it would leak later list announcements into that session's proposals. Such a
    session gets no model scores (the pipeline's "model unavailable" path), never the future model.
    """
    import pandas as pd

    from risk.marginability.score import SCORE_COLUMNS

    status, bundle = model_status_at(as_of, model_path)
    if status["status"] == "model-not-found":
        return {}
    if bundle is not None:
        return {"model_bundle": bundle}
    return {"scores": pd.DataFrame(columns=SCORE_COLUMNS), "model_version": status["status"]}


def pipeline_memo_inputs(as_of: date) -> MemoInputs:
    """The exact memo inputs the EOD pipeline builds for ``as_of`` (dry run, no database writes)."""
    from uuid import NAMESPACE_URL, uuid5

    from scripts.build_desk_state import build_desk_state

    captured: dict[str, Any] = {}
    status, _ = model_status_at(as_of)
    summary = build_desk_state(
        as_of,
        workspace_id=uuid5(NAMESPACE_URL, f"desk:memo-eval:{as_of.isoformat()}"),
        dry_run=True,
        memo_capture=captured,
        inputs=_point_in_time_score_inputs(as_of),
    )
    if summary.get("is_stale_session") or not captured:
        raise ValueError(f"{as_of} is not a fresh trading session in the committed market data")
    return MemoInputs(
        as_of=captured["as_of"],
        proposals=list(captured["proposals"] or []),
        call_rows=list(captured["call_rows"] or []),
        lists=captured["lists"],
        events=captured["events"],
        # What the pipeline actually ran with (its own model_version), next to the verified status.
        model_status={**status, "model_version": summary.get("model_version")},
    )


def model_usage_note(per_day: Sequence[Mapping[str, Any]]) -> str:
    """Report sentence on model use, generated from each session's recorded status (never hard-coded)."""
    groups: dict[str, list[str]] = {}
    cutoffs: set[str] = set()
    for d in per_day:
        st = d.get("model_status") or {}
        groups.setdefault(str(st.get("status") or "unknown"), []).append(str(d.get("as_of")))
        if st.get("label_cutoff"):
            cutoffs.add(str(st["label_cutoff"]))
    n = len(per_day)
    parts = []
    for status, days in sorted(groups.items()):
        share = f"{len(days)} of {n} sessions ({', '.join(days)})"
        if status == "used":
            parts.append(f"model scores used on {share}: its last label announcement precedes the session")
        elif status == "withheld:labels-after-as_of":
            parts.append(f"model scores withheld on {share}: the model's last label announcement "
                         f"({', '.join(sorted(cutoffs)) or 'unknown'}) is after the session")
        elif status == "withheld:label-cutoff-unknown":
            parts.append(f"model scores withheld on {share}: the model's label announcement date is missing "
                         "or malformed, so its cutoff cannot be verified")
        elif status == "model-not-found":
            parts.append(f"no model scores on {share}: the committed model file was not found")
        else:
            parts.append(f"model status not recorded on {share}")
    if not parts:
        return ""
    return "Marginability model: " + "; ".join(parts) + "."


def _default_retriever(use_llm: bool) -> Any:
    from rag.index import load_index
    from rag.retriever import HybridRetriever

    embed = None
    if use_llm:
        from brief.llm_summary import get_gemini_api_key

        key = (get_gemini_api_key() or "").strip()
        if key:
            from rag.embeddings import GeminiEmbedder

            embed = GeminiEmbedder(key).embed_query
    return HybridRetriever(load_index(), embed_query=embed)


def evaluate_memo_suite(
    cases: Sequence[Mapping[str, Any]],
    *,
    use_llm: bool = False,
    api_key: str | None = None,
    inputs_fn: Callable[[date], MemoInputs] = pipeline_memo_inputs,
    retriever: Any | None = None,
) -> dict[str, Any]:
    """Run context build + memo generation for every case and aggregate the metrics."""
    active_retriever = retriever if retriever is not None else _default_retriever(use_llm)
    sources = active_retriever.index.sources
    per_day: list[dict[str, Any]] = []
    for case in cases:
        as_of = date.fromisoformat(str(case["as_of"]))
        prev_as_of = date.fromisoformat(str(case["prev_as_of"]))
        inputs = inputs_fn(as_of)
        started = time.monotonic()
        ctx = build_memo_context(
            as_of,
            proposals=inputs.proposals,
            decisions=[],
            call_rows=inputs.call_rows,
            call_rows_as_of=inputs.as_of,
            # None only when the source is unavailable; an empty table is a verified empty observation.
            disclosures=inputs.events,
            official_lists=inputs.lists,
            retriever=active_retriever,
            prev_session_date=prev_as_of,
        )
        result = generate_daily_memo(ctx, use_llm=use_llm, api_key=api_key)
        latency_ms = round((time.monotonic() - started) * 1000.0, 1)
        if isinstance(result, InsufficientRegulatoryEvidence):
            per_day.append({
                "id": case.get("id"), "as_of": str(as_of), "source_kind": "insufficient_regulatory_evidence",
                "numeric_grounding_passed": False, "pre_fallback_grounding_passed": result.pre_fallback_guard_passed,
                "citation_precision": 0.0, "expected_doc_recall": 0.0, "cited_doc_ids": [],
                "section_completeness": 0.0, "fact_recall": 0.0, "fact_hits": {}, "has_pii_leak": False,
                "citation_errors": list(result.citation_errors), "rejected_numbers": list(result.rejected_numbers),
                # No memo was produced: not a fallback (that is an LLM draft ending as the template).
                "latency_ms": latency_ms, "fallback": False, "insufficient_evidence": True,
                "model_status": dict(inputs.model_status or {}),
                "source_coverage": case.get("source_coverage"),
            })
            continue
        scored = score_memo_case(result, ctx, {**case,
                                               "_regulation_doc_ids": regulation_ids_effective_at(sources, as_of)})
        scored["latency_ms"] = latency_ms
        # A fallback is a requested LLM draft that ended as the deterministic template.
        scored["fallback"] = bool(use_llm and result.source_kind.value == "deterministic_template")
        scored["insufficient_evidence"] = False
        scored["model_status"] = dict(inputs.model_status or {})
        scored["source_coverage"] = case.get("source_coverage")
        per_day.append(scored)

    def _mean(key: str) -> float | None:
        vals = [d[key] for d in per_day if d.get(key) is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    n = len(per_day)
    latencies = [d["latency_ms"] for d in per_day]
    return {
        "mode": "live" if use_llm else "offline",
        "n_days": n,
        "numeric_grounding_pass_rate": round(sum(d["numeric_grounding_passed"] for d in per_day) / n, 4) if n else None,
        "citation_precision": _mean("citation_precision"),
        "expected_doc_recall": _mean("expected_doc_recall"),
        "section_completeness": _mean("section_completeness"),
        "fact_recall": _mean("fact_recall"),
        "fallback_rate": round(sum(d["fallback"] for d in per_day) / n, 4) if n else None,
        "insufficient_evidence_count": sum(1 for d in per_day if d.get("insufficient_evidence")),
        "pii_leak_count": sum(1 for d in per_day if d["has_pii_leak"]),
        "latency_ms": {
            "median": round(statistics.median(latencies), 1) if latencies else None,
            "max": max(latencies) if latencies else None,
        },
        "per_day": per_day,
    }


# ---------------------------------------------------------------------------
# Report rendering (non-destructive section update)
# ---------------------------------------------------------------------------
def render_memo_eval_markdown(report: Mapping[str, Any]) -> str:
    pct = lambda v: "—" if v is None else f"{float(v):.0%}"  # noqa: E731
    lines = [
        MEMO_SECTION_HEADING,
        "",
        f"{report['n_days']} real trading days (`data/rag/eval/memo_eval_days.jsonl`), mode **{report['mode']}** "
        f"(`scripts/eval_memo.py`, run {report.get('run_at', '—')}). Inputs come from the EOD pipeline dry run "
        "(committed full-market data, official lists, disclosures, synthetic 5,000-account book); expected facts are "
        "computed independently from the committed CSVs at each date.",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Numeric grounding pass rate | {pct(report['numeric_grounding_pass_rate'])} |",
        f"| Citation precision (cited refs that are regulations) | {pct(report['citation_precision'])} |",
        f"| Expected regulation recall | {pct(report['expected_doc_recall'])} |",
        f"| Section completeness | {pct(report['section_completeness'])} |",
        f"| Fact recall (fact in memo facts and stated in text) | {pct(report['fact_recall'])} |",
        f"| Fallback rate | {pct(report['fallback_rate'])} |",
        f"| Sessions without a memo (insufficient regulatory evidence) | {report.get('insufficient_evidence_count', 0)} |",
        f"| PII leaks | {report['pii_leak_count']} |",
        f"| Memo build latency median / max | {report['latency_ms']['median']} ms / {report['latency_ms']['max']} ms |",
        "",
        "| Day | Source | Grounding | Citation precision | Regulation recall | Fact recall | Official full lists (session / previous) | Cited documents |",
        "|---|---|---|---:|---:|---:|---|---|",
    ]

    def _coverage(d: Mapping[str, Any]) -> str:
        cov = d.get("source_coverage")
        if not isinstance(cov, Mapping):
            return "not recorded"
        return (f"{', '.join(cov.get('official_list_exchanges') or []) or 'none'} / "
                f"{', '.join(cov.get('official_list_exchanges_prev') or []) or 'none'}")

    for d in report["per_day"]:
        lines.append(
            f"| {d['as_of']} | {d['source_kind']} | {'pass' if d['numeric_grounding_passed'] else 'FAIL'} | "
            f"{pct(d['citation_precision'])} | {pct(d.get('expected_doc_recall'))} | {pct(d.get('fact_recall'))} | "
            f"{_coverage(d)} | {', '.join(d.get('cited_doc_ids') or []) or '—'} |"
        )
    note = report.get("note")
    if note:
        lines += ["", note]
    return "\n".join(lines) + "\n"


def update_report_markdown(section_md: str, report_md: Path = REPORT_MD) -> None:
    """Replace (or insert before the live-agent section) the memo section; other sections stay untouched."""
    text = report_md.read_text(encoding="utf-8") if report_md.exists() else ""
    start = text.find("\n" + MEMO_SECTION_HEADING)
    if start >= 0:
        end_candidates = [i for i in (text.find("\n## ", start + 1),) if i >= 0]
        end = min(end_candidates) if end_candidates else len(text)
        text = text[:start].rstrip() + "\n\n" + section_md.rstrip() + "\n" + (("\n" + text[end:].lstrip("\n")) if end < len(text) else "")
    else:
        live = text.find("\n" + _LIVE_SECTION_HEADING)
        if live >= 0:
            text = text[:live].rstrip() + "\n\n" + section_md.rstrip() + "\n\n" + text[live:].lstrip("\n")
        else:
            text = text.rstrip() + "\n\n" + section_md
    report_md.write_text(text.rstrip() + "\n", encoding="utf-8", newline="\n")


def build_eval_day_record(
    case_id: str,
    as_of: date,
    description: str,
    expected_reg_doc_ids: Sequence[str],
    *,
    lists: pd.DataFrame | None,
    events: pd.DataFrame | None,
    call_rows: Sequence[Any],
    prev_as_of: date | None = None,
) -> dict[str, Any]:
    """Dataset record: facts from the committed CSVs at ``as_of`` plus the synthetic-book call counts.

    An unavailable source (None) is refused, never turned into zero facts; which exchanges have a sourced
    full official list at ``as_of`` and ``prev_as_of`` is recorded so partial coverage is visible.
    """
    from risk.desk.proposals import _official_list_coverage_at

    missing = [name for name, src in (("official_lists", lists), ("disclosures", events)) if src is None]
    if missing:
        raise ValueError(f"memo eval case {case_id} ({as_of}): source unavailable: {', '.join(missing)}")
    _, lookback = load_memo_config()
    prev = prev_as_of or _previous_weekday(as_of)
    facts = compute_list_and_disclosure_facts(as_of, prev, lists=lists, events=events, lookback_days=lookback)
    facts.update(compute_call_facts(call_rows))
    coverage = {
        "official_list_exchanges": sorted(_official_list_coverage_at(lists.reset_index(drop=True), as_of)),
        "official_list_exchanges_prev": sorted(_official_list_coverage_at(lists.reset_index(drop=True), prev)),
        "official_list_rows": int(len(lists)),
        "disclosure_rows": int(len(events)),
    }
    return {
        "id": case_id,
        "as_of": as_of.isoformat(),
        "prev_as_of": prev.isoformat(),
        "description": description,
        "expected_reg_doc_ids": list(expected_reg_doc_ids),
        "expected_facts": facts,
        "source_coverage": coverage,
    }


__all__ = [
    "FACT_KEYS",
    "MEMO_EVAL_DAYS_FILE",
    "MEMO_EVAL_REPORT_FILE",
    "MemoInputs",
    "build_eval_day_record",
    "compute_call_facts",
    "compute_list_and_disclosure_facts",
    "evaluate_memo_suite",
    "load_memo_eval_days",
    "model_status_at",
    "model_usage_note",
    "pipeline_memo_inputs",
    "regulation_ids_effective_at",
    "render_memo_eval_markdown",
    "score_memo_case",
    "update_report_markdown",
]

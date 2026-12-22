"""Phase 4 Task 5 tests: memo evaluation metrics, real-day dataset (zero look-ahead), offline suite, report."""
from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path
import sys

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from rag.index import load_index  # noqa: E402
from rag.retriever import HybridRetriever  # noqa: E402
from risk.desk.contracts import MemoSection  # noqa: E402
from risk.desk.memo import MemoDraft, build_deterministic_memo, build_memo_context, render_memo_markdown  # noqa: E402
from risk.desk.memo_eval import (  # noqa: E402
    MEMO_SECTION_HEADING,
    compute_list_and_disclosure_facts,
    evaluate_memo_suite,
    load_memo_eval_days,
    model_usage_note,
    regulation_ids_effective_at,
    render_memo_eval_markdown,
    score_memo_case,
    update_report_markdown,
)

AS_OF = date(2026, 12, 11)


def _row(account_id: str, status: str = "MARGIN_CALL") -> dict:
    return {"account_id": account_id, "status_now": status, "status_stress": status, "data_quality": "OK",
            "shortfall_vnd": 250_000_000, "newly_crossing": False, "zero_capacity": False}


@pytest.fixture(scope="module")
def good_case():
    ctx = build_memo_context(
        AS_OF,
        proposals=[],
        decisions=[],
        call_rows=[_row("ACC_00001"), _row("KH0002", "FORCE_SELL"), _row("KH0003", "OK")],
        call_rows_as_of=AS_OF,
        retriever=HybridRetriever(load_index(), embed_query=None),
    )
    draft = build_deterministic_memo(ctx)
    assert isinstance(draft, MemoDraft)
    case = {"id": "t", "as_of": AS_OF.isoformat(), "expected_reg_doc_ids": ["qd87_2017_ubck"],
            "expected_facts": {"call_warning_count": 2, "force_sell_count": 1},
            "_regulation_doc_ids": regulation_ids_effective_at(load_index().sources, AS_OF)}
    return draft, ctx, case


def _with_sections(draft: MemoDraft, mutate) -> MemoDraft:
    sections = [MemoSection(id=s.id, title=s.title, body=s.body) for s in draft.sections]
    sections = mutate(sections)
    return dataclasses.replace(draft, sections=sections, rendered_markdown=render_memo_markdown(sections))


def test_good_memo_scores_full_marks(good_case) -> None:
    draft, ctx, case = good_case
    s = score_memo_case(draft, ctx, case)
    assert s["numeric_grounding_passed"] is True
    assert s["section_completeness"] == 1.0 and s["citation_precision"] == 1.0
    assert s["fact_recall"] == 1.0 and s["has_pii_leak"] is False


def test_ungrounded_uncited_incomplete_and_leaking_memos_are_penalised(good_case) -> None:
    draft, ctx, case = good_case

    def add_number(secs):
        secs[0] = MemoSection(id=secs[0].id, title=secs[0].title, body=secs[0].body + "\n- Dự kiến 987654 tài khoản.")
        return secs

    def add_uncited(secs):
        secs[2] = MemoSection(id=secs[2].id, title=secs[2].title,
                              body=secs[2].body + "\n- Tỷ lệ ký quỹ duy trì bắt buộc theo quy định của Thông tư.")
        return secs

    def blank(secs):
        return secs[:3] + secs[4:]  # disclosures_and_watch missing

    def leak(secs):
        secs[2] = MemoSection(id=secs[2].id, title=secs[2].title, body=secs[2].body + "\n- Theo dõi ACC_00001.")
        return secs

    assert score_memo_case(_with_sections(draft, add_number), ctx, case)["numeric_grounding_passed"] is False
    assert score_memo_case(_with_sections(draft, add_uncited), ctx, case)["citation_precision"] == 0.0
    assert score_memo_case(_with_sections(draft, blank), ctx, case)["section_completeness"] == 0.8
    assert score_memo_case(_with_sections(draft, leak), ctx, case)["has_pii_leak"] is True
    wrong_fact = {**case, "expected_facts": {"call_warning_count": 3}}
    assert score_memo_case(draft, ctx, wrong_fact)["fact_recall"] == 0.0


def test_eval_days_are_real_sessions_with_zero_look_ahead_facts() -> None:
    from ingestion.disclosures import DEFAULT_EVENTS_PATH
    from ingestion.full_market import load_full_market
    from ingestion.margin_lists.store import DEFAULT_LISTS_PATH, load_lists
    from risk.desk.memo import load_memo_config

    cases = load_memo_eval_days()
    assert len(cases) >= 5
    years = {c["as_of"][:4] for c in cases}
    assert {"2024", "2025", "2026"} <= years
    lists = load_lists(DEFAULT_LISTS_PATH)
    events = pd.read_csv(DEFAULT_EVENTS_PATH, dtype=str).fillna("")
    _, lookback = load_memo_config()
    for case in cases:
        as_of = date.fromisoformat(case["as_of"])
        prev = date.fromisoformat(case["prev_as_of"])
        sessions = pd.to_datetime(load_full_market(prev, as_of)["date"]).dt.date.unique()
        assert as_of in set(sessions), f"{as_of} is not a trading session in data/full_market"
        full = compute_list_and_disclosure_facts(as_of, prev, lists=lists, events=events, lookback_days=lookback)
        # Zero look-ahead: dropping every row dated after as_of changes nothing.
        past_lists = lists[pd.to_datetime(lists["announce_date"]).dt.date <= as_of]
        past_events = events[pd.to_datetime(events["event_date"], errors="coerce").dt.date <= as_of]
        past = compute_list_and_disclosure_facts(as_of, prev, lists=past_lists, events=past_events,
                                                 lookback_days=lookback)
        assert full == past
        for key, value in full.items():
            assert case["expected_facts"][key] == value, (case["id"], key)


def test_offline_suite_meets_targets_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "")
    report = evaluate_memo_suite(load_memo_eval_days(), use_llm=False)
    assert report["numeric_grounding_pass_rate"] == 1.0
    assert report["section_completeness"] == 1.0
    assert report["citation_precision"] >= 0.90
    assert report["pii_leak_count"] == 0
    assert report["fallback_rate"] == 0.0
    # Facts computed independently from the CSVs / synthetic book are the ones the memo states.
    assert report["fact_recall"] == 1.0, [d["fact_hits"] for d in report["per_day"]]


def test_memo_section_update_is_non_destructive(tmp_path: Path) -> None:
    md = tmp_path / "report.md"
    md.write_text("# RAG Retrieval Evaluation\n\nretrieval table\n\n## Live agent evaluation (Gemini, free tier)\n\nlive\n",
                  encoding="utf-8")
    report = {"mode": "offline", "n_days": 1, "numeric_grounding_pass_rate": 1.0, "citation_precision": 1.0,
              "expected_doc_recall": 1.0, "section_completeness": 1.0, "fact_recall": 1.0, "fallback_rate": 0.0,
              "pii_leak_count": 0, "latency_ms": {"median": 1.0, "max": 1.0}, "per_day": []}
    update_report_markdown(render_memo_eval_markdown(report), md)
    update_report_markdown(render_memo_eval_markdown({**report, "fact_recall": 0.5}), md)
    text = md.read_text(encoding="utf-8")
    assert text.count(MEMO_SECTION_HEADING) == 1 and "| Fact recall (fact in memo facts and stated in text) | 50% |" in text
    assert text.index("retrieval table") < text.index(MEMO_SECTION_HEADING) < text.index("## Live agent evaluation")
    assert text.rstrip().endswith("live")


# -- dot review of PR #6: HIGH regressions -------------------------------------------------------------
def test_eval_withholds_model_scores_from_sessions_before_its_label_cutoff(monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.build_desk_state as bds
    from risk.desk import memo_eval
    from risk.marginability.score import DEFAULT_MODEL_PATH, load_model_bundle

    if not Path(DEFAULT_MODEL_PATH).is_file():
        pytest.skip("committed marginability model not present")
    cutoff = date.fromisoformat(str(load_model_bundle(DEFAULT_MODEL_PATH)["trained_max_next_announce_date"])[:10])
    for case in load_memo_eval_days():  # every evaluated session predates the model's last label
        inp = memo_eval._point_in_time_score_inputs(date.fromisoformat(case["as_of"]))
        assert "model_bundle" not in inp and inp["scores"].empty and inp["model_version"].startswith("withheld")
    assert "model_bundle" in memo_eval._point_in_time_score_inputs(cutoff)

    seen: dict = {}

    def fake_build(as_of, **kwargs):
        seen.update(kwargs)
        kwargs["memo_capture"].update(as_of=as_of, proposals=[], call_rows=[], lists=None, events=None)
        return {}

    monkeypatch.setattr(bds, "build_desk_state", fake_build)
    memo_eval.pipeline_memo_inputs(date(2025, 1, 8))
    assert seen["inputs"]["scores"].empty and "model_bundle" not in seen["inputs"]


def test_capture_dry_run_never_builds_a_memo_or_opens_a_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    import scripts.build_desk_state as bds
    from risk.desk.memo_eval import pipeline_memo_inputs

    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")

    def no_memo(**_kwargs):
        raise AssertionError("the capture dry run must not build a memo")

    def no_network(*_a, **_k):
        raise AssertionError("network access during an offline evaluation capture")

    monkeypatch.setattr(bds, "publish_daily_memo", no_memo)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    inputs = pipeline_memo_inputs(date(2024, 1, 5))
    assert inputs.as_of == date(2024, 1, 5) and inputs.call_rows


def test_llm_text_is_checked_strictly_for_numeric_account_ids_and_diagnostics_are_scrubbed() -> None:
    from risk.desk.contracts import MemoSourceKind

    ctx = build_memo_context(
        AS_OF, proposals=[], decisions=[],
        call_rows=[_row("908172"), _row("KH0002", "FORCE_SELL"), _row("KH0003", "OK")],
        call_rows_as_of=AS_OF, retriever=HybridRetriever(load_index(), embed_query=None),
    )
    draft = build_deterministic_memo(ctx)
    case = {"id": "t", "as_of": AS_OF.isoformat(), "expected_reg_doc_ids": [], "expected_facts": {}}

    def leak(secs):
        secs[2] = MemoSection(id=secs[2].id, title=secs[2].title, body=secs[2].body + "\n- Theo dõi riêng 908172.")
        return secs

    leaked = _with_sections(draft, leak)
    as_llm = dataclasses.replace(leaked, source_kind=MemoSourceKind.GEMINI)
    s = score_memo_case(as_llm, ctx, case)
    assert s["has_pii_leak"] is True
    assert s["numeric_grounding_passed"] is False
    assert not any("908172" in x for x in s["rejected_numbers"] + s["citation_errors"])


@pytest.mark.parametrize("cutoff", [None, "not-a-date", "2020-01-01junk", "2020-01-01T00:00:00", 20200101, "\t2020-01-01", " 2020-01-01 "])
def test_eval_withholds_scores_when_the_label_cutoff_is_unknown(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cutoff) -> None:
    import risk.marginability.score as score_mod
    from risk.desk import memo_eval

    model_file = tmp_path / "m.joblib"
    model_file.write_bytes(b"x")
    bundle = {"trained_as_of_max": "2020-01-01", "trained_max_next_announce_date": cutoff}
    monkeypatch.setattr(score_mod, "load_model_bundle", lambda _p: bundle)
    inp = memo_eval._point_in_time_score_inputs(date(2026, 3, 31), model_path=model_file)
    assert "model_bundle" not in inp and inp["scores"].empty
    assert inp["model_version"] == "withheld:label-cutoff-unknown"


def test_withheld_scores_reach_the_proposals_as_unscored(monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end on a real session: with scores withheld every proposal carries no model probability."""
    from risk.desk.memo_eval import pipeline_memo_inputs

    monkeypatch.setenv("GEMINI_API_KEY", "")
    inputs = pipeline_memo_inputs(date(2024, 1, 5))
    assert inputs.proposals
    assert all(getattr(p, "p_ineligible_next", None) is None if not isinstance(p, dict) else p.get("p_ineligible_next") is None
               for p in inputs.proposals)


# -- deferred review findings (follow-up, t5) -----------------------------------------------------------
def _replace_section(draft: MemoDraft, sid: str, body: str) -> MemoDraft:
    def mutate(secs):
        return [MemoSection(id=x.id, title=x.title, body=body if x.id == sid else x.body) for x in secs]
    return _with_sections(draft, mutate)


def test_scoring_ignores_the_drafts_own_grounding_metadata(good_case) -> None:
    draft, ctx, case = good_case

    def add_number(secs):
        secs[0] = MemoSection(id=secs[0].id, title=secs[0].title, body=secs[0].body + "\n- Dự kiến 987654 tài khoản.")
        return secs

    forged = dataclasses.replace(_with_sections(draft, add_number), allowed_numbers=[*draft.allowed_numbers, "987654"])
    assert score_memo_case(forged, ctx, case)["numeric_grounding_passed"] is False
    # A citation whose metadata points at another document no longer counts as the retrieved regulation.
    c0 = draft.citations[0]
    bad_meta = dataclasses.replace(draft, citations=[c0.model_copy(update={"doc_id": "internal_brd",
                                                                          "chunk_id": "forged"}),
                                                     *draft.citations[1:]])
    s = score_memo_case(bad_meta, ctx, case)
    assert s["citation_precision"] < 1.0
    assert any(f"[{c0.ref}] does not match a retrieved passage" in e for e in s["citation_errors"])
    # Without a list of regulations in force, nothing counts as a regulation (never the draft's own docs).
    assert score_memo_case(draft, ctx, {k: v for k, v in case.items() if k != "_regulation_doc_ids"})[
        "citation_precision"] == 0.0


def test_regulations_count_only_once_issued() -> None:
    sources = {"a": {"kind": "regulation", "issued": "2025-04-26"}, "b": {"kind": "regulation", "issued": "2025-05"},
               "c": {"kind": "regulation", "issued": ""}, "d": {"kind": "internal", "issued": "2020-01-01"}}
    assert regulation_ids_effective_at(sources, date(2025, 4, 30)) == ["a"]
    assert regulation_ids_effective_at(sources, date(2025, 5, 31)) == ["a", "b"]


def test_fact_recall_needs_the_statement_not_a_number_elsewhere(good_case) -> None:
    draft, ctx, case = good_case
    assert score_memo_case(draft, ctx, case)["fact_recall"] == 1.0
    # Drop every early-warning statement (the headings "## 1." / "## 2." still carry the digits).
    stripped = _replace_section(draft, "early_warning_calls", "- Theo dõi danh mục trong phiên tới.")
    stripped = _replace_section(stripped, "market_overview", "- Thị trường giao dịch bình thường.")
    s = score_memo_case(stripped, ctx, case)
    assert s["fact_hits"] == {"call_warning_count": False, "force_sell_count": False}
    # A zero is not "stated" by default either.
    ctx0 = build_memo_context(AS_OF, proposals=[], decisions=[], call_rows=[_row("ACC_00001")], call_rows_as_of=AS_OF,
                              retriever=HybridRetriever(load_index(), embed_query=None))
    d0 = build_deterministic_memo(ctx0)
    case0 = {**case, "expected_facts": {"force_sell_count": 0}}
    assert score_memo_case(d0, ctx0, case0)["fact_recall"] == 1.0
    assert score_memo_case(_replace_section(d0, "early_warning_calls", "- Theo dõi thêm."), ctx0, case0)[
        "fact_recall"] == 0.0


@pytest.mark.parametrize("acc", ["1", "5"])
def test_clean_memo_with_an_account_id_equal_to_a_section_number_is_not_a_leak(acc: str) -> None:
    from risk.desk.contracts import MemoSourceKind

    ctx = build_memo_context(AS_OF, proposals=[], decisions=[],
                             call_rows=[_row(acc), _row("KH0002", "FORCE_SELL"), _row("KH0003", "OK")],
                             call_rows_as_of=AS_OF, retriever=HybridRetriever(load_index(), embed_query=None))
    draft = build_deterministic_memo(ctx)
    case = {"id": "t", "as_of": AS_OF.isoformat(), "expected_reg_doc_ids": [], "expected_facts": {}}
    assert "## 1." in draft.rendered_markdown and "## 5." in draft.rendered_markdown
    for kind in (draft.source_kind, MemoSourceKind.GEMINI):
        assert score_memo_case(dataclasses.replace(draft, source_kind=kind), ctx, case)["has_pii_leak"] is False


def test_more_than_ten_new_tickers_are_judged_on_the_listed_prefix(good_case) -> None:
    draft, ctx, case = good_case
    tickers = sorted(f"T{i:02d}X" for i in range(15))
    facts = {**ctx.prompt_facts, "official_ineligible": {**(ctx.prompt_facts.get("official_ineligible") or {}),
                                                        "newly_added_tickers": tickers}}
    ctx15 = dataclasses.replace(ctx, prompt_facts=facts)
    body = next(x.body for x in draft.sections if x.id == "disclosures_and_watch")
    listed = _replace_section(draft, "disclosures_and_watch",
                              body + "\n- Mã mới bổ sung vào danh sách hạn chế ký quỹ của Sở: " + ", ".join(tickers[:10]) + ".")
    s = score_memo_case(listed, ctx15, {**case, "expected_facts": {"newly_added_tickers": tickers}})
    assert s["fact_hits"] == {"newly_added_tickers": True}


def test_insufficient_evidence_is_counted_separately_not_as_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from risk.desk import memo_eval
    from risk.desk.memo import InsufficientRegulatoryEvidence

    real = memo_eval.generate_daily_memo

    def insufficient(ctx, **_kw):
        d = real(ctx, use_llm=False)
        return InsufficientRegulatoryEvidence(as_of=ctx.as_of, reason="no_citations", message="x",
                                              guard_meta=d.guard_meta, prompt_hash=d.prompt_hash)

    monkeypatch.setattr(memo_eval, "generate_daily_memo", insufficient)
    inputs = memo_eval.MemoInputs(as_of=AS_OF, proposals=[], call_rows=[_row("KH0009")], lists=None, events=None,
                                  model_status={"status": "used", "label_cutoff": "2026-01-01"})
    case = {"id": "t", "as_of": AS_OF.isoformat(), "prev_as_of": "2026-12-10", "expected_reg_doc_ids": [],
            "expected_facts": {}}
    for use_llm in (False, True):
        rep = evaluate_memo_suite([case], use_llm=use_llm, inputs_fn=lambda _d: inputs,
                                  retriever=HybridRetriever(load_index(), embed_query=None))
        assert rep["fallback_rate"] == 0.0 and rep["insufficient_evidence_count"] == 1
        assert rep["per_day"][0]["model_status"]["status"] == "used"


def test_dataset_refuses_unavailable_sources_and_records_coverage() -> None:
    from ingestion.margin_lists.store import DEFAULT_LISTS_PATH, load_lists
    from risk.desk.memo_eval import build_eval_day_record

    with pytest.raises(ValueError, match="official_lists"):
        build_eval_day_record("x", AS_OF, "d", [], lists=None, events=pd.DataFrame(), call_rows=[])
    with pytest.raises(ValueError, match="disclosures"):
        build_eval_day_record("x", AS_OF, "d", [], lists=load_lists(DEFAULT_LISTS_PATH), events=None, call_rows=[])
    rec = build_eval_day_record("x", date(2024, 1, 5), "d", [], lists=load_lists(DEFAULT_LISTS_PATH),
                                events=pd.DataFrame(columns=["event_date", "ticker"]), call_rows=[])
    assert rec["source_coverage"]["disclosure_rows"] == 0 and rec["source_coverage"]["official_list_rows"] > 0
    assert set(rec["source_coverage"]["official_list_exchanges"]) <= {"HOSE", "HNX"}


def test_build_dataset_dry_run_writes_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import scripts.eval_memo as em

    target = tmp_path / "days.jsonl"
    target.write_text("original\n", encoding="utf-8")
    monkeypatch.setattr(em, "MEMO_EVAL_DAYS_FILE", target)
    monkeypatch.setattr(em, "_dataset_records", lambda: [{"id": "new"}])
    assert em.main(["--build-dataset", "--dry-run"]) == 0
    assert target.read_text(encoding="utf-8") == "original\n"
    assert em.main(["--build-dataset"]) == 0
    assert '"new"' in target.read_text(encoding="utf-8")


def test_model_note_is_generated_from_recorded_statuses() -> None:
    import scripts.eval_memo as em

    per_day = [{"as_of": "2024-01-05", "model_status": {"status": "withheld:labels-after-as_of", "label_cutoff": "2026-10-08"}},
               {"as_of": "2026-11-02", "model_status": {"status": "used", "label_cutoff": "2026-10-08"}},
               {"as_of": "2026-11-03", "model_status": {"status": "withheld:label-cutoff-unknown", "label_cutoff": None}}]
    note = model_usage_note(per_day)
    assert "withheld on 1 of 3 sessions (2024-01-05)" in note and "(2026-10-08) is after the session" in note
    assert "used on 1 of 3 sessions (2026-11-02)" in note and "missing or malformed" in note
    assert "2026-10-08" not in Path(em.__file__).read_text(encoding="utf-8")


def test_expected_regulations_match_the_index_the_dataset_and_the_report() -> None:
    import json

    import scripts.eval_memo as em
    from risk.desk.memo_eval import MEMO_EVAL_REPORT_FILE

    regs = {d for d, m in load_index().sources.items() if str(m.get("kind")) == "regulation"}
    assert set(em.EXPECTED_REG_DOC_IDS) <= regs
    for case in load_memo_eval_days():
        assert case["expected_reg_doc_ids"] == list(em.EXPECTED_REG_DOC_IDS), case["id"]
    report = json.loads(MEMO_EVAL_REPORT_FILE.read_text(encoding="utf-8"))
    for d in report["per_day"]:
        recomputed = sum(1 for x in em.EXPECTED_REG_DOC_IDS if x in d["cited_doc_ids"]) / len(em.EXPECTED_REG_DOC_IDS)
        assert d["expected_doc_recall"] == round(recomputed, 4), d["as_of"]


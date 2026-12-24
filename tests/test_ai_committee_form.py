"""The committee memo is in the language of the question and in plain words."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rag.autogen_committee import DECISION_MARKER, _chair_prompt, _form_request, run_autogen_committee  # noqa: E402
from rag.index import load_index  # noqa: E402
from rag.retriever import HybridRetriever  # noqa: E402
from test_frameworks_agents import BUNDLE, _box, _make_scripted_autogen_client  # noqa: E402

TOP = sorted(BUNDLE["scorecard"], key=lambda r: -r["risk_score"])[0]
ENGLISH = f"- Risk findings: {TOP['ticker']} has risk_score {TOP['risk_score']}, a high level.\n- Margin stance: tighten."
VIETNAMESE = f"- Rủi ro định lượng: {TOP['ticker']} có điểm rủi ro {TOP['risk_score']}, mức cao.\n- Quan điểm về ký quỹ: thắt chặt."


def _run(question: str, memos: List[str]) -> Any:
    client = _make_scripted_autogen_client([
        [{"name": "get_scorecard", "args": {"ticker": TOP["ticker"]}}],
        [{"name": "search_regulations", "args": {"query": "ký quỹ"}}],
        *(f"{m}\n{DECISION_MARKER}" for m in memos),
    ])
    return asyncio.run(run_autogen_committee(question, _box(HybridRetriever(load_index())), model_client=client))


def test_prompt_headings_follow_the_language() -> None:
    assert "Rủi ro định lượng" in _chair_prompt(False) and "Risk findings" not in _chair_prompt(False)
    assert "Risk findings" in _chair_prompt(True) and "{language}" not in _chair_prompt(True)


def test_form_request() -> None:
    assert "Vietnamese" in (_form_request(ENGLISH, False) or "")
    assert "risk_score" in (_form_request(ENGLISH, True) or "")
    assert _form_request(VIETNAMESE, False) is None
    assert "English" in (_form_request(VIETNAMESE, True) or "")


def test_english_memo_to_a_vietnamese_question_is_written_again() -> None:
    out = _run(f"Có nên giảm tỷ lệ cho vay với {TOP['ticker']} không?", [ENGLISH, VIETNAMESE])
    assert out["source"] == "autogen_committee" and VIETNAMESE in out["answer"]
    assert out["turns"][-1]["content"] == VIETNAMESE


def test_a_verified_memo_is_kept_when_the_rewrite_is_wrong_or_missing() -> None:
    for memos in ([ENGLISH], [ENGLISH, "- Rủi ro định lượng: điểm là 77.77."]):
        out = _run(f"Có nên giảm tỷ lệ cho vay với {TOP['ticker']} không?", memos)
        assert out["source"] == "autogen_committee" and ENGLISH in out["answer"]

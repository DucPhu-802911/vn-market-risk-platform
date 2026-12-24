"""Window names are not figures, and one unverified sentence must not cost the reader the whole answer."""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

import api.main as main
from rag.grounding import check, verify

FACTS = ["2026", "12", "23", "32.95", "50", "-28.1", "80.8152", "80.82", "0", "30", "0.87", "14.9"]


@pytest.mark.parametrize("text", [
    "FPT có mức sụt giảm tối đa 250 phiên là -28.1%.",  # the answers rejected live on 24 Dec 2026
    "HDB has the lowest risk score, 14.9, helped by low 20-day volatility.",
    "Its 120-session beta is 0.87.",
    "Điểm rủi ro 32,95 trên thang điểm 100.",
    "The score is 32.95/100, on a scale of 0-100.",
])
def test_names_of_windows_and_scales_are_not_figures(text: str) -> None:
    assert verify(text, FACTS) [0], verify(text, FACTS)


@pytest.mark.parametrize("text", [
    "Cần 20 ngày để bán hết vị thế, dù thanh khoản trung bình cao.",
    "The stock closed at the floor for 60 sessions in a row.",
    "Volatility is 20%.",
    "Mất 250 tỷ sau một phiên giảm.",
    "The beta is 120.",
    "Khoảng 33,96 điểm.",
])
def test_invented_values_are_still_rejected(text: str) -> None:
    assert not verify(text, FACTS)[0]


def test_only_the_bad_sentence_goes() -> None:
    answer = ("Có, nên giảm về 0%. Xác suất vào danh sách không được ký quỹ là 80.82%.\n"
              "- Tỷ lệ hiện tại là 30%. Khả năng này cao hơn 75% các mã khác.\n- Điểm rủi ro là 32.95.")
    out = check(answer, FACTS)
    assert out.passed and out.dropped == 1 and out.rejected == ["75"]
    assert "75%" not in out.answer and "Tỷ lệ hiện tại là 30%." in out.answer and "32.95" in out.answer


def test_a_heading_goes_with_everything_under_it() -> None:
    answer = "Có, nên giảm về 0%.\n- Rủi ro:\n- Điểm rủi ro là 32.95.\n- Cơ sở pháp lý:\n- Theo khoản 77.\n- Quan điểm:\n- Thắt chặt."
    out = check(answer, FACTS)
    assert out.passed and "Cơ sở pháp lý" not in out.answer and "Rủi ro:" in out.answer and "Quan điểm:\n- Thắt chặt." in out.answer


def test_the_answer_itself_must_be_verified() -> None:
    assert not check("Rủi ro là 77. Điểm là 32.95.", FACTS).passed
    assert not check("Có. Điểm là 77, hạng 55, tỷ lệ 44 và mức giảm 99.", FACTS).passed  # too little would be left


def test_quick_mode_asks_again_before_it_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    replies = ["Điểm là 77.", "Điểm rủi ro trung bình đã có trong dữ liệu."]
    prompts: List[str] = []

    def fake(prompt: str, **_: Any) -> Dict[str, Any]:
        prompts.append(prompt)
        return {"text": replies[min(len(prompts), 2) - 1], "model": "m", "latency_ms": 1}

    monkeypatch.setattr(main, "get_gemini_api_key", lambda: "k")
    monkeypatch.setattr(main, "_enforce_ai_limit", lambda request: None)
    monkeypatch.setattr(main, "gemini_generate", fake)
    client = TestClient(main.app)
    body = client.post("/api/ai/chat", json={"question": "Thị trường thế nào?"}).json()
    assert body["source"] == "gemini" and "77" in prompts[1]
    replies[1] = "Điểm là 77."
    body = client.post("/api/ai/chat", json={"question": "Thị trường thế nào?"}).json()
    assert body["source"] == "grounded_fallback_guard_rejected" and "Điểm rủi ro" in body["answer"]


MARKET = ["1571.11", "-2.15", "-4.7", "-6.89", "-11.96"]


@pytest.mark.parametrize("text", [
    "VN-Index giảm 2,15%.\n- Thay đổi 5 phiên: giảm 4,7%\n- Thay đổi 1 tháng: giảm 6,89%",
    "- 1 ngày: -2.15%\n- 5 phiên: -4.7%\n- 1 tháng: -6.89%",
    "The VN-Index closed at 1571.11, a 1-day change of -2.15%, down 4.7% over 5 sessions and down 6.89% over 1 month.",
])
def test_the_period_of_a_change_is_not_a_figure(text):
    result = check(text, MARKET)
    assert result.passed and result.answer == text and not result.rejected


@pytest.mark.parametrize("text", [
    "VN-Index giảm 5 phiên liên tiếp, mất 4,7%.",                       # sessions in a row: a claim of its own
    "The index fell 4.7%, and the account has 5 days to add collateral.",
    "Thị trường giảm 4,7%, khách có 5 ngày để bổ sung tài sản.",
    "The index fell for 5 days.",                                        # no change next to it
    "VN-Index giảm 4,7% trong 3 phiên.",                                 # no such column
    "VN-Index giảm 5% trong 1 tháng.",                                   # the change itself is wrong
])
def test_other_lengths_of_time_are_still_checked(text):
    assert not check(text, MARKET).passed

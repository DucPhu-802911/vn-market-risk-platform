"""One visitor cannot use up everybody's AI quota (audit L6)."""
from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import api.main as api_main  # noqa: E402

client = TestClient(api_main.app)


@pytest.fixture(autouse=True)
def _limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_main, "_chat_limiter", api_main._RateLimiter(5, per_client=2))
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: "")
    monkeypatch.setattr(api_main, "_rag_state", {})


def _search(**headers: str) -> int:
    return client.get("/api/rag/search", params={"q": "ký quỹ", "mode": "bm25"},
                      headers={k.replace("_", "-"): v for k, v in headers.items()}).status_code


def test_per_client_limit_and_overall_ceiling_on_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RENDER", "true")
    assert [_search(cf_connecting_ip="203.0.113.1") for _ in range(3)] == [200, 200, 429]
    assert _search(cf_connecting_ip="203.0.113.2") == 200          # others are not blocked
    assert [_search(cf_connecting_ip=f"203.0.113.{i}") for i in (3, 4, 5)] == [200, 200, 429]  # ceiling of 5


def test_forwarded_for_cannot_buy_a_new_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RENDER", "true")
    assert [_search(cf_connecting_ip="203.0.113.1", x_forwarded_for=f"10.0.0.{i}") for i in range(3)][-1] == 429


def test_missing_or_malformed_address_shares_one_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RENDER", "true")
    assert [_search(), _search(cf_connecting_ip="abc"), _search(cf_connecting_ip="1.2.3.4, 5.6.7.8")] == [200, 200, 429]


def test_ipv6_is_counted_per_64(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RENDER", "true")
    assert [_search(cf_connecting_ip=f"2001:db8:0:1::{i}") for i in (1, 2, 3)] == [200, 200, 429]
    assert _search(cf_connecting_ip="2001:db8:0:2::1") == 200


def test_proxy_headers_are_ignored_off_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RENDER", raising=False)
    assert [_search(cf_connecting_ip=f"203.0.113.{i}") for i in range(3)][-1] == 429


def test_refusal_says_when_to_retry() -> None:
    for _ in range(3):
        r = client.get("/api/rag/search", params={"q": "ký quỹ", "mode": "bm25"})
    assert r.status_code == 429 and r.headers["retry-after"] == "60"

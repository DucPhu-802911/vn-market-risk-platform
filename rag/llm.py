"""Minimal Gemini `generateContent` client with function calling, model fallback and a time budget.

Kept separate from brief/llm_summary.gemini_generate (text-only) because the agent must send and receive
structured `functionCall` / `functionResponse` parts and echo the model's own parts (including any
`thoughtSignature`) back unchanged on the next turn.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Protocol

import requests

from brief.llm_summary import SECOND_ROUND_DELAY_S, gemini_model_chain

_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_RETRYABLE = {404, 429, 500, 502, 503, 504}
_MAX_QUOTA_WAIT_S = 8.0
_FIRST_ANSWER_TIMEOUT_S = 9.0  # while other models are left to try, a hanging one must not use up the budget


class LLMError(RuntimeError):
    pass


class LLMTimeBudgetError(LLMError):
    """The run's wall-clock budget is spent (as opposed to the provider failing)."""


class ChatModel(Protocol):
    def generate(self, contents: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]], system: str,
                 allow_tools: bool = True) -> Dict[str, Any]: ...


def _retry_delay_s(resp: requests.Response) -> float:
    """Gemini's RetryInfo.retryDelay ("7s"); defaults to 3 s when absent."""
    try:
        for det in resp.json().get("error", {}).get("details", []):
            if str(det.get("@type", "")).endswith("RetryInfo"):
                m = re.match(r"([\d.]+)s", str(det.get("retryDelay", "")))
                if m:
                    return float(m.group(1))
    except ValueError:
        pass
    return 3.0


class GeminiChatModel:
    """Returns {"parts": [...], "model": str, "usage": {...}, "latency_ms": float}."""

    def __init__(self, api_key: str, model: Optional[str] = None, timeout: float = 15.0, total_budget_s: float = 40.0,
                 temperature: float = 0.1, max_output_tokens: int = 1536) -> None:
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not configured")
        self._key = api_key
        self.chain = gemini_model_chain(model)
        self.timeout, self.total_budget_s = timeout, total_budget_s
        self.temperature, self.max_output_tokens = temperature, max_output_tokens
        self._deadline: Optional[float] = None
        # Once a model has answered, the rest of the run must stay on it: thinking models (Gemini 3.x) reject
        # history whose functionCall parts carry no thought_signature produced by themselves (HTTP 400).
        self._pinned: Optional[str] = None

    def start_budget(self) -> None:
        """One budget for the whole agent run (all steps), so the browser never times out first."""
        self._deadline = time.perf_counter() + self.total_budget_s
        self._pinned = None

    @property
    def pinned_model(self) -> Optional[str]:
        return self._pinned

    def _remaining(self) -> float:
        return (self._deadline - time.perf_counter()) if self._deadline else self.timeout

    def generate(self, contents: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]], system: str,
                 allow_tools: bool = True) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "contents": contents,
            "systemInstruction": {"parts": [{"text": system}]},
            "generationConfig": {"temperature": self.temperature, "maxOutputTokens": self.max_output_tokens},
        }
        if tools:
            body["tools"] = [{"functionDeclarations": tools}]
            body["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO" if allow_tools else "NONE"}}
        last_err = "no model tried"
        pinned = self._pinned
        # Overloads often pass within seconds: before the first answer the whole chain gets a second round.
        for n, model in enumerate([pinned] if pinned else self.chain * 2):
            if n == len(self.chain):
                time.sleep(SECOND_ROUND_DELAY_S)
            per_call = self.timeout if pinned else min(self.timeout, _FIRST_ANSWER_TIMEOUT_S)
            quota_retries = 1 if pinned else 0
            while True:
                remaining = self._remaining()
                if remaining < 2.0:
                    raise LLMTimeBudgetError(f"time budget exhausted ({last_err})")
                t0 = time.perf_counter()
                try:
                    resp = requests.post(_ENDPOINT.format(model=model), headers={"x-goog-api-key": self._key},
                                         json=body, timeout=min(per_call, remaining))
                except requests.RequestException as exc:
                    last_err = type(exc).__name__
                    break
                latency = (time.perf_counter() - t0) * 1000
                if resp.status_code == 200:
                    data = resp.json()
                    cand = (data.get("candidates") or [{}])[0]
                    parts = (cand.get("content") or {}).get("parts") or []
                    self._pinned = model
                    return {"parts": parts, "model": model, "usage": data.get("usageMetadata", {}),
                            "latency_ms": round(latency, 1), "finish_reason": cand.get("finishReason")}
                last_err = f"HTTP {resp.status_code}"
                # Mid-run the model cannot change (thought signatures): wait out a per-minute quota blip once.
                wait = min(_retry_delay_s(resp), _MAX_QUOTA_WAIT_S)
                if quota_retries and resp.status_code in (429, 503) and self._remaining() - wait > 4.0:
                    quota_retries -= 1
                    time.sleep(wait)
                    continue
                if resp.status_code not in _RETRYABLE:
                    raise LLMError(f"Gemini request failed ({last_err}): {resp.text[:160].replace(self._key, '****')}")
                break
        raise LLMError(f"all Gemini models failed ({last_err})")

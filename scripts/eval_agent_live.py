"""Live agent evaluation against Gemini (free tier): guard pass rate, tool choice, citations, latency, tokens.

Not part of CI (needs GEMINI_API_KEY and network). Writes data/rag/eval/agent_live_report.json and appends a
section to docs/rag_eval_report.md.

    python scripts/eval_agent_live.py
"""
from __future__ import annotations

import json
from pathlib import Path
import statistics
import sys
import time

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from brief.llm_summary import get_gemini_api_key  # noqa: E402
from rag.agent import run_agent  # noqa: E402
from rag.embeddings import GeminiEmbedder  # noqa: E402
from rag.index import load_index  # noqa: E402
from rag.llm import GeminiChatModel, LLMError  # noqa: E402
from rag.retriever import HybridRetriever  # noqa: E402
from rag.tools import ToolBox  # noqa: E402
from risk.config import load_risk_config  # noqa: E402
from risk.loan_book import generate_synthetic_loan_book  # noqa: E402

# (question, tools the answer needs, whether a regulation citation is expected)
CASES = [
    ("Hạn mức cho vay giao dịch ký quỹ của công ty chứng khoán được quy định thế nào?", {"search_regulations"}, True),
    ("Biên độ dao động giá trên HNX là bao nhiêu và văn bản nào quy định?", {"search_regulations"}, True),
    ("Nhà đầu tư nước ngoài có được giao dịch ký quỹ không?", {"search_regulations"}, True),
    ("Top 5 mã rủi ro cao nhất trên sàn HNX hôm nay và tỷ lệ ký quỹ đề xuất?", {"top_risk"}, False),
    ("Điểm rủi ro và hạng của HPG là bao nhiêu, yếu tố nào chi phối?", {"get_scorecard"}, False),
    ("Nếu thị trường giảm 15% kèm 3 phiên khóa sàn thì bao nhiêu tài khoản bị call margin?", {"run_stress_test"}, False),
    ("Hôm nay có những cảnh báo rủi ro mức HIGH nào?", {"get_alerts"}, False),
    ("SHS đang ở hạng nào, và theo quy định chứng khoán nào được phép giao dịch ký quỹ?",
     {"get_scorecard", "search_regulations"}, True),
    ("What is the daily price limit on HOSE, and how many accounts are force-sold in a 10% market drop?",
     {"search_regulations", "run_stress_test"}, True),
    ("Tỷ lệ ký quỹ ban đầu tối thiểu là bao nhiêu?", {"search_regulations"}, True),
]


def main() -> None:
    key = get_gemini_api_key()
    if not key:
        raise SystemExit("GEMINI_API_KEY is required")
    bundle = json.loads((_REPO / "web/public/data/dashboard_bundle.json").read_text(encoding="utf-8"))
    risk_cfg = load_risk_config()
    accounts = generate_synthetic_loan_book(bundle["scorecard"], risk_cfg=risk_cfg)["accounts"]
    bands = {str(k): float(v) for k, v in risk_cfg.get("price_bands", {}).items()}
    retriever = HybridRetriever(load_index(), embed_query=GeminiEmbedder(key).embed_query)
    rows = []
    for q, needed, needs_cite in CASES:
        box = ToolBox(lambda: bundle, lambda: accounts, bands, retriever)
        t0 = time.perf_counter()
        try:
            out = run_agent(q, box, GeminiChatModel(key, timeout=15.0, total_budget_s=38.0))
        except LLMError as exc:
            rows.append({"question": q, "error": str(exc)[:160]})
            print("ERROR", q[:50], exc)
            continue
        tools = [s["tool"] for s in out["steps"]]
        row = {
            "question": q, "tools": tools, "needed": sorted(needed), "tools_ok": needed <= set(tools),
            "guard_passed": out["guard"]["passed"], "repaired": out["guard"]["repaired"], "source": out["source"],
            "citations": len(out["citations"]), "cite_ok": (len(out["citations"]) > 0) if needs_cite else True,
            "latency_s": round(time.perf_counter() - t0, 2), "total_tokens": out["tokens"]["total_tokens"],
            "models": out["models"], "answer": out["answer"],
        }
        rows.append(row)
        print(f"{'OK ' if row['tools_ok'] and row['guard_passed'] else '-- '} {row['latency_s']:>5}s tools={tools} "
              f"guard={row['guard_passed']} cites={row['citations']} | {q[:60]}")
        time.sleep(4)  # stay well inside the free-tier per-minute quota
    done = [r for r in rows if "error" not in r]
    summary = {
        "n": len(rows), "errors": len(rows) - len(done),
        "guard_pass_rate": sum(r["guard_passed"] for r in done) / max(1, len(done)),
        "repaired": sum(r["repaired"] for r in done),
        "fallbacks": sum(r["source"] == "guard_fallback" for r in done),
        "tool_selection_accuracy": sum(r["tools_ok"] for r in done) / max(1, len(done)),
        "citation_rate_when_expected": (sum(r["cite_ok"] for r in done if r["needed"] and "search_regulations" in r["needed"])
                                        / max(1, sum(1 for r in done if "search_regulations" in r["needed"]))),
        "p50_latency_s": statistics.median([r["latency_s"] for r in done]) if done else None,
        "max_latency_s": max([r["latency_s"] for r in done]) if done else None,
        "median_total_tokens": statistics.median([r["total_tokens"] for r in done]) if done else None,
        "models": sorted({m for r in done for m in r["models"]}),
        "run_at": time.strftime("%Y-%m-%d %H:%M"),
    }
    out_path = _REPO / "data" / "rag" / "eval" / "agent_live_report.json"
    out_path.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md = _REPO / "docs" / "rag_eval_report.md"
    text = md.read_text(encoding="utf-8").split("\n## Live agent evaluation")[0].rstrip() + "\n"
    text += (
        "\n## Live agent evaluation (Gemini, free tier)\n\n"
        f"{summary['n']} questions mixing data tools and regulation search (`scripts/eval_agent_live.py`, run {summary['run_at']}, "
        f"models: {', '.join(summary['models'])}).\n\n"
        "| Metric | Value |\n|---|---:|\n"
        f"| Numeric-guard pass rate (final answers) | {summary['guard_pass_rate']:.0%} |\n"
        f"| Answers fixed by the one repair turn | {summary['repaired']} |\n"
        f"| Answers replaced by the deterministic fallback | {summary['fallbacks']} |\n"
        f"| Tool-selection accuracy (all required tools called) | {summary['tool_selection_accuracy']:.0%} |\n"
        f"| Citation rate when a regulation was needed | {summary['citation_rate_when_expected']:.0%} |\n"
        f"| Median / max end-to-end latency | {summary['p50_latency_s']} s / {summary['max_latency_s']} s |\n"
        f"| Median tokens per answer (prompt + output) | {summary['median_total_tokens']} |\n"
        f"| API errors | {summary['errors']} |\n\n"
        "| Question | Tools called | Guard | Citations | Latency |\n|---|---|---|---:|---:|\n"
    )
    for r in done:
        text += f"| {r['question']} | {', '.join(r['tools'])} | {'PASS' if r['guard_passed'] else 'FAIL'} | {r['citations']} | {r['latency_s']} s |\n"
    md.write_text(text, encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

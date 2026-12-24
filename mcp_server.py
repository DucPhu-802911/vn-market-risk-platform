"""MCP server exposing the VN Market Risk tools to any MCP client (Claude Desktop, Cursor, MCP Inspector).

Same tool implementations as the web agent (`rag/tools.py`), so an external assistant gets the same
point-in-time data and the same regulation search with citations.

    pip install -r requirements-mcp.txt
    python mcp_server.py                     # stdio transport

Claude Desktop config (claude_desktop_config.json):
    {"mcpServers": {"vn-market-risk": {"command": "python", "args": ["<repo>/mcp_server.py"]}}}
"""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from brief.llm_summary import get_gemini_api_key  # noqa: E402
from risk.config import load_risk_config  # noqa: E402
from risk.loan_book import generate_synthetic_loan_book  # noqa: E402
from rag.index import load_index  # noqa: E402
from rag.retriever import HybridRetriever  # noqa: E402
from rag.tools import ToolBox  # noqa: E402

BUNDLE = REPO / "web" / "public" / "data" / "dashboard_bundle.json"
mcp = FastMCP("vn-market-risk")


@lru_cache(maxsize=1)
def _bundle() -> Dict[str, Any]:
    return json.loads(BUNDLE.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _accounts() -> List[Dict[str, Any]]:
    return generate_synthetic_loan_book(_bundle()["scorecard"], risk_cfg=load_risk_config())["accounts"]


@lru_cache(maxsize=1)
def _box() -> ToolBox:
    key = get_gemini_api_key()
    embed = None
    if key:
        from rag.embeddings import interactive_embedder

        embed = interactive_embedder(key).embed_query
    bands = {str(k): float(v) for k, v in load_risk_config().get("price_bands", {}).items()}
    return ToolBox(_bundle, _accounts, bands, HybridRetriever(load_index(), embed_query=embed))


@mcp.tool()
def get_market() -> Dict[str, Any]:
    """Indices, rising and falling stocks and sector changes in the latest session."""
    return _box().get_market()


@mcp.tool()
def get_scorecard(ticker: str) -> Dict[str, Any]:
    """Point-in-time margin-risk scorecard of one HOSE/HNX ticker (score 0-100, tier A-E, margin ratio, drivers)."""
    return _box().get_scorecard(ticker)


@mcp.tool()
def top_risk(n: int = 5, exchange: str = "ALL", sector: Optional[str] = None,
             order: str = "highest") -> Dict[str, Any]:
    """Tickers by risk score, highest or lowest first, optionally filtered by exchange (HOSE/HNX) or ICB sector."""
    return _box().top_risk(n, exchange, sector, order)


@mcp.tool()
def run_stress_test(shock_pct: float, floor_lock_days: int = 0, target_sector: str = "ALL",
                    call_ltv: float = 0.70, force_sell_ltv: float = 0.85) -> Dict[str, Any]:
    """Stress the 5,000-account synthetic margin book with an equity shock and optional floor-lock days."""
    return _box().run_stress_test(shock_pct, floor_lock_days, target_sector, call_ltv, force_sell_ltv)


@mcp.tool()
def get_alerts(ticker: Optional[str] = None, severity: Optional[str] = None, limit: int = 10) -> Dict[str, Any]:
    """Active automated risk alerts (tier downgrades, score spikes, volume spikes, high-risk entries)."""
    return _box().get_alerts(ticker, severity, limit)


@mcp.tool()
def search_regulations(query: str, k: int = 4) -> Dict[str, Any]:
    """Hybrid search over Vietnamese securities regulations and methodology docs; returns cited passages."""
    box = _box()
    box.citations = []
    return box.search_regulations(query, k)


if __name__ == "__main__":
    mcp.run()

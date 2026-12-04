"""EOD OHLCV ingestion client with multi-source fallback and cross-source DQ reconciliation."""

from ingestion.client import IngestionClient, check_price_discrepancy

__all__ = ["IngestionClient", "check_price_discrepancy"]

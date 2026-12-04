-- One-time Unity Catalog Bootstrap for Databricks Free Edition
-- Workspace: https://<your-workspace>.cloud.databricks.com/?o=<your-workspace-id>
-- Open Sharing ID: <your-opensharing-id>

CREATE CATALOG IF NOT EXISTS vnmarket
COMMENT 'Vietnam Equity Market Data & Margin Risk Analytics Platform';

USE CATALOG vnmarket;

CREATE SCHEMA IF NOT EXISTS bronze COMMENT 'Raw EOD market files & ingestion audit';
CREATE SCHEMA IF NOT EXISTS silver COMMENT 'Cleaned OHLCV, dimensions, point-in-time index membership, and DQ quarantine';
CREATE SCHEMA IF NOT EXISTS gold   COMMENT 'Margin risk scorecard, synthetic stress tests, alerts, morning brief, and pipeline_runs';

CREATE VOLUME IF NOT EXISTS vnmarket.bronze.raw
COMMENT 'Raw daily JSON/CSV API payloads uploaded by GitHub Actions';

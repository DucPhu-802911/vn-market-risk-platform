"""YAML configuration loaders for risk weights, equity universe, and alert thresholds."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config"


def _load_yaml(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in YAML config: {path}")
    return data


def load_risk_config(config_dir: Path | str | None = None) -> Dict[str, Any]:
    """Load `config/risk_weights.yml` and validate that factor weights sum to 1.0."""
    base = Path(config_dir) if config_dir else DEFAULT_CONFIG_DIR
    cfg = _load_yaml(base / "risk_weights.yml")
    weights = cfg.get("weights", {})
    total_weight = sum(float(v) for v in weights.values())
    if abs(total_weight - 1.0) > 1e-6:
        raise ValueError(f"Risk weights must sum to 1.0, got {total_weight:.6f}")
    return cfg


def load_universe_config(config_dir: Path | str | None = None) -> Dict[str, Any]:
    """Load `config/universe.yml` with HNX30 and VN30 metadata."""
    base = Path(config_dir) if config_dir else DEFAULT_CONFIG_DIR
    return _load_yaml(base / "universe.yml")


def load_alerts_config(config_dir: Path | str | None = None) -> Dict[str, Any]:
    """Load `config/alerts.yml` with alert rule thresholds."""
    base = Path(config_dir) if config_dir else DEFAULT_CONFIG_DIR
    return _load_yaml(base / "alerts.yml")


def get_ticker_metadata_map(universe_cfg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Build a lookup dict ticker -> metadata across every universe group (incl. benchmark indices)."""
    mapping: Dict[str, Dict[str, Any]] = {}
    for group in ("indices", "vn30", "hose_mid", "hnx30"):
        for item in universe_cfg.get(group, []):
            mapping[str(item["ticker"]).upper()] = dict(item)
    return mapping

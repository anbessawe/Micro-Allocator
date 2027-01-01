"""
Configuration loader for the micro-allocator.

Reads config.yaml and normalizes monetary/percentage fields into Decimal so
callers never touch floats for money.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Optional

import yaml


DECIMAL_KEYS = {
    "monthly_deposit",
    "expected_annual_return",
    "tax_rate",
    "tax_sgov_batch",
    "min_order",
}
DECIMAL_MAP_KEYS = {"splits", "core_weights"}
BOOL_KEYS = {"bear_core_dip", "core_rotation"}


DEFAULT_CONFIG: Dict[str, Any] = {
    "monthly_deposit": Decimal("100.00"),
    "expected_annual_return": Decimal("0.10"),
    "splits": {
        "core": Decimal("0.65"),
        "radar": Decimal("0.20"),
        "shield": Decimal("0.15"),
    },
    "core_weights": {"VOO": Decimal("0.75"), "QQQ": Decimal("0.25")},
    "shield_ticker": "SGOV",
    "sma_days": 200,
    "tax_rate": Decimal("0.27"),
    "tax_sgov_batch": Decimal("25.00"),
    "wash_days": 31,
    "min_order": Decimal("10.00"),
    "watchlist": [],
    "llm_model": "Qwen4-35B-A3B-Uncensored-oQ4e-mtp",
    "llm_timeout": 300.0,
    # Strategy toggles (default to the conservative original behavior).
    "bear_core_dip": False,
    "core_rotation": False,
    "rotation_floor": "0.25",
    "radar_etf": "",
    "income_ticker": "",
}


def _to_decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """
    Load configuration from YAML, applying defaults for missing fields.

    Args:
        path: Optional path to a YAML file. Defaults to config.yaml in the
              current working directory when present.

    Returns:
        Configuration dictionary with monetary values as Decimal.
    """
    config: Dict[str, Any] = dict(DEFAULT_CONFIG)
    config["splits"] = dict(DEFAULT_CONFIG["splits"])
    config["core_weights"] = dict(DEFAULT_CONFIG["core_weights"])
    config["watchlist"] = list(DEFAULT_CONFIG["watchlist"])

    resolved = Path(path) if path else Path("config.yaml")
    if not resolved.exists():
        return config

    with resolved.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}

    for key, value in raw.items():
        if key in DECIMAL_KEYS:
            config[key] = _to_decimal(value)
        elif key in DECIMAL_MAP_KEYS and isinstance(value, dict):
            config[key] = {str(k): _to_decimal(v) for k, v in value.items()}
        elif key in BOOL_KEYS:
            config[key] = bool(value)
        else:
            config[key] = value

    return config

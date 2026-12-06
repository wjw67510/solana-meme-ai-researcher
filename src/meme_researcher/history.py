from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def _positive(value: Any) -> bool:
    """Return True only for finite, strictly positive numeric values."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


def append_snapshot(path: Path, report: dict[str, Any]) -> bool:
    """Append one valid observation; return False when it contains no usable prices."""
    results = report.get("results", [])
    if not isinstance(results, list):
        return False

    observations = []
    for item in results:
        if not isinstance(item, dict):
            continue
        address = str(item.get("token_address") or "").strip()
        price = item.get("price_usd")
        if not address or not _positive(price):
            continue
        observations.append({
            "token_address": address,
            "price_usd": str(price),
            "research_score": item.get("research_score"),
        })

    # Do not write empty snapshots after provider failures: they break adjacent
    # observation comparisons and make outages look like genuine market history.
    if not observations:
        return False

    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "generated_at": report.get("generated_at"),
        "results": observations,
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True


def _valid_observations(row: Any) -> dict[str, float]:
    if not isinstance(row, dict):
        return {}
    items = row.get("results")
    if not isinstance(items, list):
        return {}
    prices: dict[str, float] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        address = str(item.get("token_address") or "").strip()
        price = item.get("price_usd")
        if address and _positive(price):
            prices[address] = float(price)
    return prices


def review_history(path: Path) -> dict[str, Any]:
    """Compare valid adjacent snapshots; malformed rows are ignored safely."""
    if not path.exists():
        return {
            "sample_count": 0,
            "average_forward_return_pct": None,
            "positive_rate_pct": None,
            "note": "尚无历史快照",
        }

    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except (json.JSONDecodeError, TypeError):
                    continue
                if isinstance(row, dict) and _valid_observations(row):
                    rows.append(row)
    except (OSError, UnicodeError):
        return {
            "sample_count": 0,
            "average_forward_return_pct": None,
            "positive_rate_pct": None,
            "note": "历史文件无法读取；请检查文件权限或编码",
        }

    returns: list[float] = []
    for previous, current in zip(rows, rows[1:]):
        old_prices = _valid_observations(previous)
        new_prices = _valid_observations(current)
        for address, old_price in old_prices.items():
            new_price = new_prices.get(address)
            if new_price is not None:
                change = (new_price / old_price - 1.0) * 100.0
                if math.isfinite(change):
                    returns.append(change)

    if not returns:
        return {
            "sample_count": 0,
            "average_forward_return_pct": None,
            "positive_rate_pct": None,
            "note": "连续有效快照尚未匹配到相同代币；继续积累数据",
        }
    return {
        "sample_count": len(returns),
        "average_forward_return_pct": round(sum(returns) / len(returns), 4),
        "positive_rate_pct": round(
            sum(1 for value in returns if value > 0) / len(returns) * 100, 2
        ),
        "note": "仅为相邻采集时点的观察结果，不代表可交易收益；样本可能存在幸存者偏差",
    }

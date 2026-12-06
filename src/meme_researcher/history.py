from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def append_snapshot(path: Path, report: dict[str, Any]) -> None:
    """Append one timestamped observation. Never rewrites or fabricates prior data."""
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "generated_at": report.get("generated_at"),
        "results": [
            {
                "chain": item.get("chain", "solana"),
                "token_address": item.get("token_address"),
                "creator_address": item.get("creator_address"),
                "launchpad": item.get("launchpad"),
                "price_usd": item.get("price_usd"),
                "research_score": item.get("research_score"),
            }
            for item in report.get("results", [])
            if item.get("token_address") and _positive(item.get("price_usd"))
        ],
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def _positive(value: Any) -> bool:
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def review_history(path: Path) -> dict[str, Any]:
    """Compare only adjacent snapshots: earlier score vs later observed price."""
    if not path.exists():
        return {"sample_count": 0, "average_forward_return_pct": None, "positive_rate_pct": None, "note": "尚无历史快照"}
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
        except json.JSONDecodeError:
            continue
    returns: list[float] = []
    for previous, current in zip(rows, rows[1:]):
        current_prices = {
            (item.get("chain", "solana"), item.get("token_address")): float(item["price_usd"])
            for item in current.get("results", [])
            if item.get("token_address") and _positive(item.get("price_usd"))
        }
        for item in previous.get("results", []):
            address = (item.get("chain", "solana"), item.get("token_address"))
            old_price = item.get("price_usd")
            if address in current_prices and _positive(old_price):
                returns.append((current_prices[address] / float(old_price) - 1.0) * 100.0)
    if not returns:
        return {"sample_count": 0, "average_forward_return_pct": None, "positive_rate_pct": None, "note": "连续快照尚未匹配到相同代币；继续积累数据"}
    return {
        "sample_count": len(returns),
        "average_forward_return_pct": round(sum(returns) / len(returns), 4),
        "positive_rate_pct": round(sum(1 for value in returns if value > 0) / len(returns) * 100, 2),
        "note": "仅为相邻采集时点的观察结果，不代表可交易收益；样本可能存在幸存者偏差",
    }

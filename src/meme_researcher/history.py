from __future__ import annotations

import json
from datetime import datetime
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
                "liquidity_usd": item.get("liquidity_usd"),
            }
            for item in report.get("results", [])
            if item.get("token_address") and (_positive(item.get("price_usd")) or _positive(item.get("liquidity_usd")))
        ],
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_liquidity_observations(
    path: Path,
    chain: str,
    token_address: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Read only persisted, timestamped liquidity snapshots for this chain/token."""
    if not path.exists() or not chain or not token_address or limit <= 0:
        return []
    observations: list[dict[str, Any]] = []
    target = (chain.lower(), token_address.lower())
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            snapshot = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(snapshot, dict):
            continue
        generated_at = snapshot.get("generated_at")
        try:
            timestamp = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError, OverflowError):
            continue
        for item in snapshot.get("results", []):
            if not isinstance(item, dict):
                continue
            identity = (str(item.get("chain") or "solana").lower(),
                        str(item.get("token_address") or "").lower())
            if identity != target:
                continue
            try:
                liquidity = float(item.get("liquidity_usd"))
            except (TypeError, ValueError):
                continue
            if liquidity < 0 or liquidity != liquidity or liquidity == float("inf"):
                continue
            observations.append({
                "timestamp": timestamp,
                "liquidity_usd": round(liquidity, 2),
            })
    observations.sort(key=lambda row: row["timestamp"])
    # Collapse repeated timestamps; latest row wins without inventing an observation.
    deduplicated: dict[float, dict[str, Any]] = {}
    for observation in observations:
        deduplicated[observation["timestamp"]] = observation
    return list(deduplicated.values())[-limit:]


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

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
        return number if number > 0 else None
    except (TypeError, ValueError):
        return None


def analyze_creator_history(results: list[dict[str, Any]], snapshot_path: Path) -> dict[str, Any]:
    """Summarize only previously persisted observations for each explicit creator wallet."""
    history: dict[str, dict[str, dict[str, Any]]] = {}
    if snapshot_path.exists():
        for line in snapshot_path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            tokens = row.get("results", []) if isinstance(row, dict) else []
            for token in tokens:
                if not isinstance(token, dict):
                    continue
                creator = str(token.get("creator_address") or "").strip().lower()
                address = str(token.get("token_address") or "").strip().lower()
                price = _positive(token.get("price_usd"))
                if not creator or not address or price is None:
                    continue
                entry = history.setdefault(creator, {}).setdefault(address, {"first_price": price, "last_price": price, "observations": 0})
                entry["last_price"] = price
                entry["observations"] += 1

    by_creator: dict[str, dict[str, Any]] = {}
    for item in results:
        creator = str(item.get("creator_address") or "").strip()
        address = str(item.get("token_address") or "").strip().lower()
        if not creator:
            item["creator_history_status"] = "unknown_no_creator_address"
            item["creator_history"] = None
            continue
        prior = {token: data for token, data in history.get(creator.lower(), {}).items() if token != address}
        returns = [(data["last_price"] / data["first_price"] - 1) * 100 for data in prior.values() if data["observations"] >= 2 and data["first_price"] > 0]
        summary = {
            "status": "observed" if prior else "no_prior_observed_tokens",
            "prior_observed_token_count": len(prior),
            "prior_tokens_with_multiple_price_observations": len(returns),
            "observed_return_avg_pct": round(sum(returns) / len(returns), 2) if returns else None,
            "observed_return_positive_count": sum(value > 0 for value in returns) if returns else None,
            "note": "仅统计本系统此前实际记录且有明确相同创建者地址的代币；不是完整发行清单，也不是胜率或未来收益预测。",
        }
        item["creator_history"] = summary
        item["creator_history_status"] = summary["status"]
        by_creator[creator.lower()] = summary

    return {
        "creators_checked": len(by_creator),
        "creators_with_prior_observed_tokens": sum(1 for value in by_creator.values() if value["prior_observed_token_count"] > 0),
        "creator_summaries": by_creator,
        "note": "只使用此前快照；当前扫描不会被算作自己的历史。没有明确创建者地址或历史样本时保持未知。",
    }

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from meme_researcher.identity import normalize_chain_address


def _number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _identity(item: dict[str, Any]) -> str:
    chain = str(item.get("chain") or "").lower()
    return f"{chain}:{normalize_chain_address(chain, item.get('token_address'))}"


def track_early_flow(results: list[dict[str, Any]], path: Path) -> dict[str, Any]:
    """Persist per-scan early-flow observations and compare against the previous scan.

    Missing wallet-level provenance stays unknown. This does not infer sniper,
    creator-linked, or insider wallets from aggregate buyer counts.
    """
    previous: dict[str, dict[str, Any]] = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            rows = raw.get("tokens") if isinstance(raw, dict) else {}
            if isinstance(rows, dict):
                previous = rows
        except (OSError, ValueError, TypeError):
            previous = {}

    now = datetime.now(timezone.utc).isoformat()
    current: dict[str, dict[str, Any]] = {}
    observed = 0
    liquidity_rising = 0
    liquidity_falling = 0
    buyers_growing = 0
    for item in results:
        key = _identity(item)
        if not key.split(":", 1)[-1]:
            continue
        old = previous.get(key, {})
        liquidity = _number(item.get("liquidity_usd"))
        buyers5 = _number(item.get("buyers_5m"))
        buyers15 = _number(item.get("buyers_15m"))
        buys5 = _number(item.get("buys_5m"))
        sells5 = _number(item.get("sells_5m"))
        snapshot = {
            "observed_at": now,
            "liquidity_usd": liquidity,
            "buyers_5m": buyers5,
            "buyers_15m": buyers15,
            "buys_5m": buys5,
            "sells_5m": sells5,
            "creator_address": item.get("creator_address"),
            "launch_wallet": item.get("launch_wallet"),
            "sniper_wallets": item.get("sniper_wallets") if isinstance(item.get("sniper_wallets"), list) else None,
        }
        old_liquidity = _number(old.get("liquidity_usd"))
        old_buyers5 = _number(old.get("buyers_5m"))
        liquidity_delta = (
            round(liquidity - old_liquidity, 2)
            if liquidity is not None and old_liquidity is not None else None
        )
        buyer_delta = (
            int(buyers5 - old_buyers5)
            if buyers5 is not None and old_buyers5 is not None else None
        )
        item["early_flow"] = {
            "snapshot_available": True,
            "liquidity_delta_usd_since_previous_scan": liquidity_delta,
            "unique_buyers_5m_delta_since_previous_scan": buyer_delta,
            "buy_sell_ratio_5m": round(buys5 / sells5, 3) if buys5 is not None and sells5 not in (None, 0) else None,
            "creator_address": snapshot["creator_address"],
            "launch_wallet": snapshot["launch_wallet"],
            "creator_wallet_linkage": "known_from_source" if snapshot["creator_address"] or snapshot["launch_wallet"] else "unknown",
            "sniper_wallets": snapshot["sniper_wallets"],
            "sniper_wallet_status": "provided_by_source" if snapshot["sniper_wallets"] is not None else "not_available",
            "note": "买家/流动性变化仅比较相邻扫描；创建者关联与狙击钱包只接受来源明确给出的钱包级证据",
        }
        if old:
            observed += 1
            if liquidity_delta is not None:
                liquidity_rising += int(liquidity_delta > 0)
                liquidity_falling += int(liquidity_delta < 0)
            if buyer_delta is not None:
                buyers_growing += int(buyer_delta > 0)
        current[key] = snapshot

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"updated_at": now, "tokens": current}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return {
        "status": "ok",
        "tokens_current": len(current),
        "tokens_compared_with_previous_scan": observed,
        "liquidity_rising_count": liquidity_rising,
        "liquidity_falling_count": liquidity_falling,
        "unique_buyers_5m_growing_count": buyers_growing,
        "creator_wallet_linkage_known_count": sum(1 for row in current.values() if row.get("creator_address") or row.get("launch_wallet")),
        "sniper_wallet_data_available_count": sum(1 for row in current.values() if isinstance(row.get("sniper_wallets"), list)),
        "note": "未提供钱包级交易明细的来源不会被推断为已识别狙击钱包或创建者关联钱包；首轮扫描只建基线，下一轮才可比较变化。",
    }

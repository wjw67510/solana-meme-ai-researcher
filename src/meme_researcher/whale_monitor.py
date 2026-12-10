from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any


def _finite(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _wallet_key(chain: str, address: Any) -> str:
    value = str(address or "").strip()
    if chain in {"bsc", "base", "ethereum"} and value[:2].lower() == "0x":
        return value.lower()
    return value


def holder_snapshot_is_fresh(checked_at: Any, now_unix: int, max_age_seconds: int = 900) -> bool:
    """Only compare recent swaps with a holder snapshot no older than 15 minutes."""
    if not isinstance(checked_at, str) or not checked_at.strip():
        return False
    try:
        checked = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        age = float(now_unix) - checked.astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError, OverflowError):
        return False
    return -60 <= age <= max(1, int(max_age_seconds))


def evaluate_whale_sell_pressure(
    trades: list[dict[str, Any]],
    top_holders: list[dict[str, Any]],
    *,
    chain: str,
    liquidity_usd: Any,
    feed_complete: bool,
    holder_snapshot_complete: bool,
) -> dict[str, Any]:
    """Detect material sells by known top-10 holders; incomplete feeds never alert."""
    chain_key = str(chain or "").strip().lower()
    if (not feed_complete or not holder_snapshot_complete
            or not isinstance(top_holders, list) or len(top_holders) < 10):
        return {
            "status": "unattested_or_incomplete",
            "alert": False,
            "reasons": [],
            "matched_seller_count": 0,
            "sell_volume_usd": None,
        }

    known = {}
    for holder in top_holders[:10]:
        if not isinstance(holder, dict):
            continue
        address = _wallet_key(chain_key, holder.get("address"))
        percent = _finite(holder.get("percent"))
        if address and percent is not None and percent > 0:
            known[address] = percent
    if len(known) < 10:
        return {
            "status": "insufficient_holder_addresses",
            "alert": False,
            "reasons": [],
            "matched_seller_count": 0,
            "sell_volume_usd": None,
        }

    liquidity = _finite(liquidity_usd)
    if liquidity is None or liquidity <= 0:
        return {
            "status": "liquidity_unknown",
            "alert": False,
            "reasons": [],
            "matched_seller_count": 0,
            "sell_volume_usd": None,
        }

    sells_by_wallet: dict[str, float] = {}
    seen_transactions: set[str] = set()
    for trade in trades or []:
        if not isinstance(trade, dict) or str(trade.get("side") or "").lower() != "sell":
            continue
        wallet = _wallet_key(chain_key, trade.get("wallet_address"))
        if wallet not in known:
            continue
        tx_hash = str(trade.get("tx_hash") or "").strip()
        if tx_hash and tx_hash in seen_transactions:
            continue
        if tx_hash:
            seen_transactions.add(tx_hash)
        volume = _finite(trade.get("volume_usd"))
        if volume is None or volume <= 0:
            continue
        sells_by_wallet[wallet] = sells_by_wallet.get(wallet, 0.0) + volume

    total = sum(sells_by_wallet.values())
    count = len(sells_by_wallet)
    single_threshold = max(1500.0, liquidity * 0.02)
    multi_threshold = max(3000.0, liquidity * 0.03)
    top3 = {_wallet_key(chain_key, item.get("address")) for item in top_holders[:3] if isinstance(item, dict)}
    top3_sell = sum(volume for wallet, volume in sells_by_wallet.items() if wallet in top3)
    reasons = []
    if top3_sell >= single_threshold:
        reasons.append(
            f"前3大持有人出现链上卖出，已识别卖出额约${top3_sell:,.0f}（5分钟窗口）"
        )
    if count >= 2 and total >= multi_threshold:
        reasons.append(
            f"{count}名前十持有人在5分钟内出现卖出，合计约${total:,.0f}"
        )
    return {
        "status": "alert" if reasons else "clear",
        "alert": bool(reasons),
        "reasons": reasons,
        "matched_seller_count": count,
        "sell_volume_usd": round(total, 2),
        "matched_wallets": sorted(sells_by_wallet),
        "feed_complete": True,
        "holder_snapshot_complete": True,
    }

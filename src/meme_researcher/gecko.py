from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from meme_researcher.identity import normalize_chain_address

GECKO_NETWORKS = {
    "solana": "solana",
    "bsc": "bsc",
    "base": "base",
    "ethereum": "eth",
}


def _num(value: Any) -> float:
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _optional_num(value: Any) -> float | None:
    """Parse provider metrics without converting missing or malformed data to zero."""
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _rounded_optional(value: Any, digits: int = 2) -> float | None:
    number = _optional_num(value)
    return round(number, digits) if number is not None else None


def _integer_optional(value: Any) -> int | None:
    number = _optional_num(value)
    return int(number) if number is not None else None


def _token_address(token_id: str, network: str) -> str:
    prefix = f"{network}_"
    return token_id[len(prefix):] if token_id.lower().startswith(prefix) else token_id


def discover_gecko_new_pools(
    get_json: Callable[[str], Any],
    chain: str,
    limit: int = 30,
    feed: str = "new_pools",
) -> list[dict[str, Any]]:
    """Read public GeckoTerminal new/trending pools; no API key required."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be an integer between 1 and 200")
    if feed not in {"new_pools", "trending_pools"}:
        raise ValueError("feed must be new_pools or trending_pools")
    network = GECKO_NETWORKS.get(chain)
    if not network:
        return []
    payload = get_json(
        f"https://api.geckoterminal.com/api/v2/networks/{network}/{feed}"
        "?include=base_token,quote_token,dex&page=1"
    )
    if not isinstance(payload, dict):
        return []
    included = payload.get("included") or []
    tokens = {
        str(item.get("id") or ""): item.get("attributes") or {}
        for item in included
        if isinstance(item, dict) and item.get("type") == "token"
    }
    rows: dict[str, dict[str, Any]] = {}
    observed_at_unix = datetime.now(timezone.utc).timestamp()
    for pool in payload.get("data") or []:
        if not isinstance(pool, dict):
            continue
        attrs = pool.get("attributes") or {}
        relationships = pool.get("relationships") or {}
        base_ref = ((relationships.get("base_token") or {}).get("data") or {})
        token_id = str(base_ref.get("id") or "")
        token = tokens.get(token_id, {})
        address = str(token.get("address") or _token_address(token_id, network)).strip()
        if not address:
            continue
        txns = attrs.get("transactions") or {}
        volume = attrs.get("volume_usd") or {}
        changes = attrs.get("price_change_percentage") or {}
        m5 = txns.get("m5") or {}
        m15 = txns.get("m15") or {}
        h1 = txns.get("h1") or {}
        h24 = txns.get("h24") or {}
        created = attrs.get("pool_created_at")
        age_hours = None
        created_unix = None
        future_creation_timestamp = False
        if created:
            try:
                dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                now = datetime.now(timezone.utc)
                if dt > now:
                    future_creation_timestamp = True
                else:
                    created_unix = dt.timestamp()
                    age_hours = max(0.0, (now - dt).total_seconds() / 3600)
            except (TypeError, ValueError, OverflowError):
                pass
        row = {
            "chain": chain,
            "token_address": address,
            "token_name": token.get("name") or attrs.get("name") or "Unknown",
            "token_symbol": token.get("symbol") or "N/A",
            "price_usd": attrs.get("base_token_price_usd"),
            "liquidity_usd": _rounded_optional(attrs.get("reserve_in_usd")),
            "volume_24h_usd": _rounded_optional(volume.get("h24")),
            "volume_5m_usd": _rounded_optional(volume.get("m5")),
            "volume_15m_usd": _rounded_optional(volume.get("m15")),
            "buys_24h": _integer_optional(h24.get("buys")),
            "sells_24h": _integer_optional(h24.get("sells")),
            "buyers_24h": _integer_optional(h24.get("buyers")),
            "sellers_24h": _integer_optional(h24.get("sellers")),
            "buys_5m": _integer_optional(m5.get("buys")),
            "sells_5m": _integer_optional(m5.get("sells")),
            "buyers_5m": _integer_optional(m5.get("buyers")),
            "sellers_5m": _integer_optional(m5.get("sellers")),
            "buys_15m": _integer_optional(m15.get("buys")),
            "sells_15m": _integer_optional(m15.get("sells")),
            "buyers_15m": _integer_optional(m15.get("buyers")),
            "sellers_15m": _integer_optional(m15.get("sellers")),
            "buys_1h": _integer_optional(h1.get("buys")),
            "sells_1h": _integer_optional(h1.get("sells")),
            "price_change_5m_pct": _rounded_optional(changes.get("m5")),
            "price_change_15m_pct": _rounded_optional(changes.get("m15")),
            "price_change_30m_pct": _rounded_optional(changes.get("m30")),
            "price_change_1h_pct": _rounded_optional(changes.get("h1")),
            "price_change_6h_pct": _rounded_optional(changes.get("h6")),
            "price_change_24h_pct": _rounded_optional(changes.get("h24")),
            "fdv_usd": _rounded_optional(attrs.get("fdv_usd")),
            "market_cap_usd": _rounded_optional(attrs.get("market_cap_usd")),
            "pool_age_hours": round(age_hours, 3) if age_hours is not None else None,
            "pool_created_at_unix": created_unix,
            "gecko_observed_at_unix": observed_at_unix,
            "pair_address": str(attrs.get("address") or ""),
            "url": f"https://www.geckoterminal.com/{network}/pools/{attrs.get('address') or ''}",
            "sources": ["GeckoTerminal"],
            "gecko_new_pool": feed == "new_pools",
            "gecko_trending_pool": feed == "trending_pools",
            "research_score": 0,
            "risk_flags": (["由 GeckoTerminal 新池列表发现；尚待 DexScreener 或其他市场数据交叉验证"]
                           + (["池创建时间位于未来，已丢弃该时间证据"] if future_creation_timestamp else [])),
            "score_explanation": "新池雷达记录，不是推荐",
        }
        # A token mint can have several independent pools. Deduplicate only the
        # exact chain + token + pool tuple; token-only dedup silently drops new pools.
        pool_address = str(row.get("pair_address") or "").strip()
        if pool_address:
            key = (normalize_chain_address(chain, address), normalize_chain_address(chain, pool_address))
        else:
            # Keep unscoped observations separate: without a pool address they
            # cannot safely share market, swap, security or paper-trading evidence.
            key = (normalize_chain_address(chain, address), f"unscoped:{len(rows)}")
        previous = rows.get(key)
        current_liquidity = _optional_num(row.get("liquidity_usd"))
        previous_liquidity = _optional_num(previous.get("liquidity_usd")) if previous else None
        if previous is None or (
            current_liquidity is not None
            and (previous_liquidity is None or current_liquidity > previous_liquidity)
        ):
            rows[key] = row
        if len(rows) >= limit:
            break
    return list(rows.values())



def fetch_gecko_pool_trades(
    get_json: Callable[[str], Any],
    chain: str,
    pool_address: str,
    post_json: Callable[..., Any] | None = None,
    rpc_urls: list[str] | None = None,
    max_rpc_signatures: int = 20,
    rpc_request_budget: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Fetch public recent pool trades; retain only provider-classified buy/sell swaps."""
    network = GECKO_NETWORKS.get(chain)
    if not network or not pool_address:
        return []
    payload = get_json(
        f"https://api.geckoterminal.com/api/v2/networks/{network}/pools/{pool_address}/trades"
    )
    if not isinstance(payload, dict):
        return [{"_invalid_trade_rows": 1, "source": "GeckoTerminal"}]
    rows = []
    rejected_rows = 0
    data = payload.get("data")
    if not isinstance(data, list):
        return [{"_invalid_trade_rows": 1, "source": "GeckoTerminal"}]
    now_unix = datetime.now(timezone.utc).timestamp()
    for item in data:
        if not isinstance(item, dict):
            rejected_rows += 1
            continue
        attrs = item.get("attributes")
        if not isinstance(attrs, dict):
            rejected_rows += 1
            continue
        raw_side = attrs.get("kind")
        side = str(raw_side or "").strip().lower()
        if side not in {"buy", "sell"}:
            if raw_side is None or not str(raw_side).strip():
                rejected_rows += 1
            continue
        raw_wallet = attrs.get("tx_from_address")
        if not isinstance(raw_wallet, str):
            rejected_rows += 1
            continue
        wallet = raw_wallet.strip()
        timestamp_raw = attrs.get("block_timestamp")
        if not wallet or not timestamp_raw:
            rejected_rows += 1
            continue
        try:
            timestamp = datetime.fromisoformat(str(timestamp_raw).replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            timestamp_unix = timestamp.timestamp()
        except (TypeError, ValueError, OverflowError):
            rejected_rows += 1
            continue
        if timestamp_unix > now_unix:
            rejected_rows += 1
            continue
        # GeckoTerminal kind is the explicit pool-side direction. The token
        # amount is "to" on buys and "from" on sells.
        raw_amount = attrs.get("to_token_amount") if side == "buy" else attrs.get("from_token_amount")
        if isinstance(raw_amount, bool):
            rejected_rows += 1
            continue
        amount = _optional_num(raw_amount)
        if amount is None or amount <= 0:
            rejected_rows += 1
            continue
        raw_volume_usd = attrs.get("volume_in_usd")
        volume_usd = None if isinstance(raw_volume_usd, bool) else _optional_num(raw_volume_usd)
        if volume_usd is not None and volume_usd <= 0:
            volume_usd = None
        slot = attrs.get("block_number")
        try:
            slot = int(slot) if slot is not None else None
        except (TypeError, ValueError):
            slot = None
        rows.append({
            "timestamp": timestamp_unix,
            "slot": slot,
            "wallet_address": wallet,
            "buyer_wallet": wallet if side == "buy" else None,
            "seller_wallet": wallet if side == "sell" else None,
            "side": side,
            "token_delta": amount,
            "tx_hash": attrs.get("tx_hash") or item.get("id"),
            "volume_usd": volume_usd,
            "source": "GeckoTerminal",
        })
    if rejected_rows:
        # Keep malformed provider rows visible to downstream risk analysis;
        # silently dropping a malformed sell could make the remaining feed look bullish.
        rows.append({"_invalid_trade_rows": rejected_rows, "source": "GeckoTerminal"})
    if chain == "solana" and callable(post_json) and rows:
        from meme_researcher.solana_swap_events import attach_raydium_clmm_event_ids
        rows = attach_raydium_clmm_event_ids(
            rows,
            pool_address,
            post_json,
            rpc_urls=rpc_urls,
            max_signatures=max_rpc_signatures,
            request_budget=rpc_request_budget,
        )
    return rows

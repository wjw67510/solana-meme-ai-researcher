from __future__ import annotations

import json
import math
import os
from typing import Any

from meme_researcher.identity import normalize_chain_address
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://prod.ave-api.com/v2"


class AveAPIError(RuntimeError):
    pass


def _request(path: str, params: dict[str, Any] | None = None, timeout: int = 20) -> Any:
    key = os.getenv("AVE_API_KEY", "").strip()
    if not key:
        raise AveAPIError("AVE_API_KEY is not configured")
    url = f"{BASE}{path}"
    if params:
        url += "?" + urlencode(params)
    request = Request(url, headers={"X-API-KEY": key, "Accept": "application/json", "User-Agent": "multi-chain-meme-researcher/0.6"})
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("status") not in (1, "1", True):
        raise AveAPIError(str(payload.get("msg", "AVE API returned an unsuccessful response")) if isinstance(payload, dict) else "Unexpected AVE response")
    return payload.get("data")


def _items(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("list", "tokens", "items", "data"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
    return []


def _token_supply_observations(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize AVE's human-unit supply fields without inventing missing supply."""
    appendix: dict[str, Any] = {}
    raw_appendix = row.get("appendix")
    if isinstance(raw_appendix, str) and raw_appendix.strip():
        try:
            parsed = json.loads(raw_appendix)
            if isinstance(parsed, dict):
                appendix = parsed
        except (TypeError, ValueError):
            appendix = {}

    total_supply = _strict_num(row.get("total"))
    if total_supply is None:
        total_supply = _strict_num(appendix.get("totalSupply"))
    if total_supply is not None and total_supply <= 0:
        total_supply = None

    circulating_supply = _strict_num(
        row.get("circulating_supply") if row.get("circulating_supply") is not None
        else row.get("circulatingSupply")
    )
    circulating_basis = "provider_reported" if circulating_supply is not None else None
    price = _strict_num(row.get("current_price_usd"))
    market_cap = _strict_num(row.get("market_cap"))
    if circulating_supply is None and price is not None and price > 0 and market_cap is not None and market_cap > 0:
        circulating_supply = market_cap / price
        circulating_basis = "estimated_from_ave_market_cap_div_price"
    if circulating_supply is not None and circulating_supply <= 0:
        circulating_supply = None
        circulating_basis = None

    circulating_pct = None
    if total_supply is not None and circulating_supply is not None:
        # Do not publish an impossible percentage when providers disagree.
        if circulating_supply <= total_supply * 1.05:
            circulating_pct = round(min(100.0, circulating_supply / total_supply * 100), 4)
        else:
            circulating_supply = None
            circulating_basis = None

    mintable_raw = row.get("is_mintable")
    mintable = None
    if mintable_raw in (0, "0", False):
        mintable = False
    elif mintable_raw in (1, "1", True):
        mintable = True

    scarcity_band = None
    if total_supply is not None:
        scarcity_band = (
            "under_21m_reference" if total_supply <= 21_000_000
            else "21m_to_100m" if total_supply <= 100_000_000
            else "100m_to_1b" if total_supply <= 1_000_000_000
            else "over_1b"
        )
    return {
        "total_supply": total_supply,
        "circulating_supply": circulating_supply,
        "circulating_supply_basis": circulating_basis,
        "circulating_supply_pct": circulating_pct,
        "supply_decimals": _strict_count(row.get("decimal")),
        "supply_mintable": mintable,
        "supply_source": "AVE" if total_supply is not None or circulating_supply is not None else None,
        "supply_scarcity_band": scarcity_band,
    }


def discover_market_tokens(limit_per_chain: int = 50) -> tuple[list[dict[str, Any]], list[str]]:
    """Sweep AVE production ranking boards and per-chain trending tokens.

    Production v2 documents rank topics (hot, meme, new and gainer) plus the
    independent /tokens/trending?chain=... endpoint. Failures are isolated by board.
    """
    errors: list[str] = []
    if not os.getenv("AVE_API_KEY", "").strip():
        return [], ["AVE 未连接：缺少 AVE_API_KEY"]

    merged: dict[tuple[str, str], dict[str, Any]] = {}
    boards: list[tuple[str, list[dict[str, Any]], str | None]] = []
    rate_limited = False
    rank_boards = (
        ("hot", None), ("meme", None), ("new", None), ("gainer", None),
        # AVE documents chain-specific rank topics in addition to global boards.
        # Force the chain when the row omits it; never infer chain from ticker/name.
        ("solana", "solana"), ("bsc", "bsc"), ("base", "base"), ("eth", "ethereum"),
    )
    for topic, forced_chain in rank_boards:
        try:
            rows = _items(_request("/ranks", {"topic": topic, "limit": min(300, limit_per_chain * 4)}))
            boards.append((topic, rows, forced_chain))
        except (AveAPIError, HTTPError, URLError, TimeoutError, ValueError) as exc:
            errors.append(f"AVE {topic} 榜单获取失败：{type(exc).__name__}: {exc}")
            if isinstance(exc, HTTPError) and exc.code == 429:
                rate_limited = True
                break

    # Do not hammer the provider after an explicit 429. Preserve successful
    # boards from this scan and resume the remaining topics on the next cycle.
    if not rate_limited:
        for chain in ("solana", "bsc", "base", "eth"):
            normalized_chain = "ethereum" if chain == "eth" else chain
            try:
                rows = _items(_request("/tokens/trending", {
                    "chain": chain, "current_page": 0, "page_size": min(50, max(1, limit_per_chain)),
                }))
                boards.append((f"trending:{normalized_chain}", rows, normalized_chain))
            except (AveAPIError, HTTPError, URLError, TimeoutError, ValueError) as exc:
                errors.append(f"AVE {normalized_chain} Trending 获取失败：{type(exc).__name__}: {exc}")
                if isinstance(exc, HTTPError) and exc.code == 429:
                    rate_limited = True
                    break

    for board, rows, forced_chain in boards:
        counts = {"solana": 0, "bsc": 0, "base": 0, "ethereum": 0}
        for row in rows:
            chain = forced_chain or str(row.get("chain") or row.get("chain_name") or "").lower()
            if chain in {"bnb", "bnb chain", "binance-smart-chain", "binance_smart_chain"}:
                chain = "bsc"
            elif chain in {"eth", "ethereum-mainnet"}:
                chain = "ethereum"
            elif chain == "base-mainnet":
                chain = "base"
            if chain not in counts or counts[chain] >= limit_per_chain:
                continue
            address = str(row.get("target_token") or row.get("token") or row.get("address") or row.get("token_address") or row.get("target_token_address") or "").strip()
            if not address:
                address = str(row.get("token0_address") or "").strip()
            if not address:
                continue

            key = (chain, normalize_chain_address(chain, address))
            created = row.get("created_at") or row.get("launch_at") or row.get("createdAt")
            raw_change_24h = row.get("token_price_change_24h") if row.get("token_price_change_24h") is not None else row.get("price_change_24h")
            change_24h_value = _strict_num(raw_change_24h)
            change_24h_invalid = raw_change_24h not in (None, "") and change_24h_value is None
            item = merged.get(key)
            if item is None:
                item = {
                    "chain": chain, "token_address": address,
                    "chain_identity_verified": not (chain == "solana" and address.lower().startswith("0x")),
                    "token_name": row.get("name") or row.get("token_name") or row.get("target_token_name") or "Unknown",
                    "token_symbol": row.get("symbol") or row.get("token_symbol") or row.get("target_token_symbol") or "N/A",
                    "price_usd": _strict_num(row.get("current_price_usd") if row.get("current_price_usd") is not None else row.get("price_usd", row.get("price"))),
                    "liquidity_usd": _strict_num(row.get("main_pair_tvl") if row.get("main_pair_tvl") is not None else row.get("tvl", row.get("liquidity_usd"))),
                    "volume_24h_usd": _strict_num(row.get("token_tx_volume_usd_24h") if row.get("token_tx_volume_usd_24h") is not None else row.get("tx_volume_u_24h", row.get("volume_24h_usd"))),
                    "buys_24h": _strict_count(row.get("token_buy_tx_count_24h") if row.get("token_buy_tx_count_24h") is not None else row.get("buy_tx_count_24h")),
                    "sells_24h": _strict_count(row.get("token_sell_tx_count_24h") if row.get("token_sell_tx_count_24h") is not None else row.get("sell_tx_count_24h")),
                    "price_change_1h_pct": _strict_num(row.get("token_price_change_1h") if row.get("token_price_change_1h") is not None else row.get("price_change_1h")),
                    "price_change_24h_pct": change_24h_value, "ave_price_change_24h_invalid": change_24h_invalid,
                    "fdv_usd": _strict_num(row.get("fdv")),
                    "market_cap_usd": _strict_num(row.get("market_cap") if row.get("market_cap") is not None else row.get("market_cap_usd")),
                    **_token_supply_observations(row),
                    "pool_age_hours": None, "ave_listing_age_hours": _age_hours(created),
                    "holders": _strict_count(row.get("holders")), "ave_created_at": created,
                    "ave_lp_locked_pct": _normalize_lock_percent(row.get("locked_percent")) if row.get("locked_percent") not in (None, "") else (0.0 if row.get("is_lp_not_locked") is True or row.get("is_lp_not_locked") == 1 else None),
                    "ave_lp_lock_source": "locked_percent" if row.get("locked_percent") not in (None, "") else ("is_lp_not_locked" if row.get("is_lp_not_locked") is True or row.get("is_lp_not_locked") == 1 else None),
                    "ave_lp_not_locked": row.get("is_lp_not_locked") if isinstance(row.get("is_lp_not_locked"), bool) else None,
                    "ave_risk_score": _strict_num(row.get("risk_score")),
                    "ave_risk_score_pct": (
                        round(_strict_num(row.get("risk_score")) * 100, 2)
                        if _strict_num(row.get("risk_score")) is not None and 0 <= _strict_num(row.get("risk_score")) <= 1
                        else _strict_num(row.get("risk_score"))
                    ),
                    "ave_source_topics": [], "ave_discovery_boards": [],
                    "research_score": 0, "risk_flags": [], "source": ["AVE"],
                    "url": f"https://pro.ave.ai/token/{address}-{chain}",
                }
                merged[key] = item
            if board not in item["ave_source_topics"]:
                item["ave_source_topics"].append(board)
            if board not in item["ave_discovery_boards"]:
                item["ave_discovery_boards"].append(board)
            for field, value in (
                ("price_usd", _strict_num(row.get("current_price_usd") if row.get("current_price_usd") is not None else row.get("price_usd", row.get("price")))),
                ("liquidity_usd", _strict_num(row.get("main_pair_tvl") if row.get("main_pair_tvl") is not None else row.get("tvl", row.get("liquidity_usd")))),
                ("volume_24h_usd", _strict_num(row.get("token_tx_volume_usd_24h") if row.get("token_tx_volume_usd_24h") is not None else row.get("tx_volume_u_24h", row.get("volume_24h_usd")))),
                ("price_change_24h_pct", change_24h_value),
                ("market_cap_usd", _strict_num(row.get("market_cap") if row.get("market_cap") is not None else row.get("market_cap_usd"))),
                ("ave_lp_locked_pct", _normalize_lock_percent(row.get("locked_percent")) if row.get("locked_percent") not in (None, "") else (0.0 if row.get("is_lp_not_locked") is True or row.get("is_lp_not_locked") == 1 else None)),
                ("ave_risk_score", _strict_num(row.get("risk_score"))),
                ("ave_risk_score_pct", (
                    round(_strict_num(row.get("risk_score")) * 100, 2)
                    if _strict_num(row.get("risk_score")) is not None and 0 <= _strict_num(row.get("risk_score")) <= 1
                    else _strict_num(row.get("risk_score"))
                )),
            ):
                if value is not None:
                    item[field] = value
            if change_24h_invalid:
                item["ave_price_change_24h_invalid"] = True
            counts[chain] += 1
    return list(merged.values()), errors

def discover_new_tokens(limit_per_chain: int = 50) -> tuple[list[dict[str, Any]], list[str]]:
    """Backward-compatible alias; discovery now sweeps all supported AVE boards."""
    return discover_market_tokens(limit_per_chain)
def fetch_pair_swap_transactions(
    pair_address: str,
    chain: str,
    token_address: str,
    *,
    from_time: int,
    to_time: int,
    limit: int = 300,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch AVE pair swaps and attest only a fully returned bounded time window.

    The response is complete only when AVE's total_count matches every returned
    row, the provider stayed within the requested interval, and no row needed
    to be discarded. A truncated or malformed feed remains non-attested.
    """
    if not os.getenv("AVE_API_KEY", "").strip():
        return [], {"status": "not_configured", "complete": False, "reason": "AVE_API_KEY missing"}
    if not pair_address or not token_address or chain not in {"solana", "bsc", "base", "ethereum"}:
        return [], {"status": "invalid_request", "complete": False}
    try:
        start = int(from_time)
        end = int(to_time)
        cap = max(1, min(300, int(limit)))
    except (TypeError, ValueError, OverflowError):
        return [], {"status": "invalid_request", "complete": False}
    if start <= 0 or end <= start:
        return [], {"status": "invalid_request", "complete": False}

    ave_chain = "eth" if chain == "ethereum" else chain
    pair_id = f"{pair_address}-{ave_chain}"
    payload = _request(
        f"/txs/{pair_id}",
        {"limit": cap, "from_time": start, "to_time": end, "sort": "desc"},
    )
    if not isinstance(payload, dict):
        return [{"_invalid_trade_rows": 1, "source": "AVE"}], {
            "status": "invalid_response", "complete": False,
        }
    raw_rows = payload.get("txs")
    if not isinstance(raw_rows, list):
        return [{"_invalid_trade_rows": 1, "source": "AVE"}], {
            "status": "invalid_response", "complete": False,
        }

    wanted = normalize_chain_address(chain, token_address)
    rows: list[dict[str, Any]] = []
    invalid = 0
    for item in raw_rows:
        if not isinstance(item, dict):
            invalid += 1
            continue
        from_address = normalize_chain_address(chain, item.get("from_token_address"))
        to_address = normalize_chain_address(chain, item.get("to_token_address"))
        if to_address == wanted and from_address != wanted:
            side = "buy"
            amount_raw = item.get("to_token_amount")
        elif from_address == wanted and to_address != wanted:
            side = "sell"
            amount_raw = item.get("from_token_amount")
        else:
            invalid += 1
            continue

        wallet = str(item.get("wallet_address") or item.get("sender_address") or "").strip()
        timestamp = _strict_num(item.get("tx_time"))
        amount = _strict_num(amount_raw)
        if (
            not wallet or timestamp is None or amount is None or amount <= 0
            or timestamp < start or timestamp > end
        ):
            invalid += 1
            continue
        volume = _strict_num(item.get("amount_usd"))
        if volume is not None and volume <= 0:
            volume = None
        block = _strict_count(item.get("block_number"))
        rows.append({
            "timestamp": timestamp,
            "slot": block,
            "wallet_address": wallet,
            "buyer_wallet": wallet if side == "buy" else None,
            "seller_wallet": wallet if side == "sell" else None,
            "side": side,
            "token_delta": amount,
            "tx_hash": item.get("tx_hash"),
            "volume_usd": volume,
            "source": "AVE",
        })

    total_count = _strict_count(payload.get("total_count"))
    complete = (
        total_count is not None
        and total_count == len(raw_rows)
        and len(raw_rows) <= cap
        and invalid == 0
    )
    return rows + ([{"_invalid_trade_rows": invalid, "source": "AVE"}] if invalid else []), {
        "status": "complete" if complete else "partial_or_unattested",
        "complete": complete,
        "total_count": total_count,
        "returned_rows": len(raw_rows),
        "accepted_rows": len(rows),
        "invalid_rows": invalid,
        "requested_from_time": start,
        "requested_to_time": end,
        "limit": cap,
    }


def fetch_contract_risk(token_address: str, chain: str) -> dict[str, Any]:
    ave_chain = {"ethereum": "eth", "eth": "eth", "bnb": "bsc", "bnb chain": "bsc"}.get(str(chain).strip().lower(), str(chain).strip().lower())
    token_id = f"{token_address}-{ave_chain}"
    data = _request(f"/contracts/{token_id}")
    return data if isinstance(data, dict) else {}


def _normalize_lock_percent(value: Any) -> float | None:
    """Normalize AVE lock fractions (0..1) or percentages (0..100) to percent."""
    parsed = _strict_num(value)
    if parsed is None or not 0 <= parsed <= 100:
        return None
    return parsed * 100 if parsed <= 1 else parsed


def _strict_num(value: Any) -> float | None:
    """Parse provider numbers without converting missing, booleans or invalid data to zero."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _strict_count(value: Any) -> int | None:
    """Accept exact, finite, non-negative provider counts within a defensive upper bound."""
    from decimal import Decimal, InvalidOperation

    maximum = 1_000_000_000_000_000
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, int):
            return value if 0 <= value <= maximum else None
        if isinstance(value, float):
            if not math.isfinite(value) or not value.is_integer() or value < 0 or value > maximum:
                return None
            return int(value)
        parsed = Decimal(str(value).strip())
        if (
            not parsed.is_finite()
            or parsed < 0
            or parsed > Decimal(maximum)
            or parsed != parsed.to_integral_value()
        ):
            return None
        return int(parsed)
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return None


def _num(value: Any) -> float:
    """Legacy zero-default parser for display-only summaries."""
    parsed = _strict_num(value)
    return parsed if parsed is not None else 0.0


def _age_hours(timestamp: Any) -> float | None:
    try:
        import time
        value = float(timestamp)
        if value > 10**12:
            value /= 1000
        return max(0.0, (time.time() - value) / 3600)
    except (TypeError, ValueError):
        return None


def _holder_distribution(rows: Any) -> dict[str, Any]:
    """Measure economic-holder concentration without trusting provider order or labels."""
    if not isinstance(rows, list):
        return {
            "top10_holder_percent": None, "top_holders": [], "eligible_rows": 0,
            "excluded_rows": 0, "invalid_rows": 0,
            "status": "unknown_missing_holder_rows",
        }
    eligible: list[tuple[float, str]] = []
    seen_addresses: set[str] = set()
    excluded = 0
    invalid = 0
    total_reported = 0.0
    excluded_types = {
        "lp", "liquidity_pool", "pool", "burn", "dead", "locker",
        "lock", "vault", "staking_vault", "exchange", "cex",
    }
    burn_addresses = {
        "11111111111111111111111111111111",
        "1111111111111111111111111111111111111111111",
        "0x0000000000000000000000000000000000000000",
        "0x000000000000000000000000000000000000dead",
    }
    classification_keys = ("is_lp", "is_pool", "is_burn", "is_dead", "is_locker", "is_vault", "is_exchange")
    for row in rows:
        if not isinstance(row, dict):
            invalid += 1
            continue
        row_type = str(row.get("holder_type") or row.get("type") or "").strip().lower().replace("-", "_").replace(" ", "_")
        address = str(row.get("owner") or row.get("address") or row.get("holder") or "").strip()
        address_key = address.lower() if address[:2].lower() == "0x" else address
        malformed_classification = any(
            isinstance(row.get(key), str)
            and row.get(key).strip().lower() not in {"1", "true", "yes", "y"}
            for key in classification_keys if key in row and row.get(key) is not None
        )
        if malformed_classification:
            invalid += 1
            continue
        explicit_exclusion = any(
            value is True or (type(value) in (int, float) and value == 1) or (
                isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "y"}
            )
            for key in classification_keys for value in (row.get(key),)
        )
        raw = row.get("percent")
        if isinstance(raw, bool):
            invalid += 1
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            invalid += 1
            continue
        if not math.isfinite(value) or not 0 <= value <= 1:
            invalid += 1
            continue
        total_reported += value
        if explicit_exclusion or row_type in excluded_types or address_key in burn_addresses:
            excluded += 1
            continue
        if address_key:
            if address_key in seen_addresses:
                invalid += 1
                continue
            seen_addresses.add(address_key)
        eligible.append((value, address))
    if total_reported > 1.0 + 1e-6:
        invalid += 1
    eligible.sort(key=lambda item: item[0], reverse=True)
    top10 = round(sum(value for value, _ in eligible[:10]) * 100, 2) if len(eligible) >= 10 and invalid == 0 else None
    status = "complete" if len(eligible) >= 10 and invalid == 0 else (
        "partial_invalid_rows" if invalid else "insufficient_economic_holders"
    )
    return {
        "top10_holder_percent": top10,
        "top_holders": [{"address": address, "percent": round(value * 100, 4)} for value, address in eligible[:20]] if status == "complete" else [],
        "eligible_rows": len(eligible),
        "excluded_rows": excluded,
        "invalid_rows": invalid,
        "status": status,
    }



def summarize_contract_risk(data: dict[str, Any]) -> dict[str, Any]:
    """Translate AVE/GoPlus signals into explicit warnings; unknown is never treated as safe."""
    flags: list[str] = []
    def known_binary(value: Any) -> bool:
        if isinstance(value, bool):
            return True
        if isinstance(value, (int, float)):
            return value in (0, 1)
        if isinstance(value, str):
            return value.strip().lower() in {"0", "1", "true", "false", "yes", "no"}
        return False

    def active(key: str) -> bool:
        value = data.get(key)
        return value is True or str(value).strip().lower() in {"1", "true", "yes"}
    for key, label in (
        ("is_honeypot", "AVE 检测到 honeypot 风险"),
        ("cannot_buy", "AVE 检测到无法买入风险"),
        ("cannot_sell_all", "AVE 检测到无法全部卖出风险"),
        ("has_black_method", "合约存在黑名单相关方法"),
        ("has_mint_method", "合约存在增发方法"),
        ("hidden_owner", "合约存在隐藏管理员风险"),
        ("can_take_back_ownership", "合约存在收回所有权风险"),
        ("external_call", "合约存在外部调用风险"),
        ("selfdestruct", "合约存在自毁相关风险"),
    ):
        if active(key):
            flags.append(label)
    buy_tax = _num(data.get("buy_tax"))
    sell_tax = _num(data.get("sell_tax"))
    if buy_tax > 10:
        flags.append(f"买入税偏高：{buy_tax:g}%")
    if sell_tax > 10:
        flags.append(f"卖出税偏高：{sell_tax:g}%")
    def finite_percent(value: Any, *, fraction: bool = False) -> float | None:
        if isinstance(value, bool) or value in (None, ""):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        upper = 1.0 if fraction else 100.0
        return number if math.isfinite(number) and 0 <= number <= upper else None

    # AVE documents locked_percent / pair_lock_percent as 0..1 fractions.
    # Preserve explicit zero; never use truthiness (0 is a real unlocked value).
    lp_raw = None
    lp_source = None
    for key in ("pair_lock_percent", "locked_percent", "lp_locked_percentage", "lp_locked_pct"):
        if data.get(key) not in (None, ""):
            lp_raw, lp_source = data.get(key), key
            break
    lp_locked_pct = None
    lp_locked_pct = _normalize_lock_percent(lp_raw)
    lp_not_locked = data.get("is_lp_not_locked")
    if lp_locked_pct is None and (
        lp_not_locked is True or lp_not_locked == 1
        or (isinstance(lp_not_locked, str) and lp_not_locked.strip().lower() in {"1", "true", "yes"})
    ):
        lp_locked_pct, lp_source = 0.0, "is_lp_not_locked"

    creator_pct = finite_percent(data.get("creator_percent"))
    if creator_pct is not None and creator_pct > 5:
        flags.append(f"创建者持仓比例偏高：{creator_pct:g}%")
    # AVE can use -1 (and other non-binary sentinels) for "not checked".
    # Presence alone must never turn an unknown security result into a clean pass.
    required_binary_fields = (
        "is_honeypot", "cannot_buy", "cannot_sell_all", "has_black_method",
        "has_mint_method", "hidden_owner", "can_take_back_ownership",
    )
    missing_fields = [
        key for key in required_binary_fields
        if key not in data or not known_binary(data.get(key))
    ]
    if finite_percent(data.get("creator_percent")) is None:
        missing_fields.append("creator_percent（缺失、非数值或超出0-100%范围）")
    if not isinstance(data.get("token_holders_rank"), list):
        missing_fields.append("token_holders_rank")


    # Apply an explicit project policy to AVE's numeric risk score as well as
    # its categorical label. This is OUR conservative shortlist cutoff, not an
    # AVE-published threshold. AVE deployments may encode the score as 0..1 or
    # 0..100; normalize both forms and leave malformed/out-of-range values unknown.
    raw_risk_score = data.get("risk_score", data.get("ave_risk_score"))
    risk_score_pct = None
    try:
        score_text = str(raw_risk_score).strip()
        if score_text.endswith("%"):
            score_text = score_text[:-1].strip()
        numeric_score = float(score_text)
        if 0 <= numeric_score <= 1:
            risk_score_pct = numeric_score * 100
        elif 1 < numeric_score <= 100:
            risk_score_pct = numeric_score
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        score_block_threshold = float(os.getenv("AVE_RISK_SCORE_BLOCK_THRESHOLD", "65"))
    except (TypeError, ValueError, OverflowError):
        score_block_threshold = 65.0
    if not 1 <= score_block_threshold <= 100:
        score_block_threshold = 70.0
    if risk_score_pct is not None and risk_score_pct >= score_block_threshold:
        flags.append(
            f"AVE 数值风险评分达到本项目高风险拦截线：{risk_score_pct:.1f}/100（阈值 {score_block_threshold:.1f}/100）"
        )

    risk_level = data.get("risk_level", data.get("ave_risk_level"))
    categorical_risk = str(risk_level or "").strip().lower()
    if categorical_risk in {"high", "very high", "danger", "critical", "高风险", "极高风险", "危险"}:
        flags.append(f"AVE 明确标记为高风险：{risk_level}")
    risk_info = data.get("risk_info")
    if isinstance(risk_info, str):
        try:
            risk_info = json.loads(risk_info)
        except (TypeError, ValueError):
            pass
    if isinstance(risk_info, dict):
        risk_text = " ".join(str(value) for value in risk_info.values()).lower()
    else:
        risk_text = str(risk_info or "").lower()
    if any(term in risk_text for term in ("高风险", "极高风险", "critical", "danger", "high risk")):
        flags.append("AVE 风险说明包含明确高风险标签")
    holder_rows = data.get("token_holders_rank")
    holder_distribution = _holder_distribution(holder_rows)
    top10_holder_percent = holder_distribution["top10_holder_percent"]
    if top10_holder_percent is not None and top10_holder_percent > 40:
        flags.append(f"前十经济持有人集中度偏高：约{top10_holder_percent:.1f}%")
    if holder_distribution["status"] != "complete":
        missing_fields.append(
            "token_holders_rank.percent（排除池/销毁/锁仓等非经济持有人后，前10有效持有人覆盖不足或数据无效）"
        )
    if data.get("err_code") not in (None, 0, "0"):
        status = "AVE 风险接口返回异常，未完成检查"
    elif not data:
        status = "AVE 未返回风险数据，安全状态未知"
    elif missing_fields:
        status = "AVE 已返回部分风险数据，但关键权限/持仓字段不完整"
    else:
        status = "AVE 关键风险字段齐全；仍需人工复核"
    return {
        "ave_risk_checked": bool(data),
        "ave_security_complete": bool(data) and not missing_fields and data.get("err_code") in (None, 0, "0"),
        "ave_security_missing_fields": missing_fields,
        "ave_risk_score": data.get("risk_score"),
        "ave_risk_score_pct": round(risk_score_pct, 2) if risk_score_pct is not None else None,
        "ave_lp_locked_pct": round(lp_locked_pct, 4) if lp_locked_pct is not None else None,
        "ave_lp_lock_source": lp_source,
        "ave_lp_not_locked": lp_not_locked if isinstance(lp_not_locked, bool) else None,
        "ave_risk_score_block_threshold": score_block_threshold,
        "ave_risk_level": data.get("risk_level", data.get("ave_risk_level")),
        "ave_risk_info": data.get("risk_info"),
        "ave_honeypot": data.get("is_honeypot"),
        "ave_creator_percent": creator_pct,
        "ave_top10_holder_percent": top10_holder_percent,
        "ave_top_holders": holder_distribution["top_holders"],
        "ave_holder_distribution_status": holder_distribution["status"],
        "ave_holder_rows_checked": holder_distribution["eligible_rows"],
        "ave_holder_rows_excluded": holder_distribution["excluded_rows"],
        "ave_holder_rows_invalid": holder_distribution["invalid_rows"],
        "ave_holder_distribution_status": holder_distribution["status"],
        "ave_permissions": {key: data.get(key) for key in (
            "cannot_buy", "cannot_sell_all", "has_black_method", "has_mint_method",
            "hidden_owner", "can_take_back_ownership", "external_call", "selfdestruct",
        ) if key in data},
        "ave_risk_flags": flags,
        "ave_security_status": status,
    }

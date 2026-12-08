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


def discover_market_tokens(limit_per_chain: int = 50) -> tuple[list[dict[str, Any]], list[str]]:
    """Sweep AVE's documented discovery/ranking boards; deduplicate by chain + address."""
    errors: list[str] = []
    if not os.getenv("AVE_API_KEY", "").strip():
        return [], ["AVE 未连接：缺少 AVE_API_KEY"]

    # These topic IDs are listed by AVE's v2 rank-topics documentation.
    topics = ("new", "hot", "meme", "gainer", "loser", "solana", "bsc")
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for topic in topics:
        try:
            rows = _items(_request("/ranks", {"topic": topic, "limit": min(300, limit_per_chain * 4)}))
        except (AveAPIError, HTTPError, URLError, TimeoutError, ValueError) as exc:
            errors.append(f"AVE {topic} 榜单获取失败：{type(exc).__name__}: {exc}")
            continue
        counts = {"solana": 0, "bsc": 0, "base": 0, "ethereum": 0}
        for row in rows:
            chain = str(row.get("chain") or row.get("chain_name") or "").lower()
            if chain in {"bnb", "bnb chain", "binance-smart-chain", "binance_smart_chain"}:
                chain = "bsc"
            elif chain in {"eth", "ethereum-mainnet"}:
                chain = "ethereum"
            elif chain in {"base-mainnet"}:
                chain = "base"
            if chain not in counts:
                # Some chain-specific rank boards omit the chain field.
                if topic in counts:
                    chain = topic
                else:
                    continue
            if counts[chain] >= limit_per_chain:
                continue
            address = str(row.get("token") or row.get("address") or row.get("token_address") or "").strip()
            if not address:
                continue
            key = (chain, normalize_chain_address(chain, address))
            created = row.get("created_at") or row.get("launch_at")
            item = merged.get(key)
            if item is None:
                item = {
                    "chain": chain,
                    "token_address": address,
                    "token_name": row.get("name") or row.get("token_name") or "Unknown",
                    "token_symbol": row.get("symbol") or "N/A",
                    "price_usd": row.get("current_price_usd") or row.get("price"),
                    "liquidity_usd": _num(row.get("main_pair_tvl") or row.get("tvl")),
                    "volume_24h_usd": _num(row.get("token_tx_volume_usd_24h") or row.get("tx_volume_u_24h")),
                    "buys_24h": int(_num(row.get("token_buy_tx_count_24h") or row.get("buy_tx_count_24h"))),
                    "sells_24h": int(_num(row.get("token_sell_tx_count_24h") or row.get("sell_tx_count_24h"))),
                    "price_change_1h_pct": _num(row.get("token_price_change_1h") or row.get("price_change_1h")),
                    "price_change_24h_pct": _num(row.get("token_price_change_24h") or row.get("price_change_24h")),
                    "fdv_usd": _num(row.get("fdv")),
                    "market_cap_usd": _num(row.get("market_cap") or row.get("market_cap_usd")),
                    "pool_age_hours": None,  # AVE listing/launch timestamps are not proof of pool creation time
                    
                    "ave_listing_age_hours": _age_hours(created),
                    "holders": int(_num(row.get("holders"))),
                    "ave_created_at": created,
                    "ave_source_topics": [],
                    "research_score": 0,
                    "risk_flags": [],
                    "source": ["AVE"],
                    "url": f"https://pro.ave.ai/token/{address}-{chain}",
                }
                merged[key] = item
            item["ave_source_topics"].append(topic)
            # Keep the freshest non-empty board values without erasing known values.
            for field, value in (
                ("price_usd", row.get("current_price_usd") or row.get("price")),
                ("liquidity_usd", _num(row.get("main_pair_tvl") or row.get("tvl"))),
                ("volume_24h_usd", _num(row.get("token_tx_volume_usd_24h") or row.get("tx_volume_u_24h"))),
                ("price_change_24h_pct", _num(row.get("token_price_change_24h") or row.get("price_change_24h"))),
                ("market_cap_usd", _num(row.get("market_cap") or row.get("market_cap_usd"))),
            ):
                if value not in (None, "", 0, 0.0):
                    item[field] = value
            counts[chain] += 1
    return list(merged.values()), errors


def discover_new_tokens(limit_per_chain: int = 50) -> tuple[list[dict[str, Any]], list[str]]:
    """Backward-compatible alias; discovery now sweeps all supported AVE boards."""
    return discover_market_tokens(limit_per_chain)
def fetch_contract_risk(token_address: str, chain: str) -> dict[str, Any]:
    ave_chain = {"ethereum": "eth", "eth": "eth", "bnb": "bsc", "bnb chain": "bsc"}.get(str(chain).lower(), str(chain).lower())
    token_id = f"{token_address}-{ave_chain}"
    data = _request(f"/contracts/{token_id}")
    return data if isinstance(data, dict) else {}


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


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
    """Calculate concentration from economic holders, excluding explicit pool/burn/locker rows.

    Provider order is not trusted. Percentages must be finite fractions in [0, 1].
    Unknown row types are retained rather than silently excluded.
    """
    if not isinstance(rows, list):
        return {"top10_holder_percent": None, "eligible_rows": 0, "excluded_rows": 0,
                "invalid_rows": 0, "status": "unknown_missing_holder_rows"}
    eligible: list[float] = []
    seen_addresses: set[str] = set()
    excluded = 0
    invalid = 0
    all_holder_percent_total = 0.0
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
    for row in rows:
        if not isinstance(row, dict):
            invalid += 1
            continue
        row_type = str(row.get("holder_type") or row.get("type") or "").strip().lower().replace("-", "_").replace(" ", "_")
        address = str(row.get("owner") or row.get("address") or row.get("holder") or "").strip()
        address_key = address.lower() if address[:2].lower() == "0x" else address
        classification_keys = ("is_lp", "is_pool", "is_burn", "is_dead", "is_locker", "is_vault", "is_exchange")
        # Positive provider labels may conservatively exclude a known non-economic
        # account. A string "false"/"no" is not accepted as proof that the row is
        # an ordinary holder: provider booleans must be native bool or 0/1.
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
            for key in classification_keys
            for value in (row.get(key),)
        )
        # Validate every row's percentage before excluding non-economic accounts.
        # An LP/burn label must not make malformed provider evidence disappear.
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
        all_holder_percent_total += value
        if explicit_exclusion or row_type in excluded_types or address_key in burn_addresses:
            excluded += 1
            continue
        if address_key:
            if address_key in seen_addresses:
                invalid += 1
                continue
            seen_addresses.add(address_key)
        eligible.append(value)
    # Provider rows describe disjoint holder balances; their aggregate cannot
    # exceed the full token supply. Check before top-10 truncation/rounding.
    if all_holder_percent_total > 1.0 + 1e-6:
        invalid += 1
    eligible.sort(reverse=True)
    top10 = round(sum(eligible[:10]) * 100, 2) if len(eligible) >= 10 and invalid == 0 else None
    status = "complete" if len(eligible) >= 10 and invalid == 0 else (
        "partial_invalid_rows" if invalid else "insufficient_economic_holders"
    )
    return {
        "top10_holder_percent": top10,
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
    creator_pct = _num(data.get("creator_percent"))
    if creator_pct > 5:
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
    for key in ("creator_percent", "token_holders_rank"):
        if key not in data or data.get(key) is None:
            missing_fields.append(key)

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
        score_block_threshold = float(os.getenv("AVE_RISK_SCORE_BLOCK_THRESHOLD", "70"))
    except (TypeError, ValueError, OverflowError):
        score_block_threshold = 70.0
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
            "token_holders_rank（排除池/销毁/锁仓等非经济持有人后，前10有效持有人覆盖不足或数据无效）"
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
        "ave_risk_score_block_threshold": score_block_threshold,
        "ave_risk_level": data.get("risk_level", data.get("ave_risk_level")),
        "ave_risk_info": data.get("risk_info"),
        "ave_honeypot": data.get("is_honeypot"),
        "ave_creator_percent": creator_pct if "creator_percent" in data else None,
        "ave_top10_holder_percent": top10_holder_percent,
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

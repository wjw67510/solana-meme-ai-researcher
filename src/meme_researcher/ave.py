from __future__ import annotations

import json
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
            raw_change_24h = row.get("token_price_change_24h") if row.get("token_price_change_24h") is not None else row.get("price_change_24h")
            item = merged.get(key)
            if item is None:
                item = {
                    "chain": chain,
                    "token_address": address,
                    "token_name": row.get("name") or row.get("token_name") or "Unknown",
                    "token_symbol": row.get("symbol") or "N/A",
                    "price_usd": _strict_num(row.get("current_price_usd") if row.get("current_price_usd") is not None else row.get("price")),
                    "liquidity_usd": _strict_num(row.get("main_pair_tvl") if row.get("main_pair_tvl") is not None else row.get("tvl")),
                    "volume_24h_usd": _strict_num(row.get("token_tx_volume_usd_24h") if row.get("token_tx_volume_usd_24h") is not None else row.get("tx_volume_u_24h")),
                    "buys_24h": _strict_count(row.get("token_buy_tx_count_24h") if row.get("token_buy_tx_count_24h") is not None else row.get("buy_tx_count_24h")),
                    "sells_24h": _strict_count(row.get("token_sell_tx_count_24h") if row.get("token_sell_tx_count_24h") is not None else row.get("sell_tx_count_24h")),
                    "price_change_1h_pct": _strict_num(row.get("token_price_change_1h") if row.get("token_price_change_1h") is not None else row.get("price_change_1h")),
                    "price_change_24h_pct": _strict_num(row.get("token_price_change_24h") if row.get("token_price_change_24h") is not None else row.get("price_change_24h")),
                    "fdv_usd": _strict_num(row.get("fdv")),
                    "market_cap_usd": _strict_num(row.get("market_cap") if row.get("market_cap") is not None else row.get("market_cap_usd")),
                    "pool_age_hours": _age_hours(created),
                    "holders": _strict_count(row.get("holders")),
                    "ave_created_at": created,
                    "ave_price_change_24h_invalid": False,
                    "ave_source_topics": [],
                    "research_score": 0,
                    "risk_flags": [],
                    "source": ["AVE"],
                    "url": f"https://pro.ave.ai/token/{address}-{chain}",
                }
                merged[key] = item
            item["ave_source_topics"].append(topic)
            # An explicitly supplied malformed AVE observation remains a hard-stop signal
            # even if another board or market provider supplies a plausible replacement.
            if raw_change_24h is not None and _strict_num(raw_change_24h) is None:
                item["ave_price_change_24h_invalid"] = True
            # Keep the freshest non-empty board values without erasing known values.
            for field, value in (
                ("price_usd", _strict_num(row.get("current_price_usd") if row.get("current_price_usd") is not None else row.get("price"))),
                ("liquidity_usd", _strict_num(row.get("main_pair_tvl") if row.get("main_pair_tvl") is not None else row.get("tvl"))),
                ("volume_24h_usd", _strict_num(row.get("token_tx_volume_usd_24h") if row.get("token_tx_volume_usd_24h") is not None else row.get("tx_volume_u_24h"))),
                ("price_change_24h_pct", _strict_num(row.get("token_price_change_24h") if row.get("token_price_change_24h") is not None else row.get("price_change_24h"))),
                ("market_cap_usd", _strict_num(row.get("market_cap") if row.get("market_cap") is not None else row.get("market_cap_usd"))),
            ):
                if value is not None:
                    item[field] = value
            counts[chain] += 1
    return list(merged.values()), errors


def discover_new_tokens(limit_per_chain: int = 50) -> tuple[list[dict[str, Any]], list[str]]:
    """Backward-compatible alias; discovery now sweeps all supported AVE boards."""
    return discover_market_tokens(limit_per_chain)
def fetch_contract_risk(token_address: str, chain: str) -> dict[str, Any]:
    token_id = f"{token_address}-{chain}"
    data = _request(f"/contracts/{token_id}")
    return data if isinstance(data, dict) else {}


def _num(value: Any) -> float:
    """Legacy zero-default parser used only by non-decision display helpers."""
    parsed = _strict_num(value)
    return parsed if parsed is not None else 0.0


def _strict_num(value: Any) -> float | None:
    """Parse provider numerics without turning missing, bool, NaN or junk into zero."""
    import math
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _strict_count(value: Any) -> int | None:
    """Accept only exact, finite, non-negative integer counts.

    Parse decimal strings before converting to float so values such as
    "99.99999999999999999" cannot round up to a valid-looking integer.
    """
    from decimal import Decimal, InvalidOperation
    import math

    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, int):
            if value < 0 or value > 10**15:
                return None
            count = value
        elif isinstance(value, float):
            if not math.isfinite(value) or not value.is_integer() or value < 0 or value > 10**15:
                return None
            count = int(value)
        else:
            parsed = Decimal(str(value).strip())
            if not parsed.is_finite() or parsed < 0 or parsed != parsed.to_integral_value():
                return None
            # Avoid converting hostile exponents such as 1e1000000000 to a huge int.
            if parsed != 0 and parsed.adjusted() > 15:
                return None
            count = int(parsed)
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return None
    return count if count >= 0 else None


def _age_hours(timestamp: Any) -> float | None:
    try:
        import time
        value = float(timestamp)
        if value > 10**12:
            value /= 1000
        return max(0.0, (time.time() - value) / 3600)
    except (TypeError, ValueError):
        return None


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
    buy_tax = _strict_num(data.get("buy_tax"))
    sell_tax = _strict_num(data.get("sell_tax"))
    if buy_tax is not None and buy_tax > 10:
        flags.append(f"买入税偏高：{buy_tax:g}%")
    if sell_tax is not None and sell_tax > 10:
        flags.append(f"卖出税偏高：{sell_tax:g}%")
    creator_pct = _strict_num(data.get("creator_percent"))
    if creator_pct is not None and creator_pct > 5:
        flags.append(f"创建者持仓比例偏高：{creator_pct:g}%")
    holders = data.get("token_holders_rank") or []
    if isinstance(holders, list):
        top10_values = [_strict_num(x.get("percent")) for x in holders[:10] if isinstance(x, dict) and not x.get("is_lp")]
        top10 = sum(value * 100 for value in top10_values if value is not None)
        if top10 > 40:
            flags.append(f"前十持有人集中度偏高：约{top10:.1f}%")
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
    for key, parsed in (("buy_tax", buy_tax), ("sell_tax", sell_tax), ("creator_percent", creator_pct)):
        if key in data and data.get(key) is not None and parsed is None:
            missing_fields.append(key + "（数值格式无效）")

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
        import math
        if isinstance(raw_risk_score, bool) or not math.isfinite(numeric_score):
            raise ValueError("invalid AVE risk score")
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
    if not isinstance(holder_rows, list) or len(holder_rows) < 10:
        missing_fields.append("token_holders_rank（不足10条持有人记录）")
    elif any(not isinstance(row, dict) or _strict_num(row.get("percent")) is None for row in holder_rows[:10]):
        missing_fields.append("token_holders_rank.percent（前10持有人比例不完整）")
    top10_holder_percent = None
    if isinstance(holder_rows, list):
        holder_values = [
            _strict_num(row.get("percent"))
            for row in holder_rows[:10]
            if isinstance(row, dict) and not row.get("is_lp")
        ]
        top10_holder_percent = (
            round(sum(value * 100 for value in holder_values if value is not None), 2)
            if all(value is not None for value in holder_values) else None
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
        "ave_holder_rows_checked": len(holder_rows) if isinstance(holder_rows, list) else 0,
        "ave_permissions": {key: data.get(key) for key in (
            "cannot_buy", "cannot_sell_all", "has_black_method", "has_mint_method",
            "hidden_owner", "can_take_back_ownership", "external_call", "selfdestruct",
        ) if key in data},
        "ave_risk_flags": flags,
        "ave_security_status": status,
    }

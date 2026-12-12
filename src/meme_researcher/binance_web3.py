from __future__ import annotations

import json
import math
import time
from uuid import uuid4
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from meme_researcher.identity import token_identity

BASE = "https://web3.binance.com/bapi/defi/v1/public/wallet-direct"
RANK_URL = f"{BASE}/buw/wallet/market/token/pulse/unified/rank/list/ai"
INFLOW_URL = f"{BASE}/tracker/wallet/token/inflow/rank/query/ai"
AUDIT_URL = f"{BASE}/security/token/audit"
MEME_RUSH_URL = f"{BASE}/buw/wallet/market/token/pulse/rank/list/ai"
CHAIN_IDS = {"solana": "CT_501", "bsc": "56", "base": "8453"}
CHAIN_NAMES = {value: key for key, value in CHAIN_IDS.items()}


class BinanceWeb3Error(RuntimeError):
    pass


def _request(url: str, body: dict[str, Any], timeout: int = 12) -> Any:
    request = Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "Content-Type": "application/json",
            "User-Agent": "binance-web3/1.4 (Skill)",
            "source": "agent",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
        raise BinanceWeb3Error(f"{type(exc).__name__}: {exc}") from exc
    if not isinstance(payload, dict):
        raise BinanceWeb3Error("unexpected response shape")
    if str(payload.get("code", "000000")) not in {"000000", "0"}:
        raise BinanceWeb3Error(f"provider code {payload.get('code')}: {payload.get('message') or payload.get('msg') or 'request failed'}")
    return payload.get("data")


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if row.get(key) not in (None, ""):
            return row[key]
    return None


def _rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("tokens", "list", "leaderBoardList", "data", "records"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def _normalize(row: dict[str, Any], board: str, chain: str) -> dict[str, Any] | None:
    meta = row.get("metaInfo") if isinstance(row.get("metaInfo"), dict) else {}
    market = row.get("marketInfo") if isinstance(row.get("marketInfo"), dict) else {}
    address = str(_first(row, "contractAddress", "ca", "tokenAddress", "address") or meta.get("contractAddress") or "").strip()
    if not address:
        return None
    launch_ms = _number(_first(row, "launchTime", "createTime") or _first(meta, "launchTime", "createTime"))
    if launch_ms is not None and launch_ms > 0:
        if launch_ms < 10**12:
            launch_ms *= 1000
        age_hours = max(0.0, (time.time() * 1000 - launch_ms) / 3_600_000)
    else:
        # Binance tokenAge is a duration in minutes, not an epoch timestamp.
        token_age_raw = _first(row, "tokenAge")
        if token_age_raw is None:
            token_age_raw = meta.get("tokenAge")
        token_age_minutes = _number(token_age_raw)
        age_hours = token_age_minutes / 60 if token_age_minutes is not None and token_age_minutes >= 0 else None
    def val(*keys: str) -> float | None:
        return _number(_first(row, *keys) if _first(row, *keys) is not None else _first(market, *keys))
    return {
        "chain": chain,
        "token_address": address,
        "token_name": str(_first(row, "name", "tokenName") or meta.get("name") or "Unknown"),
        "token_symbol": str(_first(row, "symbol", "tokenSymbol") or meta.get("symbol") or "N/A"),
        "price_usd": val("price"),
        "market_cap_usd": val("marketCap", "market_cap"),
        "liquidity_usd": val("liquidity"),
        # Rank requests use period=20 (5m); generic "volume" is therefore
        # short-window turnover and must never be mislabeled as 24h volume.
        "volume_5m_usd": val("volume5m", "volume_5m", "volume"),
        "volume_24h_usd": val("volume24h", "volume_24h"),
        "price_change_5m_pct": val("percentChange5m"),
        "price_change_1h_pct": val("percentChange1h"),
        "price_change_24h_pct": val("percentChange24h", "priceChange"),
        "buys_5m": val("count5mBuy", "buys5m"),
        "sells_5m": val("count5mSell", "sells5m"),
        "buyers_5m": val("uniqueTrader5m", "uniqueTraders5m", "traders5m"),
        "holders": val("holders"),
        "binance_web3_net_buy_usd": val("netBuy", "netBuy5m"),
        "binance_web3_smart_money_inflow_usd": val("inflow"),
        "binance_web3_smart_money_traders": val("traders"),
        "top10_holder_percent": val("holdersTop10Percent"),
        "token_age_hours": age_hours,
        "binance_launch_time_ms": launch_ms,
        "binance_web3_boards": [board],
        "binance_web3_trending": board.startswith("trending"),
        "binance_web3_rank": _first(row, "rank"),
        "binance_web3_audit_risk": (row.get("auditInfo") or {}).get("riskLevel") if isinstance(row.get("auditInfo"), dict) else None,
        "binance_web3_audit_risk_num": (row.get("auditInfo") or {}).get("riskNum") if isinstance(row.get("auditInfo"), dict) else None,
        "binance_web3_source": "Binance Web3",
        "sources": ["Binance Web3"],
        "url": f"https://web3.binance.com/en/token/{address}?chain={CHAIN_IDS[chain]}",
    }


def _normalize_meme_rush(row: dict[str, Any], board: str, chain: str, rank_type: int) -> dict[str, Any] | None:
    meta = row.get("metaInfo") if isinstance(row.get("metaInfo"), dict) else {}
    address = str(_first(row, "contractAddress", "address", "ca") or meta.get("contractAddress") or "").strip()
    if not address:
        return None
    create_ms = _number(row.get("createTime"))
    migrate_ms = _number(row.get("migrateTime"))
    age_source = create_ms if create_ms and create_ms > 0 else None
    if age_source is not None and age_source < 10**12:
        age_source *= 1000
    age_hours = max(0.0, (time.time() * 1000 - age_source) / 3_600_000) if age_source else None
    if age_hours is None and rank_type in (10, 20):
        token_age_minutes = _number(row.get("tokenAge"))
        age_hours = token_age_minutes / 60 if token_age_minutes is not None and token_age_minutes >= 0 else None
    def pct(field: str) -> float | None:
        value = _number(row.get(field))
        return value
    flags = []
    if row.get("tagDevWashTrading") == 1:
        flags.append("Binance Web3 标记开发者疑似刷量")
    if row.get("tagInsiderWashTrading") == 1:
        flags.append("Binance Web3 标记内幕交易/刷量")
    if row.get("devPosition") == 2:
        flags.append("Binance Web3 显示开发者已清仓")
    return {
        "chain": chain, "token_address": address,
        "token_name": str(row.get("name") or meta.get("name") or "Unknown"),
        "token_symbol": str(row.get("symbol") or "N/A"),
        "price_usd": _number(row.get("price")),
        "market_cap_usd": _number(row.get("marketCap")),
        "liquidity_usd": _number(row.get("liquidity")),
        # Keep the normalized schema stable when a Meme Rush row is the
        # first source for a token; its reported volume window is unspecified.
        "volume_5m_usd": None,
        "volume_24h_usd": None,
        # Meme Rush lifecycle payloads do not consistently document the
        # volume window. Preserve the raw metric separately; do not call it 24h.
        "binance_web3_reported_volume_usd": _number(row.get("volume")),
        "price_change_24h_pct": pct("priceChange"),
        "holders": _number(row.get("holders")),
        "top10_holder_percent": pct("holdersTop10Percent"),
        "token_age_hours": age_hours,
        "binance_launch_time_ms": age_source,
        "binance_migrate_time_ms": migrate_ms,
        "binance_web3_boards": [board],
        "binance_web3_trending": False,
        "binance_web3_source": "Binance Web3 Meme Rush",
        "binance_web3_lifecycle": {10: "new_bonding_curve", 20: "finalizing_migration", 30: "recently_migrated"}.get(rank_type),
        "binance_web3_progress_pct": pct("progress"),
        "binance_web3_net_buy_usd": _number(row.get("netBuy")),
        "binance_web3_buys": _number(row.get("countBuy")),
        "binance_web3_sells": _number(row.get("countSell")),
        "binance_web3_dev_percent": pct("holdersDevPercent"),
        "binance_web3_sniper_percent": pct("holdersSniperPercent"),
        "binance_web3_insider_percent": pct("holdersInsiderPercent"),
        "binance_web3_bundler_percent": pct("bundlerHoldingPercent"),
        "binance_web3_new_wallet_percent": pct("newWalletHoldingPercent"),
        "binance_web3_smart_money_holders": _number(row.get("smartMoneyHolders")),
        "binance_web3_dev_address": row.get("devAddress"),
        "binance_web3_dev_sell_percent": pct("devSellPercent"),
        "binance_web3_dev_position": row.get("devPosition"),
        "binance_web3_migrate_status": row.get("migrateStatus"),
        "binance_web3_tax_buy": row.get("taxRateBuy"),
        "binance_web3_tax_sell": row.get("taxRateSell"),
        "binance_web3_protocol": row.get("protocol"),
        "binance_web3_dev_wash_tag": row.get("tagDevWashTrading"),
        "binance_web3_insider_wash_tag": row.get("tagInsiderWashTrading"),
        "risk_flags": flags,
        "sources": ["Binance Web3"],
        "url": f"https://web3.binance.com/en/token/{address}?chain={CHAIN_IDS[chain]}",
    }


def discover_homepage_tokens(
    *, chains: tuple[str, ...] = ("solana", "bsc", "base"), limit: int = 50,
    audit_limit: int = 8, request_fn=None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Read Binance Web3's public 5m trending, newest-launch and volume boards.

    The API is read-only and requires no wallet connection. Smart-money inflow is
    collected for Solana and BSC as an additional provenance board, not a buy signal.
    """
    call = request_fn or _request
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    errors: list[str] = []
    for chain in chains:
        chain_id = CHAIN_IDS.get(chain)
        if not chain_id:
            continue
        queries = (
            ("trending_5m", RANK_URL, {
                "rankType": 10, "chainId": chain_id, "period": 20,
                "sortBy": 0, "page": 1, "size": min(100, max(1, limit)),
                "countMin": 0, "launchTimeMin": 0, "liquidityMin": 0,
                "uniqueTraderMin": 0, "volumeMin": 0, "tagFilter": [],
            }),
            ("newest_launches", RANK_URL, {
                "rankType": 10, "chainId": chain_id, "period": 20,
                "sortBy": 10, "page": 1, "size": min(100, max(1, limit)),
                "countMin": 0, "launchTimeMin": 0, "liquidityMin": 0,
                "uniqueTraderMin": 0, "volumeMin": 0, "tagFilter": [],
            }),
            ("volume_5m", RANK_URL, {
                "rankType": 10, "chainId": chain_id, "period": 20,
                "sortBy": 70, "page": 1, "size": min(100, max(1, limit)),
                "countMin": 0, "launchTimeMin": 0, "liquidityMin": 0,
                "uniqueTraderMin": 0, "volumeMin": 0, "tagFilter": [],
            }),
        )
        # Binance Meme Rush exposes the launch lifecycle directly: brand-new
        # bonding-curve tokens, near-migration tokens, and newly migrated tokens.
        for rank_type, board in ((10, "meme_rush_new"), (20, "meme_rush_finalizing"), (30, "meme_rush_migrated")):
            try:
                launch_rows = _rows(call(MEME_RUSH_URL, {
                    "chainId": chain_id, "rankType": rank_type,
                    "tokenAgeMax": 720, "limit": min(100, max(1, limit)),
                }))
            except BinanceWeb3Error as exc:
                errors.append(f"Binance Web3 {chain} {board}: {exc}")
                launch_rows = []
            for raw in launch_rows:
                item = _normalize_meme_rush(raw, board, chain, rank_type)
                if not item:
                    continue
                key = token_identity(chain, item["token_address"])
                current = merged.get(key)
                if current is None:
                    merged[key] = item
                else:
                    current["binance_web3_boards"] = sorted(set(current["binance_web3_boards"] + [board]))
                    for field, value in item.items():
                        if field == "risk_flags":
                            current[field] = sorted(set(current.get(field) or []) | set(value or []))
                        elif current.get(field) is None and value is not None:
                            current[field] = value
        for board, url, body in queries:
            try:
                rows = _rows(call(url, body))
            except BinanceWeb3Error as exc:
                errors.append(f"Binance Web3 {chain} {board}: {exc}")
                continue
            for raw in rows:
                item = _normalize(raw, board, chain)
                if not item:
                    continue
                key = token_identity(chain, item["token_address"])
                current = merged.get(key)
                if current is None:
                    merged[key] = item
                else:
                    current["binance_web3_boards"] = sorted(set(current["binance_web3_boards"] + [board]))
                    current["binance_web3_trending"] = current["binance_web3_trending"] or item["binance_web3_trending"]
                    for field, value in item.items():
                        if current.get(field) is None and value is not None:
                            current[field] = value
        if chain in {"solana", "bsc"}:
            try:
                inflow_rows = _rows(call(INFLOW_URL, {"chainId": chain_id, "period": "5m", "tagType": 2}))
            except BinanceWeb3Error as exc:
                errors.append(f"Binance Web3 {chain} smart-money inflow: {exc}")
                continue
            for raw in inflow_rows:
                item = _normalize(raw, "smart_money_inflow_5m", chain)
                if not item:
                    continue
                key = token_identity(chain, item["token_address"])
                current = merged.get(key)
                if current is None:
                    current = item
                    merged[key] = current
                else:
                    current["binance_web3_boards"] = sorted(set(current["binance_web3_boards"] + ["smart_money_inflow_5m"]))
                current["binance_web3_smart_money_inflow_usd"] = _number(raw.get("inflow"))
                current["binance_web3_smart_money_traders"] = _number(raw.get("traders"))
                current["binance_web3_risk_level"] = raw.get("tokenRiskLevel")
    # Deep-audit only a small, bounded set per scan. This adds independent
    # Binance security evidence without multiplying requests across every row.
    # Audit absence/unsupported responses remain UNKNOWN, never "safe".
    audit_candidates = sorted(
        merged.values(),
        key=lambda row: (
            row.get("token_age_hours") is None,
            row.get("token_age_hours") if row.get("token_age_hours") is not None else float("inf"),
            -len(row.get("binance_web3_boards") or []),
            -(_number(row.get("liquidity_usd")) or 0.0),
        ),
    )[:max(0, min(int(audit_limit), 20))]
    for item in audit_candidates:
        chain_id = CHAIN_IDS.get(str(item.get("chain") or "").lower())
        if not chain_id:
            continue
        try:
            audit = call(AUDIT_URL, {
                "binanceChainId": chain_id,
                "contractAddress": item["token_address"],
                "requestId": str(uuid4()),
            })
        except BinanceWeb3Error as exc:
            errors.append(f"Binance Web3 {item.get('chain')} audit {str(item.get('token_address'))[:8]}…: {exc}")
            item["binance_web3_audit_status"] = "error"
            continue
        if not isinstance(audit, dict) or audit.get("hasResult") is not True or audit.get("isSupported") is not True:
            item["binance_web3_audit_status"] = "unavailable"
            continue
        risk_items = audit.get("riskItems", [])
        if not isinstance(risk_items, list):
            item["binance_web3_audit_status"] = "malformed"
            errors.append(f"Binance Web3 {item.get('chain')} audit {str(item.get('token_address'))[:8]}…: malformed riskItems")
            continue
        if any(
            isinstance(group, dict) and group.get("details") is not None
            and not isinstance(group.get("details"), list)
            for group in risk_items
        ):
            item["binance_web3_audit_status"] = "malformed"
            errors.append(f"Binance Web3 {item.get('chain')} audit {str(item.get('token_address'))[:8]}…: malformed risk details")
            continue
        item["binance_web3_audit_status"] = "complete"
        item["binance_web3_audit_risk"] = audit.get("riskLevelEnum")
        item["binance_web3_audit_risk_num"] = _number(audit.get("riskLevel"))
        extra = audit.get("extraInfo") if isinstance(audit.get("extraInfo"), dict) else {}
        item["binance_web3_audit_buy_tax_pct"] = _number(extra.get("buyTax"))
        item["binance_web3_audit_sell_tax_pct"] = _number(extra.get("sellTax"))
        item["binance_web3_contract_verified"] = extra.get("isVerified") if isinstance(extra.get("isVerified"), bool) else None
        audit_flags = []
        for group in risk_items:
            if not isinstance(group, dict):
                continue
            for detail in group.get("details") or []:
                if isinstance(detail, dict) and detail.get("isHit") is True:
                    title = str(detail.get("title") or group.get("name") or "风险项")
                    severity = str(detail.get("riskType") or "CAUTION")
                    audit_flags.append(f"Binance审计{severity}：{title[:120]}")
        risk_num = item["binance_web3_audit_risk_num"]
        if risk_num is not None and risk_num >= 4:
            audit_flags.append(f"Binance Web3 风险等级 {risk_num:g}/5（高风险）")
        for field, label in (("binance_web3_audit_buy_tax_pct", "买税"), ("binance_web3_audit_sell_tax_pct", "卖税")):
            tax = item.get(field)
            if tax is not None and tax > 10:
                audit_flags.append(f"Binance Web3 {label}超过10%（{tax:g}%）")
        if item.get("binance_web3_contract_verified") is False:
            audit_flags.append("Binance Web3 未验证合约源码")
        if audit_flags:
            item["risk_flags"] = sorted(set((item.get("risk_flags") or []) + audit_flags))
        item["binance_web3_audit_risk_items"] = audit_flags
    return list(merged.values()), errors

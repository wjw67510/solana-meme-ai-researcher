from __future__ import annotations

import json
import math
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from meme_researcher.identity import token_identity

BASE = "https://web3.binance.com/bapi/defi/v1/public/wallet-direct"
RANK_URL = f"{BASE}/buw/wallet/market/token/pulse/unified/rank/list/ai"
INFLOW_URL = f"{BASE}/tracker/wallet/token/inflow/rank/query/ai"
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
            "User-Agent": "solana-meme-ai-researcher/1.0",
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
    launch_ms = _number(_first(row, "launchTime", "createTime", "tokenAge") or meta.get("tokenAge"))
    if launch_ms is not None and launch_ms > 0:
        if launch_ms < 10**12:
            launch_ms *= 1000
        age_hours = max(0.0, (time.time() * 1000 - launch_ms) / 3_600_000)
    else:
        age_hours = None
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
        "volume_24h_usd": val("volume24h", "volume"),
        "price_change_5m_pct": val("percentChange5m"),
        "price_change_1h_pct": val("percentChange1h"),
        "price_change_24h_pct": val("percentChange24h", "priceChange"),
        "buys_5m": val("count5mBuy", "buys5m"),
        "sells_5m": val("count5mSell", "sells5m"),
        "holders": val("holders"),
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


def discover_homepage_tokens(
    *, chains: tuple[str, ...] = ("solana", "bsc", "base"), limit: int = 50,
    request_fn=None,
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
    return list(merged.values()), errors

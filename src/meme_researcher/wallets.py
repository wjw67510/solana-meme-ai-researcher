from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from meme_researcher.identity import normalize_chain_address
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://api.pump.fun/v1"


def _get_json(path: str, params: dict[str, Any] | None = None) -> Any:
    key = os.getenv("PUMP_API_KEY", "").strip()
    if not key:
        raise RuntimeError("PUMP_API_KEY is not configured")
    url = f"{BASE}{path}"
    if params:
        url += "?" + urlencode(params)
    request = Request(url, headers={
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
        "User-Agent": "solana-meme-ai-researcher/0.8",
    })
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def _rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("entries", "traders", "users", "items", "results", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
            if isinstance(value, dict):
                nested = _rows(value)
                if nested:
                    return nested
    return []


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def _position_mints(row: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for key in ("topPositions", "top_positions", "positions", "tokens"):
        items = row.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    mint = _first(item, "mint", "tokenMint", "token_address", "coinMint", "address")
                    if mint:
                        values.append(normalize_chain_address("solana", mint))
    return values


def monitor_smart_wallets(results: list[dict[str, Any]], limit: int = 25) -> dict[str, Any]:
    """Read-only weekly PnL leaderboard; a discovery/watch signal, never an auto-copy signal."""
    if not os.getenv("PUMP_API_KEY", "").strip():
        return {
            "status": "not_configured",
            "source": "pump.fun official read-only API",
            "wallet_count": 0,
            "wallets": [],
            "token_wallet_overlap": {},
            "note": "未配置 PUMP_API_KEY；钱包追踪未启动。申请获批后可读取公开排行榜与钱包资料。",
        }
    try:
        payload = _get_json("/pnl-leaderboard", {"period": "weekly", "limit": min(50, max(1, limit))})
        rows = _rows(payload)
    except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError) as exc:
        return {
            "status": "unavailable",
            "source": "pump.fun official read-only API",
            "wallet_count": 0,
            "wallets": [],
            "token_wallet_overlap": {},
            "note": f"钱包排行榜暂不可用：{type(exc).__name__}: {exc}",
        }

    wallets: list[dict[str, Any]] = []
    token_wallets: dict[str, list[str]] = {}
    seen: set[str] = set()
    for row in rows:
        address = _first(row, "walletAddress", "wallet_address", "address", "userId", "user_id")
        if not address:
            continue
        address = str(address)
        if address in seen:
            continue
        seen.add(address)
        item = {
            "wallet": address,
            "username": _first(row, "username", "name"),
            "rank": _first(row, "rank", "position"),
            "pnl": _first(row, "pnl", "realizedPnl", "realized_pnl", "totalPnl"),
            "period": "weekly",
            "top_positions": _position_mints(row),
        }
        wallets.append(item)
        for mint in item["top_positions"]:
            token_wallets.setdefault(mint, []).append(address)

    overlap: dict[str, list[str]] = {}
    for token in results:
        address = normalize_chain_address("solana", token.get("token_address"))
        matched = token_wallets.get(address, [])
        if matched:
            overlap[address] = matched
            token["smart_wallet_overlap_count"] = len(matched)
            token["smart_wallets"] = matched
        else:
            token["smart_wallet_overlap_count"] = 0
            token["smart_wallets"] = []

    return {
        "status": "ok" if wallets else "empty",
        "source": "pump.fun official read-only API",
        "period": "weekly",
        "wallet_count": len(wallets),
        "wallets": wallets,
        "token_wallet_overlap": overlap,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": "排行榜仅用于发现观察钱包；榜单排名不代表未来收益，钱包可能多地址操作或快速改变仓位。",
    }


def compare_wallet_history(path: Path, report: dict[str, Any]) -> dict[str, Any]:
    """Compare this public leaderboard snapshot with the previous saved observation."""
    previous: dict[str, dict[str, Any]] = {}
    if path.exists():
        for line in reversed(path.read_text(encoding="utf-8").splitlines()):
            try:
                row = json.loads(line)
                if isinstance(row, dict) and isinstance(row.get("wallets"), list):
                    previous = {
                        str(item.get("wallet")): item
                        for item in row["wallets"]
                        if isinstance(item, dict) and item.get("wallet")
                    }
                    break
            except json.JSONDecodeError:
                continue
    repeated = 0
    for item in report.get("wallets", []):
        old = previous.get(str(item.get("wallet")))
        if not old:
            item["previously_seen"] = False
            item["rank_change"] = None
            item["pnl_change"] = None
            continue
        repeated += 1
        item["previously_seen"] = True
        try:
            item["rank_change"] = int(old.get("rank")) - int(item.get("rank"))
        except (TypeError, ValueError):
            item["rank_change"] = None
        try:
            item["pnl_change"] = round(float(item.get("pnl")) - float(old.get("pnl")), 4)
        except (TypeError, ValueError):
            item["pnl_change"] = None
    return {
        "previous_snapshot_wallets": len(previous),
        "repeated_wallets": repeated,
        "note": "排名变化按上一轮观察比较；榜单周期和字段口径不变时才可比较，不能当作未来收益预测。",
    }


def append_wallet_snapshot(path: Path, report: dict[str, Any]) -> None:
    """Persist only public leaderboard observations; no credentials or signing material."""
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "generated_at": report.get("generated_at"),
        "status": report.get("status"),
        "wallets": [
            {"wallet": item.get("wallet"), "rank": item.get("rank"), "pnl": item.get("pnl"), "period": item.get("period")}
            for item in report.get("wallets", [])
        ],
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")

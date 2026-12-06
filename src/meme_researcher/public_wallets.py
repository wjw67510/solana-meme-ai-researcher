from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

DEFAULT_RPCS = {
    "solana": "https://api.mainnet-beta.solana.com",
    "ethereum": "https://cloudflare-eth.com",
    "bsc": "https://bsc-dataseed.binance.org",
    "base": "https://mainnet.base.org",
}
EVM_CHAINS = {"ethereum", "bsc", "base"}


def _rpc(url: str, method: str, params: list[Any]) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = Request(url, data=body, headers={"Content-Type": "application/json", "Accept": "application/json"})
    with urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("error"):
        raise RuntimeError(str(payload["error"])[:240])
    return payload.get("result")


def load_watchlist(path: Path) -> list[dict[str, str]]:
    """Load explicit public addresses; never load keys, seed phrases, or signing material."""
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("wallets", []) if isinstance(payload, dict) else []
    output = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        chain = str(row.get("chain") or "").lower().strip()
        address = str(row.get("address") or "").strip()
        if chain in DEFAULT_RPCS and address:
            output.append({"chain": chain, "address": address, "label": str(row.get("label") or address[:10])})
    return output


def monitor_public_wallets(path: Path) -> dict[str, Any]:
    """Read-only public RPC watch for user-supplied addresses across Solana and EVM chains."""
    try:
        wallets = load_watchlist(path)
    except (OSError, ValueError, TypeError) as exc:
        return {
            "status": "invalid_configuration",
            "source": "public chain RPC (read-only)",
            "wallet_count": 0,
            "monitored_count": 0,
            "observed_count": 0,
            "observations": [],
            "errors": [f"公开钱包名单读取失败：{type(exc).__name__}: {str(exc)[:180]}"],
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "note": "请检查 data/public_wallets.json 是否为有效 JSON，且 wallets 为数组。",
        }
    observations = []
    errors = []
    for item in wallets[:20]:
        chain, address = item["chain"], item["address"]
        try:
            if chain == "solana":
                result = _rpc(DEFAULT_RPCS[chain], "getBalance", [address, {"commitment": "confirmed"}])
                lamports = int((result or {}).get("value", 0))
                signatures = _rpc(DEFAULT_RPCS[chain], "getSignaturesForAddress", [address, {"limit": 5, "commitment": "confirmed"}]) or []
                observations.append({
                    **item, "status": "ok", "native_balance": lamports / 1_000_000_000,
                    "native_symbol": "SOL", "recent_activity_count": len(signatures),
                    "latest_signature": signatures[0].get("signature") if signatures else None,
                    "latest_activity_time": signatures[0].get("blockTime") if signatures else None,
                })
            else:
                balance = _rpc(DEFAULT_RPCS[chain], "eth_getBalance", [address, "latest"])
                nonce = _rpc(DEFAULT_RPCS[chain], "eth_getTransactionCount", [address, "latest"])
                block = _rpc(DEFAULT_RPCS[chain], "eth_blockNumber", [])
                observations.append({
                    **item, "status": "ok", "native_balance": int(balance or "0x0", 16) / 10**18,
                    "native_symbol": {"ethereum": "ETH", "bsc": "BNB", "base": "ETH"}[chain],
                    "transaction_count": int(nonce or "0x0", 16), "latest_block": int(block or "0x0", 16),
                })
        except Exception as exc:
            errors.append(f"{chain}:{address[:10]}: {type(exc).__name__}: {str(exc)[:180]}")
            observations.append({**item, "status": "unavailable", "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
    return {
        "status": "not_configured" if not wallets else ("partial" if errors else "ok"),
        "source": "public chain RPC (read-only)",
        "wallet_count": len(wallets),
        "monitored_count": min(len(wallets), 20),
        "observed_count": sum(x.get("status") == "ok" for x in observations),
        "observations": observations,
        "errors": errors,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": "仅监控用户明确加入名单的公开地址（每轮最多查询前20个）；余额和最近活动不等于完整交易追踪。公共 RPC 可能限流或不可用。",
    }


def append_public_wallet_snapshot(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "generated_at": report.get("generated_at"),
        "observations": [
            {k: item.get(k) for k in ("chain", "address", "status", "native_balance", "native_symbol", "transaction_count", "latest_signature", "latest_activity_time", "latest_block")}
            for item in report.get("observations", [])
        ],
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")

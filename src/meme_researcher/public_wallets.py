from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from meme_researcher.identity import normalize_chain_address, token_identity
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
            item = {"chain": chain, "address": address, "label": str(row.get("label") or address[:10])}
            # Optional attribution metadata is retained verbatim and never upgraded to verified automatically.
            for field in ("entity_type", "wallet_role", "attribution_confidence", "source_name", "source_url", "verified_at", "notes"):
                value = row.get(field)
                if value not in (None, ""):
                    item[field] = str(value).strip()
            output.append(item)
    return output


def monitor_public_wallets(path: Path, results: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Read-only public RPC watch for explicitly listed public addresses.

    Solana SPL token holdings are compared with current candidates when results are
    supplied. This is a holdings snapshot, not proof of a fresh buy or endorsement.
    EVM token holdings are not inferred by this module.
    """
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
                token_holdings: list[dict[str, Any]] = []
                token_holdings_status = "not_requested"
                if results is not None:
                    try:
                        token_payload = _rpc(
                            DEFAULT_RPCS[chain], "getTokenAccountsByOwner",
                            [address, {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"}, {"encoding": "jsonParsed", "commitment": "confirmed"}],
                        ) or {}
                        for account in (token_payload.get("value") or [])[:500]:
                            info = (((account.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {}
                            amount = (info.get("tokenAmount") or {})
                            mint = str(info.get("mint") or "").strip()
                            try:
                                raw_amount = float(amount.get("uiAmountString") or amount.get("uiAmount") or 0)
                            except (TypeError, ValueError):
                                raw_amount = 0
                            if mint and raw_amount > 0:
                                token_holdings.append({"mint": mint, "amount": raw_amount})
                        token_holdings_status = "ok"
                    except Exception as token_exc:
                        token_holdings_status = "unavailable"
                        errors.append(f"{chain}:{address[:10]} token holdings: {type(token_exc).__name__}: {str(token_exc)[:160]}")
                observations.append({
                    **item, "status": "ok", "native_balance": lamports / 1_000_000_000,
                    "native_symbol": "SOL", "recent_activity_count": len(signatures),
                    "latest_signature": signatures[0].get("signature") if signatures else None,
                    "latest_activity_time": signatures[0].get("blockTime") if signatures else None,
                    "token_holdings": token_holdings if results is not None and token_holdings_status == "ok" else None,
                    "token_holdings_status": token_holdings_status,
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
    candidate_by_identity = {
        token_identity(row.get("chain"), row.get("token_address")): row
        for row in (results or [])
        if row.get("chain") and row.get("token_address")
    }
    candidate_overlaps: list[dict[str, Any]] = []
    for observation in observations:
        if observation.get("chain") != "solana" or observation.get("status") != "ok":
            continue
        held_mints = {normalize_chain_address("solana", x.get("mint")) for x in (observation.get("token_holdings") or [])}
        for (chain, mint), candidate in candidate_by_identity.items():
            if chain == "solana" and mint in held_mints:
                match = {
                    "wallet_address": observation["address"],
                    "wallet_label": observation.get("label"),
                    "entity_type": observation.get("entity_type", "unknown"),
                    "wallet_role": observation.get("wallet_role", "unknown"),
                    "attribution_confidence": observation.get("attribution_confidence", "unknown"),
                    "source_name": observation.get("source_name"),
                    "source_url": observation.get("source_url"),
                    "chain": chain,
                    "token_address": mint,
                    "token_symbol": candidate.get("token_symbol"),
                    "evidence": "current SPL token account balance > 0",
                    "interpretation": "持仓快照；不能证明本轮新买入、机构背书或未来看涨",
                }
                candidate.setdefault("entity_wallet_holders", []).append(match)
                candidate["entity_wallet_overlap_count"] = len(candidate["entity_wallet_holders"])
                candidate_overlaps.append(match)

    return {
        "status": "not_configured" if not wallets else ("partial" if errors else "ok"),
        "source": "public chain RPC (read-only)",
        "wallet_count": len(wallets),
        "monitored_count": min(len(wallets), 20),
        "observed_count": sum(x.get("status") == "ok" for x in observations),
        "observations": observations,
        "candidate_token_holding_overlaps": candidate_overlaps,
        "candidate_overlap_count": len(candidate_overlaps),
        "errors": errors,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": "仅监控用户明确加入名单的公开地址（每轮最多查询前20个）。Solana SPL 持仓匹配只是余额快照，不证明近期买入或机构背书；EVM 代币持仓匹配尚未接入。交易所热/冷钱包、客户充值地址、投资基金和做市钱包必须分角色，不可混为聪明钱。",
    }


def append_public_wallet_snapshot(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "generated_at": report.get("generated_at"),
        "observations": [
            {k: item.get(k) for k in ("chain", "address", "label", "entity_type", "wallet_role", "attribution_confidence", "source_name", "source_url", "status", "native_balance", "native_symbol", "transaction_count", "latest_signature", "latest_activity_time", "latest_block", "token_holdings")}
            for item in report.get("observations", [])
        ],
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")

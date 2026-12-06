from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def record_cross_token_early_buyers(
    path: Path,
    observations: list[dict[str, Any]],
    *,
    history_limit: int = 20000,
    repeat_threshold: int = 2,
) -> dict[str, Any]:
    """Persist exact early-buyer wallet appearances across distinct chain/token launches.

    Only explicit wallet addresses from provider-classified buy swaps within the
    first five minutes are accepted. This is recurrence tracking, not a PnL or
    smart-money label.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    prior: list[dict[str, Any]] = []
    if path.exists():
        try:
            prior = [
                row for line in path.read_text(encoding="utf-8").splitlines()[-history_limit:]
                for row in [json.loads(line)]
                if isinstance(row, dict)
            ]
        except (OSError, json.JSONDecodeError):
            prior = []

    valid: list[dict[str, Any]] = []
    seen_current: set[tuple[str, str, str, str]] = set()
    def _ts(row: dict[str, Any]) -> float:
        try:
            return float(row.get("first_buy_timestamp"))
        except (TypeError, ValueError):
            return float("inf")

    for row in sorted(observations, key=_ts):
        chain = str(row.get("chain") or "").strip().lower()
        token = str(row.get("token_address") or "").strip().lower()
        wallet = str(row.get("wallet_address") or "").strip()
        scan = str(row.get("scan_id") or "").strip()
        try:
            timestamp = float(row.get("first_buy_timestamp"))
        except (TypeError, ValueError):
            continue
        if not chain or not token or not wallet or not scan or timestamp <= 0:
            continue
        key = (scan, chain, token, wallet)
        if key in seen_current:
            continue
        seen_current.add(key)
        valid.append({
            "scan_id": scan, "chain": chain, "token_address": token,
            "wallet_address": wallet, "first_buy_timestamp": timestamp,
            "launchpad": str(row.get("launchpad") or "") or None,
        })

    # Deduplicate re-runs of the same scan/token/wallet; preserve prior observations.
    known = {
        (str(row.get("scan_id")), str(row.get("chain")), str(row.get("token_address")),
         str(row.get("wallet_address")))
        for row in prior
    }
    new_rows = [
        row for row in valid
        if (row["scan_id"], row["chain"], row["token_address"], row["wallet_address"]) not in known
    ]
    if new_rows:
        prior.extend(new_rows)
        prior = prior[-history_limit:]
        with path.open("w", encoding="utf-8") as stream:
            for row in prior:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    by_wallet: dict[str, set[tuple[str, str]]] = {}
    for row in prior:
        wallet = str(row.get("wallet_address") or "")
        chain = str(row.get("chain") or "").lower()
        token = str(row.get("token_address") or "").lower()
        if wallet and chain and token:
            by_wallet.setdefault(wallet, set()).add((chain, token))

    current_wallets = {row["wallet_address"] for row in valid}
    profiles = []
    for wallet in current_wallets:
        launches = sorted(by_wallet.get(wallet, set()))
        if len(launches) >= repeat_threshold:
            profiles.append({
                "wallet_address": wallet,
                "distinct_launch_count": len(launches),
                "launches": [{"chain": chain, "token_address": token} for chain, token in launches[-10:]],
            })
    profiles.sort(key=lambda item: (-item["distinct_launch_count"], item["wallet_address"]))
    return {
        "status": "observed" if valid else "no_early_buyer_observations",
        "current_early_buyer_wallets": len(current_wallets),
        "new_wallet_observations": len(new_rows),
        "repeat_wallet_count": len(profiles),
        "repeat_wallets": profiles[:50],
        "history_rows_retained": len(prior),
        "history_limit": history_limit,
        "note": "跨币重复出现仅代表同一公开地址在多个新币前5分钟买入记录中出现；不代表盈利、共同控制或未来表现。没有完整成交/持仓与固定期限价格数据，不计算胜率或收益率。",
    }

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any

CHAIN_IDS = {"solana": "sol", "bsc": "bsc", "base": "base", "ethereum": "eth"}


def _rows(payload: Any) -> list[dict[str, Any]]:
    """Accept the documented CLI JSON envelope without assuming every field exists."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("list", "tokens", "items", "rows"):
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    for key in ("data", "result"):
        nested = payload.get(key)
        found = _rows(nested)
        if found:
            return found
    return []


def _address(row: dict[str, Any]) -> str:
    token = row.get("token")
    if isinstance(token, dict):
        token = token.get("address") or token.get("token_address")
    return str(
        row.get("token_address") or row.get("address") or row.get("contract_address")
        or token or ""
    ).strip()


def fetch_trending(*, chain: str, limit: int = 30, runner=subprocess.run) -> tuple[list[dict[str, Any]], str | None]:
    """Read-only GMGN trending query. No wallet/private-key/trading command is used."""
    api_key = os.getenv("GMGN_API_KEY", "").strip()
    if not api_key:
        return [], "GMGN 未连接：缺少 GMGN_API_KEY"
    cli = shutil.which("gmgn-cli")
    command = ([cli] if cli else ["npx", "--yes", "gmgn-cli"])
    command += [
        "market", "trending", "--chain", CHAIN_IDS.get(chain, chain),
        "--interval", "1h", "--limit", str(max(1, min(limit, 100))), "--raw",
    ]
    env = dict(os.environ)
    env["GMGN_API_KEY"] = api_key
    try:
        completed = runner(
            command, check=False, capture_output=True, text=True, timeout=30, env=env
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], f"GMGN {chain} 查询失败：{type(exc).__name__}"
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "CLI returned non-zero").strip()
        # Do not echo credentials or arbitrary long provider output into reports.
        return [], f"GMGN {chain} 查询失败：{detail[:240]}"
    try:
        payload = json.loads(completed.stdout)
    except (TypeError, ValueError):
        return [], f"GMGN {chain} 返回内容不是有效 JSON"
    normalized = []
    for row in _rows(payload):
        address = _address(row)
        if not address:
            continue
        normalized.append({
            "chain": chain,
            "token_address": address,
            "gmgn_symbol": row.get("symbol") or row.get("token_symbol"),
            "gmgn_name": row.get("name") or row.get("token_name"),
            "gmgn_rank": row.get("rank"),
            "gmgn_smart_degen_count": row.get("smart_degen_count") or row.get("smartDegenCount"),
            "gmgn_renowned_count": row.get("renowned_count") or row.get("renownedCount"),
            "gmgn_top10_holder_rate": row.get("top10_holder_rate") or row.get("top10HolderRate"),
            "gmgn_insider_rate": row.get("insider_rate") or row.get("insiderRate"),
            "gmgn_bundler_rate": row.get("bundler_rate") or row.get("bundlerRate"),
            "gmgn_source": "GMGN",
        })
    return normalized, None


def enrich_with_gmgn(results: list[dict[str, Any]], *, fetcher=fetch_trending) -> dict[str, Any]:
    """Attach GMGN radar context; it does not independently certify safety or promote a token."""
    if not os.getenv("GMGN_API_KEY", "").strip():
        return {"status": "not_configured", "connected": False, "queried_by_chain": {}, "matched_tokens": 0,
                "errors": [], "note": "未配置 GMGN_API_KEY；不影响其他公开数据扫描。"}
    by_identity = {
        (str(item.get("chain") or "").lower(), str(item.get("token_address") or "").lower()): item
        for item in results
    }
    queried: dict[str, int] = {}
    errors: list[str] = []
    matched = 0
    for chain in CHAIN_IDS:
        rows, error = fetcher(chain=chain, limit=30)
        queried[chain] = len(rows)
        if error:
            errors.append(error)
        for row in rows:
            identity = (chain, str(row.get("token_address") or "").lower())
            candidate = by_identity.get(identity)
            if candidate is None:
                continue
            candidate["gmgn_trending"] = True
            candidate["gmgn_rank"] = row.get("gmgn_rank")
            candidate["gmgn_smart_degen_count"] = row.get("gmgn_smart_degen_count")
            candidate["gmgn_renowned_count"] = row.get("gmgn_renowned_count")
            candidate["gmgn_top10_holder_rate"] = row.get("gmgn_top10_holder_rate")
            candidate["gmgn_insider_rate"] = row.get("gmgn_insider_rate")
            candidate["gmgn_bundler_rate"] = row.get("gmgn_bundler_rate")
            candidate.setdefault("research_notes", []).append(
                "GMGN 1小时热度榜出现；仅作雷达交叉线索，不等于安全审查或买入信号"
            )
            matched += 1
    return {
        "status": "connected_with_errors" if errors else "connected",
        "connected": True,
        "queried_by_chain": queried,
        "matched_tokens": matched,
        "errors": errors,
        "note": "GMGN 数据仅作独立雷达线索；未验证的安全字段不会被视为通过，也不会单独触发推荐。",
    }

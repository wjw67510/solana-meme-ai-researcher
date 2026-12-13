from __future__ import annotations

import base64
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from meme_researcher.history import append_snapshot, load_liquidity_observations, load_price_observations, review_history, compare_candidate_rechecks
from meme_researcher.creator_history import analyze_creator_history
from meme_researcher.golden import update_golden_tracker
from meme_researcher.ave import discover_market_tokens, fetch_contract_risk, fetch_pair_swap_transactions, summarize_contract_risk
from meme_researcher.security_fallbacks import fetch_goplus_security, fetch_goplus_solana_security, fetch_rugcheck_security, fetch_honeypot_is_security, fetch_solana_mint_authority_rpc
from meme_researcher.gmgn import enrich_with_gmgn, fetch_trending
from meme_researcher.binance_web3 import discover_homepage_tokens
from meme_researcher.gecko import discover_gecko_new_pools, fetch_gecko_pool_trades
from meme_researcher.wallet_flow import analyze_early_wallet_flow, select_wallet_flow_targets, select_wallet_flow_scan_targets
from meme_researcher.solana_launch_stream import fetch_direct_funding_edges, _rpc_http_endpoints
from meme_researcher.zora_launch_stream import load_recent_zora_launches
from meme_researcher.genius_launch_stream import load_recent_genius_launches
from meme_researcher.early_flow import track_early_flow
from meme_researcher.launchpad_sources import discover_launchpad_tokens
from meme_researcher.decision import build_decisions, classify_radar, build_radar_summary
from meme_researcher.telegram import send_candidate_alerts, send_test_message, send_no_recommendation_digest, send_recommendation_followup_alerts, send_supply_scarcity_alerts, send_x_public_signal_alerts, send_radar_activity_alerts, send_cross_source_candidate_alerts
from meme_researcher.socials import summarize_social_presence, annotate_reused_social_links
from meme_researcher.x_social import collect_x_mentions, update_x_post_performance, load_x_followup_targets, load_recent_x_launch_leads
from meme_researcher.wallets import monitor_smart_wallets, append_wallet_snapshot, compare_wallet_history
from meme_researcher.team import run_team_review
from meme_researcher.ai_review import run_ai_adversarial_review
from meme_researcher.public_wallets import monitor_public_wallets, append_public_wallet_snapshot
from meme_researcher.cross_token_wallets import record_cross_token_early_buyers, update_wallet_forward_performance, build_cross_token_association_graph, load_cross_token_wallet_history, attach_wallet_track_records
from meme_researcher.recommendation_tracker import acknowledge_security_alerts, exclude_revoked_from_decision_summary, load_recommendation_targets, update_recommendation_tracker
from meme_researcher.paper_trader import apply_paper_trades, attach_paper_trades_to_candidates
from meme_researcher.pump_fun_activity import annotate_pump_fun_activity
from meme_researcher.identity import normalize_chain_address, token_identity
from meme_researcher.whale_monitor import evaluate_creator_sell, evaluate_whale_sell_pressure, holder_snapshot_is_fresh
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEX_BASE = "https://api.dexscreener.com"
USER_AGENT = "solana-meme-ai-researcher/0.2 (+https://github.com/wjw67510/solana-meme-ai-researcher)"




def is_homepage_whitelist_candidate(candidate: dict[str, Any]) -> bool:
    """Only explicit professional-homepage provenance can enter recommendation alerts."""
    if not isinstance(candidate, dict):
        return False

    def has_board(value: Any) -> bool:
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, (list, tuple, set)):
            return any(isinstance(item, str) and item.strip() for item in value)
        return False

    if has_board(candidate.get("ave_source_topics")) or has_board(candidate.get("ave_discovery_boards")):
        return True
    if candidate.get("gmgn_trending") is True:
        return True
    if has_board(candidate.get("binance_web3_boards")) or candidate.get("binance_web3_trending") is True:
        return True
    if candidate.get("coinwings_homepage_listed") is True or candidate.get("coinwings_homepage") is True:
        return True
    if has_board(candidate.get("coinwings_homepage_boards")):
        return True
    return False


def homepage_whitelist_candidates(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return only candidates explicitly listed on AVE, GMGN, Binance Web3 or CoinWings homepages."""
    return [row for row in results if is_homepage_whitelist_candidate(row)]

def _append_unique_candidate_values(candidate: dict[str, Any], field: str, values: list[str]) -> None:
    """Append string evidence safely even when older persisted rows contain null or malformed fields."""
    current = candidate.get(field)
    if not isinstance(current, list):
        current = []
    for value in values:
        if isinstance(value, str) and value and value not in current:
            current.append(value)
    candidate[field] = current


def send_no_recommendation_diagnostic(
    report: dict[str, Any], state_path: Path, test_mode: bool = False
) -> dict[str, Any]:
    """Send diagnostics for an empty strict shortlist without promoting radar-only tokens."""
    if test_mode:
        return {"status": "test_mode", "sent": 0}
    summary = report.get("decision_summary") if isinstance(report, dict) else {}
    summary = summary if isinstance(summary, dict) else {}
    if summary.get("top_candidates"):
        return {"status": "not_needed", "sent": 0}
    return send_no_recommendation_digest(report, state_path)




def format_security_provider_errors(chain: str, address: str, provider_errors: list[str]) -> list[str]:
    """Format only this token's provider failures; never replay prior tokens' errors."""
    prefix = f"{str(chain).lower()}:{str(address)[:8]}… "
    return [prefix + str(detail) for detail in provider_errors if str(detail).strip()]


def build_launchpad_scanner_status(
    fourmeme_outcome: str | None,
    genius_outcome: str | None,
) -> tuple[dict[str, str], list[str]]:
    """Expose non-fatal launch scanner outcomes so stale discovery is never hidden."""
    statuses: dict[str, str] = {}
    errors: list[str] = []
    for source, raw in (
        ("Four.Meme", fourmeme_outcome),
        ("Genius.fun", genius_outcome),
    ):
        value = str(raw or "").strip().lower()
        if not value:
            status = "not_reported"
        elif value in {"success", "failure", "cancelled", "skipped"}:
            status = value
        else:
            status = "unknown"
        statuses[source] = status
        if status == "failure":
            errors.append(
                f"{source} launch scanner failed before market analysis; "
                "this scan may be missing newly launched tokens"
            )
        elif status == "cancelled":
            errors.append(
                f"{source} launch scanner was cancelled; "
                "new launch coverage may be incomplete"
            )
    return statuses, errors


def _checkpoint_json_to_github(path: Path, state: dict[str, Any]) -> bool:
    """Commit critical alert state immediately so runner loss cannot erase delivery progress."""
    repository = os.getenv("GITHUB_REPOSITORY", "").strip()
    token = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
    ref = os.getenv("GITHUB_REF", "")
    if not repository or not token or ref != "refs/heads/main":
        return False
    try:
        relative_path = path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except (OSError, ValueError):
        return False
    api_url = f"https://api.github.com/repos/{repository}/contents/{relative_path}"
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "solana-meme-ai-researcher",
    }
    encoded = base64.b64encode(
        json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8")
    ).decode("ascii")
    for _ in range(3):
        sha = None
        try:
            get_request = Request(api_url + "?ref=main", headers=headers)
            with urlopen(get_request, timeout=15) as response:
                existing = json.loads(response.read().decode("utf-8"))
                sha = existing.get("sha") if isinstance(existing, dict) else None
        except HTTPError as exc:
            if exc.code != 404:
                if exc.code in (409, 422):
                    continue
                return False
        except (URLError, TimeoutError, ValueError, OSError):
            return False

        payload = {
            "message": f"data: checkpoint {relative_path} after alert state transition",
            "content": encoded,
            "branch": "main",
        }
        if isinstance(sha, str) and sha:
            payload["sha"] = sha
        try:
            put_request = Request(
                api_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={**headers, "Content-Type": "application/json"},
                method="PUT",
            )
            with urlopen(put_request, timeout=20) as response:
                response.read()
            return True
        except HTTPError as exc:
            if exc.code in (409, 422):
                continue
            return False
        except (URLError, TimeoutError, ValueError, OSError):
            return False
    return False

def merge_security_invalid_fields(ave: dict[str, Any], goplus_normalized: dict[str, Any]) -> list[str]:
    """Preserve explicit invalid evidence from every provider; completeness fallback cannot erase it."""
    invalid_sets = (
        ave.get("ave_security_invalid_fields") or [],
        goplus_normalized.get("invalid_fields") or [],
    )
    return sorted({
        str(field)
        for fields in invalid_sets
        if isinstance(fields, (list, tuple, set))
        for field in fields
        if isinstance(field, str) and field.strip()
    })

def _is_http_429(exc: Exception) -> bool:
    """Recognize an explicit provider rate-limit response; do not infer from message text."""
    return isinstance(exc, HTTPError) and exc.code == 429


GECKO_MARKET_FIELDS = (
    "buyers_5m", "sellers_5m", "buys_5m", "sells_5m",
    "buyers_15m", "sellers_15m", "buys_15m", "sells_15m",
    "price_change_5m_pct", "price_change_15m_pct", "price_change_30m_pct",
    "price_change_1h_pct", "price_change_6h_pct", "price_change_24h_pct",
    "buyers_1h", "sellers_1h", "buys_1h", "sells_1h",
)


def _pool_candidate_identity(row: dict[str, Any], unscoped_key: str) -> tuple[str, str, str]:
    """Identify a market candidate by chain + token + exact pool; never collapse sibling pools."""
    chain_name, token_address = token_identity(row.get("chain"), row.get("token_address"))
    pool_address = str(row.get("pair_address") or "").strip()
    pool_key = normalize_chain_address(chain_name, pool_address) if pool_address else unscoped_key
    return chain_name, token_address, pool_key


def _find_current_pool_row(
    tracked: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Find only the exact tracked pool; legacy token-only rows require one unambiguous pool."""
    identity = token_identity(tracked.get("chain"), tracked.get("token_address"))
    matches = [
        row for row in rows
        if isinstance(row, dict)
        and token_identity(row.get("chain"), row.get("token_address")) == identity
    ]
    raw_pool = str(tracked.get("pool_address") or tracked.get("pair_address") or "").strip()
    if raw_pool:
        expected = normalize_chain_address(identity[0], raw_pool)
        return next((
            row for row in matches
            if str(row.get("pair_address") or row.get("pair") or row.get("pool_address") or "").strip()
            and normalize_chain_address(
                identity[0], row.get("pair_address") or row.get("pair") or row.get("pool_address")
            ) == expected
        ), None)
    return matches[0] if len(matches) == 1 else None


def _wallet_flow_pool_ineligibility(row: dict[str, Any]) -> str | None:
    if not str(row.get("pair_address") or row.get("pool_address") or "").strip():
        return "missing_pool_address"
    if row.get("pool_created_at_unix") is None:
        return "missing_pool_creation_time"
    age = _optional_number(row.get("pool_age_hours"))
    if age is None:
        return "missing_or_invalid_pool_age"
    if age < 0:
        return "invalid_negative_pool_age"
    if age > 12:
        return "outside_twelve_hour_recommendation_window"
    return None


def merge_gecko_market_fields(existing: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Merge Gecko pool metrics only after exact chain, token and pool identity checks."""
    chain = str(existing.get("chain") or "").strip().lower()
    candidate_chain = str(candidate.get("chain") or "").strip().lower()
    token = str(existing.get("token_address") or "").strip()
    candidate_token = str(candidate.get("token_address") or "").strip()
    existing_pool = str(existing.get("pair_address") or "").strip()
    candidate_pool = str(candidate.get("pair_address") or "").strip()

    if (
        not chain or chain != candidate_chain
        or not token or not candidate_token
        or token_identity(chain, token) != token_identity(candidate_chain, candidate_token)
        or not existing_pool or not candidate_pool
        or normalize_chain_address(chain, existing_pool)
        != normalize_chain_address(candidate_chain, candidate_pool)
    ):
        existing["gecko_pool_match_status"] = "pool_identity_unavailable_or_mismatched"
        return existing

    existing_created = _launch_timestamp_unix(existing.get("pool_created_at_unix"))
    candidate_created = _launch_timestamp_unix(candidate.get("pool_created_at_unix"))
    if (
        existing_created is not None and candidate_created is not None
        and abs(existing_created - candidate_created) > 60
    ):
        existing["gecko_pool_match_status"] = "pool_creation_time_mismatch"
        return existing

    sources = existing.get("sources")
    if not isinstance(sources, list):
        sources = [sources] if isinstance(sources, str) and sources else []
    existing["sources"] = sorted(set(str(value) for value in sources if value) | {"GeckoTerminal"})
    existing["gecko_new_pool"] = True
    existing["gecko_pool_identity_verified"] = True
    existing["gecko_pool_address"] = candidate_pool
    existing["gecko_pool_match_status"] = (
        "matched_with_creation_time"
        if existing_created is not None and candidate_created is not None
        else "matched_identity_time_unverified"
    )
    for field in GECKO_MARKET_FIELDS:
        value = candidate.get(field)
        if value is not None:
            existing[field] = value
    if candidate.get("pool_created_at_unix") is not None:
        existing["pool_created_at_unix"] = candidate["pool_created_at_unix"]
        existing["pool_age_hours"] = candidate.get("pool_age_hours")
    return existing


def build_supply_scarcity_watchlist(
    results: list[dict[str, Any]], *, limit: int = 100,
    max_pool_age_hours: float = 24.0, max_market_cap_usd: float = 1_000_000.0,
) -> list[dict[str, Any]]:
    """Radar every low nominal-supply token; age/cap affect priority, never silent exclusion.

    Supply units are provider-reported human units and are not comparable across
    denominations. This list is an observation alert only, never a BUY decision.
    """
    watchlist = []
    for row in results:
        if not isinstance(row, dict):
            continue
        total = _optional_number(row.get("ave_total_supply", row.get("total_supply")))
        if total is None or total <= 0 or total > 21_000_000:
            continue
        age_hours = _optional_number(row.get("pool_age_hours"))
        market_cap = _optional_number(row.get("ave_market_cap_usd", row.get("market_cap_usd")))
        age_verified = age_hours is not None and 0 <= age_hours <= max_pool_age_hours
        cap_verified = market_cap is not None and 0 < market_cap <= max_market_cap_usd
        decimals = _optional_number(row.get("ave_supply_decimals", row.get("supply_decimals")))
        circulating = row.get("ave_circulating_supply", row.get("circulating_supply"))
        circulating_pct = row.get("ave_circulating_supply_pct", row.get("circulating_supply_pct"))
        mintable = row.get("ave_supply_mintable", row.get("supply_mintable"))
        supply_basis = row.get("ave_circulating_supply_basis", row.get("circulating_supply_basis"))
        blockers = []
        if not age_verified:
            blockers.append("交易池年龄未知或已超过早期窗口")
        if not cap_verified:
            blockers.append("市值未知或已超过早期低市值窗口")
        if supply_basis == "estimated_from_ave_market_cap_div_price":
            blockers.append("供应量为AVE按市值/价格估算，尚未链上核实")
        elif not (
            row.get("supply_onchain_verified") is True
            or row.get("ave_supply_onchain_verified") is True
            or row.get("supply_verification_status") == "onchain_verified"
            or row.get("ave_supply_verification_status") == "onchain_verified"
        ):
            blockers.append("供应量仅为数据提供方报告，尚未链上核实")
        if mintable is True:
            blockers.append("存在继续增发可能")
        watchlist.append({
            "chain": row.get("chain"),
            "token_symbol": row.get("token_symbol"),
            "token_name": row.get("token_name"),
            "token_address": row.get("token_address"),
            "total_supply": total,
            "supply_decimals": int(decimals) if decimals is not None and decimals >= 0 else None,
            "supply_unit_basis": "provider_human_units",
            "supply_verified": (
                row.get("supply_onchain_verified") is True
                or row.get("ave_supply_onchain_verified") is True
                or row.get("supply_verification_status") == "onchain_verified"
                or row.get("ave_supply_verification_status") == "onchain_verified"
            ),
            "supply_verification_status": (
                "onchain_verified"
                if (
                    row.get("supply_onchain_verified") is True
                    or row.get("ave_supply_onchain_verified") is True
                    or row.get("supply_verification_status") == "onchain_verified"
                    or row.get("ave_supply_verification_status") == "onchain_verified"
                )
                else "estimated"
                if supply_basis == "estimated_from_ave_market_cap_div_price"
                else "provider_reported_unverified"
            ),
            "max_supply": row.get("ave_max_supply", row.get("max_supply")),
            "circulating_supply": circulating,
            "circulating_supply_pct": circulating_pct,
            "supply_mintable": mintable,
            "supply_source": row.get("ave_supply_source", row.get("supply_source")),
            "market_cap_usd": market_cap,
            "fdv_usd": row.get("ave_fdv_usd", row.get("fdv_usd")),
            "pool_age_hours": round(age_hours, 2) if age_hours is not None and age_hours >= 0 else None,
            "early_pool_qualified": age_verified and cap_verified,
            "watch_status": "低供应量优先雷达；仅观察，不是买入信号" + ("；" + "；".join(blockers) if blockers else "；早期池与市值条件已满足，仍须独立安全和买盘核验"),
            "watch_blockers": blockers,
        })
    watchlist.sort(key=lambda item: (
        not item["early_pool_qualified"],
        item["pool_age_hours"] if item["pool_age_hours"] is not None else float("inf"),
        item["total_supply"],
        str(item.get("chain") or ""),
        str(item.get("token_address") or ""),
    ))
    return watchlist[:max(0, min(int(limit), 200))]


def merge_ave_market_fields(existing: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Keep AVE token-level observations separate from canonical pool-level metrics."""
    sources = existing.get("sources")
    if not isinstance(sources, list):
        sources = [sources] if isinstance(sources, str) and sources else []
    existing["sources"] = sorted(set(str(value) for value in sources if value) | {"AVE"})
    topics = existing.get("ave_source_topics")
    if not isinstance(topics, list):
        topics = []
    candidate_topics = candidate.get("ave_source_topics")
    if isinstance(candidate_topics, list):
        topics.extend(candidate_topics)
    existing["ave_source_topics"] = sorted(set(str(value) for value in topics if value))
    if candidate.get("ave_price_change_24h_invalid") is True:
        existing["ave_price_change_24h_invalid"] = True
    else:
        existing.setdefault("ave_price_change_24h_invalid", False)

    for source_field, target_field in (
        ("price_usd", "ave_price_usd"),
        ("liquidity_usd", "ave_liquidity_usd"),
        ("volume_24h_usd", "ave_volume_24h_usd"),
        ("buys_24h", "ave_buys_24h"),
        ("sells_24h", "ave_sells_24h"),
        ("price_change_1h_pct", "ave_price_change_1h_pct"),
        ("price_change_24h_pct", "ave_price_change_24h_pct"),
        ("fdv_usd", "ave_fdv_usd"),
        ("market_cap_usd", "ave_market_cap_usd"),
        ("total_supply", "ave_total_supply"),
        ("circulating_supply", "ave_circulating_supply"),
        ("circulating_supply_pct", "ave_circulating_supply_pct"),
        ("circulating_supply_basis", "ave_circulating_supply_basis"),
        ("supply_decimals", "ave_supply_decimals"),
        ("supply_mintable", "ave_supply_mintable"),
        ("supply_scarcity_band", "ave_supply_scarcity_band"),
        ("supply_source", "ave_supply_source"),
        ("holders", "ave_holders"),
        ("ave_created_at", "ave_created_at"),
        ("ave_listing_age_hours", "ave_listing_age_hours"),
        ("url", "ave_url"),
    ):
        value = candidate.get(source_field)
        if value is not None:
            existing[target_field] = value
    return existing


def build_ave_only_radar_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    """Represent an AVE discovery as a radar lead, never as a verified market pool."""
    item = dict(candidate)
    item["sources"] = ["AVE"]
    item["ave_source_topics"] = list(candidate.get("ave_source_topics") or [])
    for source_field, target_field in (
        ("price_usd", "ave_price_usd"),
        ("liquidity_usd", "ave_liquidity_usd"),
        ("volume_24h_usd", "ave_volume_24h_usd"),
        ("buys_24h", "ave_buys_24h"),
        ("sells_24h", "ave_sells_24h"),
        ("price_change_1h_pct", "ave_price_change_1h_pct"),
        ("price_change_24h_pct", "ave_price_change_24h_pct"),
        ("fdv_usd", "ave_fdv_usd"),
        ("market_cap_usd", "ave_market_cap_usd"),
        ("total_supply", "ave_total_supply"),
        ("circulating_supply", "ave_circulating_supply"),
        ("circulating_supply_pct", "ave_circulating_supply_pct"),
        ("circulating_supply_basis", "ave_circulating_supply_basis"),
        ("supply_decimals", "ave_supply_decimals"),
        ("supply_mintable", "ave_supply_mintable"),
        ("supply_scarcity_band", "ave_supply_scarcity_band"),
        ("supply_source", "ave_supply_source"),
        ("holders", "ave_holders"),
    ):
        item[target_field] = candidate.get(source_field)
        item[source_field] = None
    item["ave_created_at"] = candidate.get("ave_created_at")
    item["ave_listing_age_hours"] = candidate.get("ave_listing_age_hours")
    item["pool_age_hours"] = None
    item["pool_created_at_unix"] = None
    item["pair_address"] = None
    item["research_score"] = 0
    item["risk_flags"] = ["仅由 AVE 发现；没有可核验的 DexScreener/GeckoTerminal 交易池，不得进入严格推荐"]
    return item


def _rotating_pick(rows: list[dict[str, Any]], count: int, scan_slot: int) -> list[dict[str, Any]]:
    """Select a deterministic rotating slice so ranked discoveries do not starve the tail."""
    if count <= 0 or not rows:
        return []
    take = min(count, len(rows))
    start = (scan_slot * take) % len(rows)
    return [rows[(start + offset) % len(rows)] for offset in range(take)]


def enrich_ave_only_candidates(
    results: list[dict[str, Any]],
    *,
    per_chain_limit: int = 5,
    scan_slot: int = 0,
) -> dict[str, Any]:
    """Cross-check AVE radar leads with exact live pools and rotate the unvisited backlog."""
    if isinstance(per_chain_limit, bool) or not isinstance(per_chain_limit, int) or not 1 <= per_chain_limit <= 10:
        raise ValueError("per_chain_limit must be an integer between 1 and 10")
    if isinstance(scan_slot, bool) or not isinstance(scan_slot, int) or scan_slot < 0:
        raise ValueError("scan_slot must be a non-negative integer")
    summary: dict[str, Any] = {
        "attempted": 0, "matched": 0, "unmatched": 0, "errors": [],
        "scan_rotation_slot": scan_slot, "selected_by_chain": {},
        "rate_limited": False,
    }
    token_metric_fields = (
        ("price_usd", "ave_price_usd"),
        ("liquidity_usd", "ave_liquidity_usd"),
        ("volume_24h_usd", "ave_volume_24h_usd"),
        ("buys_24h", "ave_buys_24h"),
        ("sells_24h", "ave_sells_24h"),
        ("price_change_1h_pct", "ave_price_change_1h_pct"),
        ("price_change_24h_pct", "ave_price_change_24h_pct"),
        ("fdv_usd", "ave_fdv_usd"),
        ("market_cap_usd", "ave_market_cap_usd"),
        ("total_supply", "ave_total_supply"),
        ("circulating_supply", "ave_circulating_supply"),
        ("circulating_supply_pct", "ave_circulating_supply_pct"),
        ("circulating_supply_basis", "ave_circulating_supply_basis"),
        ("supply_decimals", "ave_supply_decimals"),
        ("supply_mintable", "ave_supply_mintable"),
        ("supply_scarcity_band", "ave_supply_scarcity_band"),
        ("supply_source", "ave_supply_source"),
    )
    for chain in ("solana", "bsc", "base", "ethereum"):
        candidates = [
            row for row in results
            if str(row.get("chain") or "").strip().lower() == chain
            and row.get("token_address")
            and "AVE" in (row.get("sources") or [])
            and not row.get("pair_address")
        ]
        fresh = [
            row for row in candidates
            if {str(topic).strip().lower() for topic in (row.get("ave_source_topics") or [])} & {"new", "hot", "meme", "gainer", "trending:solana", "trending:bsc", "trending:base", "trending:ethereum"}
        ]
        fresh.sort(
            key=lambda row: (
                _optional_number(row.get("ave_listing_age_hours"))
                if _optional_number(row.get("ave_listing_age_hours")) is not None else float("inf"),
                -_number(row.get("ave_volume_24h_usd")),
                -_number(row.get("ave_liquidity_usd")),
            )
        )
        fresh_slots = min(per_chain_limit, max(1, (per_chain_limit * 2 + 2) // 3))
        picked = _rotating_pick(fresh, fresh_slots, scan_slot)
        picked_ids = {
            token_identity(chain, row.get("token_address")) for row in picked
        }
        remaining = [
            row for row in candidates
            if token_identity(chain, row.get("token_address")) not in picked_ids
        ]
        remaining.sort(
            key=lambda row: (
                "new" not in {str(topic).strip().lower() for topic in (row.get("ave_source_topics") or [])},
                _optional_number(row.get("ave_listing_age_hours"))
                if _optional_number(row.get("ave_listing_age_hours")) is not None else float("inf"),
                -_number(row.get("ave_volume_24h_usd")),
                -_number(row.get("ave_liquidity_usd")),
            )
        )
        picked.extend(_rotating_pick(
            remaining, max(0, per_chain_limit - len(picked)), scan_slot
        ))
        summary["selected_by_chain"][chain] = len(picked)

        for candidate_index, candidate in enumerate(picked):
            address = str(candidate.get("token_address") or "").strip()
            identity = token_identity(chain, address)
            summary["attempted"] += 1
            # AVE rank fields are token-level context only. They never become
            # pool age, pool liquidity, or wallet-flow evidence.
            for field, ave_field in token_metric_fields:
                if candidate.get(ave_field) is None and candidate.get(field) is not None:
                    candidate[ave_field] = candidate.get(field)
                candidate[field] = None
            try:
                pairs = fetch_token_pairs(address, chain)
                matching = []
                for pair in pairs:
                    base_address = _mapping(pair.get("baseToken")).get("address")
                    if token_identity(chain, base_address) != identity:
                        continue
                    analyzed = analyze_pair(pair, chain)
                    if token_identity(analyzed.get("chain"), analyzed.get("token_address")) != identity:
                        continue
                    if not str(analyzed.get("pair_address") or "").strip():
                        continue
                    matching.append(analyzed)
                if not matching:
                    candidate["ave_market_crosscheck_status"] = "no_matching_live_pool"
                    candidate["ave_market_crosscheck_checked_at"] = datetime.now(timezone.utc).isoformat()
                    summary["unmatched"] += 1
                    continue
                best = max(matching, key=_pair_rank_key)
                for field in (
                    "pair_address", "dex", "url", "price_usd", "liquidity_usd",
                    "volume_24h_usd", "buys_24h", "sells_24h", "buys_1h",
                    "sells_1h", "price_change_1h_pct", "price_change_24h_pct",
                    "fdv_usd", "market_cap_usd", "pool_age_hours",
                    "pool_created_at_unix", "research_score",
                ):
                    candidate[field] = best.get(field)
                candidate["sources"] = sorted(set(candidate.get("sources") or []) | {"DexScreener"})
                candidate["ave_market_crosscheck_status"] = "matched_exact_token_pool"
                candidate["ave_market_crosscheck_checked_at"] = datetime.now(timezone.utc).isoformat()
                placeholder = "仅由 AVE 新币榜发现；尚无 DexScreener 交易池交叉数据"
                prior_flags = [
                    flag for flag in (candidate.get("risk_flags") or [])
                    if flag != placeholder
                ]
                candidate["risk_flags"] = sorted(set(prior_flags + (best.get("risk_flags") or [])))
                summary["matched"] += 1
            except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                rate_limited = isinstance(exc, HTTPError) and exc.code == 429
                candidate["ave_market_crosscheck_status"] = "rate_limited" if rate_limited else "provider_error"
                candidate["ave_market_crosscheck_checked_at"] = datetime.now(timezone.utc).isoformat()
                summary["errors"].append(
                    f"{chain}:{address[:8]}… AVE discovery live-pool cross-check: {type(exc).__name__}: {str(exc)[:140]}"
                )
                if rate_limited:
                    # This lookup is backed by the shared DexScreener pair API.
                    # Once it returns 429, stop all remaining chain/token lookups
                    # in this scan; rotating discovery candidates are retried later.
                    summary["rate_limited"] = True
                    break
        if summary["rate_limited"]:
            break
    return summary


def get_json(url: str, timeout: int = 20, headers: dict[str, str] | None = None) -> Any:
    request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    request = Request(url, headers=request_headers)
    try:
        with urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status} from data provider")
            return json.loads(response.read().decode("utf-8"))
    except HTTPError:
        # Preserve HTTP status details: callers use 429 to open provider-specific
        # rate-limit circuits and defer only that source's remaining lookups.
        raise
    except (HTTPException, OSError, UnicodeError) as exc:
        # Normalize disconnects, truncated responses, DNS/TLS/socket failures and
        # decode errors so the source-level isolation handlers can record the
        # failure and continue with other providers/chains.
        raise RuntimeError(
            f"data provider request failed ({type(exc).__name__}): {str(exc)[:180]}"
        ) from exc


def post_json(url: str, payload: dict[str, Any], timeout: int = 20) -> Any:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json", "Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status} from RPC provider")
        return json.loads(response.read().decode("utf-8"))


def _launch_timestamp_unix(value: Any) -> float | None:
    """Normalize a provider/on-chain launch timestamp; reject malformed or future data."""
    parsed: float | None = None
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        if parsed > 100_000_000_000:
            parsed /= 1000.0
    elif isinstance(value, str):
        raw = value.strip()
        try:
            parsed = float(raw)
            if parsed > 100_000_000_000:
                parsed /= 1000.0
        except (TypeError, ValueError, OverflowError):
            try:
                parsed_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if parsed_dt.tzinfo is None:
                    parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
                parsed = parsed_dt.astimezone(timezone.utc).timestamp()
            except (TypeError, ValueError, OverflowError, OSError):
                return None
    if parsed is None or not math.isfinite(parsed) or parsed <= 0:
        return None
    now = datetime.now(timezone.utc).timestamp()
    if parsed > now + 300:
        return None
    return parsed


def merge_launch_metadata(candidate: dict[str, Any], launch: dict[str, Any]) -> dict[str, Any]:
    """Merge launch metadata without losing prior source attribution."""
    launchpad = str(launch.get("launchpad") or "").strip()
    sources = candidate.get("sources")
    if not isinstance(sources, list):
        sources = []
    candidate["sources"] = sorted(set(str(x) for x in sources if x) | ({launchpad} if launchpad else set()))
    launchpads = candidate.get("launchpads")
    if not isinstance(launchpads, list):
        launchpads = [str(candidate["launchpad"])] if candidate.get("launchpad") else []
    if launchpad and launchpad not in launchpads:
        launchpads.append(launchpad)
    if launchpads:
        candidate["launchpads"] = sorted(set(launchpads))
    if launchpad and not candidate.get("launchpad"):
        candidate["launchpad"] = launchpad
    candidate["launchpad_discovered"] = True
    raw_created = launch.get("launchpad_created_at")
    if raw_created in (None, ""):
        raw_created = launch.get("timestamp", launch.get("created_at"))
    if raw_created not in (None, "") and candidate.get("launchpad_created_at") is None:
        candidate["launchpad_created_at"] = raw_created
    if candidate.get("token_created_at_unix") is None:
        token_created = _launch_timestamp_unix(raw_created)
        if token_created is not None:
            candidate["token_created_at_unix"] = token_created
            candidate["token_age_hours"] = round(max(0.0, (datetime.now(timezone.utc).timestamp() - token_created) / 3600), 4)
            candidate["token_creation_time_status"] = "verified_launch_source_timestamp"
            candidate["token_creation_time_source"] = launchpad or str(launch.get("source") or "launch_event")
        else:
            candidate["token_age_hours"] = None
            candidate["token_creation_time_status"] = "unknown"
    for field in ("creator_address", "launch_wallet", "launch_signature", "launch_slot", "launch_protocol"):
        value = launch.get(field)
        if value not in (None, "") and candidate.get(field) in (None, ""):
            candidate[field] = value
    for field in (
        "social_signal_kind", "social_signal_handle", "social_signal_source_role",
        "social_signal_post_url", "social_signal_excerpt", "social_signal_match_confidence",
        "social_signal_post_published_at", "social_signal_creation_time_note",
    ):
        value = launch.get(field)
        if value not in (None, "") and candidate.get(field) in (None, ""):
            candidate[field] = value
    return candidate


def build_unindexed_launchpad_candidate(launch: dict[str, Any]) -> dict[str, Any]:
    """Keep a source-discovered token visible without inventing unobserved market metrics."""
    return {
        **launch,
        "dex": "unindexed_launchpad",
        "pair_address": "",
        "url": "",
        "price_usd": None,
        "liquidity_usd": None,
        "volume_24h_usd": None,
        "buys_24h": None,
        "sells_24h": None,
        "buys_1h": None,
        "sells_1h": None,
        "price_change_1h_pct": None,
        "price_change_24h_pct": None,
        "fdv_usd": None,
        "market_cap_usd": None,
        "pool_age_hours": None,
        "pool_created_at_unix": None,
        "research_score": 0,
        "risk_flags": ["发射平台已发现，但尚无可验证的公开交易池数据"],
        "score_explanation": "发射平台源头发现；等待市场与合约数据验证",
    }


def prioritize_launchpad_enrichment(
    launchpad_rows: list[dict[str, Any]],
    existing_results: list[dict[str, Any]],
    per_chain_limit: int = 50,
    max_age_seconds: int = 2 * 3600,
    now_unix: float | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Bound market lookups to fresh, newest launchpad leads before public APIs rate-limit.

    Existing market-indexed tokens receive provenance updates without spending a lookup.
    Older launch records stay in their source ledgers but are not repeatedly re-queried
    after the strict two-hour early-discovery window.
    """
    now = float(now_unix if now_unix is not None else datetime.now(timezone.utc).timestamp())
    if not math.isfinite(now) or now <= 0:
        now = datetime.now(timezone.utc).timestamp()
    try:
        budget = max(0, min(50, int(per_chain_limit)))
    except (TypeError, ValueError, OverflowError):
        budget = 12
    try:
        max_age = max(60, min(48 * 3600, int(max_age_seconds)))
    except (TypeError, ValueError, OverflowError):
        max_age = 2 * 3600

    known = {
        token_identity(row.get("chain"), row.get("token_address")): row
        for row in existing_results
        if isinstance(row, dict) and row.get("chain") and row.get("token_address")
    }
    deduplicated: dict[tuple[str, str], dict[str, Any]] = {}
    stats: dict[str, Any] = {
        "input_rows": len(launchpad_rows),
        "unique_tokens": 0,
        "already_indexed_merged": 0,
        "duplicate_sources_merged": 0,
        "eligible_unindexed": 0,
        "selected_for_market_lookup": 0,
        "deferred_by_budget": 0,
        "expired_or_invalid_timestamp": 0,
        "per_chain_limit": budget,
        "max_age_seconds": max_age,
        "by_chain": {},
    }

    for launch in launchpad_rows:
        if not isinstance(launch, dict):
            continue
        chain = str(launch.get("chain") or "").strip().lower()
        address = str(launch.get("token_address") or "").strip()
        if chain not in {"solana", "bsc", "base", "ethereum"} or not address:
            continue
        identity = token_identity(chain, address)
        if not identity[0] or not identity[1]:
            continue
        if identity in known:
            merge_launch_metadata(known[identity], launch)
            stats["already_indexed_merged"] += 1
            continue
        if identity in deduplicated:
            merge_launch_metadata(deduplicated[identity], launch)
            stats["duplicate_sources_merged"] += 1
            continue
        deduplicated[identity] = dict(launch)

    stats["unique_tokens"] = len(deduplicated)
    by_chain: dict[str, list[tuple[float, tuple[str, str], dict[str, Any]]]] = {
        chain: [] for chain in ("solana", "bsc", "base", "ethereum")
    }
    for identity, launch in deduplicated.items():
        chain = identity[0]
        created = _launch_timestamp_unix(
            launch.get("launchpad_created_at", launch.get("timestamp", launch.get("created_at")))
        )
        discovered = _launch_timestamp_unix(
            launch.get("launchpad_discovered_at", launch.get("discovered_at"))
        )
        event_time = created if created is not None else discovered
        if event_time is None:
            stats["expired_or_invalid_timestamp"] += 1
            chain_stats = stats["by_chain"].setdefault(chain, {})
            chain_stats["missing_timestamp"] = chain_stats.get("missing_timestamp", 0) + 1
            continue
        age = now - event_time
        if age < -300 or age > max_age:
            stats["expired_or_invalid_timestamp"] += 1
            chain_stats = stats["by_chain"].setdefault(chain, {})
            chain_stats["outside_freshness_window"] = chain_stats.get("outside_freshness_window", 0) + 1
            continue
        by_chain[chain].append((event_time, identity, launch))

    selected: list[dict[str, Any]] = []
    for chain, rows in by_chain.items():
        rows.sort(key=lambda item: (item[0], item[1][1]), reverse=True)
        rotation_offset = 0
        rotated_backlog_count = 0
        if len(rows) <= budget:
            chosen = rows[:]
        elif budget < 3:
            chosen = rows[:budget]
        else:
            # Keep most slots for the newest launches, but rotate one-third of
            # the budget through the remaining queue every five-minute scan.
            # This prevents a permanent newest-first queue from starving older
            # launches before their two-hour discovery window expires.
            backlog_slots = min(max(1, budget // 3), len(rows) - 1)
            fresh_slots = budget - backlog_slots
            fresh_cutoff = now - 15 * 60
            fresh = [item for item in rows if item[0] >= fresh_cutoff]
            chosen = fresh[:fresh_slots]
            chosen_identities = {item[1] for item in chosen}
            remaining = [item for item in rows if item[1] not in chosen_identities]

            # If fewer than the reserved fresh slots are available, fill those
            # slots from the next-newest leads before applying backlog rotation.
            fill_count = max(0, fresh_slots - len(chosen))
            if fill_count:
                fill = remaining[:fill_count]
                chosen.extend(fill)
                chosen_identities.update(item[1] for item in fill)
                remaining = [item for item in remaining if item[1] not in chosen_identities]

            # Oldest unprocessed leads are most likely to age out, so rotate
            # this pool in deterministic five-minute buckets (no API or state).
            rotation_pool = sorted(remaining, key=lambda item: (item[0], item[1][1]))
            rotated_backlog_count = min(backlog_slots, len(rotation_pool))
            if rotated_backlog_count:
                rotation_offset = (
                    int(now // 300) * rotated_backlog_count
                ) % len(rotation_pool)
                end = rotation_offset + rotated_backlog_count
                rotated = rotation_pool[rotation_offset:end]
                if len(rotated) < rotated_backlog_count:
                    rotated += rotation_pool[:rotated_backlog_count - len(rotated)]
                chosen.extend(rotated)

            chosen_identities = {item[1] for item in chosen}
            if len(chosen) < budget:
                for item in rows:
                    if item[1] not in chosen_identities:
                        chosen.append(item)
                        chosen_identities.add(item[1])
                    if len(chosen) >= budget:
                        break

        deferred = max(0, len(rows) - len(chosen))
        selected.extend(item[2] for item in chosen)
        stats["eligible_unindexed"] += len(rows)
        stats["selected_for_market_lookup"] += len(chosen)
        stats["deferred_by_budget"] += deferred
        chain_stats = stats["by_chain"].setdefault(chain, {})
        chain_stats.update({
            "eligible_unindexed": len(rows),
            "selected_for_market_lookup": len(chosen),
            "deferred_by_budget": deferred,
            "rotating_backlog_selected": rotated_backlog_count,
            "rotation_offset": rotation_offset,
            "already_indexed_merged": chain_stats.get("already_indexed_merged", 0),
            "duplicate_sources_merged": chain_stats.get("duplicate_sources_merged", 0),
        })

    return selected, stats


def discover_tokens(chain: str, limit: int = 30) -> list[dict[str, Any]]:
    """Discover recently surfaced token profiles for one supported chain; public endpoint, no key."""
    payload = get_json(f"{DEX_BASE}/token-profiles/latest/v1")
    if not isinstance(payload, list):
        raise ValueError("Unexpected token profile response")
    seen: set[str] = set()
    found: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict) or str(item.get("chainId", "")).lower() != chain:
            continue
        address = str(item.get("tokenAddress") or "").strip()
        if not address or address in seen:
            continue
        seen.add(address)
        found.append(item)
        if len(found) >= limit:
            break
    return found


def fetch_token_pairs(address: str, chain: str = "solana") -> list[dict[str, Any]]:
    payload = get_json(f"{DEX_BASE}/token-pairs/v1/{chain}/{address}")
    if not isinstance(payload, list):
        return []
    return [p for p in payload if isinstance(p, dict) and str(p.get("chainId", "")).lower() == chain]


def fetch_token_pairs_batch(chain: str, addresses: list[str]) -> list[dict[str, Any]]:
    """Fetch up to 30 token addresses in one DexScreener request."""
    normalized_chain = str(chain or "").strip().lower()
    if normalized_chain not in {"solana", "bsc", "base", "ethereum"}:
        raise ValueError("unsupported chain for batched token-pair lookup")
    if not isinstance(addresses, list) or not 1 <= len(addresses) <= 30:
        raise ValueError("batch lookup requires between 1 and 30 token addresses")
    unique: list[str] = []
    seen: set[tuple[str, str]] = set()
    for raw in addresses:
        address = str(raw or "").strip()
        identity = token_identity(normalized_chain, address)
        if not address or not identity[0] or not identity[1] or identity in seen:
            continue
        seen.add(identity)
        unique.append(address)
    if not unique:
        return []
    payload = get_json(
        f"{DEX_BASE}/tokens/v1/{normalized_chain}/" + ",".join(unique)
    )
    if not isinstance(payload, list):
        return []
    return [
        pair for pair in payload
        if isinstance(pair, dict)
        and str(pair.get("chainId") or "").strip().lower() == normalized_chain
    ]


def select_gecko_trending_chains(scan_slot: int) -> tuple[str, ...]:
    """Keep Solana trending fresh and rotate one EVM chain per five-minute scan slot."""
    if isinstance(scan_slot, bool) or not isinstance(scan_slot, int) or scan_slot < 0:
        raise ValueError("scan_slot must be a non-negative integer")
    evm_chains = ("bsc", "base", "ethereum")
    return ("solana", evm_chains[scan_slot % len(evm_chains)])


def _rotate_security_tier(rows: list[dict[str, Any]], scan_slot: int) -> list[dict[str, Any]]:
    """Keep the strongest row in the fast lane while rotating the remaining checks."""
    if len(rows) <= 2:
        return rows
    anchor, tail = rows[:1], rows[1:]
    offset = scan_slot % len(tail)
    return anchor + tail[offset:] + tail[:offset]


def _dedupe_security_candidates(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse sibling pools to one contract-level security check per chain/token.

    Keep the best time-qualified market row, while retaining independent source
    provenance from sibling rows. Pool-specific market metrics are never mixed.
    """
    chosen: dict[tuple[str, str], dict[str, Any]] = {}

    def rank(row: dict[str, Any]) -> tuple[float, ...]:
        pool_age = _optional_number(row.get("pool_age_hours"))
        if pool_age is not None and 0 <= pool_age <= 12:
            age_tier, age_value = 0.0, pool_age
        elif pool_age is None:
            ages = [
                value for value in (
                    _optional_number(row.get("token_age_hours")),
                    _optional_number(row.get("ave_listing_age_hours")),
                )
                if value is not None and 0 <= value <= 12
            ]
            age_tier, age_value = 1.0, min(ages) if ages else float("inf")
        else:
            age_tier, age_value = 2.0, pool_age
        sources = row.get("sources") if isinstance(row.get("sources"), list) else []
        source_count = len({str(value).strip().lower() for value in sources if str(value).strip()})
        return (
            age_tier, age_value, -float(source_count),
            -_number(row.get("liquidity_usd")),
            -_number(row.get("volume_5m_usd")),
        )

    list_fields = (
        "sources", "ave_source_topics", "ave_discovery_boards",
        "binance_web3_boards", "coinwings_homepage_boards",
    )
    bool_fields = (
        "gmgn_trending", "binance_web3_trending", "coinwings_homepage_listed",
        "coinwings_homepage", "gecko_trending_pool", "launchpad_discovered",
    )
    for raw in results:
        if not isinstance(raw, dict):
            continue
        chain, address = token_identity(raw.get("chain"), raw.get("token_address"))
        if not chain or not address:
            continue
        key = (chain, address)
        candidate = dict(raw)
        current = chosen.get(key)
        if current is None:
            chosen[key] = candidate
            continue

        preferred, secondary = (
            (candidate, current) if rank(candidate) < rank(current)
            else (current, candidate)
        )
        merged = dict(preferred)
        for field in list_fields:
            values: list[Any] = []
            for source_row in (current, candidate):
                raw_values = source_row.get(field)
                if isinstance(raw_values, (list, tuple, set)):
                    for value in raw_values:
                        if value not in values:
                            values.append(value)
                elif isinstance(raw_values, str) and raw_values and raw_values not in values:
                    values.append(raw_values)
            if values:
                merged[field] = values
        for field in bool_fields:
            merged[field] = bool(current.get(field) is True or candidate.get(field) is True)
        try:
            old_count = int(current.get("source_count") or 0)
        except (TypeError, ValueError, OverflowError):
            old_count = 0
        try:
            new_count = int(candidate.get("source_count") or 0)
        except (TypeError, ValueError, OverflowError):
            new_count = 0
        merged["source_count"] = max(old_count, new_count, len(merged.get("sources") or []))
        chosen[key] = merged
    return list(chosen.values())


def select_security_targets(
    results: list[dict[str, Any]],
    per_chain_limit: int = 5,
    newborn_limit: int = 2,
    scan_slot: int = 0,
    max_pool_age_hours: float = 2.0,
) -> list[dict[str, Any]]:
    """Precheck confirmed launch events before the trading pool is indexed.

    Pools under one minute and launchpad-confirmed tokens under one minute with
    no indexed pool both enter the reserved security precheck. The caller may
    extend the verified-pool-age window for rotating checks, but missing pool
    age is never inferred from token age and can never unlock a BUY-style action.
    """
    if isinstance(scan_slot, bool) or not isinstance(scan_slot, int) or scan_slot < 0:
        raise ValueError("scan_slot must be a non-negative integer")
    selected: list[dict[str, Any]] = []
    budget = max(0, int(per_chain_limit))
    max_age = _optional_number(max_pool_age_hours)
    if max_age is None or max_age < 0:
        raise ValueError("max_pool_age_hours must be a finite non-negative number")
    newborn_budget = min(budget, max(0, int(newborn_limit)))
    security_candidates = _dedupe_security_candidates(results)
    for chain in ("solana", "bsc", "base", "ethereum"):
        newborn = []
        early = []
        unknown_pool_age = []
        for item in security_candidates:
            if str(item.get("chain") or "").lower() != chain or not item.get("token_address"):
                continue
            age = _optional_number(item.get("pool_age_hours"))
            if age is None:
                token_age = _optional_number(item.get("token_age_hours"))
                listing_age = _optional_number(item.get("ave_listing_age_hours"))
                known_discovery_ages = [
                    value for value in (token_age, listing_age)
                    if value is not None and 0 <= value <= 12
                ]
                if (
                    item.get("launchpad_discovered") is True
                    and token_age is not None
                    and 0 <= token_age < (1 / 60)
                ):
                    newborn.append(item)
                    continue

                # Professionally cross-surfaced tokens with a known <=12h
                # token/listing age enter a separate security-only rotation.
                # This does not infer pool age, establish a new pool, or unlock BUY.
                sources = item.get("sources") if isinstance(item.get("sources"), list) else []
                try:
                    source_count = int(item.get("source_count")) if item.get("source_count") is not None else len(set(str(x) for x in sources if x))
                except (TypeError, ValueError, OverflowError):
                    source_count = len(set(str(x) for x in sources if x))
                professionally_surfaced = (
                    source_count >= 2
                    or item.get("ave_market_crosscheck_status") == "matched_exact_token_pool"
                    or bool(item.get("ave_source_topics") or item.get("ave_discovery_boards"))
                    or bool(item.get("binance_web3_boards"))
                    or item.get("binance_web3_trending") is True
                    or item.get("gmgn_trending") is True
                    or item.get("gecko_trending_pool") is True
                    or item.get("coinwings_homepage_listed") is True
                )
                if known_discovery_ages and professionally_surfaced:
                    unknown_pool_age.append(item)
                continue
            if age < 0 or age > max_age:
                continue
            if age < (1 / 60):
                newborn.append(item)
            else:
                early.append(item)

        newborn.sort(key=lambda item: (
            _number(item.get("liquidity_usd")),
            _number(item.get("volume_5m_usd")),
            _number(item.get("buyers_5m")),
            _number(item.get("buys_5m")),
            -(
                _optional_number(item.get("pool_age_hours"))
                if _optional_number(item.get("pool_age_hours")) is not None
                else (_optional_number(item.get("token_age_hours")) or 0.0)
            ),
        ), reverse=True)
        early.sort(key=lambda item: (
            _optional_number(item.get("pool_age_hours"))
            if _optional_number(item.get("pool_age_hours")) is not None else float("inf"),
            -_number(item.get("liquidity_usd")),
            -_number(item.get("volume_5m_usd")),
            -_number(item.get("buyers_5m")),
            -_number(item.get("volume_24h_usd")),
        ))
        def professional_source_count(item: dict[str, Any]) -> int:
            sources = {
                str(source).strip().lower()
                for source in (item.get("sources") or [])
                if source
            }
            count = len(sources.intersection({"ave", "gmgn", "binance web3", "coinwings"}))
            if item.get("ave_source_topics") or item.get("ave_discovery_boards"):
                count = max(count, 1 + int("binance web3" in sources or bool(item.get("binance_web3_boards"))))
            if item.get("binance_web3_boards") and "binance web3" not in sources:
                count += 1
            if item.get("gmgn_trending") is True and "gmgn" not in sources:
                count += 1
            if item.get("coinwings_homepage_listed") is True and "coinwings" not in sources:
                count += 1
            return count

        unknown_pool_age.sort(key=lambda item: (
            -professional_source_count(item),
            0 if item.get("ave_market_crosscheck_status") == "matched_exact_token_pool" else 1,
            min(
                value for value in (
                    _optional_number(item.get("token_age_hours")),
                    _optional_number(item.get("ave_listing_age_hours")),
                ) if value is not None and 0 <= value <= 12
            ),
            -(
                int(item.get("source_count") or 0)
                if str(item.get("source_count") or "").strip().isdigit()
                else len(set(str(x) for x in (item.get("sources") or []) if x))
            ),
            -_number(item.get("liquidity_usd")),
            -_number(item.get("volume_5m_usd")),
        ))

        # Keep newborns in the immediate lane, reserve one verified-young-pool
        # slot when available, and devote up to six rotating checks to professional
        # candidates with unknown pool age. Unknown age remains unknown and never BUY-eligible.
        picked_newborn = _rotate_security_tier(newborn, scan_slot)[:newborn_budget]
        early_reserve = 1 if early and budget > newborn_budget else 0
        unknown_budget = min(6, max(0, budget - newborn_budget - early_reserve))
        picked_unknown = _rotate_security_tier(unknown_pool_age, scan_slot)[:unknown_budget]
        remaining = max(0, budget - len(picked_newborn) - len(picked_unknown))
        picked_early = _rotate_security_tier(early, scan_slot)[:remaining]
        for candidate in picked_newborn:
            candidate["security_precheck_lane"] = "newborn_launch"
        for candidate in picked_early:
            candidate["security_precheck_lane"] = "verified_young_pool"
        for candidate in picked_unknown:
            candidate["security_precheck_lane"] = "unknown_pool_age_professional_source"
        selected.extend(picked_newborn)
        selected.extend(picked_early)
        selected.extend(picked_unknown)
    return selected


def _unknown_pool_age_security_eligible(item: dict[str, Any]) -> bool:
    """True only for unknown-pool-age rows with a known <=12h age and cross-source evidence."""
    if not isinstance(item, dict) or _optional_number(item.get("pool_age_hours")) is not None:
        return False
    known_ages = [
        value for value in (
            _optional_number(item.get("token_age_hours")),
            _optional_number(item.get("ave_listing_age_hours")),
        )
        if value is not None and 0 <= value <= 12
    ]
    if not known_ages:
        return False
    sources = item.get("sources") if isinstance(item.get("sources"), list) else []
    try:
        source_count = int(item.get("source_count")) if item.get("source_count") is not None else len(set(str(value) for value in sources if value))
    except (TypeError, ValueError, OverflowError):
        source_count = len(set(str(value) for value in sources if value))
    return bool(
        source_count >= 2
        or item.get("ave_market_crosscheck_status") == "matched_exact_token_pool"
        or item.get("ave_source_topics")
        or item.get("ave_discovery_boards")
        or item.get("binance_web3_boards")
        or item.get("binance_web3_trending") is True
        or item.get("gmgn_trending") is True
        or item.get("gecko_trending_pool") is True
        or item.get("coinwings_homepage_listed") is True
    )


def build_security_rotation_audit(
    results: list[dict[str, Any]], selected: list[dict[str, Any]]
) -> dict[str, Any]:
    """Expose eligible, selected and deferred security-rotation candidates in each live report."""
    by_chain: dict[str, Any] = {}
    for chain in ("solana", "bsc", "base", "ethereum"):
        eligible = [
            row for row in _dedupe_security_candidates(results)
            if str(row.get("chain") or "").lower() == chain
            and _unknown_pool_age_security_eligible(row)
        ]
        selected_rows = [
            row for row in selected
            if str(row.get("chain") or "").lower() == chain
        ]
        unknown_selected = [
            row for row in selected_rows
            if row.get("security_precheck_lane") == "unknown_pool_age_professional_source"
        ]
        by_chain[chain] = {
            "unknown_pool_age_eligible_count": len(eligible),
            "unknown_pool_age_selected_count": len(unknown_selected),
            "unknown_pool_age_deferred_count": max(0, len(eligible) - len(unknown_selected)),
            "selected_count": len(selected_rows),
            "selected": [
                {
                    "token_symbol": row.get("token_symbol"),
                    "token_name": row.get("token_name"),
                    "token_address": row.get("token_address"),
                    "lane": row.get("security_precheck_lane"),
                    "token_age_hours": row.get("token_age_hours"),
                    "ave_listing_age_hours": row.get("ave_listing_age_hours"),
                    "pool_age_hours": row.get("pool_age_hours"),
                    "sources": row.get("sources") or [],
                    "security_provider": row.get("security_provider"),
                    "provider_results": {
                        name: {
                            "status": value.get("status") or value.get("ave_security_status") or "unknown",
                            "complete": _provider_bool(value.get("complete")) or _provider_bool(value.get("ave_security_complete")),
                        }
                        for name, value in (row.get("security_provider_results") or {}).items()
                        if isinstance(value, dict)
                    },
                }
                for row in selected_rows
            ],
        }
    return {
        "selected_total": len(selected),
        "unknown_pool_age_eligible_total": sum(value["unknown_pool_age_eligible_count"] for value in by_chain.values()),
        "unknown_pool_age_selected_total": sum(value["unknown_pool_age_selected_count"] for value in by_chain.values()),
        "unknown_pool_age_deferred_total": sum(value["unknown_pool_age_deferred_count"] for value in by_chain.values()),
        "by_chain": by_chain,
        "note": "池龄未知候选只进入安全预检，不推断池龄、不代表安全通过，也不会解锁买入资格。",
    }


def _provider_bool(value: Any) -> bool:
    """Accept only explicit provider truth values; never use truthiness of strings."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return math.isfinite(float(value)) and float(value) == 1.0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return False


def _record_security_provider_result(
    provider_results: list[tuple[str, dict[str, Any]]],
    counters: dict[str, int],
    provider_name: str,
    value: dict[str, Any],
) -> None:
    """Record provider metadata, but count a check only when the provider actually ran."""
    provider_results.append((provider_name, value))
    if _provider_bool(value.get("checked")):
        counters[provider_name] = counters.get(provider_name, 0) + 1


def _solana_security_coverage_status(
    provider_results: list[tuple[str, dict[str, Any]]],
) -> str:
    """Describe only providers that actually returned a report; configuration is not a check."""
    checked = {
        name for name, value in provider_results
        if _provider_bool(value.get("checked"))
    }
    if {"RugCheck", "GoPlusSolanaBeta"}.issubset(checked):
        return "RugCheck 与 GoPlus Solana Beta 均已返回检查数据；买卖模拟/蜜罐仍需独立核验"
    if {"RugCheck", "SolanaRPC"}.issubset(checked):
        return "RugCheck 与 Solana RPC 已返回检查数据；买卖模拟/蜜罐仍未知"
    if "RugCheck" in checked:
        return "仅取得 RugCheck 报告；GoPlus Solana Beta 未完成，买卖模拟/蜜罐仍未知"
    if "GoPlusSolanaBeta" in checked:
        return "仅取得 GoPlus Solana Beta 报告；RugCheck 未完成，买卖模拟/蜜罐仍未知"
    if "SolanaRPC" in checked:
        return "仅取得 Solana RPC 链上权限数据；合约风险/LP 锁仓/蜜罐仍未知"
    return "所有 Solana 独立安全来源均未取得有效检查数据，安全状态未知"


def _number(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    try:
        number = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _optional_number(value: Any) -> float | None:
    """Return None for absent/invalid metrics; preserve an explicitly observed zero."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _pair_rank_key(item: dict[str, Any]) -> tuple[float, float]:
    """Rank pools safely when a provider omitted liquidity or volume."""
    return (_number(item.get("liquidity_usd")), _number(item.get("volume_24h_usd")))


def _append_liquidity_observation(
    observations: list[dict[str, Any]],
    liquidity_value: Any,
    timestamp: float,
) -> bool:
    """Append only an explicitly supplied, finite, non-negative liquidity value.

    Missing/invalid provider fields are unknown, not a zero-liquidity event.
    An explicit numeric zero is retained because it may represent a real pool drain.
    """
    if liquidity_value is None or isinstance(liquidity_value, bool):
        return False
    try:
        amount = float(liquidity_value)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(amount) or amount < 0:
        return False
    observations.append({"timestamp": timestamp, "liquidity_usd": round(amount, 2)})
    return True


def analyze_pair(pair: dict[str, Any], chain: str | None = None, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    pair = _mapping(pair)
    base_token = _mapping(pair.get("baseToken"))
    liquidity_raw = _mapping(pair.get("liquidity")).get("usd")
    liquidity = _number(liquidity_raw)
    liquidity_observed = liquidity_raw is not None and not isinstance(liquidity_raw, bool)
    if liquidity_observed:
        try:
            liquidity_observed = math.isfinite(float(liquidity_raw)) and float(liquidity_raw) >= 0
        except (TypeError, ValueError, OverflowError):
            liquidity_observed = False
    volume = _optional_number(_mapping(pair.get("volume")).get("h24"))
    txns = _mapping(pair.get("txns"))
    h1 = _mapping(txns.get("h1"))
    h24 = _mapping(txns.get("h24"))
    buys_1h, sells_1h = _optional_number(h1.get("buys")), _optional_number(h1.get("sells"))
    buys_24h, sells_24h = _optional_number(h24.get("buys")), _optional_number(h24.get("sells"))
    price_change = _mapping(pair.get("priceChange"))
    change_1h, change_24h = _optional_number(price_change.get("h1")), _optional_number(price_change.get("h24"))
    fdv = _optional_number(pair.get("fdv"))
    volume_for_score = volume if volume is not None else 0.0
    buys_for_score = buys_24h if buys_24h is not None else 0.0
    sells_for_score = sells_24h if sells_24h is not None else 0.0
    pair_created = _number(pair.get("pairCreatedAt"))
    pool_created_at_unix = pair_created / 1000 if pair_created else None
    age_hours = max(0.0, (datetime.now(timezone.utc).timestamp() * 1000 - pair_created) / 3_600_000) if pair_created else None

    score = 0
    flags: list[str] = []
    if liquidity >= 100_000:
        score += 25
    elif liquidity >= 25_000:
        score += 15
    elif liquidity < 5_000:
        flags.append("流动性极低或缺失")
    if volume is None:
        flags.append("24小时成交量数据未知")
    elif volume_for_score >= 100_000:
        score += 20
    elif volume_for_score >= 20_000:
        score += 12
    elif volume_for_score == 0:
        flags.append("24小时成交量明确为零")
    if buys_24h is None or sells_24h is None:
        flags.append("24小时买卖笔数数据不完整")
    elif buys_for_score + sells_for_score >= 500:
        score += 15
    elif buys_for_score + sells_for_score >= 100:
        score += 8
    if buys_24h is not None and sells_24h is not None and buys_for_score + sells_for_score and buys_for_score == 0:
        flags.append("24小时买入笔数为零")
    if change_24h is not None and abs(change_24h) > 100:
        flags.append("24小时价格波动超过100%")
    if age_hours is not None and age_hours < 2:
        flags.append("交易池创建不足2小时，数据极不稳定")
    if fdv is not None and fdv and liquidity and fdv / liquidity > 100:
        flags.append("FDV与流动性比值过高")
    if not base_token.get("address"):
        flags.append("缺少代币地址")

    score = min(100, score)
    if len(flags) >= 3:
        score = min(score, 35)
    elif flags:
        score = min(score, 70)

    market_cap = _optional_number(pair.get("marketCap") or pair.get("marketCapUsd"))
    if market_cap is None:
        market_cap = fdv
    social = summarize_social_presence(_mapping(profile).get("links"), _mapping(pair.get("info")))
    return {
        **social,
        "chain": str(chain or pair.get("chainId") or "solana").lower(),
        "token_address": base_token.get("address", ""),
        "token_name": base_token.get("name", "Unknown"),
        "token_symbol": base_token.get("symbol", "N/A"),
        "dex": pair.get("dexId", "unknown"),
        "pair_address": pair.get("pairAddress", ""),
        "url": pair.get("url", ""),
        "price_usd": pair.get("priceUsd") if _number(pair.get("priceUsd")) > 0 else None,
        "liquidity_usd": round(liquidity, 2) if liquidity_observed else None,
        "volume_24h_usd": round(volume, 2) if volume is not None else None,
        "buys_24h": int(buys_24h) if buys_24h is not None else None,
        "sells_24h": int(sells_24h) if sells_24h is not None else None,
        "buys_1h": int(buys_1h) if buys_1h is not None else None,
        "sells_1h": int(sells_1h) if sells_1h is not None else None,
        "sources": ["DexScreener"],
        "price_change_1h_pct": round(change_1h, 2) if change_1h is not None else None,
        "price_change_24h_pct": round(change_24h, 2) if change_24h is not None else None,
        "fdv_usd": round(fdv, 2) if fdv is not None else None,
        "market_cap_usd": round(market_cap, 2) if market_cap is not None else None,
        "pool_age_hours": round(age_hours, 2) if age_hours is not None else None,
        "pool_created_at_unix": pool_created_at_unix,
        "research_score": score,
        "risk_flags": flags,
        "score_explanation": "启发式观察分，不是预测概率或买卖信号",
    }



def send_research_alert_channels(report: dict[str, Any], state_dir: Path, *, test_mode: bool = False) -> None:
    """Disable all observation-only Telegram channels; only strict gold recommendations may notify."""
    disabled = {"status": "disabled_non_recommendation", "sent": 0}
    for name in ("no_recommendation_digest", "supply_scarcity_alerts", "x_public_signal_alerts"):
        report[name] = dict(disabled)



def add_gmgn_discovery_candidates(
    results: list[dict[str, Any]],
    trending_by_chain: dict[str, list[dict[str, Any]]],
    *,
    pair_fetcher=fetch_token_pairs,
    analyzer=analyze_pair,
    social_summarizer=summarize_social_presence,
) -> dict[str, Any]:
    """Promote GMGN homepage trending rows into the research pool only after exact DEX pair confirmation."""
    by_identity = {
        token_identity(row.get("chain"), row.get("token_address")): row
        for row in results
        if isinstance(row, dict) and row.get("chain") and row.get("token_address")
    }
    summary: dict[str, Any] = {
        "queried_by_chain": {chain: len(rows) for chain, rows in trending_by_chain.items()},
        "matched_existing": 0,
        "new_market_confirmed": 0,
        "no_exact_market_pair": 0,
        "lookup_errors": [],
    }
    for chain in ("solana", "bsc", "base", "ethereum"):
        for observation in trending_by_chain.get(chain, []):
            if not isinstance(observation, dict):
                continue
            address = str(observation.get("token_address") or "").strip()
            identity = token_identity(chain, address)
            if not address or not identity[1]:
                continue
            candidate = by_identity.get(identity)
            if candidate is not None:
                candidate["gmgn_trending"] = True
                for key, value in observation.items():
                    if key.startswith("gmgn_") and value is not None:
                        candidate[key] = value
                candidate["sources"] = sorted(set(candidate.get("sources") or []) | {"GMGN"})
                summary["matched_existing"] += 1
                continue
            try:
                pairs = pair_fetcher(address, chain)
                analyzed = [
                    analyzer(pair, chain)
                    for pair in pairs
                    if isinstance(pair, dict)
                ]
                analyzed = [
                    row for row in analyzed
                    if token_identity(row.get("chain"), row.get("token_address")) == identity
                ]
            except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                summary["lookup_errors"].append(
                    f"{chain}:{address[:8]}… GMGN market cross-check: {type(exc).__name__}"
                )
                continue
            if not analyzed:
                summary["no_exact_market_pair"] += 1
                continue
            candidate = max(analyzed, key=_pair_rank_key)
            candidate["gmgn_trending"] = True
            for key, value in observation.items():
                if key.startswith("gmgn_") and value is not None:
                    candidate[key] = value
            candidate["sources"] = sorted(set(candidate.get("sources") or []) | {"DexScreener", "GMGN"})
            candidate.setdefault("research_notes", []).append(
                "由 GMGN 首页5分钟热度榜独立发现，并已通过同链同合约 DexScreener 交易池核对；仍需完整资金流与安全审查"
            )
            candidate.update(social_summarizer())
            results.append(candidate)
            by_identity[identity] = candidate
            summary["new_market_confirmed"] += 1
    summary["lookup_errors"] = summary["lookup_errors"][:20]
    return summary

def add_binance_web3_discovery_candidates(
    results: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    *,
    pair_fetcher=fetch_token_pairs,
    analyzer=analyze_pair,
    social_summarizer=summarize_social_presence,
) -> dict[str, Any]:
    """Attach Binance Web3 board provenance to exact token identities.

    When Binance lists a token without a matching indexed DEX pool, retain it as
    an observation-only homepage lead with explicit unknown-market/security state.
    It can trigger a WATCH alert but cannot qualify as a BUY recommendation.
    """
    by_identity = {
        token_identity(row.get("chain"), row.get("token_address")): row
        for row in results
        if isinstance(row, dict) and row.get("chain") and row.get("token_address")
    }
    summary = {"listed": len(observations), "matched_existing": 0, "new_market_confirmed": 0,
               "homepage_only_no_pair": 0, "lookup_errors": []}
    for observation in observations:
        if not isinstance(observation, dict):
            continue
        chain = str(observation.get("chain") or "").lower()
        address = str(observation.get("token_address") or "").strip()
        identity = token_identity(chain, address)
        if not address or not identity[1]:
            continue
        candidate = by_identity.get(identity)
        if candidate is not None:
            candidate["binance_web3_boards"] = sorted(set(
                (candidate.get("binance_web3_boards") or []) + (observation.get("binance_web3_boards") or [])
            ))
            candidate["binance_web3_trending"] = bool(candidate.get("binance_web3_trending") or observation.get("binance_web3_trending"))
            for key, value in observation.items():
                if key.startswith("binance_web3_") and value is not None:
                    candidate[key] = value
            candidate["sources"] = sorted(set(candidate.get("sources") or []) | {"Binance Web3"})
            summary["matched_existing"] += 1
            continue
        analyzed = []
        try:
            pairs = pair_fetcher(address, chain)
            analyzed = [
                analyzer(pair, chain) for pair in pairs
                if isinstance(pair, dict)
                and token_identity(chain, pair.get("baseToken", {}).get("address") if isinstance(pair.get("baseToken"), dict) else pair.get("token_address")) == identity
            ]
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            summary["lookup_errors"].append(f"{chain}:{address[:8]}… Binance Web3 pool lookup: {type(exc).__name__}")
        if analyzed:
            candidate = max(analyzed, key=_pair_rank_key)
            summary["new_market_confirmed"] += 1
        else:
            candidate = dict(observation)
            candidate["binance_web3_market_pair_status"] = "not_confirmed"
            candidate["security_status"] = "未知"
            candidate["security_complete"] = False
            candidate["risk_flags"] = sorted(set(candidate.get("risk_flags") or []) | {"Binance Web3 首页上榜，但尚未确认可交易DEX池；仅观察"})
            candidate.setdefault("research_notes", []).append("Binance Web3 首页发现；未匹配到已索引交易池，不进入买入判断")
            summary["homepage_only_no_pair"] += 1
        candidate["binance_web3_boards"] = sorted(set(
            (candidate.get("binance_web3_boards") or []) + (observation.get("binance_web3_boards") or [])
        ))
        candidate["binance_web3_trending"] = bool(candidate.get("binance_web3_trending") or observation.get("binance_web3_trending"))
        for key, value in observation.items():
            if key.startswith("binance_web3_") and value is not None:
                candidate[key] = value
        candidate["sources"] = sorted(set(candidate.get("sources") or []) | {"Binance Web3"})
        candidate.update(social_summarizer())
        results.append(candidate)
        by_identity[identity] = candidate
    summary["lookup_errors"] = summary["lookup_errors"][:20]
    return summary


def run_research(limit: int = 30) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    errors: list[str] = []
    launchpad_scanner_status, launchpad_scanner_errors = build_launchpad_scanner_status(
        os.getenv("FOUR_MEME_SCAN_OUTCOME"),
        os.getenv("GENIUS_SCAN_OUTCOME"),
    )
    errors.extend(launchpad_scanner_errors)
    results: list[dict[str, Any]] = []
    discovered_by_chain: dict[str, int] = {}
    for chain in ("solana", "bsc", "base", "ethereum"):
        try:
            tokens = discover_tokens(chain, limit=limit)
            discovered_by_chain[chain] = len(tokens)
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError) as exc:
            tokens = []
            discovered_by_chain[chain] = 0
            errors.append(f"{chain} discovery failed: {type(exc).__name__}: {exc}")
        for token in tokens:
            address = str(token.get("tokenAddress") or "")
            try:
                pairs = fetch_token_pairs(address, chain)
                analyzed = [analyze_pair(p, chain, token) for p in pairs]
                if analyzed:
                    best = max(analyzed, key=_pair_rank_key)
                    best["profile_url"] = token.get("url")
                    results.append(best)
            except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError) as exc:
                errors.append(f"{chain}:{address[:8]}…: {type(exc).__name__}: {exc}")

    # Independent early-pool discovery: retain new pools even when no DexScreener profile exists.
    gecko_discovered_by_chain: dict[str, int] = {}
    gecko_trending_by_chain: dict[str, int] = {}
    gecko_errors: list[str] = []
    # Match provider observations by exact pool, never by token mint alone.
    # Otherwise a Gecko new pool can be discarded merely because DexScreener's
    # best-ranked pool for that mint is a different venue.
    by_identity_gecko = {
        _pool_candidate_identity(row, f"existing-unscoped:{index}"): row
        for index, row in enumerate(results)
    }
    for chain in ("solana", "bsc", "base", "ethereum"):
        try:
            gecko_rows = discover_gecko_new_pools(get_json, chain, limit=limit)
            gecko_discovered_by_chain[chain] = len(gecko_rows)
            for index, candidate in enumerate(gecko_rows):
                key = _pool_candidate_identity(candidate, f"gecko-unscoped:{chain}:{index}")
                existing = by_identity_gecko.get(key)
                if existing:
                    merge_gecko_market_fields(existing, candidate)
                else:
                    candidate.update(summarize_social_presence())
                    candidate["price_change_24h_pct"] = candidate.get("price_change_24h_pct")
                    results.append(candidate)
                    by_identity_gecko[key] = candidate
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            gecko_discovered_by_chain[chain] = 0
            gecko_errors.append(f"{chain} GeckoTerminal new-pool discovery failed: {type(exc).__name__}: {exc}")
    # Public GeckoTerminal trending pools are a no-key substitute for inaccessible
    # app-only ranking feeds. Keep rank membership as evidence, never as a BUY signal.
    gecko_trending_scan_chains = select_gecko_trending_chains(
        max(0, int(started.timestamp() // 300))
    )
    for chain in gecko_trending_scan_chains:
        try:
            trending_rows = discover_gecko_new_pools(
                get_json, chain, limit=limit, feed="trending_pools"
            )
            gecko_trending_by_chain[chain] = len(trending_rows)
            for index, candidate in enumerate(trending_rows):
                key = _pool_candidate_identity(candidate, f"gecko-trending-unscoped:{chain}:{index}")
                existing = by_identity_gecko.get(key)
                if existing:
                    existing["gecko_trending_pool"] = True
                    existing["gecko_trending_source"] = "GeckoTerminal"
                    _append_unique_candidate_values(existing, "sources", ["GeckoTerminal Trending"])
                    _append_unique_candidate_values(existing, "research_notes", [
                        "进入 GeckoTerminal 公开热门池榜；仅作发现/热度证据，不代表安全或买入建议"
                    ])
                else:
                    candidate["gecko_trending_source"] = "GeckoTerminal"
                    _append_unique_candidate_values(candidate, "sources", ["GeckoTerminal Trending"])
                    _append_unique_candidate_values(candidate, "research_notes", [
                        "由 GeckoTerminal 公开热门池榜独立发现；仍需合约、流动性和资金流核验"
                    ])
                    candidate.update(summarize_social_presence())
                    results.append(candidate)
                    by_identity_gecko[key] = candidate
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            gecko_trending_by_chain[chain] = 0
            gecko_errors.append(
                f"{chain} GeckoTerminal trending-pool discovery failed: {type(exc).__name__}: {exc}"
            )
    errors.extend(gecko_errors)

    # First-party launchpad discovery: distinct Raydium LaunchLab and LetsBonk indexes, Bags, Moonshot, Clanker and Flaunch feeds.
    # A launch event is only an early radar lead; market and security gates still decide eligibility.
    launchpad_rows, launchpad_counts, launchpad_errors = discover_launchpad_tokens(get_json, limit=limit)
    # These public feed rows were observed during this scan. Persisted event-ledger
    # rows below carry their original discovered_at instead of being made "new" again.
    for launch in launchpad_rows:
        if isinstance(launch, dict):
            launch.setdefault("launchpad_discovered_at", started.isoformat())
    errors.extend(launchpad_errors)
    # Replay recent exact-contract public-post launch leads into market enrichment.
    # Post time is discovery evidence only, never treated as token creation time.
    x_launch_lead_path = Path("data/x_public_launch_leads.json")
    x_launch_leads = load_recent_x_launch_leads(
        x_launch_lead_path, now=started, max_age_hours=2, limit=50
    )
    launchpad_rows.extend(x_launch_leads)
    # Merge the independently persisted Solana on-chain launch ledger (Pump.fun + LaunchLab).
    # Only recent events are replayed into the radar; security and market gates remain unchanged.
    solana_launch_state_path = Path("data/solana_launch_events.json")
    if solana_launch_state_path.exists():
        try:
            launch_state = json.loads(solana_launch_state_path.read_text(encoding="utf-8"))
            launch_events = (launch_state.get("events") or {}).values() if isinstance(launch_state, dict) else []
            cutoff = datetime.now(timezone.utc).timestamp() - 48 * 3600
            pump_count = 0
            for event in launch_events:
                if not isinstance(event, dict):
                    continue
                if float(event.get("discovered_at") or 0) < cutoff:
                    continue
                address = str(event.get("token_address") or "").strip()
                if not address:
                    continue
                launchpad_rows.append({
                    "chain": "solana",
                    "token_address": address,
                    "token_name": "Unknown",
                    "token_symbol": "N/A",
                    "launchpad": str(event.get("launchpad") or "Solana launchpad"),
                    "launchpad_created_at": event.get("timestamp"),
                    "launchpad_discovered_at": event.get("discovered_at"),
                    "launchpad_discovered": True,
                    "sources": [str(event.get("launchpad") or "Solana launchpad")],
                })
                pump_count += 1
            launchpad_counts["solana_onchain_recent"] = pump_count
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            errors.append(f"Solana launch event ledger unavailable: {type(exc).__name__}: {str(exc)[:160]}")
            launchpad_counts["solana_onchain_recent"] = 0
    else:
        launchpad_counts["solana_onchain_recent"] = 0
    # Merge PumpPortal's free Pump.fun create/migration feed. This source is
    # discovery-only; timestamps are not fabricated and the early radar window
    # is capped at 12 hours. The existing market/security gates remain unchanged.
    pumpportal_state_path = Path("data/pumpportal_launch_events.json")
    try:
        pumpportal_state = json.loads(pumpportal_state_path.read_text(encoding="utf-8"))
        pumpportal_events = (pumpportal_state.get("events") or {}).values() if isinstance(pumpportal_state, dict) else []
        cutoff = datetime.now(timezone.utc).timestamp() - 12 * 3600
        pumpportal_count = 0
        for event in pumpportal_events:
            if not isinstance(event, dict):
                continue
            discovered_at = _launch_timestamp_unix(event.get("discovered_at"))
            created_at = _launch_timestamp_unix(event.get("timestamp"))
            if discovered_at is None or discovered_at < cutoff:
                continue
            address = str(event.get("token_address") or "").strip()
            if not address:
                continue
            launchpad_rows.append({
                "chain": "solana",
                "token_address": address,
                "token_name": str(event.get("token_name") or "Unknown"),
                "token_symbol": str(event.get("token_symbol") or "N/A"),
                "launchpad": str(event.get("launchpad") or "Pump.fun (PumpPortal)"),
                "launchpad_created_at": created_at,
                "launchpad_discovered_at": discovered_at,
                "launchpad_discovered": True,
                "creator_address": event.get("creator_address"),
                "sources": ["PumpPortal free launch feed"],
                "pumpportal_signature": event.get("signature"),
                "verification_status": "awaiting_market_and_security_checks",
            })
            pumpportal_count += 1
        launchpad_counts["pumpportal_solana_recent"] = pumpportal_count
    except FileNotFoundError:
        launchpad_counts["pumpportal_solana_recent"] = 0
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        errors.append(f"PumpPortal launch event ledger unavailable: {type(exc).__name__}: {str(exc)[:160]}")
        launchpad_counts["pumpportal_solana_recent"] = 0

    launchpad_discovered_by_source = launchpad_counts
    # Merge the BNB Chain Four.Meme TokenCreate event ledger.
    fourmeme_state_path = Path("data/fourmeme_launch_events.json")
    if fourmeme_state_path.exists():
        try:
            fourmeme_state = json.loads(fourmeme_state_path.read_text(encoding="utf-8"))
            fourmeme_events = (fourmeme_state.get("events") or {}).values() if isinstance(fourmeme_state, dict) else []
            cutoff = datetime.now(timezone.utc).timestamp() - 48 * 3600
            fourmeme_count = 0
            for event in fourmeme_events:
                if not isinstance(event, dict) or float(event.get("discovered_at") or 0) < cutoff:
                    continue
                address = str(event.get("token_address") or "").strip()
                if not address:
                    continue
                launchpad_rows.append({
                    "chain": "bsc",
                    "token_address": address,
                    "token_name": str(event.get("token_name") or "Unknown"),
                    "token_symbol": str(event.get("token_symbol") or "N/A"),
                    "launchpad": "four.meme",
                    "launchpad_created_at": (
                        event.get("launch_time")
                        if _optional_number(event.get("launch_time")) is not None
                        and _optional_number(event.get("launch_time")) > 0
                        else None
                    ),
                    "launchpad_discovered_at": event.get("discovered_at"),
                    "launchpad_block_number": event.get("block_number"),
                    "launchpad_created_at_source": event.get("launch_time_source") or "four.meme TokenCreate event",
                    "launchpad_discovered": True,
                    "creator_address": event.get("creator_address"),
                    "sources": ["four.meme TokenCreate event"],
                })
                fourmeme_count += 1
            launchpad_counts["fourmeme_bsc_onchain_recent"] = fourmeme_count
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            errors.append(f"Four.Meme launch event ledger unavailable: {type(exc).__name__}: {str(exc)[:160]}")
            launchpad_counts["fourmeme_bsc_onchain_recent"] = 0
    else:
        launchpad_counts["fourmeme_bsc_onchain_recent"] = 0

    # Merge recent Zora Base factory events captured by the scheduled read-only radar.
    zora_state_path = Path("data/zora_launch_events.json")
    try:
        zora_rows = load_recent_zora_launches(
            zora_state_path, datetime.now(timezone.utc).timestamp() - 48 * 3600
        )
        launchpad_rows.extend(zora_rows)
        launchpad_counts["zora_base_onchain_recent"] = len(zora_rows)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        errors.append(f"Zora launch event ledger unavailable: {type(exc).__name__}: {str(exc)[:160]}")
        launchpad_counts["zora_base_onchain_recent"] = 0

    # Merge recent Genius.fun BNB factory launches; the factory event is provenance, not a safety signal.
    genius_state_path = Path("data/genius_launch_events.json")
    try:
        genius_rows = load_recent_genius_launches(
            genius_state_path, datetime.now(timezone.utc).timestamp() - 48 * 3600
        )
        launchpad_rows.extend(genius_rows)
        launchpad_counts["genius_fun_bsc_onchain_recent"] = len(genius_rows)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        errors.append(f"Genius.fun launch event ledger unavailable: {type(exc).__name__}: {str(exc)[:160]}")
        launchpad_counts["genius_fun_bsc_onchain_recent"] = 0

    try:
        launchpad_market_limit = max(1, min(50, int(os.getenv("LAUNCHPAD_ENRICH_LIMIT_PER_CHAIN", "50"))))
    except (TypeError, ValueError, OverflowError):
        launchpad_market_limit = 50
    launchpad_enrichment_rows, launchpad_market_enrichment = prioritize_launchpad_enrichment(
        launchpad_rows,
        results,
        per_chain_limit=launchpad_market_limit,
        max_age_seconds=2 * 3600,
        now_unix=started.timestamp(),
    )

    # DexScreener's batch endpoint accepts up to 30 token addresses. Batch the
    # launchpad backlog so a crowded launch window does not consume one request
    # per token or silently starve most launches behind a tiny per-scan budget.
    launchpad_pairs_by_identity: dict[tuple[str, str], list[dict[str, Any]]] = {}
    launchpad_lookup_errors: set[tuple[str, str]] = set()
    launchpad_market_api_batches = 0
    launchpad_market_api_addresses = 0
    launchpad_individual_fallback_attempted = 0
    try:
        launchpad_individual_fallback_cap = max(
            0, min(10, int(os.getenv("LAUNCHPAD_INDIVIDUAL_FALLBACK_CAP", "10")))
        )
    except (TypeError, ValueError, OverflowError):
        launchpad_individual_fallback_cap = 10
    for chain in ("solana", "bsc", "base", "ethereum"):
        chain_rows = [
            row for row in launchpad_enrichment_rows
            if str(row.get("chain") or "").strip().lower() == chain
        ]
        for start_index in range(0, len(chain_rows), 30):
            batch_rows = chain_rows[start_index:start_index + 30]
            batch_addresses = [
                str(row.get("token_address") or "").strip()
                for row in batch_rows
            ]
            batch_identities = {
                token_identity(chain, address) for address in batch_addresses
            }
            launchpad_market_api_batches += 1
            launchpad_market_api_addresses += len(batch_addresses)
            try:
                batch_pairs = fetch_token_pairs_batch(chain, batch_addresses)
                for pair in batch_pairs:
                    base_address = _mapping(pair.get("baseToken")).get("address")
                    identity = token_identity(chain, base_address)
                    if identity in batch_identities:
                        launchpad_pairs_by_identity.setdefault(identity, []).append(pair)
            except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                launchpad_lookup_errors.update(batch_identities)
                first_address = batch_addresses[0] if batch_addresses else ""
                errors.append(
                    f"{chain}:{first_address[:8]}… batched launchpad market lookup "
                    f"({len(batch_addresses)} tokens) failed: {type(exc).__name__}: {str(exc)[:160]}"
                )
                # A failed multi-token request must not erase every early lead.
                # Retry a small bounded slice individually; remaining leads stay
                # explicitly unverified and are eligible for later scans.
                for fallback_row in batch_rows[:launchpad_individual_fallback_cap]:
                    fallback_address = str(fallback_row.get("token_address") or "").strip()
                    fallback_key = token_identity(chain, fallback_address)
                    if not fallback_address:
                        continue
                    launchpad_individual_fallback_attempted += 1
                    try:
                        fallback_pairs = fetch_token_pairs(fallback_address, chain)
                        for fallback_pair in fallback_pairs:
                            base_address = _mapping(fallback_pair.get("baseToken")).get("address")
                            if token_identity(chain, base_address) == fallback_key:
                                launchpad_pairs_by_identity.setdefault(fallback_key, []).append(fallback_pair)
                        launchpad_lookup_errors.discard(fallback_key)
                    except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as fallback_exc:
                        errors.append(
                            f"{chain}:{fallback_address[:8]}… individual launchpad fallback failed: "
                            f"{type(fallback_exc).__name__}: {str(fallback_exc)[:120]}"
                        )
    launchpad_market_enrichment["market_api_batches"] = launchpad_market_api_batches
    launchpad_market_enrichment["market_api_addresses_requested"] = launchpad_market_api_addresses
    launchpad_market_enrichment["market_api_lookup_error_tokens"] = len(launchpad_lookup_errors)
    launchpad_market_enrichment["individual_fallback_attempted"] = launchpad_individual_fallback_attempted

    for launch in launchpad_enrichment_rows:
        chain = str(launch.get("chain") or "").strip().lower()
        address = str(launch.get("token_address") or "").strip()
        key = token_identity(chain, address)
        pairs = launchpad_pairs_by_identity.get(key, [])
        analyzed = []
        for pair in pairs:
            try:
                candidate_pair = analyze_pair(pair, chain)
            except (ValueError, RuntimeError, KeyError, TypeError):
                continue
            # A batch response may include unrelated quote-side pairs. Only the
            # requested token as base asset can enrich this launch record.
            if token_identity(chain, candidate_pair.get("token_address")) == key:
                analyzed.append(candidate_pair)
        if analyzed:
            candidate = max(analyzed, key=_pair_rank_key)
            candidate["sources"] = sorted(set(candidate.get("sources", []) + [launch.get("launchpad", "launchpad")]))
        else:
            candidate = build_unindexed_launchpad_candidate(launch)
            candidate["market_lookup_status"] = (
                "provider_error" if key in launchpad_lookup_errors else "no_matching_live_pool"
            )
            if key in launchpad_lookup_errors:
                flags = candidate.get("risk_flags")
                flags = flags if isinstance(flags, list) else []
                candidate["risk_flags"] = sorted(set(flags + ["DexScreener 市场查询失败，交易池状态仍未知"]))
        merge_launch_metadata(candidate, launch)
        candidate.update(summarize_social_presence())
        candidate["dexscreener_boosted"] = False
        candidate["community_takeover"] = False
        results.append(candidate)

    # Promotion metadata is context only, never a quality signal.
    boost_map: set[tuple[str, str]] = set()
    takeover_map: set[tuple[str, str]] = set()
    try:
        for item in get_json(f"{DEX_BASE}/token-boosts/latest/v1"):
            if isinstance(item, dict):
                boost_map.add((str(item.get("chainId") or "").lower(), str(item.get("tokenAddress") or "").lower()))
    except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError) as exc:
        errors.append(f"DexScreener boost metadata unavailable: {type(exc).__name__}: {exc}")
    try:
        for item in get_json(f"{DEX_BASE}/community-takeovers/latest/v1"):
            if isinstance(item, dict):
                takeover_map.add((str(item.get("chainId") or "").lower(), str(item.get("tokenAddress") or "").lower()))
    except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError) as exc:
        errors.append(f"DexScreener community takeover metadata unavailable: {type(exc).__name__}: {exc}")
    for candidate in results:
        identity = token_identity(candidate.get("chain"), candidate.get("token_address"))
        candidate["dexscreener_boosted"] = identity in boost_map
        candidate["community_takeover"] = identity in takeover_map
        if candidate["dexscreener_boosted"]:
            candidate.setdefault("research_notes", []).append("DexScreener 检测到推广/Boost记录；可能是付费曝光，不代表真实社区热度")
        if candidate["community_takeover"]:
            candidate.setdefault("research_notes", []).append("DexScreener 标记为社区接管；需核实接管团队与历史背景")
    ave_tokens, ave_errors = discover_market_tokens(limit_per_chain=limit)
    errors.extend(ave_errors)
    by_identity = {token_identity(x.get('chain'), x.get('token_address')): x for x in results}
    for candidate in ave_tokens:
        key = token_identity(candidate['chain'], candidate['token_address'])
        if key in by_identity:
            merge_ave_market_fields(by_identity[key], candidate)
        else:
            candidate = build_ave_only_radar_candidate(candidate)
            candidate.update(summarize_social_presence())
            candidate['dexscreener_boosted'] = key in boost_map
            candidate['community_takeover'] = key in takeover_map
            results.append(candidate)
            by_identity[key] = candidate
    # GMGN 5-minute homepage trending is an independent discovery source.
    # Only exact chain+contract matches with a live DexScreener pool enter the market research set.
    gmgn_trending_cache: dict[str, list[dict[str, Any]]] = {}
    gmgn_discovery_summary: dict[str, Any] = {
        "queried_by_chain": {}, "matched_existing": 0, "new_market_confirmed": 0,
        "no_exact_market_pair": 0, "lookup_errors": [],
    }
    gmgn_rate_limited = False
    if os.getenv("GMGN_API_KEY", "").strip():
        for chain in ("solana", "bsc", "base", "ethereum"):
            rows, gmgn_error = fetch_trending(chain=chain, limit=30, interval="5m")
            gmgn_trending_cache[chain] = rows
            if gmgn_error:
                errors.append(f"{chain} GMGN homepage trending: {gmgn_error}")
                lowered_error = gmgn_error.lower()
                if "429" in lowered_error or "too many requests" in lowered_error or "rate limit" in lowered_error:
                    gmgn_rate_limited = True
                    break
        gmgn_discovery_summary = add_gmgn_discovery_candidates(
            results, gmgn_trending_cache
        )
        errors.extend(gmgn_discovery_summary.get("lookup_errors") or [])
        gmgn_discovery_summary["rate_limited"] = gmgn_rate_limited
        gmgn_discovery_summary["queried_by_chain"] = {
            chain: len(rows) for chain, rows in gmgn_trending_cache.items()
        }
    # Binance Web3 public read-only homepage boards: 5m trending, newest launches,
    # 5m volume and 5m smart-money inflow. This feed is not a buy signal by itself.
    binance_web3_observations, binance_web3_errors = discover_homepage_tokens(limit=50)
    errors.extend(binance_web3_errors)
    binance_web3_discovery_summary = add_binance_web3_discovery_candidates(
        results, binance_web3_observations
    )
    try:
        ave_pair_limit = max(1, min(10, int(os.getenv("AVE_PAIR_ENRICH_LIMIT_PER_CHAIN", "10"))))
    except (TypeError, ValueError):
        ave_pair_limit = 10
    ave_pair_enrichment = enrich_ave_only_candidates(
        results,
        per_chain_limit=ave_pair_limit,
        scan_slot=max(0, int(started.timestamp() // 300)),
    )
    errors.extend(ave_pair_enrichment.get("errors") or [])
    # Inspect up to three genuinely new pools per chain. This expands early-wallet
    # coverage beyond the single highest-liquidity pool while keeping the public
    # GeckoTerminal request budget explicit and bounded (12 calls per scan).
    wallet_flow_errors = []
    wallet_flow_checked = 0
    wallet_flow_observed = 0
    wallet_flow_failed = 0
    wallet_flow_eligible = 0
    wallet_flow_budget_skipped = 0
    try:
        wallet_flow_request_cap = max(1, min(12, int(os.getenv("GECKO_POOL_TRADE_LIMIT_PER_SCAN", "12"))))
    except (TypeError, ValueError, OverflowError):
        wallet_flow_request_cap = 12
    wallet_flow_requests = 0
    gecko_trade_rate_limited = False
    gecko_trade_skipped_after_limit = 0
    funding_wallet_lookup_cap = 10
    funding_wallets_checked = 0
    funding_wallet_diagnostics: dict[str, Any] = {}
    # Share one short deadline and finite request budget across optional on-chain
    # swap-event verification and creator-funding lookups; never hold the scan open.
    rpc_http_request_budget: dict[str, Any] = {
        "remaining": 40,
        "used": 0,
        "signatures_attempted": 0,
        "deadline_monotonic": time.monotonic() + 12.0,
    }
    rpc_signature_lookup_cap = 40
    rpc_signature_lookups_attempted = 0

    # Keep an explicit reason on every candidate so a missing trade-feed check
    # is distinguishable from an actual negative wallet-flow result.
    for item in results:
        reason = _wallet_flow_pool_ineligibility(item)
        item["wallet_flow_scan_stage"] = "not_eligible" if reason else "eligible_for_rotation"
        item["wallet_flow_scan_reason"] = reason
    # Put every eligible pool into the rotation queue. The request budget limits
    # calls in this run, not the set of pools retained for later five-minute slots.
    flow_candidates_by_chain: dict[str, list[dict[str, Any]]] = {}
    wallet_flow_scan_chains = ("solana", "bsc", "base", "ethereum")
    for chain in wallet_flow_scan_chains:
        flow_targets = [
            item for item in results
            if str(item.get("chain") or "").lower() == chain
            and _wallet_flow_pool_ineligibility(item) is None
        ]
        wallet_flow_eligible += len(flow_targets)
        # Keep every eligible pool in the rotating queue. The global request
        # budget limits per-run API calls, not the number of pools remembered.
        selected_flow_targets = select_wallet_flow_targets(
            flow_targets, limit=max(1, len(flow_targets))
        )
        flow_candidates_by_chain[chain] = selected_flow_targets

    wallet_flow_scan_slot = max(0, int(started.timestamp() // 300))
    wallet_flow_scan_targets, wallet_flow_deferred_targets = select_wallet_flow_scan_targets(
        flow_candidates_by_chain,
        request_limit=wallet_flow_request_cap,
        scan_slot=wallet_flow_scan_slot,
    )
    wallet_flow_budget_skipped = len(wallet_flow_deferred_targets)
    for target in wallet_flow_deferred_targets:
        target["wallet_flow_scan_stage"] = "deferred_shared_request_budget"
        target["wallet_flow_scan_reason"] = "shared_request_budget_exhausted_this_scan"
        target["wallet_flow"] = {
            "status": "request_budget_deferred",
            "missing": ["全链共享成交查询预算已用完；候选将在后续轮转扫描"],
            "creator_funded_wallets": [],
            "sniper_wallets_first_3_slots": None,
            "early_buyers_first_3_observed_slots": [],
        }
        target["wallet_flow_source"] = "GeckoTerminal fair-rotation request budget"
        target["wallet_flow_trade_rows"] = 0

    wallet_flow_ave_fallback_requests = 0
    wallet_flow_ave_fallback_successes = 0
    for request_index, target in enumerate(wallet_flow_scan_targets):
        target["wallet_flow_scan_stage"] = "trade_feed_requested"
        target["wallet_flow_scan_reason"] = None
        chain = str(target.get("chain") or "").lower()
        wallet_flow_requests += 1
        address = str(target.get("token_address") or "")
        feed_coverage_complete = False
        feed_source = "GeckoTerminal"
        try:
            remaining_signature_budget = max(
                0, rpc_signature_lookup_cap - rpc_signature_lookups_attempted
            )
            signatures_for_pool = min(20, remaining_signature_budget)
            rpc_lookup_enabled = (
                chain == "solana"
                and signatures_for_pool > 0
                and rpc_http_request_budget["remaining"] > 0
            )
            trades = []
            use_ave_fallback = gecko_trade_rate_limited
            if not use_ave_fallback:
                try:
                    trades = fetch_gecko_pool_trades(
                        get_json,
                        chain,
                        str(target.get("pair_address")),
                        post_json=post_json if rpc_lookup_enabled else None,
                        rpc_urls=_rpc_http_endpoints() if rpc_lookup_enabled else None,
                        max_rpc_signatures=max(1, signatures_for_pool),
                        rpc_request_budget=rpc_http_request_budget if rpc_lookup_enabled else None,
                    )
                except HTTPError as trade_error:
                    if not _is_http_429(trade_error):
                        raise
                    gecko_trade_rate_limited = True
                    use_ave_fallback = True
                    wallet_flow_errors.append("GeckoTerminal trades reached HTTP 429; switched this and subsequent pools to AVE pair-swap fallback")
            if use_ave_fallback:
                wallet_flow_ave_fallback_requests += 1
                now_unix = int(datetime.now(timezone.utc).timestamp())
                trades, ave_feed = fetch_pair_swap_transactions(
                    str(target.get("pair_address") or ""),
                    chain,
                    address,
                    from_time=max(1, now_unix - 900),
                    to_time=now_unix,
                    limit=300,
                )
                feed_coverage_complete = ave_feed.get("complete") is True
                feed_source = "AVE Cloud pair swaps fallback"
                wallet_flow_ave_fallback_successes += int(bool(trades) and ave_feed.get("status") == "complete")
            rpc_signature_lookups_attempted = (
                rpc_http_request_budget["signatures_attempted"]
            )
            funding_lookup_wallets = {}
            if chain == "solana":
                first_buys = {}
                for trade in trades:
                    if trade.get("side") != "buy" or not trade.get("wallet_address"):
                        continue
                    wallet = str(trade["wallet_address"])
                    try:
                        trade_ts = float(trade.get("timestamp"))
                    except (TypeError, ValueError):
                        continue
                    if trade_ts < float(target["pool_created_at_unix"]):
                        continue
                    first_buys[wallet] = min(first_buys.get(wallet, trade_ts), trade_ts)
                remaining_funding_budget = max(0, funding_wallet_lookup_cap - funding_wallets_checked)
                funding_targets = sorted(first_buys.items(), key=lambda item: item[1])[:min(5, remaining_funding_budget)]
                for wallet, first_buy_ts in funding_targets:
                    funding_wallets_checked += 1
                    funding_lookup_wallets.update(fetch_direct_funding_edges(
                        [wallet], first_buy_ts, max_wallets=1,
                        max_signatures_per_wallet=12, lookback_seconds=86400,
                        diagnostics=funding_wallet_diagnostics,
                        rpc_request_budget=rpc_http_request_budget,
                    ))
                for wallet, edges in funding_lookup_wallets.items():
                    first_buy_ts = first_buys.get(wallet)
                    if first_buy_ts is None:
                        continue
                    first_buy_row = next((
                        trade for trade in trades
                        if str(trade.get("wallet_address") or "") == wallet
                        and trade.get("side") == "buy"
                        and _number(trade.get("timestamp")) == first_buy_ts
                    ), None)
                    if first_buy_row is not None:
                        first_buy_row["native_transfers"] = edges

            liquidity_observations = load_liquidity_observations(
                Path("data/snapshots.jsonl"), chain, address,
            )
            price_observations = load_price_observations(
                Path("data/snapshots.jsonl"), chain, address,
            )
            current_price = _number(target.get("price_usd"))
            if current_price is not None and current_price > 0:
                price_observations.append({
                    "timestamp": datetime.now(timezone.utc).timestamp(),
                    "price_usd": current_price,
                })
            _append_liquidity_observation(
                liquidity_observations,
                target.get("liquidity_usd"),
                datetime.now(timezone.utc).timestamp(),
            )
            target["wallet_flow"] = analyze_early_wallet_flow(
                trades,
                launch_timestamp=float(target["pool_created_at_unix"]),
                launch_slot=int(target["launch_slot"]) if str(target.get("launch_slot") or "").isdigit() else None,
                creator_wallet=target.get("creator_address"),
                liquidity_observations=liquidity_observations,
                price_observations=price_observations,
                feed_coverage_complete=feed_coverage_complete,
            )
            target["wallet_flow_source"] = feed_source
            target["wallet_flow_trade_rows"] = len(trades)
            target["_wallet_flow_trades"] = trades
            wallet_flow_checked += 1
            target["wallet_flow_scan_stage"] = "trade_feed_checked"
            target["wallet_flow_scan_reason"] = None
            wallet_flow_observed += int(target["wallet_flow"].get("status") == "observed")
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            wallet_flow_failed += 1
            target["wallet_flow_scan_stage"] = "trade_feed_failed"
            target["wallet_flow_scan_reason"] = "provider_rate_limited" if _is_http_429(exc) else "provider_error"
            rate_limited = _is_http_429(exc)
            if rate_limited:
                gecko_trade_rate_limited = True
                wallet_flow_errors.append(f"{chain}:{address[:8]}… trade feed HTTP 429: {type(exc).__name__}")
            else:
                wallet_flow_errors.append(f"{chain}:{address[:8]}… trade feed: {type(exc).__name__}: {str(exc)[:160]}")
            target["wallet_flow"] = {
                "status": "rate_limited" if rate_limited else "unavailable",
                "missing": ["provider_http_429_rate_limited" if rate_limited else "public_recent_trades_unavailable"],
                "creator_funded_wallets": [],
                "sniper_wallets_first_3_slots": None,
                "early_buyers_first_3_observed_slots": [],
            }


    errors.extend(wallet_flow_errors)
    # Build a cross-token early-buyer cohort from the actual provider-classified
    # buy swaps already fetched above. No guessed launch times or wallet labels.
    cross_token_observations = []
    scan_id = started.isoformat()
    for item in results:
        flow = item.get("wallet_flow") or {}
        if flow.get("status") != "observed":
            continue
        try:
            launch_ts = float(item.get("pool_created_at_unix"))
        except (TypeError, ValueError):
            continue
        if launch_ts <= 0:
            continue
        for trade in (item.get("_wallet_flow_trades") or []):
            if trade.get("side") != "buy" or not trade.get("wallet_address"):
                continue
            try:
                trade_ts = float(trade.get("timestamp"))
            except (TypeError, ValueError):
                continue
            if launch_ts <= trade_ts <= launch_ts + 300:
                cross_token_observations.append({
                    "scan_id": scan_id,
                    "chain": item.get("chain"),
                    "token_address": item.get("token_address"),
                    "wallet_address": trade.get("wallet_address"),
                    "first_buy_timestamp": trade_ts,
                    "launchpad": item.get("launchpad"),
                    "price_observed_at": started.timestamp(),
                    "entry_price_usd": item.get("price_usd"),
                    "direct_funders": [
                        str(edge.get("source") or "").strip()
                        for edge in (trade.get("native_transfers") or [])
                        if str(edge.get("destination") or "").strip() == str(trade.get("wallet_address") or "").strip()
                        and str(edge.get("source") or "").strip()
                    ],
                })
    # Do not leak raw trade rows into the report or persisted snapshots.
    for item in results:
        item.pop("_wallet_flow_trades", None)
    cross_token_wallet_watch = record_cross_token_early_buyers(
        Path("data/cross_token_early_buyers.jsonl"),
        cross_token_observations,
    )
    cross_token_history_path = Path("data/cross_token_early_buyers.jsonl")
    cross_token_history = load_cross_token_wallet_history(cross_token_history_path)
    cross_token_history_rows = cross_token_history["rows"]
    cross_token_association_graph = build_cross_token_association_graph(cross_token_history_rows)
    cross_token_association_graph["history_rows_loaded"] = len(cross_token_history_rows)
    cross_token_association_graph["history_malformed_rows_skipped"] = cross_token_history["malformed_rows"]
    cross_token_association_graph["history_status"] = cross_token_history["status"]
    cross_token_wallet_performance = update_wallet_forward_performance(
        Path("data/cross_token_early_buyers.jsonl"),
        results,
        observed_at=started.timestamp(),
    )
    wallet_samples = cross_token_wallet_performance.get("wallet_samples", {})
    for item in results:
        matched_repeat_wallets = [
            row for row in cross_token_wallet_watch.get("repeat_wallets", [])
            if any(
                launch["chain"] == str(item.get("chain") or "").lower()
                and token_identity(launch.get("chain"), launch.get("token_address")) == token_identity(item.get("chain"), item.get("token_address"))
                for launch in row.get("launches", [])
            )
        ]
        item["cross_token_early_buyer_watch"] = {
            "matched_repeat_wallets": attach_wallet_track_records(
                matched_repeat_wallets, wallet_samples
            )
        }
    wallet_flow_status = (
        "no_eligible_recent_pools" if wallet_flow_eligible == 0 else
        "fallback_used" if gecko_trade_rate_limited and wallet_flow_ave_fallback_requests > 0
            and wallet_flow_ave_fallback_successes == wallet_flow_ave_fallback_requests
            and wallet_flow_failed == 0 else
        "rate_limited" if gecko_trade_rate_limited and wallet_flow_ave_fallback_successes < wallet_flow_ave_fallback_requests else
        "unavailable" if wallet_flow_requests and wallet_flow_checked == 0 else
        "partial" if wallet_flow_failed or gecko_trade_skipped_after_limit or wallet_flow_budget_skipped else
        "checked" if wallet_flow_checked else "unavailable"
    )
    wallet_flow_summary = {
        "status": wallet_flow_status,
        "eligible_pool_trade_feeds": wallet_flow_eligible,
        "pool_trade_feeds_checked": wallet_flow_checked,
        "pool_trade_feeds_successful": wallet_flow_checked,
        "pools_with_verified_buy_wallets": wallet_flow_observed,
        "pool_trade_feeds_failed": wallet_flow_failed,
        "provider_errors": len(wallet_flow_errors),
        "max_requests_per_scan": wallet_flow_request_cap,
        "scan_rotation_slot": wallet_flow_scan_slot,
        "selection_policy": "round_robin_across_chains_and_top_three_recent_pools",
        "pool_trade_feeds_requested": wallet_flow_requests,
        "pool_trade_feeds_skipped_by_request_budget": wallet_flow_budget_skipped,
        "ave_fallback_requests": wallet_flow_ave_fallback_requests,
        "ave_fallback_complete_feeds": wallet_flow_ave_fallback_successes,
        "gecko_terminal_rate_limited": gecko_trade_rate_limited,
        "pool_trade_feeds_skipped_after_rate_limit": gecko_trade_skipped_after_limit,
        "per_chain_pool_queue_policy": "all_eligible_pools",
        "eligible_pools_queued_by_chain": {chain: len(rows) for chain, rows in flow_candidates_by_chain.items()},
        "scan_stage_counts_by_chain": {
            chain: {stage: sum(1 for item in results if str(item.get("chain") or "").lower() == chain and item.get("wallet_flow_scan_stage") == stage)
                    for stage in ("not_eligible", "eligible_for_rotation", "deferred_shared_request_budget", "trade_feed_requested", "trade_feed_checked", "trade_feed_failed")}
            for chain in wallet_flow_scan_chains
        },
        "funding_wallets_checked": funding_wallets_checked,
        "funding_wallet_lookup_cap": funding_wallet_lookup_cap,
        "funding_wallet_diagnostics": funding_wallet_diagnostics,
        "rpc_signature_lookups_attempted": rpc_signature_lookups_attempted,
        "rpc_signature_lookup_budget": rpc_signature_lookup_cap,
        "rpc_http_requests_attempted": rpc_http_request_budget["used"],
        "rpc_http_request_budget": 40,
        "rpc_request_budget_remaining": rpc_http_request_budget["remaining"],
        "coverage_attestation_status": (
            "provider_attested_complete" if wallet_flow_checked > 0 and wallet_flow_ave_fallback_successes == wallet_flow_checked
            else "partially_provider_attested" if wallet_flow_ave_fallback_successes > 0
            else "unattested_recent_trades_sample" if wallet_flow_checked else "not_observed"
        ),
        "note": "每条链的全部符合条件交易池都进入五分钟轮转队列，单轮全链共享请求上限默认12。GeckoTerminal触发429时切换AVE Cloud池内成交接口；只有AVE返回总记录数与有效记录逐条吻合时才标记该池覆盖完整。未检查候选仍明确标记为预算暂缓。每轮最多追查10个Solana早期买家钱包的直接SOL转账；首批观察买家不是恶意狙击证明。",
    }

    # Multi-provider security pass: AVE is optional enrichment, never a single point of failure.
    # EVM tokens are checked independently by GoPlus and Honeypot.is; AVE is queried too
    # when configured. Solana uses RugCheck + GoPlus Solana Beta. No provider's missing
    # fields are inferred from another provider, and only a complete AVE or GoPlus EVM
    # report can satisfy the current strict EVM hard gate.
    risk_targets = select_security_targets(
        results,
        per_chain_limit=8,
        max_pool_age_hours=12.0,
        scan_slot=max(0, int(started.timestamp() // 300)),
    )
    security_checks_by_provider = {"AVE": 0, "GoPlus": 0, "Honeypot.is": 0, "GoPlusSolanaBeta": 0, "RugCheck": 0, "SolanaRPC": 0}
    security_check_errors = []
    for candidate in risk_targets:
        chain = str(candidate.get("chain") or "").lower()
        address = str(candidate.get("token_address") or "")
        provider_results = []
        provider_errors = []
        if chain in {"bsc", "base", "ethereum"}:
            if os.getenv("AVE_API_KEY", "").strip():
                try:
                    ave_data = fetch_contract_risk(address, chain)
                    ave_summary = summarize_contract_risk(ave_data)
                    provider_results.append(("AVE", ave_summary))
                    security_checks_by_provider["AVE"] += 1
                except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                    provider_errors.append(f"AVE: {type(exc).__name__}: {str(exc)[:140]}")
            for provider_name, fetcher in (
                ("GoPlus", lambda: fetch_goplus_security(chain, address, get_json)),
                ("Honeypot.is", lambda: fetch_honeypot_is_security(chain, address, get_json, candidate.get("pair_address"))),
            ):
                try:
                    provider_value = fetcher()
                    provider_results.append((provider_name, provider_value))
                    if provider_value.get("checked"):
                        security_checks_by_provider[provider_name] += 1
                except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                    provider_errors.append(f"{provider_name}: {type(exc).__name__}: {str(exc)[:140]}")
            ave = next((value for name, value in provider_results if name == "AVE"), {})
            gp = next((value for name, value in provider_results if name == "GoPlus"), {})
            hp = next((value for name, value in provider_results if name == "Honeypot.is"), {})
            gp_normalized = gp.get("normalized") or {}
            gp_summary = summarize_contract_risk(gp_normalized) if gp_normalized else {}
            candidate["security_provider"] = " + ".join(name for name, _ in provider_results) or "无可用安全源"
            candidate["security_provider_results"] = {
                name: {"status": value.get("status") or value.get("ave_security_status") or ("complete" if _provider_bool(value.get("ave_security_complete")) else "partial"), "complete": _provider_bool(value.get("complete")) or _provider_bool(value.get("ave_security_complete")),
                       "missing_fields": value.get("missing_fields") or value.get("ave_security_missing_fields") or []}
                for name, value in provider_results
            }
            # A GoPlus adapter-level "complete" flag is insufficient unless the
            # normalized permission and holder fields also pass our shared audit.
            gp_complete = (
                _provider_bool(gp.get("complete"))
                and _provider_bool(gp_summary.get("ave_security_complete"))
            )
            if gp:
                gp_missing = sorted(set(
                    (gp.get("missing_fields") or [])
                    + (gp_summary.get("ave_security_missing_fields") or [])
                ))
                candidate["security_provider_results"]["GoPlus"] = {
                    "status": "complete" if gp_complete else "partial",
                    "complete": gp_complete,
                    "missing_fields": gp_missing,
                }
            candidate["ave_risk_checked"] = any(
                _provider_bool(value.get("checked")) or _provider_bool(value.get("ave_risk_checked"))
                for _, value in provider_results
            )
            candidate["ave_security_complete"] = (
                _provider_bool(ave.get("ave_security_complete")) or gp_complete
            )
            missing_sets = []
            if ave:
                missing_sets.append(ave.get("ave_security_missing_fields") or [])
            if gp:
                missing_sets.append(gp.get("missing_fields") or [])
                missing_sets.append(gp_summary.get("ave_security_missing_fields") or [])
            if not ave and not gp:
                missing_sets.append(["AVE/GoPlus 均未取得完整合约权限与持有人报告"])
            candidate["ave_security_missing_fields"] = sorted(set(
                field for group in missing_sets for field in group
            ))
            candidate["ave_security_invalid_fields"] = merge_security_invalid_fields(
                ave, gp_normalized
            )
            risk_flags = []
            for source_summary in (ave, gp_summary):
                risk_flags.extend(source_summary.get("ave_risk_flags") or [])
            risk_flags.extend(gp.get("raw_risk_flags") or [])
            risk_flags.extend(hp.get("risk_flags") or [])
            candidate["ave_risk_flags"] = sorted(set(risk_flags))
            # Preserve AVE's raw risk evidence even when GoPlus also returns
            # a normalized report; previously the AVE score/level could be lost.
            candidate["ave_risk_score"] = ave.get("ave_risk_score") if ave.get("ave_risk_score") is not None else candidate.get("ave_risk_score")
            candidate["ave_risk_score_pct"] = ave.get("ave_risk_score_pct") if ave.get("ave_risk_score_pct") is not None else candidate.get("ave_risk_score_pct")
            candidate["ave_lp_locked_pct"] = ave.get("ave_lp_locked_pct") if ave.get("ave_lp_locked_pct") is not None else candidate.get("ave_lp_locked_pct")
            candidate["ave_lp_lock_source"] = ave.get("ave_lp_lock_source") or candidate.get("ave_lp_lock_source")
            candidate["ave_lp_not_locked"] = ave.get("ave_lp_not_locked") if ave.get("ave_lp_not_locked") is not None else candidate.get("ave_lp_not_locked")
            candidate["ave_risk_level"] = ave.get("ave_risk_level")
            candidate["ave_risk_info"] = ave.get("ave_risk_info")
            candidate["ave_security_status"] = (
                f"多源检查：{candidate['security_provider']}；"
                + ("至少一个完整权限/持有人报告已取得，仍需人工复核"
                   if candidate["ave_security_complete"] else
                   "尚无完整权限/持有人报告，未知项继续阻止严格推荐")
            )
            # Preserve GoPlus source-verification evidence explicitly. A missing
            # field remains unknown; AVE completeness cannot substitute for it.
            source_open = gp_normalized.get("is_open_source") if gp_normalized else None
            if source_open in (1, "1", True):
                candidate["contract_source_verified"] = True
            elif source_open in (0, "0", False):
                candidate["contract_source_verified"] = False
            else:
                candidate["contract_source_verified"] = None
            candidate["contract_source_status"] = (
                "verified_open_source" if candidate["contract_source_verified"] is True
                else "unverified_or_closed" if candidate["contract_source_verified"] is False
                else "unknown"
            )
            if gp_normalized:
                candidate.update({
                    "ave_honeypot": gp_normalized.get("is_honeypot"),
                    "ave_creator_percent": gp_normalized.get("creator_percent"),
                    "ave_permissions": {key: gp_normalized.get(key) for key in (
                        "cannot_buy", "cannot_sell_all", "has_black_method", "has_mint_method",
                        "hidden_owner", "can_take_back_ownership", "external_call", "selfdestruct",
                    ) if key in gp_normalized},
                    "ave_top10_holder_percent": gp_summary.get("ave_top10_holder_percent"),
                    "ave_holder_rows_checked": len(gp_normalized.get("token_holders_rank") or []),
                    "goplus_lp_holder_analysis": gp_normalized.get("lp_holder_analysis"),
                })
            elif ave:
                candidate.update({key: value for key, value in ave.items() if key.startswith("ave_")})
            candidate["evm_proxy_detected"] = (
                gp_normalized.get("is_proxy") in (1, "1", True)
                or hp.get("contract_is_proxy") is True
            )
            candidate["honeypot_is_result"] = {
                "is_honeypot": hp.get("is_honeypot"),
                "buy_tax": hp.get("buy_tax"), "sell_tax": hp.get("sell_tax"),
                "simulation_success": hp.get("simulation_success"),
                "contract_is_proxy": hp.get("contract_is_proxy"),
            }
            candidate["risk_flags"].extend(candidate["ave_risk_flags"])
            if hp.get("is_honeypot") is True:
                candidate["risk_flags"].append("Honeypot.is 模拟检测为 Honeypot")
        elif chain == "solana":
            for provider_name, fetcher in (
                ("RugCheck", lambda: fetch_rugcheck_security(address, get_json)),
                ("GoPlusSolanaBeta", lambda: fetch_goplus_solana_security(address, get_json)),
                ("SolanaRPC", lambda: fetch_solana_mint_authority_rpc(address, post_json)),
            ):
                try:
                    provider_value = fetcher()
                    _record_security_provider_result(
                        provider_results, security_checks_by_provider, provider_name, provider_value
                    )
                except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                    provider_errors.append(f"{provider_name}: {type(exc).__name__}: {str(exc)[:140]}")
            rug = next((value for name, value in provider_results if name == "RugCheck"), {})
            gp = next((value for name, value in provider_results if name == "GoPlusSolanaBeta"), {})
            rpc = next((value for name, value in provider_results if name == "SolanaRPC"), {})
            candidate["security_provider"] = " + ".join(name for name, _ in provider_results) or "无可用安全源"
            candidate["security_provider_results"] = {
                name: {"status": value.get("status"), "complete": _provider_bool(value.get("complete")),
                       "missing_fields": value.get("missing_fields") or []}
                for name, value in provider_results
            }
            candidate["ave_risk_checked"] = any(_provider_bool(value.get("checked")) for _, value in provider_results)
            candidate["ave_security_complete"] = False
            candidate["ave_security_missing_fields"] = sorted(set(
                list(rug.get("missing_fields") or []) + list(gp.get("missing_fields") or []) + list(rpc.get("missing_fields") or [])
            ))
            candidate["ave_security_status"] = _solana_security_coverage_status(provider_results)
            candidate["ave_risk_flags"] = list(rug.get("risk_flags") or []) + list(gp.get("risk_flags") or []) + list(rpc.get("risk_flags") or [])
            candidate["rugcheck_risk_score_normalised"] = rug.get("risk_score_normalised")
            candidate["rugcheck_lp_locked_pct"] = rug.get("lp_locked_pct")
            candidate["rugcheck_mint_authority"] = rug.get("mint_authority") if rug.get("mint_authority") is not None else rpc.get("mint_authority")
            candidate["rugcheck_freeze_authority"] = rug.get("freeze_authority") if rug.get("freeze_authority") is not None else rpc.get("freeze_authority")
            candidate["rugcheck_mint_authority_revoked"] = rug.get("mint_authority_revoked") if rug.get("mint_authority_revoked") is not None else rpc.get("mint_authority_revoked")
            candidate["rugcheck_freeze_authority_revoked"] = rug.get("freeze_authority_revoked") if rug.get("freeze_authority_revoked") is not None else rpc.get("freeze_authority_revoked")
            candidate["rugcheck_metadata_mutable"] = rug.get("metadata_mutable")
            candidate["goplus_solana_beta_fields"] = gp.get("fields") or {}
            candidate["goplus_solana_beta_top_holders"] = gp.get("top_holders") or []
            candidate["solana_token_program"] = rpc.get("token_program_kind")
            candidate["token_2022_extensions_checked"] = rpc.get("token_2022_extensions_checked")
            candidate["token_2022_extensions"] = rpc.get("token_2022_extensions") or []
            candidate["unknown_token_2022_extension_types"] = rpc.get("unknown_token_2022_extension_types") or []
            candidate["risk_flags"].extend(candidate["ave_risk_flags"])
        security_check_errors.extend(
            format_security_provider_errors(chain, address, provider_errors)
        )
        if not provider_results:
            candidate["security_provider"] = "无可用安全源"
            candidate["ave_risk_checked"] = False
            candidate["ave_security_complete"] = False
            candidate["ave_security_status"] = "所有独立安全来源均不可用，安全状态未知"
        candidate["security_checked_at"] = (
            datetime.now(timezone.utc).isoformat()
            if any(_provider_bool(value.get("checked")) for _, value in provider_results)
            else None
        )
    # Append provider failures once after all candidates have been processed.
    errors.extend(security_check_errors)
    total_security_checks = sum(security_checks_by_provider.values())
    def cached_gmgn_fetcher(*, chain: str, limit: int, interval: str):
        return gmgn_trending_cache.get(chain, []), None

    gmgn_summary = enrich_with_gmgn(
        results,
        fetcher=cached_gmgn_fetcher if gmgn_trending_cache else fetch_trending,
    )
    gmgn_summary["discovery"] = gmgn_discovery_summary
    errors.extend(gmgn_summary.get('errors', []))
    x_social_summary = collect_x_mentions(
        results, launch_leads_path=Path("data/x_public_launch_leads.json")
    )
    community_link_audit = annotate_reused_social_links(results, Path("data/community_link_history.jsonl"))
    x_performance_path = Path("data/x_post_performance.json")
    current_token_ids = {
        token_identity(item.get("chain"), item.get("token_address"))
        for item in results if item.get("chain") and item.get("token_address")
    }
    x_followup_targets = [
        item for item in load_x_followup_targets(x_performance_path, limit=8)
        if token_identity(item["chain"], item["token_address"]) not in current_token_ids
    ]
    x_followup_price_updates = []
    x_followup_errors = []
    for tracked in x_followup_targets:
        try:
            pairs = fetch_token_pairs(tracked["token_address"], tracked["chain"])
            analyzed_pairs = [analyze_pair(pair, tracked["chain"]) for pair in pairs]
            if analyzed_pairs:
                best_pair = max(analyzed_pairs, key=lambda row: (_number(row.get("liquidity_usd")), _number(row.get("volume_24h_usd"))))
                x_followup_price_updates.append({
                    "chain": tracked["chain"],
                    "token_address": tracked["token_address"],
                    "price_usd": best_pair.get("price_usd"),
                })
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            x_followup_errors.append(f"{tracked['chain']}:{tracked['token_address'][:8]}… X follow-up price: {type(exc).__name__}: {str(exc)[:120]}")
    x_social_summary["followup_tokens_checked"] = len(x_followup_targets)
    x_social_summary["followup_price_lookup_errors"] = len(x_followup_errors)
    x_post_performance_summary = update_x_post_performance(
        results, x_performance_path, price_updates=x_followup_price_updates,
    )
    errors.extend([f"X RSS: {item}" for item in x_social_summary.get('errors', [])])
    errors.extend(x_followup_errors)
    # Attach persisted Pump.fun decoded trade evidence before radar classification.
    # This is observation-only and does not alter security/homepage BUY gates.
    pump_fun_activity_summary = annotate_pump_fun_activity(
        results,
        Path(os.getenv("SOLANA_LAUNCH_STATE", "data/solana_launch_events.json")),
        now=started.timestamp(),
    )
    results.sort(key=lambda x: (_number(x.get('research_score')), _number(x.get('liquidity_usd')), _number(x.get('volume_24h_usd'))), reverse=True)
    for candidate in results:
        candidate.update(classify_radar(candidate))
    radar_summary = build_radar_summary(results)
    wallet_report = monitor_smart_wallets(results)
    early_flow_summary = track_early_flow(results, Path("data/early_flow_snapshots.json"))
    return {
        "wallet_watch": wallet_report,
        "early_flow_tracking": early_flow_summary,
        "wallet_flow_tracking": wallet_flow_summary,
        "pump_fun_activity": pump_fun_activity_summary,
        "schema_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "started_at": started.isoformat(),
        "source": "First-party launchpad discovery + DexScreener + GeckoTerminal + independent security checks (GoPlus, Honeypot.is, RugCheck, GoPlus Solana Beta) + optional AVE/GMGN",
        "gmgn": gmgn_summary,
        "binance_web3": {"status": "connected" if binance_web3_observations else "no_data_or_unavailable", **binance_web3_discovery_summary},
        "x_social_watch": x_social_summary,
        "x_launch_lead_replay": {"loaded": len(x_launch_leads), "max_age_hours": 2},
        "x_post_performance": x_post_performance_summary,
        "ave_connected": bool(os.getenv("AVE_API_KEY", "").strip()),
        "ave_discovered_tokens": len(ave_tokens),
        "ave_pair_enrichment": ave_pair_enrichment,
        "ave_contract_risk_checks": security_checks_by_provider.get("AVE", 0),
        "security_checks_total": total_security_checks,
        "security_checks_by_provider": security_checks_by_provider,
        "security_rotation_audit": build_security_rotation_audit(results, risk_targets),
        "ave_status": "已配置 API Key" if os.getenv("AVE_API_KEY", "").strip() else "未配置（已尝试 GoPlus、Honeypot.is、RugCheck 等免费只读安全源）",
        "security_provider_status": {"AVE": "optional_enrichment_when_configured", "GoPlus": "always_attempted_free_public_evm_security", "Honeypot.is": "always_attempted_free_public_evm_simulation", "RugCheck": "free_single_token_report_for_solana", "GoPlusSolanaBeta": "requires_optional_GOPLUS_API_KEY_bearer_token"},
        "chains": ["solana", "bsc", "base", "ethereum"],
        "discovered_profiles_by_chain": discovered_by_chain,
        "gecko_new_pools_by_chain": gecko_discovered_by_chain,
        "gecko_trending_pools_by_chain": gecko_trending_by_chain,
        "gecko_trending_scan_chains": list(gecko_trending_scan_chains),
        "discovery_sources": ["Bags public launch feed", "Raydium LaunchLab newest mints + dedicated LetsBonk public index", "Solana on-chain listener: Pump.fun, Raydium LaunchLab, Meteora DBC (brand unconfirmed), Heaven", "Moonshot new-token view", "Pump.fun + Raydium LaunchLab + Meteora DBC (brand unconfirmed) + Heaven on-chain creation events", "Clanker deployed-token ledger (Base/Ethereum)", "Flap live launch stream", "Four.Meme TokenCreate on-chain events", "DexScreener latest token profiles", "GeckoTerminal new pools", "GeckoTerminal trending pools (public no-key ranking substitute)", "AVE (when configured)", "GMGN trending (requires optional key; skipped by default)", "Binance Web3 Meme Rush (public new/finalizing/migrated launch boards)", "Binance Web3 5m Trending/Newest/Volume boards", "Binance Web3 5m Smart Money Inflow"],
        "launchpad_scanner_status": launchpad_scanner_status,
        "launchpad_discovered_by_source": launchpad_discovered_by_source,
        "launchpad_market_enrichment": launchpad_market_enrichment,
        "analyzed_tokens": len(results),
        "radar_summary": radar_summary,
        "supply_scarcity_watchlist": build_supply_scarcity_watchlist(results),
        "scan_audit": {"profiles_discovered": sum(discovered_by_chain.values()) + sum(gecko_discovered_by_chain.values()), "dexscreener_profiles_discovered": sum(discovered_by_chain.values()), "gecko_new_pools_discovered": sum(gecko_discovered_by_chain.values()), "tokens_analyzed": len(results), "provider_errors": len(errors), "provider_error_details": errors[:20], "security_checks_total": total_security_checks, "security_checks_by_provider": security_checks_by_provider, "security_check_errors": security_check_errors[:20], "recommendation_count": sum(int((part or {}).get("shortlist_count") or 0) for part in ({chain: build_decisions([x for x in homepage_whitelist_candidates(results) if x.get("chain") == chain]) for chain in ("solana", "bsc", "base", "ethereum")}).values())},
        "errors": errors,
        "methodology": "Separate Solana, BNB Chain, Base and Ethereum screening. DexScreener public market data plus optional AVE discovery and contract risk reports. Not an investment recommendation.",
        "community_link_audit": community_link_audit,
        "cross_token_wallet_watch": cross_token_wallet_watch,
        "cross_token_wallet_performance": cross_token_wallet_performance,
        "cross_token_association_graph": cross_token_association_graph,
        "results": results,
        "homepage_gate": {"eligible_count": len(homepage_whitelist_candidates(results)), "blocked_non_homepage_count": len(results) - len(homepage_whitelist_candidates(results)), "allowed_sources": ["AVE homepage", "GMGN homepage", "Binance Web3 homepage", "CoinWings homepage (only when explicit provenance exists)"], "coinwings_integration_available": any(x.get("coinwings_homepage_listed") is True or x.get("coinwings_homepage") is True or x.get("coinwings_homepage_boards") for x in results)},
        "decision_summary": {
            "summary": "推荐资格只来自 AVE、GMGN、Binance Web3、CoinWings 专业平台首页明确入选；新池、发射事件、DexScreener/Gecko 单独发现和单纯涨幅不能触发推荐。Binance Web3 首页未确认交易池的币只可观察，不可买入。",
            "status": "STRONG_CANDIDATES_AVAILABLE" if any(build_decisions([x for x in homepage_whitelist_candidates(results) if x.get("chain") == chain])["status"] == "STRONG_CANDIDATES_AVAILABLE" for chain in ("solana", "bsc", "base", "ethereum")) else "NO_STRONG_CANDIDATES",
            "by_chain": {chain: build_decisions([x for x in homepage_whitelist_candidates(results) if x.get("chain") == chain]) for chain in ("solana", "bsc", "base", "ethereum")},
            "top_candidates": [dict(candidate, chain=chain) for chain in ("solana", "bsc", "base", "ethereum") for candidate in build_decisions([x for x in homepage_whitelist_candidates(results) if x.get("chain") == chain])["top_candidates"]],
        },
        "historical_review": {"sample_count": 0, "average_forward_return_pct": None, "positive_rate_pct": None, "note": "尚无足够连续快照"},
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Solana + BNB Chain Meme Token Research Snapshot",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Source: {report['source']}",
        f"- Profiles discovered by chain: {report.get('discovered_profiles_by_chain', {})}",
        f"- Tokens analyzed: {report['analyzed_tokens']}",
        f"- Low-supply watchlist: {len(report.get('supply_scarcity_watchlist') or [])} (at or below 21 million token units; observation only)",
        f"- BNB launch scanner outcomes: Four.Meme={(report.get('launchpad_scanner_status') or {}).get('Four.Meme', 'not_reported')}; Genius.fun={(report.get('launchpad_scanner_status') or {}).get('Genius.fun', 'not_reported')}",
        f"- X public-feed watch: {(report.get('x_social_watch') or {}).get('status', 'not_configured')} (checked={(report.get('x_social_watch') or {}).get('feeds_checked', 0)}, exact-address matches={(report.get('x_social_watch') or {}).get('matched_mentions', 0)})",
        f"- Collection errors: {len(report['errors'])}",
        "",
        "> Research observations only. Scores are heuristic, not probabilities or buy/sell signals. Data may be delayed, incomplete or manipulated.",
        "",
        "| Chain | Token | Score | Liquidity USD | 24h volume USD | 24h change | Risk flags |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    x_watch = report.get("x_social_watch") or {}
    x_perf = report.get("x_post_performance") or {}
    lines.extend(["", "## X / KOL 公开推文观察", "",
                  f"- 监控状态：{x_watch.get('status', 'unknown')}；已检查账号源：{x_watch.get('feeds_checked', 0)}；精确合约匹配：{x_watch.get('matched_mentions', 0)}",
                  f"- 新币发行/看好/风险动态：匹配 {x_watch.get('public_signal_matches', 0)} 条；其中代号匹配 {x_watch.get('cashtag_signal_matches', 0)} 条；分类={x_watch.get('signal_counts', {})}；仅观察，不加推荐分",
                  f"- 明确发行帖合约线索：本轮新增入队 {((x_watch.get('launch_lead_queue') or {}).get('new_post_leads', 0))} 条；已追踪 {((x_watch.get('launch_lead_queue') or {}).get('tracked_tokens', 0))} 个；下轮最多回查 {((report.get('x_launch_lead_replay') or {}).get('loaded', 0))} 个；不把发帖时间当成代币创建时间",
                  f"- 账号名单：官方生态 {((x_watch.get('watchlist_groups') or {}).get('ecosystem_official', 0))} 个；公众人物 {((x_watch.get('watchlist_groups') or {}).get('public_figure', 0))} 个；链上研究 {((x_watch.get('watchlist_groups') or {}).get('onchain_research', 0))} 个；名单分类不等于 X 实时认证",
                  f"- 后续表现记录：{x_perf.get('tracked_posts_total', 0)} 条；本轮新增价格观察：{x_perf.get('new_price_observations', 0)} 条",
                  f"- 历史推文代币补查：本轮检查 {x_watch.get('followup_tokens_checked', 0)} 个已离开新币列表的代币；补到价格 {x_perf.get('followup_price_updates_applied', 0)} 个",
                  f"- 口径：{x_perf.get('baseline_note', '以首次观察价格为基准，不冒充发帖时价格。')}"])
    for account in (x_perf.get("account_performance") or [])[:10]:
        one_hour = (account.get("horizons") or {}).get("60m") or {}
        lines.append(f"- @{account.get('handle')}：历史匹配推文 {account.get('tracked_post_count')} 条；+1h 样本 {one_hour.get('sample_count')}；平均变化 {one_hour.get('average_return_pct')}%；正收益比例 {one_hour.get('positive_rate_pct')}%；{account.get('status')}")
    for item in report.get("results", []):
        for post in (item.get("x_post_performance") or [])[:3]:
            forward = post.get("forward_returns") or {}
            returns = "，".join(f"{k}:{v.get('return_pct')}%（观察于+{v.get('observed_after_baseline_minutes')}分钟）" for k, v in sorted(forward.items()))
            lines.append(f"- [{item.get('chain')}] {item.get('token_symbol')}: @{post.get('handle')} 发帖后首次观察延迟 {post.get('observation_delay_minutes')} 分钟；基准价={post.get('first_observed_price_usd')}；后续={returns or '尚无达到观察窗口的数据'}；{post.get('post_url')}")
    if not any(item.get("x_post_performance") for item in report.get("results", [])):
        lines.append("- 本轮没有可与候选合约精确匹配的推文，或尚无可用价格。")
    lines.extend(["", "## 发行后前5分钟买盘质量与撤退预警", "",
                  "只对可验证的池内 swap 方向进行判断；缺少卖出记录时标记卖压未知，不当作安全信号。"])
    for item in report.get("results", []):
        flow_quality = ((item.get("wallet_flow") or {}).get("flow_quality") or {})
        if not flow_quality:
            continue
        flags = "；".join(flow_quality.get("flags") or []) or "暂无明确异常标记"
        coverage = ((item.get("wallet_flow") or {}).get("observation_coverage") or {})
        lines.append(
            f"- [{item.get('chain')}] {item.get('token_symbol') or item.get('token_name')}: "
            f"{flow_quality.get('status', 'unknown')}；"
            f"买家1m/3m/5m={flow_quality.get('unique_buyers_1m')}/"
            f"{flow_quality.get('unique_buyers_3m')}/{flow_quality.get('unique_buyers_5m')}；"
            f"买卖数量比={flow_quality.get('buy_sell_amount_ratio_5m')}；"
            f"最大买家份额={flow_quality.get('top_buyer_token_share_5m_pct')}%；"
            f"成交原始行/有效行/去重后={coverage.get('source_rows_received', '未知')}/"
            f"{coverage.get('valid_swap_rows_before_dedup', '未知')}/"
            f"{coverage.get('unique_swap_rows_counted', '未知')}；"
            f"重复事件剔除={coverage.get('duplicate_swap_events_removed', '未知')}；"
            f"观测跨度={coverage.get('observed_trade_span_seconds', '未知')}秒；"
            f"提示：{flags}；成交覆盖说明：{coverage.get('coverage_note', '未知')}"
        )
    if not any((item.get("wallet_flow") or {}).get("flow_quality") for item in report.get("results", [])):
        lines.append("- 本轮没有可用的早期钱包成交质量数据。")
    lines.extend(["", "## 早期买家后续卖出观察（按返回的池内 swap）", "",
                  "只统计明确标记的同地址 sell swap。返回记录未见卖出不代表钱包仍持有；接口可能截断或漏单。"])
    followup_pool_count = 0
    for item in report.get("results", []):
        behavior = ((item.get("wallet_flow") or {}).get("wallet_behavior") or {})
        wallet_rows = behavior.get("early_buyer_sell_followup_windows") or []
        if not wallet_rows:
            continue
        followup_pool_count += 1
        horizon_summaries = []
        for horizon in ("5m", "15m", "1h", "6h"):
            statuses = [
                ((wallet.get("horizons") or {}).get(horizon) or {}).get("status")
                for wallet in wallet_rows if isinstance(wallet, dict)
            ]
            sell_count = sum(status == "sell_observed" for status in statuses)
            no_sell_count = sum(status == "no_sell_observed_in_returned_feed" for status in statuses)
            awaiting_count = sum(status == "awaiting_window" for status in statuses)
            horizon_summaries.append(
                f"{horizon}:明确卖出{sell_count}/返回记录未见卖出{no_sell_count}/窗口未覆盖{awaiting_count}"
            )
        lines.append(
            f"- [{item.get('chain')}] {item.get('token_symbol') or item.get('token_name')}: "
            f"早期买家{len(wallet_rows)}个；" + "；".join(horizon_summaries)
        )
    if followup_pool_count == 0:
        lines.append("- 本轮没有可用的早期买家后续卖出跟踪记录。")
    lines.append("")
    radar = report.get("radar_summary") or {}
    stage_counts = radar.get("by_stage") or {}
    lines.extend(["", "## 新币雷达分层（收录不等于推荐）", "",
                  f"- 本轮发现并分析：{radar.get('discovered_total', report.get('analyzed_tokens', 0))} 个",
                  f"- 刚发现（0–30分钟）：{stage_counts.get('NEW_TOKEN_RADAR', 0)} 个",
                  f"- 早期活跃（30分钟–2小时）：{stage_counts.get('EARLY_ACTIVE', 0)} 个",
                  f"- 早期观察、数据不足：{stage_counts.get('WATCH_NEEDS_DATA', 0)} 个",
                  f"- 观察区（2–6小时）：{stage_counts.get('WATCH_ONLY', 0)} 个",
                  f"- 已过早期推荐时段（6–24小时）：{stage_counts.get('OUT_OF_RECOMMENDATION', 0)} 个",
                  f"- 超过24小时：{stage_counts.get('OUT_OF_WINDOW', 0)} 个",
                  f"- 池龄未核实：{stage_counts.get('DATA_PENDING', 0)} 个",
                  f"- 说明：{radar.get('note', '新币先观察，风险筛选通过后才进入重点研究。')}", ""])
    audit = report.get("scan_audit") or {}
    lines.extend(["", "## 本轮扫描诊断", "",
                  f"- 数据源发现资料数：{audit.get('profiles_discovered', 0)}",
                  f"- 实际分析代币数：{audit.get('tokens_analyzed', 0)}",
                  f"- 本轮重点研究候选：{audit.get('recommendation_count', 0)}",
                  f"- 数据源错误数：{audit.get('provider_errors', 0)}",
                  f"- 独立安全检查次数：{audit.get('security_checks_total', 0)}；分来源：{audit.get('security_checks_by_provider', {})}",
                  "- 若候选为0，请查看每条链的拦截原因，不能把未知安全状态当作通过。", ""])
    rotation = report.get("security_rotation_audit") or {}
    lines.extend([
        "## 安全轮转覆盖审计",
        "",
        f"- 本轮安全预检目标：{rotation.get('selected_total', 0)} 个",
        f"- 池龄未知且符合近期/多源条件：{rotation.get('unknown_pool_age_eligible_total', 0)} 个；实际入选：{rotation.get('unknown_pool_age_selected_total', 0)} 个；本轮预算暂缓：{rotation.get('unknown_pool_age_deferred_total', 0)} 个",
        f"- 说明：{rotation.get('note', '池龄未知不等于新池，也不等于安全通过。')}",
        "",
    ])
    for chain, detail in (rotation.get("by_chain") or {}).items():
        lines.append(
            f"### {chain.upper()} 安全轮转：未知池龄符合条件 {detail.get('unknown_pool_age_eligible_count', 0)}；入选 {detail.get('unknown_pool_age_selected_count', 0)}；暂缓 {detail.get('unknown_pool_age_deferred_count', 0)}"
        )
        for candidate in (detail.get("selected") or []):
            providers = ", ".join(
                f"{name}:{value.get('status')}({'complete' if value.get('complete') else 'partial'})"
                for name, value in (candidate.get("provider_results") or {}).items()
            ) or "尚无提供方结果"
            lines.append(
                f"- [{candidate.get('lane')}] {candidate.get('token_symbol') or candidate.get('token_name')}: {candidate.get('token_address')}；token_age={candidate.get('token_age_hours', '未知')}h；AVE_listing_age={candidate.get('ave_listing_age_hours', '未知')}h；pool_age={candidate.get('pool_age_hours', '未知')}h；sources={','.join(candidate.get('sources') or [])}；安全结果={providers}"
            )
        lines.append("")
    for chain, summary in (report.get("decision_summary", {}).get("by_chain") or {}).items():
        diag = summary.get("diagnostics") or {}
        lines.extend([
            f"### {chain.upper()} 推荐拦截诊断",
            f"- 分析 {diag.get('analyzed_count', 0)}；已检查安全 {diag.get('security_checked_count', 0)}；安全数据不完整 {diag.get('security_incomplete_count', 0)}；未检查 {diag.get('security_not_checked_count', 0)}",
            f"- 有短线数据 {diag.get('short_window_data_count', 0)}；短线买盘达标 {diag.get('short_window_positive_count', 0)}；多源交叉 {diag.get('multi_source_count', 0)}；池龄未知 {diag.get('unknown_pool_age_count', 0)}",
            "- 最常见拦截原因：" + ("；".join(f"{item.get('reason')}（{item.get('count')}）" for item in diag.get("top_blockers", [])[:6]) or "暂无"),
            "",
        ])
    recommendation_followup = report.get("recommendation_followup") or {}
    lines.extend(["", "## 已推荐代币逐轮回验（先复查旧推荐，再发新推荐）", "",
                  f"- 正在跟踪：{recommendation_followup.get('active_count', 0)} 个；本轮复查：{recommendation_followup.get('checked_count', 0)} 个；新建推荐基准：{recommendation_followup.get('newly_tracked_count', 0)} 个",
                  "- 涨跌倍数以首次推荐时记录的价格为基准；最高倍数和最大回撤分别计算。缺失价格/流动性不会伪装成零。",
                  "- “疑似跑路/崩盘”只是价格或流动性异常预警，不是链上定论；必须结合池子、交易和权限证据人工核实。"])
    for item in (recommendation_followup.get("records") or [])[:30]:
        lines.append(
            f"- [{item.get('chain')}] ${item.get('token_symbol') or '未知'} {item.get('token_address')}: "
            f"状态={item.get('status')}；推荐基准价={item.get('entry_price_usd', '未知')}；"
            f"当前价={item.get('current_price_usd', '未知')}；当前倍数={item.get('current_multiple', '未知')}x；"
            f"最高={item.get('max_multiple', '未知')}x；最大回撤={item.get('max_drawdown_pct', '未知')}%；"
            f"流动性变化={item.get('liquidity_change_pct', '未知')}%；"
            f"安全复核={item.get('security_review_status', '尚无有效安全基线')}；"
            f"上次安全复核时间={(item.get('security_review') or {}).get('checked_at', '未知')}；"
            f"安全变化={'；'.join(item.get('security_alert_reasons') or []) or '暂无'}；"
            f"复查时间={item.get('last_checked_at', '未知')}"
        )
    for error in recommendation_followup.get("lookup_errors", [])[:10]:
        lines.append(f"- 回验数据不可用：{error}")
    lines.append("")
    rechecks = report.get("candidate_rechecks") or {}
    lines.extend(["", "## 候选币持续复查（同链同合约历史比较）", "",
                  f"- 本轮复查：{rechecks.get('checked_count', 0)} 个；首次观察：{rechecks.get('first_observation_count', 0)} 个；风险升级：{rechecks.get('risk_escalation_count', 0)} 个",
                  f"- 说明：{rechecks.get('note', '尚无数据')}"])
    for review in (rechecks.get("risk_escalations") or [])[:20]:
        lines.append(
            f"- ⚠️ {review.get('chain')}:{str(review.get('token_address') or '')[:10]}…："
            + "；".join(review.get("signals") or [])
            + f"；流动性变化={review.get('liquidity_delta_pct', '未知')}%；买卖笔数比变化={review.get('buy_pressure_delta_pct', '未知')}%"
            + f"；买卖笔数基线={review.get('buy_pressure_baseline_timestamp') or '未评估'}"
            + f"；比较范围={review.get('buy_pressure_comparison_scope', '未知')}"
        )
    lines.append("")
    flow = report.get("wallet_flow_tracking") or {}
    lines.extend(["", "## 早期钱包成交追踪（只读观察）", "",
                  f"- 符合追踪条件的交易池：{flow.get('eligible_pool_trade_feeds', '未知')} 个",
                  f"- 实际请求/成功/失败：{flow.get('pool_trade_feeds_requested', '未知')}/{flow.get('pool_trade_feeds_successful', flow.get('pool_trade_feeds_checked', '未知'))}/{flow.get('pool_trade_feeds_failed', '未知')} 个",
                  f"- 因请求预算跳过：{flow.get('pool_trade_feeds_skipped_by_request_budget', '未知')} 个；因429限流跳过：{flow.get('pool_trade_feeds_skipped_after_rate_limit', 0)} 个",
                  f"- 本轮状态：{flow.get('status', 'unknown')}；发现可验证买家钱包的交易池：{flow.get('pools_with_verified_buy_wallets', 0)} 个",
                  f"- 成交覆盖证明：{flow.get('coverage_attestation_status', 'unknown')}；近期样本不等于完整窗口。",
                  f"- 数据源错误：{flow.get('provider_errors', 0)}",
                  f"- Solana直接资金追查：{flow.get('funding_wallets_checked', 0)} / {flow.get('funding_wallet_lookup_cap', 10)} 个钱包",
                  f"- 资金来源查询状态：{(flow.get('funding_wallet_diagnostics') or {}).get('status', 'unknown')}；签名页触顶：{(flow.get('funding_wallet_diagnostics') or {}).get('truncated_signature_pages', 0)}；RPC失败：{(flow.get('funding_wallet_diagnostics') or {}).get('signature_lookup_failures', 0) + (flow.get('funding_wallet_diagnostics') or {}).get('transaction_lookup_failures', 0)}",
                  f"- 已核实直接转账边：{(flow.get('funding_wallet_diagnostics') or {}).get('inbound_transfer_edges', 0)}；覆盖声明：{(flow.get('funding_wallet_diagnostics') or {}).get('coverage_status', 'unknown')}",
                  f"- 交易查询：{(flow.get('funding_wallet_diagnostics') or {}).get('transactions_requested', 0)}次；无效签名行：{(flow.get('funding_wallet_diagnostics') or {}).get('invalid_signature_rows', 0)}；无效响应：{(flow.get('funding_wallet_diagnostics') or {}).get('invalid_transaction_responses', 0)}",
                  f"- 说明：{flow.get('note', '尚未执行')}",
                  "- 前三观察区块的买家只表示较早出现，不等于恶意狙击；创建者关联钱包必须有明确原生币转账证据。", ""])
    cross_wallet = report.get("cross_token_wallet_watch") or {}
    lines.extend(["", "## 跨新币重复早期买家观察", "",
                  f"- 本轮前5分钟买家地址：{cross_wallet.get('current_early_buyer_wallets', 0)} 个",
                  f"- 新增钱包观察记录：{cross_wallet.get('new_wallet_observations', 0)} 条",
                  f"- 曾在至少两个不同新币早期出现的钱包：{cross_wallet.get('repeat_wallet_count', 0)} 个",
                  f"- 历史记录保留：{cross_wallet.get('history_rows_retained', 0)} / {cross_wallet.get('history_limit', 0)} 条",
                  f"- 说明：{cross_wallet.get('note', '尚无可用观察数据')}", ""])
    for wallet in (cross_wallet.get("repeat_wallets") or [])[:20]:
        launches = ", ".join(f"{x.get('chain')}:{str(x.get('token_address') or '')[:8]}…" for x in wallet.get("launches", []))
        lines.append(f"- 重复钱包 {wallet.get('wallet_address')}：出现于 {wallet.get('distinct_launch_count')} 个新币；{launches}")
    lines.append("")
    association = report.get("cross_token_association_graph") or {}
    lines.extend(["", "## 跨新币钱包资金关联图谱", "",
                  f"- 可验证共同直接资金来源簇：{association.get('cluster_count', 0)} 个",
                  f"- 同一新币早期买家共同资金组：{association.get('same_token_group_count', 0)} 个",
                  f"- 状态：{association.get('status', 'unknown')}",
                  f"- 证据边界：{association.get('note', '暂无')}", ""])
    for cluster in (association.get("direct_funder_clusters") or [])[:20]:
        lines.append(f"- 资金来源 {cluster.get('funder_wallet')} → {cluster.get('recipient_wallet_count')} 个早期买家（{cluster.get('chain')}）：{', '.join(cluster.get('recipient_wallets') or [])}")
    lines.append("")
    performance = report.get("cross_token_wallet_performance") or {}
    lines.extend(["", "## 早期买家钱包历史表现（固定期限观察）", "",
                  f"- 有后续价格数据的钱包：{performance.get('wallets_with_horizon_data', 0)} 个",
                  f"- 本轮新增固定期限匹配：{performance.get('matched_updates', 0)} 条",
                  f"- 状态：{performance.get('status', 'unknown')}",
                  f"- 说明：{performance.get('note', '尚无后续价格数据')}", ""])
    for wallet, horizons in list((performance.get("wallet_samples") or {}).items())[:20]:
        details = []
        if not isinstance(horizons, dict):
            # Older checkpoints may contain a pre-rendered text summary instead
            # of the current per-horizon mapping. Keep it visible, but never
            # assume untrusted persisted state is a dictionary.
            details.append(f"历史摘要：{str(horizons)[:240]}")
        else:
            # Current persisted rows wrap per-horizon metrics with wallet
            # metadata; older rows may store the horizon map directly.
            if isinstance(horizons.get("horizons"), dict):
                horizons = horizons["horizons"]
            for label, stats in horizons.items():
                if not isinstance(stats, dict):
                    details.append(f"{label}：历史摘要 {str(stats)[:160]}")
                    continue
                details.append(
                    f"{label}:样本{stats.get('sample_count')}、均值{stats.get('average_token_return_pct')}%、"
                    f"正收益占比{stats.get('positive_rate_pct')}%、{stats.get('evidence_grade')}"
                )
        lines.append(f"- {wallet}：{'；'.join(details)}")
    lines.append("")
    gmgn = report.get("gmgn") or {}
    lines.extend(["", "## GMGN 独立热度交叉观察（只读）", "",
                  f"- 状态：{gmgn.get('status', 'unknown')}",
                  f"- 各链榜单收录：{gmgn.get('queried_by_chain', {})}",
                  f"- 与本轮候选匹配：{gmgn.get('matched_tokens', 0)} 个",
                  f"- 首页榜独立发现并通过交易池核对：{(gmgn.get('discovery') or {}).get('new_market_confirmed', 0)} 个",
                  f"- 未找到精确交易池：{(gmgn.get('discovery') or {}).get('no_exact_market_pair', 0)} 个（不进入推荐）",
                  f"- 说明：{gmgn.get('note', '未连接')}", ""])
    public_wallet_watch = report.get("public_wallet_watch") or {}
    lines.extend(["", "## 自定义公开钱包观察（只读）", "",
                  f"- 状态：{public_wallet_watch.get('status', 'unknown')}",
                  f"- 已配置地址：{public_wallet_watch.get('wallet_count', 0)} 个；本轮实际查询：{public_wallet_watch.get('monitored_count', 0)} 个",
                  f"- 成功读取：{public_wallet_watch.get('observed_count', 0)} 个；不可用：{len(public_wallet_watch.get('errors') or [])} 个",
                  f"- 候选币与名单钱包持仓匹配：{public_wallet_watch.get('candidate_overlap_count', 0)} 条",
                  f"- 角色归属：名单必须区分交易所热/冷钱包、客户充值地址、基金/风投、做市商、项目方等；未核实身份保持 unknown",
                  f"- 说明：{public_wallet_watch.get('note', '暂无')}", ""])
    for match in (public_wallet_watch.get("candidate_token_holding_overlaps") or [])[:30]:
        lines.append(f"- [{match.get('chain')}] {match.get('token_symbol') or match.get('token_address')}: 钱包 {match.get('wallet_label')} / {match.get('wallet_address')} 持有；类别={match.get('entity_type')}；角色={match.get('wallet_role')}；归属置信={match.get('attribution_confidence')}；来源={match.get('source_name') or '未提供'}；仅为持仓快照，不是本轮新买入证据")
    lines.append("")
    wallet_watch = report.get("wallet_watch") or {}
    lines.extend(["", "## 智能钱包观察", "",
                  f"- 状态：{wallet_watch.get('status', 'unknown')}",
                  f"- 来源：{wallet_watch.get('source', '未连接')}",
                  f"- 本轮观察钱包：{wallet_watch.get('wallet_count', 0)}",
                  f"- 与上一轮重复出现：{(report.get('wallet_watch_history') or {}).get('repeated_wallets', 0)}",
                  f"- 说明：{wallet_watch.get('note', '暂无')}", ""])
    decisions = report.get("decision_summary", {})
    lines.extend(["", "## 本轮早期新币筛选结论", "", decisions.get("summary", "暂无结论"), ""])
    near_misses = decisions.get("near_misses") or []
    if near_misses:
        lines.extend(["", "## 最接近门槛但未通过的观察对象（不是推荐）", "",
                      "以下只用于解释本轮为什么没有金狗候选；不会进入推荐榜或候选推送。", ""])
        for item in near_misses:
            blockers = "；".join(str(x) for x in (item.get("blockers") or [])[:5]) or "暂无明确阻断项"
            lines.append(
                f"- [{item.get('chain')}] {item.get('token_symbol')}：评分 {item.get('gem_score')}；"
                f"池龄 {item.get('pool_age_hours')} 小时；流动性 USD {item.get('liquidity_usd')}；"
                f"安全完整={item.get('security_complete')}；未通过原因：{blockers}"
            )
        lines.append("")
    supply_watchlist = report.get("supply_scarcity_watchlist") or []
    if supply_watchlist:
        lines.extend(["", "## 低供应量观察名单（仅观察，不自动买入）"])
        for item in supply_watchlist:
            lines.append(
                f"- [{item.get('chain')}] {item.get('token_symbol') or '未知'}：总量 {item.get('total_supply')}；"
                f"流通量 {item.get('circulating_supply', '未知')}；流通比例 {item.get('circulating_supply_pct', '未知')}%；"
                f"增发权限={item.get('supply_mintable', '未知')}；市值={item.get('market_cap_usd', '未知')}；"
                f"FDV={item.get('fdv_usd', '未知')}；合约={item.get('token_address')}"
            )
        lines.append("说明：2,100万枚仅作数量级筛查参考；供应单位不可跨项目直接比较，低供应量本身不构成买入理由。")
    lines.append("")
    for candidate in decisions.get("top_candidates", []):
        mention_quality = candidate.get("x_mention_quality") if isinstance(candidate.get("x_mention_quality"), dict) else {}
        mention_count = candidate.get("x_mention_count")
        mention_count_label = "未知" if mention_count is None else str(mention_count)
        mention_source_status = mention_quality.get("source_status") or "unknown"
        lines.extend([
            f"### [{candidate.get('chain', 'solana')}] {candidate.get('token_symbol')}（{candidate.get('token_name')}）",
            f"- 合约地址：{candidate.get('token_address')}",
            f"- 池龄：{candidate.get('pool_age_hours')} 小时；流动性：{candidate.get('liquidity_usd')} 美元；24小时成交量：{candidate.get('volume_24h_usd')} 美元",
            f"- 发行量观察：总量={candidate.get('ave_total_supply', candidate.get('total_supply', '未知'))}；流通量={candidate.get('ave_circulating_supply', candidate.get('circulating_supply', '未知'))}；流通比例={candidate.get('ave_circulating_supply_pct', candidate.get('circulating_supply_pct', '未知'))}%；增发标记={candidate.get('ave_supply_mintable', candidate.get('supply_mintable', '未知'))}；稀缺参考={candidate.get('ave_supply_scarcity_band', candidate.get('supply_scarcity_band', '未知'))}（仅观察，不单独触发买入）",
            f"- 结论：{candidate.get('decision')}；研究信号分：{candidate.get('gem_score', '暂无')}/100",
            f"- 流动性变化：总变化 {((candidate.get('wallet_flow') or {}).get('liquidity_change_pct', '数据不足'))}%；最近区间 {((candidate.get('wallet_flow') or {}).get('liquidity_last_interval_change_pct', '数据不足'))}% / {((candidate.get('wallet_flow') or {}).get('liquidity_last_interval_minutes', '未知'))}分钟；快速下降警报={((candidate.get('wallet_flow') or {}).get('rapid_liquidity_drop', False))}",
            f"- 钱包级早期买卖：{(candidate.get('wallet_flow') or {}).get('status', '暂无数据')}；5分钟买家/卖家：{((candidate.get('wallet_flow') or {}).get('windows') or {}).get('5m', {}).get('independent_buyers', '未知')}/{((candidate.get('wallet_flow') or {}).get('windows') or {}).get('5m', {}).get('independent_sellers', '未知')}；净买入代币量：{((candidate.get('wallet_flow') or {}).get('windows') or {}).get('5m', {}).get('net_buy_token_amount', '未知')}",
            f"- 5分钟买卖笔数：{((candidate.get('wallet_flow') or {}).get('windows') or {}).get('5m', {}).get('buy_transactions', '未知')}/{((candidate.get('wallet_flow') or {}).get('windows') or {}).get('5m', {}).get('sell_transactions', '未知')}；买卖量比：{((candidate.get('wallet_flow') or {}).get('windows') or {}).get('5m', {}).get('buy_sell_amount_ratio', '未知')}；来源：{candidate.get('wallet_flow_source', '未知')}",
            f"- 买家质量：5分钟重复买家 {((candidate.get('wallet_flow') or {}).get('windows') or {}).get('5m', {}).get('repeat_buyers', '未知')} 个；重复买家率 {((candidate.get('wallet_flow') or {}).get('windows') or {}).get('5m', {}).get('repeat_buyer_rate_pct', '未知')}%；前5分钟买家中重复买入 {((candidate.get('wallet_flow') or {}).get('wallet_behavior') or {}).get('early_buyer_repeat_buyer_count', '未知')} 个；卖出后再买的钱包 {len(((candidate.get('wallet_flow') or {}).get('wallet_behavior') or {}).get('early_buyer_rebuy_after_sell_wallets') or [])} 个。未观察到卖出不代表仍持有。",
            f"- 早期买家后续卖出：{((candidate.get('wallet_flow') or {}).get('wallet_behavior') or {}).get('early_buyers_with_later_observed_sells', '未知')} / {((candidate.get('wallet_flow') or {}).get('wallet_behavior') or {}).get('early_buyer_wallets_in_first_5m', '未知')} 个早期买家；创建者卖出：{((candidate.get('wallet_flow') or {}).get('wallet_behavior') or {}).get('creator_sell_status', '未知')}，数量 {((candidate.get('wallet_flow') or {}).get('wallet_behavior') or {}).get('creator_sell_token_amount', '未知')}",
            f"- 钱包卖压风险：{(candidate.get('wallet_risk') or {}).get('level', '未知')}；早期买家卖出比例={(candidate.get('wallet_risk') or {}).get('early_buyer_sell_ratio_pct', '未知')}%；近5分钟净卖压={(candidate.get('wallet_risk') or {}).get('net_sell_pressure_5m', '未知')}；信号={'；'.join((candidate.get('wallet_risk') or {}).get('signals') or []) or '暂无已验证风险信号'}",
            f"- 资金来源关联：{(candidate.get('wallet_flow') or {}).get('wallet_behavior', {}).get('funding_link_status', '未知')}；创建者注资后又卖出的早期买家={(candidate.get('wallet_risk') or {}).get('creator_funded_early_buyers_that_sold', 0)}个；共同资金来源卖出簇={len((candidate.get('wallet_risk') or {}).get('shared_funder_early_seller_clusters') or {})}个",
            f"- 短线买盘：{candidate.get('short_window_signal', {}).get('window', '暂无')}；买入占比：{candidate.get('short_window_signal', {}).get('buy_pressure_pct', '暂无')}%；独立买家：{candidate.get('short_window_signal', {}).get('buyers', '暂无')}",
            f"- 入选理由：{'；'.join(candidate.get('reasons') or [])}",
            f"- 风险/反对理由：{'；'.join(candidate.get('objections') or [])}",
            f"- 安全来源：{candidate.get('security_provider') or '未知'}；状态：{candidate.get('security_status')}；完整检查={candidate.get('security_complete', False)}",
            f"- 创建者持仓：{candidate.get('ave_creator_percent', '未知')}%；前10持有人集中度：{candidate.get('ave_top10_holder_percent', '未知')}%；持有人记录：{candidate.get('ave_holder_rows_checked', 0)}条",
            f"- 合约权限检查：{candidate.get('ave_permissions') or '未知'}；缺失字段：{'、'.join(candidate.get('ave_security_missing_fields') or []) or '无'}",
            f"- Solana权限：Mint Authority={candidate.get('rugcheck_mint_authority') or '已撤销/未返回'}；Freeze Authority={candidate.get('rugcheck_freeze_authority') or '已撤销/未返回'}；Metadata可修改={candidate.get('rugcheck_metadata_mutable', '未知')}；RugCheck LP锁仓={candidate.get('rugcheck_lp_locked_pct', '未知')}%",
            f"- 多源安全状态：{candidate.get('security_provider_results') or '未知'}；风险信号：{'；'.join(candidate.get('ave_risk_flags') or []) or '未观察到已知风险标记（不代表安全）'}",
            f"- LP锁仓证据（GoPlus）：{(candidate.get('goplus_lp_holder_analysis') or {}).get('locked_lp_share_pct', '未知')}%；可识别LP持有人 {(candidate.get('goplus_lp_holder_analysis') or {}).get('lock_coverage_rows', 0)}/{(candidate.get('goplus_lp_holder_analysis') or {}).get('rows', 0)} 条；说明：{(candidate.get('goplus_lp_holder_analysis') or {}).get('note', '未提供LP持有人明细')}",
            f"- 社交资料：{candidate.get('social_status')}；X：{candidate.get('x_url') or '未提供'}；Telegram：{candidate.get('telegram_url') or '未提供'}；官网：{candidate.get('website_url') or '未提供'}",
            f"- X 监控提及：{mention_count_label} 个监控账号按完整合约地址提及；来源状态={mention_source_status}；账号={', '.join(candidate.get('x_mention_accounts') or []) or '暂无'}；状态={candidate.get('x_mention_status', '未查询')}；仅观察，不加推荐分",
            f"- 官方/公众人物动态：{candidate.get('x_public_signal_count', '未知')} 条；账号={', '.join(candidate.get('x_public_signal_accounts') or []) or '暂无'}；状态={candidate.get('x_public_signal_status', '未查询')}；必须核验原帖与账号身份，不改变买入门槛",
            f"- 发行帖早期线索：{('@' + str(candidate.get('social_signal_handle')) + '｜' + str(candidate.get('social_signal_source_role') or '观察名单账号')) if candidate.get('social_signal_handle') else '暂无'}；原帖={candidate.get('social_signal_post_url') or '暂无'}；匹配={candidate.get('social_signal_match_confidence') or '暂无'}；{candidate.get('social_signal_creation_time_note') or '未发现可回查的明确发行帖合约线索'}",
            f"- X粉丝数：{candidate.get('x_followers_status')}；创建者历史：{candidate.get('creator_history_status')}；历史摘要：{candidate.get('creator_history') or '未知'}",
            f"- 推广/社区：Boost={candidate.get('dexscreener_boosted', False)}；社区接管={candidate.get('community_takeover', False)}；备注：{'；'.join(candidate.get('research_notes') or []) or '暂无'}",
            f"- GMGN 5分钟热度：上榜={candidate.get('gmgn_trending', False)}；排名={candidate.get('gmgn_rank', '未知')}；Smart Degen={candidate.get('gmgn_smart_degen_count', '未知')}；KOL={candidate.get('gmgn_renowned_count', '未知')}",
            f"- GMGN 安全复核：{candidate.get('gmgn_diligence_status', '未查询')}；Honeypot={candidate.get('gmgn_is_honeypot', '未知')}；Rug比例={candidate.get('gmgn_rug_ratio', '未知')}；Top10={candidate.get('gmgn_top10_holder_rate', '未知')}；Dev团队持仓={candidate.get('gmgn_dev_team_hold_rate', '未知')}；内幕占比={candidate.get('gmgn_insider_rate', '未知')}；Bundler占比={candidate.get('gmgn_bundler_rate', '未知')}",
            f"- GMGN 创建者：{candidate.get('gmgn_creator_address', '未知')}；持仓状态={candidate.get('gmgn_creator_token_status', '未知')}；缺失字段={'、'.join(candidate.get('gmgn_diligence_missing_fields') or []) or '无'}",
        ])
    for item in report["results"][:25]:
        flags = "；".join(item["risk_flags"]) or "未触发规则标记"
        liquidity_label = f"{_number(item.get('liquidity_usd')):,.0f}" if item.get("liquidity_usd") is not None else "未知"
        volume_label = f"{_number(item.get('volume_24h_usd')):,.0f}" if item.get("volume_24h_usd") is not None else "未知"
        price_change = item.get("price_change_24h_pct")
        price_label = f"{_number(price_change):.1f}%" if price_change is not None else "未知"
        lines.append(
            f"| {item['chain']} | {item['token_symbol']} ({item['token_name']}) | {item['research_score']} | "
            f"{liquidity_label} | {volume_label} | {price_label} | {flags} |"
        )
    tracker = report.get("golden_tracker") or {}
    lines.extend(["", "## 1小时 / 6小时 / 24小时前瞻表现（按链分开）", "",
                  "以下统计以首次观测时间为起点，记录达到时长后的首个快照；不是可成交收益或未来预测。", ""])
    for chain, chain_data in (tracker.get("forward_performance_by_chain") or {}).items():
        lines.append(f"### {chain.upper()}（样本 {chain_data.get('cohort_count', 0)}；已复查 {chain_data.get('observed_count', 0)}）")
        for horizon, stats in (chain_data.get("forward_performance") or {}).items():
            avg = stats.get("average_return_pct")
            med = stats.get("median_return_pct")
            rate = stats.get("positive_rate_pct")
            lines.append(f"- {horizon}：样本 {stats.get('sample_count', 0)}；平均 {avg if avg is not None else '待积累'}%；中位数 {med if med is not None else '待积累'}%；上涨样本 {rate if rate is not None else '待积累'}%")
        lines.append("")
    review = report.get("historical_review", {})
    lines.extend(["", "## Historical forward review", "", f"- Valid forward samples: {review.get('sample_count', 0)}", f"- Raw matched samples: {review.get('raw_sample_count', review.get('sample_count', 0))}", f"- Extreme jumps excluded (>10000%): {review.get('excluded_extreme_count', 0)}", f"- Average next-snapshot price change (filtered): {review.get('average_forward_return_pct')}", f"- Median next-snapshot price change: {review.get('median_forward_return_pct')}", f"- Positive sample rate (filtered): {review.get('positive_rate_pct')}", f"- Note: {review.get('note', '尚无足够连续快照')}"])
    if not report["results"]:
        lines.append("| 暂无可用数据 | - | - | - | - | 请检查数据源或稍后重试 |")
    if report["errors"]:
        lines.extend(["", "## Collection errors"])
        lines.extend([f"- {error}" for error in report["errors"][:20]])
    team = report.get("team_review") or {}
    lines.extend(["", "## 多角色研究团队复核", "",
                  f"- 工作模式：{team.get('mode', '未运行')}",
                  f"- 本轮执行角色：{team.get('roles_total', 0)} 个",
                  f"- 完成候选复核：{team.get('candidates_reviewed', 0)} 个",
                  f"- 重点观察候选：{team.get('shortlist_count', 0)} 个",
                  f"- 钱包监控状态：{team.get('wallet_monitor_status', '未知')}",
                  f"- 回测可匹配样本：{team.get('historical_sample_count', 0)}",
                  f"- 团队结论：{team.get('team_conclusion', '暂无')}", ""])
    for role in team.get("roles_run", []):
        lines.append(f"- 已执行：{role}")
    for review_item in team.get("candidate_reviews", []):
        lines.extend(["", f"### 岗位复核：[{review_item.get('chain', 'unknown')}] {review_item.get('token_symbol') or 'Unknown'}",
                      f"- 合约：{review_item.get('token_address') or '未知'}",
                      f"- 当前结论：{review_item.get('decision') or '暂不推荐'}"])
        for note in review_item.get("role_reviews", []):
            lines.append(f"- **{note.get('role')}｜{note.get('status')}**：{note.get('evidence')}")
        for blocker in review_item.get("blockers", []):
            lines.append(f"- 阻断项：{blocker}")
    for limitation in team.get("limitations", []):
        lines.append(f"- 限制：{limitation}")
    ai_review = report.get("ai_adversarial_review") or {}
    ai_providers = ai_review.get("providers") or {}
    lines.extend([
        "",
        "## 外部 AI 反方复核（只作风险提示）",
        "",
        f"- 总状态：{ai_review.get('status', '未运行')}",
        f"- 本轮复核候选：{ai_review.get('reviewed_candidate_count', 0)} 个",
        "- 服务状态：" + "；".join(f"{name}={item.get('status', 'unknown')}" for name, item in ai_providers.items()),
        "- 决策影响：无；AI 不能提高评分、改变推荐名单或绕过安全门槛。",
        "",
    ])
    for item in (ai_review.get("candidate_summaries") or [])[:10]:
        lines.append(
            f"- [{item.get('chain')}] {str(item.get('token_address') or '')[:12]}…："
            f"AI 阻断意见 {item.get('block_count', 0)}；谨慎意见 {item.get('caution_count', 0)}"
        )
    lines.extend(["", "## Important limitations", "",
                  "- Social links are self-declared metadata; they do not prove account authenticity, active followers or genuine community engagement.",
                  "- X official API is not connected. Optional X RSS mirrors are administrator-configured; feeds may be delayed, incomplete or unavailable.",
                  "- X mention matching requires the exact contract address. Ticker-only posts are ignored; mentions never increase recommendation scores.",
                  "- X account identity, paid promotion, wallet ownership and post authenticity still require independent verification.",
                  "- X follower counts and creator prior-launch history are not yet connected; these fields remain explicitly unknown rather than guessed.",
                  "- DexScreener boosts may represent paid promotion and are never treated as organic demand.",
                  "- This snapshot does not verify token program authorities, mint/freeze permissions, holder concentration, honeypot behavior or social-account authenticity.",
                  "- A high score does not mean a token is safe or likely to rise.",
                  "- No wallet connection, private key, signing or trading is implemented.",
                  ""])
    return "\n".join(lines)


def main() -> int:
    limit = int(os.getenv("TOKEN_LIMIT", "30"))
    limit = max(1, min(limit, 50))
    output = Path(os.getenv("REPORT_DIR", "reports"))
    output.mkdir(parents=True, exist_ok=True)
    report = run_research(limit)
    history_path = output.parent / "data" / "snapshots.jsonl"
    report["creator_history_review"] = analyze_creator_history(report.get("results", []), history_path)
    # Apply creator-history hard blocks before recommendation alerts and persistence.
    creator_history_blocked = sum(1 for item in report.get("results", []) if item.get("creator_history_hard_block") is True)
    homepage_results = homepage_whitelist_candidates(report.get("results", []))
    report["homepage_gate"] = {
        "eligible_count": len(homepage_results),
        "blocked_non_homepage_count": len(report.get("results", [])) - len(homepage_results),
        "allowed_sources": ["AVE homepage", "GMGN homepage", "Binance Web3 homepage", "CoinWings homepage (only when explicit provenance exists)"],
        "coinwings_integration_available": any(
            item.get("coinwings_homepage_listed") is True
            or item.get("coinwings_homepage") is True
            or bool(item.get("coinwings_homepage_boards"))
            for item in report.get("results", [])
        ),
    }
    by_chain = {
        chain: build_decisions([item for item in homepage_results if item.get("chain") == chain])
        for chain in ("solana", "bsc", "base", "ethereum")
    }
    top_candidates = [
        dict(candidate, chain=chain)
        for chain, decision in by_chain.items()
        for candidate in decision.get("top_candidates", [])
    ]
    report["decision_summary"] = {
        "summary": "只允许 AVE/GMGN/CoinWings 首页明确入选的币进入推荐决策；创建者历史、安全、流动性和钱包风险仍执行硬拦截。",
        "status": "STRONG_CANDIDATES_AVAILABLE" if top_candidates else "NO_STRONG_CANDIDATES",
        "by_chain": by_chain,
        "top_candidates": top_candidates,
        "creator_history_hard_blocked_count": creator_history_blocked,
    }
    # Review only after creator-history hard blocks and final chain decisions are applied.
    total_shortlist = sum(int((part or {}).get("shortlist_count") or 0) for part in by_chain.values())
    report["team_review"] = run_team_review(
        homepage_results,
        {"shortlist_count": total_shortlist},
        report.get("historical_review") or {},
        report.get("wallet_watch") or {},
    )
    # Optional model-based adversarial review; never changes deterministic decisions.
    report["ai_adversarial_review"] = run_ai_adversarial_review(report)
    if isinstance(report.get("scan_audit"), dict):
        report["scan_audit"]["recommendation_count"] = sum(int(item.get("shortlist_count") or 0) for item in by_chain.values())
    report["candidate_rechecks"] = compare_candidate_rechecks(history_path, report.get("results", []))
    recommendation_tracker_path = history_path.parent / "recommendation_tracker.json"
    tracked_targets = load_recommendation_targets(recommendation_tracker_path, limit=20)
    followup_rows = list(report.get("results", []))
    followup_lookup_errors = []
    for tracked in tracked_targets:
        identity = token_identity(tracked.get("chain"), tracked.get("token_address"))
        current_row = _find_current_pool_row(tracked, followup_rows)
        has_price = current_row is not None and _number(current_row.get("price_usd")) > 0
        has_liquidity = current_row is not None and current_row.get("liquidity_usd") is not None
        if has_price and has_liquidity:
            continue
        try:
            pairs = fetch_token_pairs(tracked["token_address"], tracked["chain"])
            analyzed = [analyze_pair(pair, tracked["chain"]) for pair in pairs]
            # DexScreener may return pools where the requested mint is the quote token.
            # Never use the other side's price as this recommendation's outcome.
            analyzed = [
                row for row in analyzed
                if token_identity(row.get("chain") or tracked["chain"], row.get("token_address")) == identity
            ]
            tracked_pool = str(tracked.get("pool_address") or tracked.get("pair_address") or "").strip()
            if tracked_pool:
                expected_pool = normalize_chain_address(identity[0], tracked_pool)
                analyzed = [
                    row for row in analyzed
                    if str(row.get("pair_address") or row.get("pair") or "").strip()
                    and normalize_chain_address(identity[0], row.get("pair_address") or row.get("pair")) == expected_pool
                ]
            elif len(analyzed) != 1:
                analyzed = []
            if analyzed:
                best = max(analyzed, key=_pair_rank_key)
                best["chain"] = tracked["chain"]
                followup_rows.append(best)
            else:
                followup_lookup_errors.append(
                    f"{tracked['chain']}:{tracked['token_address'][:8]}… no exact/unambiguous current pool data"
                )
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            followup_lookup_errors.append(f"{tracked['chain']}:{tracked['token_address'][:8]}… follow-up: {type(exc).__name__}: {str(exc)[:120]}")
    # Recheck recent AVE swaps for already-recommended tokens and match sellers
    # against their last complete top-holder snapshot. Incomplete feeds never alert.
    whale_sell_monitor = {"status": "not_configured", "checked_count": 0, "alert_count": 0, "skipped_count": 0, "stale_holder_snapshot_count": 0}
    if os.getenv("AVE_API_KEY", "").strip():
        try:
            whale_limit = max(1, min(10, int(os.getenv("AVE_WHALE_SELL_MONITOR_LIMIT", "5"))))
        except (TypeError, ValueError, OverflowError):
            whale_limit = 5
        now_unix = int(datetime.now(timezone.utc).timestamp())
        whale_sell_monitor["status"] = "checked"
        for tracked in tracked_targets[:whale_limit]:
            identity = token_identity(tracked.get("chain"), tracked.get("token_address"))
            market_row = _find_current_pool_row(tracked, followup_rows)
            if not market_row:
                whale_sell_monitor["skipped_count"] += 1
                continue
            review = tracked.get("security_review") if isinstance(tracked.get("security_review"), dict) else {}
            permissions = review.get("permissions") if isinstance(review.get("permissions"), dict) else {}
            top_holders = permissions.get("ave_top_holders")
            holder_complete = permissions.get("ave_holder_distribution_status") == "complete"
            holder_fresh = holder_snapshot_is_fresh(review.get("checked_at"), now_unix)
            pair_address = market_row.get("pair_address") or market_row.get("pair") or tracked.get("pool_address")
            if not pair_address:
                whale_sell_monitor["skipped_count"] += 1
                continue
            try:
                trades, feed = fetch_pair_swap_transactions(
                    str(pair_address), str(tracked.get("chain") or ""), str(tracked.get("token_address") or ""),
                    from_time=max(1, now_unix - 300), to_time=now_unix, limit=300,
                )
                feed_complete = feed.get("complete") is True
                whale_sell_monitor["checked_count"] += 1
                creator_result = evaluate_creator_sell(
                    trades, tracked.get("creator_address"), chain=str(tracked.get("chain") or ""),
                    feed_complete=feed_complete,
                )
                if creator_result.get("alert"):
                    market_row["creator_sell_alert_reasons"] = list(creator_result.get("reasons") or [])
                    market_row["creator_sell_this_run"] = True
                    market_row["creator_sell_alert_details"] = {
                        "sell_transactions": creator_result.get("sell_transactions"),
                        "sell_volume_usd": creator_result.get("sell_volume_usd"),
                        "feed": feed,
                    }
                    whale_sell_monitor["alert_count"] += 1
                if not holder_fresh:
                    whale_sell_monitor["stale_holder_snapshot_count"] += 1
                elif holder_complete and isinstance(top_holders, list) and len(top_holders) >= 10:
                    evaluation = evaluate_whale_sell_pressure(
                        trades, top_holders, chain=str(tracked.get("chain") or ""),
                        liquidity_usd=market_row.get("liquidity_usd") or tracked.get("current_liquidity_usd"),
                        feed_complete=feed_complete,
                        holder_snapshot_complete=holder_complete,
                    )
                    if evaluation.get("alert"):
                        market_row["ave_whale_sell_alert_reasons"] = list(evaluation.get("reasons") or [])
                        market_row["ave_whale_sell_alert_details"] = {
                            "matched_seller_count": evaluation.get("matched_seller_count"),
                            "sell_volume_usd": evaluation.get("sell_volume_usd"),
                            "feed": feed,
                        }
                        whale_sell_monitor["alert_count"] += 1
                else:
                    whale_sell_monitor["skipped_count"] += 1
            except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                whale_sell_monitor["skipped_count"] += 1
                followup_lookup_errors.append(
                    f"whale sell check {tracked.get('chain')}:{str(tracked.get('token_address') or '')[:8]}… {type(exc).__name__}"
                )
        if whale_sell_monitor["checked_count"] == 0:
            whale_sell_monitor["status"] = "no_attested_checks"
    report["whale_sell_monitor"] = whale_sell_monitor
    report["recommendation_followup"] = update_recommendation_tracker(
        recommendation_tracker_path,
        followup_rows,
        (report.get("decision_summary") or {}).get("top_candidates") or [],
        observed_at=report.get("generated_at"),
        attempted_identities=[
            (
                token_identity(item.get("chain"), item.get("token_address"))[0],
                token_identity(item.get("chain"), item.get("token_address"))[1],
                normalize_chain_address(
                    str(item.get("chain") or ""),
                    item.get("pool_address") or item.get("pair_address") or "",
                ) if (item.get("pool_address") or item.get("pair_address")) else "",
            )
            for item in tracked_targets
        ],
    )
    paper_summary = apply_paper_trades(
        recommendation_tracker_path,
        (report.get("decision_summary") or {}).get("top_candidates") or [],
        observed_at=report.get("generated_at"),
    )
    report["paper_trader"] = {
        key: value for key, value in paper_summary.items() if key != "records"
    }
    report["recommendation_followup"]["records"] = paper_summary.get("records") or []
    attach_paper_trades_to_candidates(
        (report.get("decision_summary") or {}).get("top_candidates") or [],
        paper_summary.get("records") or [],
    )
    # A revoked identity is excluded from the actual notification shortlist, not
    # merely labelled in the follow-up tracker. This applies across later scans.
    revoked = {
        (str(item.get("chain") or "").lower(), str(item.get("token_address") or ""))
        for item in (report.get("recommendation_followup") or {}).get("revoked_identities", [])
        if isinstance(item, dict) and item.get("chain") and item.get("token_address")
    }
    if revoked:
        summary = report.get("decision_summary") or {}
        exclude_revoked_from_decision_summary(summary, revoked)
        if isinstance(report.get("scan_audit"), dict):
            report["scan_audit"]["recommendation_count"] = sum(
                int(item.get("shortlist_count") or 0)
                for item in (summary.get("by_chain") or {}).values()
            )
    report["recommendation_followup"]["lookup_errors"] = followup_lookup_errors
    report.setdefault("errors", []).extend(followup_lookup_errors)
    append_snapshot(history_path, report)
    report["historical_review"] = review_history(history_path)
    report["golden_tracker"] = update_golden_tracker(history_path.parent / "golden_tracker.json", report.get("results", []), report.get("generated_at"))
    report["golden_tracker"]["ave_connected"] = report.get("ave_connected", False)
    public_wallet_watch_path = history_path.parent / "public_wallets.json"
    report["public_wallet_watch"] = monitor_public_wallets(public_wallet_watch_path, report.get("results", []))
    if report["public_wallet_watch"].get("wallet_count"):
        append_public_wallet_snapshot(history_path.parent / "public_wallets_history.jsonl", report["public_wallet_watch"])
    wallet_history_path = history_path.parent / "wallets.jsonl"
    report["wallet_watch_history"] = compare_wallet_history(wallet_history_path, report.get("wallet_watch") or {})
    append_wallet_snapshot(wallet_history_path, report.get("wallet_watch") or {})
    sent_path = history_path.parent / "telegram_sent.json"
    test_mode = os.getenv("TELEGRAM_TEST_MESSAGE", "").strip().lower() == "true"

    # Keep urgent follow-up alerts ONLY for tokens already admitted to the
    # strict recommendation tracker. These are risk/exit alerts for prior gold
    # recommendations, not general market/radar notifications.
    if not test_mode:
        checkpoint_required = (
            os.getenv("GITHUB_ACTIONS", "").lower() == "true"
            and os.getenv("GITHUB_REF") == "refs/heads/main"
        )
        checkpoint_callback = (
            _checkpoint_json_to_github
            if checkpoint_required and (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN"))
            else None
        )
        if checkpoint_required and checkpoint_callback is None:
            report["recommendation_followup_alerts"] = {
                "status": "checkpoint_unavailable", "sent": 0,
                "message": "缺少 GitHub 写入凭据，已停止发送，避免丢失待发告警",
            }
        else:
            try:
                tracker_state = json.loads(recommendation_tracker_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                tracker_state = {}
            tracker_checkpoint_ok = (
                checkpoint_callback(recommendation_tracker_path, tracker_state)
                if checkpoint_callback else True
            )
            if not tracker_checkpoint_ok:
                report["recommendation_followup_alerts"] = {
                    "status": "checkpoint_failed", "sent": 0,
                    "message": "待发告警未能写入远程检查点，已停止发送",
                }
            else:
                report["recommendation_followup_alerts"] = send_recommendation_followup_alerts(
                    report.get("recommendation_followup") or {},
                    history_path.parent / "recommendation_followup_alerts.json",
                    include_all=False,
                    checkpoint_callback=checkpoint_callback,
                )
                sent_security_events = report["recommendation_followup_alerts"].get("sent_events") or []
                if sent_security_events:
                    acknowledged = acknowledge_security_alerts(
                        recommendation_tracker_path, sent_security_events
                    )
                    report["recommendation_followup_alerts"]["pending_security_alerts_acknowledged"] = acknowledged
                    if checkpoint_callback:
                        try:
                            tracker_state = json.loads(recommendation_tracker_path.read_text(encoding="utf-8"))
                        except (OSError, ValueError):
                            tracker_state = {}
                        report["recommendation_followup_alerts"]["tracker_ack_checkpointed"] = (
                            checkpoint_callback(recommendation_tracker_path, tracker_state)
                        )
    else:
        report["recommendation_followup_alerts"] = {"status": "test_mode", "sent": 0}

    # Every recommendation/early-candidate Telegram route is restricted to explicit homepage provenance.
    # Other sources remain research-only and cannot independently trigger a Telegram candidate alert.
    report["decision_summary"]["top_candidates"] = [
        item for item in report["decision_summary"].get("top_candidates", [])
        if is_homepage_whitelist_candidate(item)
    ]
    notification = send_test_message() if test_mode else send_candidate_alerts(report, sent_path)
    if test_mode:
        report["cross_source_candidate_alerts"] = {"status": "test_mode", "sent": 0, "eligible": 0}
        report["radar_activity_alerts"] = {"status": "test_mode", "sent": 0}
    else:
        report["cross_source_candidate_alerts"] = send_cross_source_candidate_alerts(
            homepage_results,
            history_path.parent / "telegram_cross_source_candidates.json",
            limit=10,
        )
        report["radar_activity_alerts"] = send_radar_activity_alerts(
            homepage_results,
            history_path.parent / "telegram_radar_activity.json",
        )
    report["launchpad_discovery_alerts"] = {"status": "disabled_non_recommendation", "sent": 0}
    report["golden_telegram"] = {"status": "disabled_non_recommendation", "sent": 0}
    report["no_recommendation_digest"] = {"status": "disabled_non_recommendation", "sent": 0}
    report["supply_scarcity_alerts"] = {"status": "disabled_non_recommendation", "sent": 0}
    report["x_public_signal_alerts"] = {"status": "disabled_non_recommendation", "sent": 0}
    report["telegram_notification"] = notification
    report["notification_audit"] = {
        "candidate_alerts": notification,
        "cross_source_candidate_alerts": report.get("cross_source_candidate_alerts", {"status": "not_run"}),
        "recommendation_followup_alerts": report.get("recommendation_followup_alerts", {"status": "not_run"}),
        "launchpad_discovery_alerts": report.get("launchpad_discovery_alerts", {"status": "not_run"}),
        "golden_leaderboard": report.get("golden_telegram", {"status": "not_run"}),
        "radar_activity_alerts": report.get("radar_activity_alerts", {"status": "not_run"}),
        "no_recommendation_digest": report.get("no_recommendation_digest", {"status": "not_run"}),
        "x_public_signal_alerts": report.get("x_public_signal_alerts", {"status": "not_run"}),
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    (output / "latest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "latest.md").write_text(render_markdown(report), encoding="utf-8")

    # Make every scheduled run auditable from the GitHub Actions log.
    print(f"Analyzed {report['analyzed_tokens']} tokens; errors={len(report['errors'])}")
    scanner_status = report.get("launchpad_scanner_status") or {}
    print(f"Launchpad scanners: Four.Meme={scanner_status.get('Four.Meme', 'not_reported')}; Genius.fun={scanner_status.get('Genius.fun', 'not_reported')}")
    print(f"Discovery by chain: {json.dumps(report.get('discovered_profiles_by_chain', {}), ensure_ascii=False, sort_keys=True)}")
    print(f"Gecko new pools by chain: {json.dumps(report.get('gecko_new_pools_by_chain', {}), ensure_ascii=False, sort_keys=True)}")
    print(f"Gecko trending pools by chain: {json.dumps(report.get('gecko_trending_pools_by_chain', {}), ensure_ascii=False, sort_keys=True)}")
    print(f"AVE enrichment: {report.get('ave_status')} (contract risk checks={report.get('ave_contract_risk_checks', 0)})")
    print(f"GMGN read-only radar: {(report.get('gmgn') or {}).get('status')} (matched={(report.get('gmgn') or {}).get('matched_tokens', 0)}, diligence={(report.get('gmgn') or {}).get('diligence_checked', 0)}/{(report.get('gmgn') or {}).get('diligence_attempted', 0)})")
    for chain, decision in (report.get("decision_summary", {}).get("by_chain") or {}).items():
        print(f"Decision {chain}: status={decision.get('status')}; shortlist={decision.get('shortlist_count', 0)}; strong_watch={decision.get('strong_watch_count', 0)}")
    print(f"Telegram candidate alerts: {notification.get('status')} (tokens={notification.get('sent', 0)}, messages={notification.get('messages_sent', 0)})")
    followup = report.get("recommendation_followup") or {}
    print(f"Recommendation follow-up: checked={followup.get('checked_count', 0)} active={followup.get('active_count', 0)} new={followup.get('newly_tracked_count', 0)}")
    print(f"Telegram recommendation follow-up alerts: {(report.get('recommendation_followup_alerts') or {}).get('status', 'not_run')}")
    public_watch = report.get("public_wallet_watch") or {}
    print(f"Public wallet watch: {public_watch.get('status')} (configured={public_watch.get('wallet_count', 0)}, observed={public_watch.get('observed_count', 0)})")
    for channel in ("no_recommendation_digest",):
        outcome = report.get(channel) or {}
        print(f"Telegram {channel}: {outcome.get('status', 'not_run')} (sent={outcome.get('sent', 0)})")
    for candidate in (report.get("decision_summary", {}).get("top_candidates") or []):
        print(f"Shortlist candidate: {candidate.get('chain')} ${candidate.get('token_symbol')} score={candidate.get('gem_score')} grade={candidate.get('gem_grade')} address={candidate.get('token_address')}")
    if report["errors"]:
        for error in report["errors"][:10]:
            print(f"Provider warning: {error}")
    if report["analyzed_tokens"] == 0:
        print("No token data collected. See reports/latest.json for provider errors.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

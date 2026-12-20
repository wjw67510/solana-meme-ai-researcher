from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from meme_researcher.history import iter_snapshot_lines, snapshot_history_files
from meme_researcher.identity import normalize_chain_address


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    except (TypeError, ValueError):
        return None


def analyze_creator_history(results: list[dict[str, Any]], snapshot_path: Path) -> dict[str, Any]:
    """Summarize only previously persisted observations for each explicit creator wallet."""
    history: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    malformed_snapshot_rows = 0
    deduplicated_snapshot_observations = 0
    conflicting_snapshot_observations = 0
    conflicted_creators: set[tuple[str, str]] = set()
    conflicting_observations_by_creator: dict[tuple[str, str], int] = {}
    seen_snapshot_observations: set[tuple[str, str, str, str]] = set()
    history_source_status = "missing"
    snapshot_files = snapshot_history_files(snapshot_path)
    if snapshot_files or (snapshot_path.exists() and not snapshot_path.is_file()):
        try:
            if not snapshot_files:
                raise OSError("Snapshot history path exists but is not a readable JSONL file.")
            snapshot_lines = list(iter_snapshot_lines(snapshot_path))
            history_source_status = "observed"
        except (OSError, UnicodeError):
            snapshot_lines = []
            history_source_status = "unavailable"
        snapshot_groups: dict[tuple[str, str, str, str], set[float]] = {}
        observation_events: list[tuple[Any, ...]] = []
        seen_snapshot_keys: set[tuple[str, str, str, str]] = set()
        for line in snapshot_lines:
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                malformed_snapshot_rows += 1
                continue
            if not isinstance(row, dict):
                malformed_snapshot_rows += 1
                continue
            snapshot_id = str(row.get("generated_at") or "").strip()
            tokens = row.get("results", [])
            if not isinstance(tokens, list):
                malformed_snapshot_rows += 1
                continue
            for token in tokens:
                if not isinstance(token, dict):
                    malformed_snapshot_rows += 1
                    continue
                chain = str(token.get("chain") or "").strip().lower()
                creator = normalize_chain_address(chain, token.get("creator_address"))
                address = normalize_chain_address(chain, token.get("token_address"))
                price = _positive(token.get("price_usd"))
                if not creator or not chain or not address or price is None:
                    continue
                if not snapshot_id:
                    # Preserve historical line-order behavior for legacy snapshots.
                    observation_events.append(("legacy", chain, creator, address, price))
                    continue
                observation_key = (snapshot_id, chain, creator, address)
                snapshot_groups.setdefault(observation_key, set()).add(price)
                if observation_key not in seen_snapshot_keys:
                    seen_snapshot_keys.add(observation_key)
                    observation_events.append(("snapshot_ref", observation_key))
                else:
                    deduplicated_snapshot_observations += 1

        # Resolve snapshot references only after the whole file is read. If
        # duplicate rows disagree, discard that ambiguous observation rather
        # than letting row order choose the price used for later drawdowns.
        for event in observation_events:
            if event[0] == "snapshot_ref":
                observation_key = event[1]
                prices = snapshot_groups[observation_key]
                if len(prices) != 1:
                    conflicting_snapshot_observations += 1
                    malformed_snapshot_rows += 1
                    _, chain, creator, _address = observation_key
                    creator_key = (chain, creator)
                    conflicted_creators.add(creator_key)
                    conflicting_observations_by_creator[creator_key] = (
                        conflicting_observations_by_creator.get(creator_key, 0) + 1
                    )
                    continue
                _, chain, creator, address = observation_key
                price = next(iter(prices))
            else:
                _, chain, creator, address, price = event
            creator_key = (chain, creator)
            entry = history.setdefault(creator_key, {}).setdefault(address, {
                "first_price": price,
                "last_price": price,
                "peak_price": price,
                "max_drawdown_pct": 0.0,
                "observations": 0,
            })
            entry["last_price"] = price
            entry["peak_price"] = max(entry["peak_price"], price)
            drawdown_pct = (price / entry["peak_price"] - 1) * 100 if entry["peak_price"] > 0 else 0.0
            entry["max_drawdown_pct"] = min(entry["max_drawdown_pct"], drawdown_pct)
            entry["observations"] += 1

    by_creator: dict[str, dict[str, Any]] = {}
    for item in results:
        creator = str(item.get("creator_address") or "").strip()
        chain = str(item.get("chain") or "").strip().lower()
        address = normalize_chain_address(chain, item.get("token_address"))
        if history_source_status == "unavailable":
            item["creator_history_status"] = "history_unavailable"
            item["creator_history"] = None
            item["creator_history_hard_block"] = False
            item["creator_history_block_reason"] = None
            continue
        if not creator:
            item["creator_history_status"] = "unknown_no_creator_address"
            item["creator_history"] = None
            continue
        if not chain:
            item["creator_history_status"] = "unknown_no_chain"
            item["creator_history"] = None
            continue
        creator = normalize_chain_address(chain, creator)
        creator_key = (chain, creator)
        prior = {token: data for token, data in history.get(creator_key, {}).items() if token != address}
        measured = [data for data in prior.values() if data["observations"] >= 2 and data["first_price"] > 0]
        returns = [(data["last_price"] / data["first_price"] - 1) * 100 for data in measured]
        drawdowns = [data["max_drawdown_pct"] for data in measured]
        severe_drawdown_count = sum(value <= -80 for value in drawdowns)
        # Require repeated, independently observed prior launches before applying
        # a creator-level hard block; small samples remain diagnostic only.
        creator_rug_pattern = len(drawdowns) >= 3 and severe_drawdown_count >= 2
        creator_history_conflicted = creator_key in conflicted_creators
        summary = {
            "status": "history_conflicted" if creator_history_conflicted else ("observed" if prior else "no_prior_observed_tokens"),
            "history_conflicted": creator_history_conflicted,
            "chain": chain,
            "creator_address": creator,
            "prior_observed_token_count": len(prior),
            "prior_tokens_with_multiple_price_observations": len(returns),
            "observed_return_avg_pct": round(sum(returns) / len(returns), 2) if returns else None,
            "observed_return_positive_count": sum(value > 0 for value in returns) if returns else None,
            "observed_max_drawdown_avg_pct": round(sum(drawdowns) / len(drawdowns), 2) if drawdowns else None,
            "prior_tokens_with_50pct_observed_drawdown": sum(value <= -50 for value in drawdowns) if drawdowns else None,
            "prior_tokens_with_80pct_observed_drawdown": severe_drawdown_count,
            "drawdown_sample_count": len(drawdowns),
            "conflicting_snapshot_observations": conflicting_observations_by_creator.get(creator_key, 0),
            "creator_rug_pattern_hard_block": creator_rug_pattern,
            "creator_rug_pattern_rule": "至少3个有多次价格观察的历史代币，且其中至少2个出现观察到的峰值至后续价格回撤达到80%；样本不足只提示，不硬拦截。",
            "note": "回撤按本系统已记录的价格序列从此前观察峰值到后续观察价格计算；未观测到的盘中高低点不会补猜。样本不代表创建者完整发行清单，也不是未来收益预测。",
        }
        item["creator_history"] = summary
        item["creator_history_status"] = summary["status"]
        item["creator_history_hard_block"] = creator_rug_pattern
        item["creator_history_block_reason"] = (
            f"创建者历史硬拦截：{len(drawdowns)}个可评估历史代币中有{severe_drawdown_count}个出现至少80%观察回撤"
            if creator_rug_pattern else None
        )
        by_creator[f"{chain}:{creator}"] = summary

    return {
        "history_source_status": history_source_status,
        "malformed_snapshot_rows_skipped": malformed_snapshot_rows,
        "deduplicated_snapshot_observations": deduplicated_snapshot_observations,
        "conflicting_snapshot_observations": conflicting_snapshot_observations,
        "creators_checked": len(by_creator),
        "creators_with_prior_observed_tokens": sum(1 for value in by_creator.values() if value["prior_observed_token_count"] > 0),
        "creators_hard_blocked": sum(1 for value in by_creator.values() if value.get("creator_rug_pattern_hard_block")),
        "creator_summaries": by_creator,
        "note": "只使用此前快照；当前扫描不会被算作自己的历史。相同 generated_at 的重复发布不会重复累计；历史文件不可读时明确标记不可用。没有明确创建者地址、链标识或历史样本时保持未知。",
    }

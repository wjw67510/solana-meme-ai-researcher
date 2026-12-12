from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime
from typing import Any


def _time_value(value: Any) -> float:
    if value in (None, ""):
        return float("-inf")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.timestamp()
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        try:
            return float(value)
        except (TypeError, ValueError, OverflowError):
            return float("-inf")


def _record_time(record: dict[str, Any]) -> float:
    for key in ("last_seen_at", "updated_at", "last_attempt_at", "last_checked_at", "recommended_at", "observed_at", "discovered_at", "last_scan_at", "last_seen_post_at"):
        value = _time_value(record.get(key))
        if value != float("-inf"):
            return value
    return float("-inf")


def _json_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _union_lists(left: list[Any], right: list[Any]) -> list[Any]:
    seen: set[str] = set()
    result: list[Any] = []
    for item in left + right:
        key = _json_key(item)
        if key not in seen:
            seen.add(key)
            result.append(deepcopy(item))
    return result


def _merge_record(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Merge two observations of one token/event without losing earlier evidence."""
    left_time = _record_time(left)
    right_time = _record_time(right)
    newer, older = (right, left) if right_time > left_time else (left, right)
    merged = deepcopy(older)
    for key, value in newer.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_dict(merged[key], value, key)
        elif isinstance(value, list) and isinstance(merged.get(key), list):
            merged[key] = _union_lists(merged[key], value)
        else:
            merged[key] = deepcopy(value)

    # Preserve the earliest observation and initial baseline.
    for key in ("first_seen_at", "first_seen_post_at", "created_at", "launch_time"):
        if left.get(key) not in (None, "", 0) and right.get(key) not in (None, "", 0):
            merged[key] = min((left[key], right[key]), key=_time_value) if key.endswith("_at") else (
                left[key] if _time_value(left[key]) <= _time_value(right[key]) else right[key]
            )
        elif left.get(key) not in (None, "", 0):
            merged[key] = deepcopy(left[key])
        elif right.get(key) not in (None, "", 0):
            merged[key] = deepcopy(right[key])

    for key in ("initial_market_cap_usd", "initial_price_usd", "initial_liquidity_usd"):
        first_left = _time_value(left.get("first_seen_at"))
        first_right = _time_value(right.get("first_seen_at"))
        source = left if first_left <= first_right else right
        if source.get(key) is not None:
            merged[key] = deepcopy(source[key])

    for key, value in left.items():
        if key.startswith("peak_") and isinstance(value, (int, float)) and not isinstance(value, bool):
            other = right.get(key)
            if isinstance(other, (int, float)) and not isinstance(other, bool):
                merged[key] = max(value, other)
            elif key not in merged:
                merged[key] = value
    for key, value in right.items():
        if key.startswith("peak_") and isinstance(value, (int, float)) and not isinstance(value, bool):
            other = left.get(key)
            if isinstance(other, (int, float)) and not isinstance(other, bool):
                merged[key] = max(value, other)

    # A hard revocation is permanent across concurrent snapshots.
    if left.get("recommendation_revoked") is True or right.get("recommendation_revoked") is True:
        merged["recommendation_revoked"] = True
        revoked_record = right if right.get("recommendation_revoked") is True else left
        for key in ("recommendation_revoked_reason", "recommendation_revoked_at"):
            if revoked_record.get(key) not in (None, ""):
                merged[key] = deepcopy(revoked_record[key])
    if "observations" in left or "observations" in right:
        counts = [
            int(value) for value in (left.get("observations"), right.get("observations"))
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
        ]
        if counts:
            merged["observations"] = max(counts)

    return merged


def _merge_keyed_map(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(left)
    for key, value in right.items():
        if key not in merged:
            merged[key] = deepcopy(value)
        elif isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _merge_record(merged[key], value)
        elif merged[key] != value:
            # Preserve both values only when there is no record identity to compare.
            merged[key] = deepcopy(value) if _time_value(value) > _time_value(merged[key]) else merged[key]
    return merged


def _merge_record_list(left: list[Any], right: list[Any]) -> list[Any]:
    """Merge recommendation history by exact chain/token identity, not full JSON equality."""
    merged: dict[str, dict[str, Any]] = {}
    unkeyed: list[Any] = []
    for item in left + right:
        if not isinstance(item, dict):
            unkeyed.append(item)
            continue
        chain = str(item.get("chain") or "").strip().lower()
        address = str(item.get("token_address") or item.get("address") or "").strip()
        identity = f"{chain}:{address.lower() if address.startswith('0x') else address}" if chain and address else ""
        if not identity:
            unkeyed.append(item)
        elif identity not in merged:
            merged[identity] = deepcopy(item)
        else:
            merged[identity] = _merge_record(merged[identity], item)
    return [merged[key] for key in sorted(merged)] + _union_lists([], unkeyed)


def _merge_dict(left: dict[str, Any], right: dict[str, Any], parent_key: str = "") -> dict[str, Any]:
    merged = deepcopy(left)
    for key, value in right.items():
        if key not in merged:
            merged[key] = deepcopy(value)
            continue
        current = merged[key]
        if isinstance(current, dict) and isinstance(value, dict):
            if key in {"tokens", "events", "recommendations_by_identity", "leads"}:
                merged[key] = _merge_keyed_map(current, value)
            elif key == "next_block_by_factory":
                merged[key] = {
                    factory: max(
                        int(current.get(factory) or 0),
                        int(value.get(factory) or 0),
                    )
                    for factory in set(current) | set(value)
                }
            else:
                merged[key] = _merge_dict(current, value, key)
        elif isinstance(current, list) and isinstance(value, list):
            if key == "recommendations":
                merged[key] = _merge_record_list(current, value)
            else:
                merged[key] = _union_lists(current, value)
        elif key == "program_cursors" and isinstance(current, dict) and isinstance(value, dict):
            # Solana signatures are opaque strings, not sortable cursors. Choose
            # conflicting per-program cursors from the newer whole-scan snapshot,
            # while retaining programs absent from that snapshot.
            incoming_is_newer = _time_value(right.get("updated_at")) > _time_value(left.get("updated_at"))
            cursors = deepcopy(current)
            for program, signature in value.items():
                if program not in cursors or incoming_is_newer:
                    cursors[program] = deepcopy(signature)
            merged[key] = cursors
        elif key in {"next_block", "last_scan_at", "observations"}:
            try:
                merged[key] = max(current, value)
            except TypeError:
                merged[key] = current
        elif key in {"updated_at", "generated_at"}:
            merged[key] = value if _time_value(value) > _time_value(current) else current
        elif isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _merge_record(current, value)
        else:
            # The upstream/main value wins an unresolved scalar conflict by default.
            # Per-token/event records and monotonic cursors have explicit merge rules.
            merged[key] = current
    return merged


def _merge_jsonl(upstream: str, incoming: str) -> str:
    unique: dict[str, tuple[str, str]] = {}
    for source in (upstream, incoming):
        for raw in source.splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                sort_key = str(row.get("generated_at") or row.get("observed_at") or "")
            except (ValueError, TypeError, AttributeError):
                row = None
                sort_key = ""
            # Exact lines are deduplicated; separate observations at the same time remain distinct.
            unique[line] = (sort_key, line)
    ordered = sorted(unique.values(), key=lambda item: (item[0], item[1]))
    return "".join(line + "\n" for _, line in ordered)


def merge_state_contents(path: str, upstream: bytes, incoming: bytes) -> bytes:
    """Three-way rebase conflict resolver for append-only and keyed research state."""
    left = upstream.decode("utf-8")
    right = incoming.decode("utf-8")
    if path.endswith(".jsonl"):
        return _merge_jsonl(left, right).encode("utf-8")
    if not path.endswith(".json"):
        raise ValueError(f"Unsupported conflicted research state file: {path}")
    left_doc = json.loads(left) if left.strip() else {}
    right_doc = json.loads(right) if right.strip() else {}
    if not isinstance(left_doc, dict) or not isinstance(right_doc, dict):
        raise ValueError(f"Expected JSON object for research state file: {path}")
    merged = _merge_dict(left_doc, right_doc)
    return (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

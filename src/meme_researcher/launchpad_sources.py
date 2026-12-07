from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from meme_researcher.identity import normalize_chain_address


CLANKER_BASE = "https://www.clanker.world"
RAYDIUM_LAUNCHLAB_BASE = "https://launch-mint-v1.raydium.io"
LETSBONK_LIST_PATH = "/get/list-bonk-custom"
MOONSHOT_BASE = "https://api.moonshot.cc"
FLAUNCH_BASE = "https://dev-api.flayerlabs.xyz"
BAGS_DATA_BASE = "https://data-api.bags.fm"

# Clanker is indexed on Base and Ethereum; Raydium LaunchLab is Solana-only.
CLANKER_CHAIN_IDS = {"base": 8453, "ethereum": 1}


def _rows(payload: Any) -> list[dict[str, Any]]:
    """Extract token-like rows from documented API response envelopes."""
    found: list[dict[str, Any]] = []
    seen: set[int] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            marker = id(value)
            if marker in seen:
                return
            seen.add(marker)
            if any(key in value for key in ("contract_address", "mint", "tokenAddress")):
                found.append(value)
            for child in value.values():
                if isinstance(child, (dict, list)):
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(payload)
    return found


def _first(item: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return value
    return None


def _normalize(item: dict[str, Any], chain: str, launchpad: str) -> dict[str, Any] | None:
    address = _first(item, "contract_address", "mint", "tokenAddress")
    if not isinstance(address, str) or not address.strip():
        return None
    address = address.strip()
    name = _first(item, "name", "tokenName", "token_name") or "Unknown"
    symbol = _first(item, "symbol", "tokenSymbol", "token_symbol") or "N/A"
    created = _first(item, "deployed_at", "createdAt", "createTime", "created_at", "launchTime")
    if isinstance(created, str):
        # Keep provider timestamps as metadata; market-pool age remains authoritative.
        created_at = created
    elif isinstance(created, (int, float)):
        created_at = created
    else:
        created_at = None
    normalized = {
        "chain": chain,
        "token_address": address,
        "token_name": str(name),
        "token_symbol": str(symbol),
        "launchpad": launchpad,
        "launchpad_created_at": created_at,
        "launchpad_discovered": True,
        "sources": [launchpad],
    }
    for target, keys in {
        "creator_address": ("creator", "creatorAddress", "creator_address"),
        "launch_wallet": ("launchWallet", "launch_wallet"),
        "launch_signature": ("signature", "launchSignature", "launch_signature"),
        "launch_slot": ("slot", "launchSlot", "launch_slot"),
        "launch_protocol": ("launchpad", "launchpadName", "protocol"),
    }.items():
        value = _first(item, *keys)
        if value not in (None, ""):
            normalized[target] = value
    return normalized


def discover_clanker(get_json, chain: str, limit: int = 20) -> list[dict[str, Any]]:
    """Read the public Clanker launch ledger; no API key or wallet required."""
    chain_id = CLANKER_CHAIN_IDS.get(chain)
    if chain_id is None:
        return []
    query = urlencode({
        "chainId": chain_id,
        "sortBy": "deployed-at",
        "sort": "desc",
        "limit": min(max(int(limit), 1), 20),
        "includeMarket": "true",
    })
    payload = get_json(f"{CLANKER_BASE}/api/tokens?{query}")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _rows(payload):
        item = _normalize(row, chain, "Clanker")
        if not item:
            continue
        key = normalize_chain_address(chain, item["token_address"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= limit:
            break
    return result


def discover_raydium_launchlab(get_json, limit: int = 30) -> list[dict[str, Any]]:
    """Read Raydium's public LaunchLab newest-mints index; no auth for reads."""
    payload = get_json(f"{RAYDIUM_LAUNCHLAB_BASE}/get/list?sort=new")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _rows(payload):
        item = _normalize(row, "solana", "Raydium LaunchLab")
        if not item:
            continue
        key = normalize_chain_address("solana", item["token_address"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= limit:
            break
    return result



def discover_letsbonk_launches(get_json, limit: int = 30) -> list[dict[str, Any]]:
    """Read the Bonk-specific public LaunchLab mint index."""
    query = urlencode({"sort": "new"})
    payload = get_json(f"{RAYDIUM_LAUNCHLAB_BASE}{LETSBONK_LIST_PATH}?{query}")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _rows(payload):
        item = _normalize(row, "solana", "LetsBonk")
        if not item:
            continue
        key = normalize_chain_address("solana", item["token_address"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= limit:
            break
    return result


def discover_moonshot_new(get_json, limit: int = 30) -> list[dict[str, Any]]:
    """Read Moonshot's documented public 'new' token view for Solana."""
    payload = get_json(f"{MOONSHOT_BASE}/tokens/v1/new/solana")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _rows(payload):
        item = _normalize(row, "solana", "Moonshot")
        if not item:
            continue
        key = normalize_chain_address("solana", item["token_address"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= limit:
            break
    return result



def _next_cursor(payload: Any) -> str | None:
    """Read an opaque pagination cursor from known Bags response envelopes."""
    if not isinstance(payload, dict):
        return None
    for key in ("nextCursor", "next_cursor"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    for key in ("data", "result"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            cursor = _next_cursor(nested)
            if cursor:
                return cursor
    return None


def discover_bags_launches(get_json, limit: int = 200, max_pages: int = 4) -> list[dict[str, Any]]:
    """Read Bags' cursor-paginated launch feed; preserve unknown fields as unknown.

    The API documents opaque nextCursor pagination and a maximum page size of 200.
    Bound requests to max_pages so a scheduled scan cannot walk an unbounded feed.
    """
    page_size = min(max(int(limit), 1), 200)
    pages = min(max(int(max_pages), 1), 8)
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor: str | None = None
    seen_cursors: set[str] = set()
    for _ in range(pages):
        params = {"limit": page_size}
        if cursor:
            params["cursor"] = cursor
        query = urlencode(params)
        payload = get_json(f"{BAGS_DATA_BASE}/v2/launches?{query}")
        for row in _rows(payload):
            item = _normalize(row, "solana", "Bags")
            if not item:
                continue
            key = normalize_chain_address("solana", item["token_address"])
            if key in seen:
                continue
            seen.add(key)
            # Bags' launch protocol is distinct from launchpad attribution.
            protocol = _first(row, "launchProtocol", "launch_protocol")
            if protocol:
                item["launch_protocol"] = protocol
            result.append(item)
            if len(result) >= page_size * pages:
                return result
        next_cursor = _next_cursor(payload)
        if not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    return result

def discover_flaunch_new(get_json, limit: int = 30) -> list[dict[str, Any]]:
    """Read Flaunch's documented public Base new-token REST endpoint."""
    query = urlencode({"limit": min(max(int(limit), 1), 100), "offset": 0})
    payload = get_json(f"{FLAUNCH_BASE}/v1/base/tokens/new?{query}")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _rows(payload):
        item = _normalize(row, "base", "Flaunch")
        if not item:
            continue
        key = normalize_chain_address("base", item["token_address"])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
        if len(result) >= limit:
            break
    return result


def discover_launchpad_tokens(get_json, limit: int = 20) -> tuple[list[dict[str, Any]], dict[str, int], list[str]]:
    """Collect first-party launchpad discovery data, isolated by chain and provider."""
    rows: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    errors: list[str] = []
    sources = (
        ("raydium_launchlab", lambda: discover_raydium_launchlab(get_json, limit)),
        ("letsbonk_solana", lambda: discover_letsbonk_launches(get_json, limit)),
        ("moonshot_solana", lambda: discover_moonshot_new(get_json, limit)),
        ("clanker_base", lambda: discover_clanker(get_json, "base", limit)),
        ("clanker_ethereum", lambda: discover_clanker(get_json, "ethereum", limit)),
        ("flaunch_base", lambda: discover_flaunch_new(get_json, limit)),
        ("bags_solana", lambda: discover_bags_launches(get_json, limit)),
    )
    for source_name, fetch in sources:
        try:
            found = fetch()
            rows.extend(found)
            counts[source_name] = len(found)
        except Exception as exc:
            counts[source_name] = 0
            errors.append(f"{source_name} launchpad discovery failed: {type(exc).__name__}: {str(exc)[:180]}")
    return rows, counts, errors

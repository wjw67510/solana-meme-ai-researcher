from __future__ import annotations

from typing import Any

EVM_CHAINS = frozenset({"ethereum", "eth", "bsc", "base"})


def normalize_chain_address(chain: Any, address: Any) -> str:
    """Normalize EVM hex addresses case-insensitively; preserve Solana base58 case."""
    chain_name = str(chain or "").strip().lower()
    value = str(address or "").strip()
    if chain_name in EVM_CHAINS:
        return value.lower()
    return value


def token_identity(chain: Any, address: Any) -> tuple[str, str]:
    """Return a chain-scoped token identity without corrupting case-sensitive keys."""
    chain_name = str(chain or "").strip().lower()
    return chain_name, normalize_chain_address(chain_name, address)

#!/usr/bin/env python3
"""Migrate the legacy oversized snapshot JSONL file into bounded Git-safe shards."""

from pathlib import Path

from meme_researcher.history import migrate_snapshot_history


if __name__ == "__main__":
    shards = migrate_snapshot_history(Path("data/snapshots.jsonl"))
    total_bytes = sum(shard.stat().st_size for shard in shards)
    print(
        f"Snapshot history migration complete: {len(shards)} shards, "
        f"{total_bytes} bytes preserved."
    )

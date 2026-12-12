#!/usr/bin/env python3
"""Three-way merge JSON workflow state without discarding events or advancing cursors."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


_MISSING = object()


def merge_state(base: Any, remote: Any, local: Any, path: tuple[str, ...] = ()) -> Any:
    if local == base:
        return remote
    if remote == base:
        return local

    if isinstance(base, dict) and isinstance(remote, dict) and isinstance(local, dict):
        merged = {}
        for key in dict.fromkeys([*base.keys(), *remote.keys(), *local.keys()]):
            b = base.get(key, _MISSING)
            r = remote.get(key, _MISSING)
            l = local.get(key, _MISSING)
            if r is _MISSING and l is _MISSING:
                continue
            if r is _MISSING:
                if b is _MISSING:
                    merged[key] = l
                elif l != b:
                    merged[key] = l
                continue
            if l is _MISSING:
                if b is _MISSING or r != b:
                    merged[key] = r
                continue
            merged[key] = merge_state(
                None if b is _MISSING else b, r, l, (*path, str(key))
            )
        return merged

    if isinstance(remote, list) and isinstance(local, list):
        # Preserve every distinct signature/event row from both concurrent runs.
        result = []
        seen = set()
        for item in [*(base if isinstance(base, list) else []), *remote, *local]:
            marker = json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            if marker not in seen:
                seen.add(marker)
                result.append(item)
        return result

    # If two runs advanced the same on-chain cursor independently, fall back
    # to the common ancestor so the next bounded backfill replays the overlap
    # instead of skipping events that only one run observed.
    if len(path) == 2 and path[0] == "program_cursors":
        return None if base is _MISSING else base
    if path and path[-1] in {"before_signature", "latest_signature"}:
        return None if base is _MISSING else base
    if path and path[-1] in {"pages", "attempts"}:
        values = [x for x in (remote, local) if isinstance(x, int) and not isinstance(x, bool)]
        return max(values) if values else remote

    # For conflicting metadata, keep the already-published remote value.
    # Event maps and retry queues are merged recursively above.
    return remote


def main() -> int:
    if len(sys.argv) != 5:
        raise SystemExit("usage: merge-json-state.py BASE.json REMOTE.json LOCAL.json OUTPUT.json")
    base_path, remote_path, local_path, output_path = map(Path, sys.argv[1:])
    base = json.loads(base_path.read_text(encoding="utf-8")) if base_path.exists() else {}
    remote = json.loads(remote_path.read_text(encoding="utf-8")) if remote_path.exists() else {}
    local = json.loads(local_path.read_text(encoding="utf-8")) if local_path.exists() else {}
    merged = merge_state(base, remote, local)
    if not isinstance(merged, dict):
        raise SystemExit("merged workflow state must be a JSON object")
    output_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

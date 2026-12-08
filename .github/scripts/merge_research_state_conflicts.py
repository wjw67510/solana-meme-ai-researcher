#!/usr/bin/env python3
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from meme_researcher.state_merge import merge_state_contents


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=check,
    )


def main() -> int:
    output = git("diff", "--name-only", "--diff-filter=U", "-z").stdout
    paths = [item.decode("utf-8") for item in output.split(b"\0") if item]
    if not paths:
        print("No conflicted state files to merge")
        return 0

    for path in paths:
        if not path.startswith("data/"):
            print(f"Refusing to auto-resolve non-data conflict: {path}", file=sys.stderr)
            return 1
        upstream = git("show", f":2:{path}", check=False)
        incoming = git("show", f":3:{path}", check=False)
        if upstream.returncode or incoming.returncode:
            print(f"Missing conflict stages for {path}", file=sys.stderr)
            return 1
        try:
            merged = merge_state_contents(path, upstream.stdout, incoming.stdout)
        except (ValueError, TypeError, KeyError) as exc:
            print(f"Could not merge {path}: {exc}", file=sys.stderr)
            return 1
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(merged)
        git("add", "--", path)
        print(f"Merged concurrent research state: {path}")

    unresolved = git("diff", "--name-only", "--diff-filter=U", "-z").stdout
    if unresolved:
        print("Unresolved conflicts remain after research-state merge", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import json
import os
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


def dispatch_research_signal(source: str, reason: str, token: str | None = None, repository: str | None = None) -> bool:
    """Ask GitHub Actions to run an immediate strict re-check after a verified launch event.

    Scheduled scans remain a recovery path; this event dispatch is an acceleration path,
    not a substitute for an always-on listener or a guarantee of instant execution.
    """
    auth = (token or os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
    repo = (repository or os.getenv("GITHUB_REPOSITORY") or "").strip()
    if not auth or not repo or "/" not in repo:
        return False
    payload = {
        "event_type": "meme_research_signal",
        "client_payload": {
            "source": str(source)[:80],
            "reason": str(reason)[:160],
        },
    }
    request = Request(
        f"https://api.github.com/repos/{repo}/dispatches",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {auth}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "solana-meme-ai-researcher",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=8) as response:
            return 200 <= int(response.status) < 300
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return False

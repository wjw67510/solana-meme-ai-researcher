from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


def _host(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        return (urlparse(text).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def annotate_reused_social_links(
    candidates: list[dict[str, Any]],
    history_path: Any = None,
    now_timestamp: float | None = None,
) -> dict[str, Any]:
    """Detect exact project-link reuse in this scan and recent scan history.

    Reuse is an investigation lead only, never proof of shared control or fraud.
    Historical evidence is limited to 30 days and malformed rows are ignored.
    """
    import json
    import math
    import re
    import time
    from collections import defaultdict
    from pathlib import Path

    now = float(now_timestamp if now_timestamp is not None else time.time())
    if not math.isfinite(now):
        raise ValueError("now_timestamp must be finite")
    retention_seconds = 30 * 24 * 60 * 60
    common_hosts = {
        "linktr.ee", "beacons.ai", "bio.site", "t.me", "x.com", "twitter.com",
        "discord.gg", "discord.com", "github.com", "reddit.com", "youtube.com",
    }
    fields = (
        ("x", "x_url"), ("telegram", "telegram_url"), ("discord", "discord_url"),
        ("github", "github_url"), ("reddit", "reddit_url"), ("youtube", "youtube_url"),
        ("website", "website_url"),
    )
    observations: dict[tuple[str, str], dict[str, Any]] = defaultdict(lambda: {"tokens": set(), "url": ""})
    token_links: dict[str, list[tuple[str, str, str]]] = defaultdict(list)

    def add_link(chain: str, address: str, platform: str, raw: str, observed_at: float) -> None:
        host = _host(raw)
        if not host:
            return
        parsed = urlparse(raw if "://" in raw else "https://" + raw)
        path = parsed.path.strip("/").lower()
        if platform == "website":
            if host in common_hosts:
                return
            key_value = host
        else:
            key_value = f"{host}/{path}"
        key_value = re.sub(r"/+", "/", key_value).rstrip("/")
        if not key_value:
            return
        identity = f"{chain}:{address.lower()}"
        key = (platform, key_value)
        observations[key]["tokens"].add(identity)
        observations[key]["url"] = raw
        token_links[identity].append((platform, key_value, raw))

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        chain = str(candidate.get("chain") or "").strip().lower()
        address = str(candidate.get("token_address") or "").strip()
        if not chain or not address:
            continue
        for platform, field in fields:
            raw = str(candidate.get(field) or "").strip()
            if raw:
                add_link(chain, address, platform, raw, now)

    history_rows = []
    path_obj = Path(history_path) if history_path is not None else None
    if path_obj is not None and path_obj.exists():
        try:
            for line in path_obj.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    observed_at = float(row.get("observed_at")) if isinstance(row, dict) else None
                    if (
                        not isinstance(row, dict) or observed_at is None
                        or not math.isfinite(observed_at)
                        or observed_at > now + 300 or now - observed_at > retention_seconds
                    ):
                        continue
                    chain = str(row.get("chain") or "").strip().lower()
                    address = str(row.get("token_address") or "").strip()
                    platform = str(row.get("platform") or "").strip().lower()
                    raw = str(row.get("url") or "").strip()
                    if chain and address and platform and raw:
                        history_rows.append(row)
                        add_link(chain, address, platform, raw, observed_at)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
        except OSError:
            history_rows = []

    new_rows = []
    seen_rows = set()
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        chain = str(candidate.get("chain") or "").strip().lower()
        address = str(candidate.get("token_address") or "").strip()
        if not chain or not address:
            continue
        for platform, field in fields:
            raw = str(candidate.get(field) or "").strip()
            if not raw:
                continue
            host = _host(raw)
            if not host:
                continue
            parsed = urlparse(raw if "://" in raw else "https://" + raw)
            path = parsed.path.strip("/").lower()
            key_value = host if platform == "website" else f"{host}/{path}"
            key_value = re.sub(r"/+", "/", key_value).rstrip("/")
            if platform == "website" and host in common_hosts:
                continue
            row_key = (chain, address.lower(), platform, key_value)
            if row_key in seen_rows:
                continue
            seen_rows.add(row_key)
            new_rows.append({
                "chain": chain, "token_address": address, "platform": platform,
                "url": raw, "observed_at": now,
            })

    if path_obj is not None and new_rows:
        path_obj.parent.mkdir(parents=True, exist_ok=True)
        retained = history_rows + new_rows
        # Keep the latest observation for each chain/token/platform/identity tuple.
        deduped = {}
        for row in retained:
            key = (
                str(row.get("chain") or "").lower(),
                str(row.get("token_address") or "").lower(),
                str(row.get("platform") or "").lower(),
                str(row.get("url") or "").strip().lower(),
            )
            previous = deduped.get(key)
            if previous is None or float(row["observed_at"]) > float(previous["observed_at"]):
                deduped[key] = row
        temp_path = path_obj.with_suffix(path_obj.suffix + ".tmp")
        temp_path.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in deduped.values()),
            encoding="utf-8",
        )
        temp_path.replace(path_obj)

    reused_by_identity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    clusters = []
    for (platform, key_value), item in observations.items():
        identities = sorted(item["tokens"])
        if len(identities) < 2:
            continue
        cluster = {
            "platform": platform, "identity": key_value, "url": item["url"],
            "token_count": len(identities), "tokens": identities[:20],
            "note": "同一公开链接在最近30天内被多个代币使用；可能是同一团队，也可能是合法多项目账号；不是共同控制人结论，需人工核验",
        }
        clusters.append(cluster)
        for identity in identities:
            reused_by_identity[identity].append({
                "platform": platform, "url": item["url"], "token_count": len(identities)
            })

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        identity = f"{str(candidate.get('chain') or '').lower()}:{str(candidate.get('token_address') or '').strip().lower()}"
        matches = reused_by_identity.get(identity, [])
        candidate["reused_social_links"] = matches
        candidate["community_link_reuse_risk"] = bool(matches)
        candidate["community_link_reuse_status"] = (
            f"发现{len(matches)}类公开链接在最近30天内被多个代币重复使用，属于关联调查线索，不是共同控制人结论"
            if matches else "最近30天记录中未发现重复项目链接"
        )
    return {
        "cluster_count": len(clusters),
        "clusters": clusters[:100],
        "history_rows_loaded": len(history_rows),
        "history_rows_added": len(new_rows),
        "history_window_days": 30,
    }


def summarize_social_presence(profile_links: Any = None, pair_info: Any = None) -> dict[str, Any]:
    """Summarize declared public links only; presence is not proof of an active audience."""
    links: list[dict[str, str]] = []
    for item in profile_links or []:
        if isinstance(item, dict):
            links.append({"type": str(item.get("type") or item.get("label") or ""), "url": str(item.get("url") or "")})
    info = pair_info if isinstance(pair_info, dict) else {}
    for item in info.get("socials") or []:
        if isinstance(item, dict):
            links.append({"type": str(item.get("platform") or item.get("type") or ""), "url": str(item.get("url") or item.get("handle") or "")})
    for item in info.get("websites") or []:
        if isinstance(item, dict):
            links.append({"type": "website", "url": str(item.get("url") or "")})

    found: dict[str, str] = {}
    for item in links:
        url = item.get("url", "").strip()
        host = _host(url)
        kind = (item.get("type") or "").lower()
        if "twitter" in host or host in {"x.com", "t.co"} or "twitter" in kind or kind == "x":
            found.setdefault("x", url)
        elif "t.me" in host or "telegram" in host or "telegram" in kind:
            found.setdefault("telegram", url)
        elif "discord" in host or "discord" in kind:
            found.setdefault("discord", url)
        elif "github.com" in host or "github" in kind:
            found.setdefault("github", url)
        elif "reddit.com" in host or "reddit" in kind:
            found.setdefault("reddit", url)
        elif "youtube.com" in host or "youtu.be" in host or "youtube" in kind:
            found.setdefault("youtube", url)
        elif host and host not in {"x.com", "t.co", "twitter.com", "t.me"}:
            found.setdefault("website", url)

    declared = sorted(found)
    # Declared links are contact points, not evidence of genuine community activity.
    activity_status = "仅发现联系方式；社区活跃度和项目执行情况尚未核验" if declared else "没有发现公开社区/官网入口；项目活动无法核验"
    return {
        "social_presence": found,
        "social_links_count": len(declared),
        "social_status": "已发现公开社交/官网链接" if declared else "未发现可验证的公开社交/官网链接",
        "community_activity_status": activity_status,
        "community_activity_verified": False,
        "community_quality_note": "需进一步核验账号历史、真实讨论、公开群组消息、开发更新及跨币重复链接；粉丝数/群人数/宣传文案不计为活跃证明",
        "x_url": found.get("x"),
        "telegram_url": found.get("telegram"),
        "discord_url": found.get("discord"),
        "github_url": found.get("github"),
        "reddit_url": found.get("reddit"),
        "youtube_url": found.get("youtube"),
        "website_url": found.get("website"),
        "x_followers": None,
        "x_followers_status": "未查询：当前未接入 X 官方粉丝数数据源",
        "creator_launch_history": None,
        "creator_history_status": "未知：当前数据源未提供可核验的创建者历史发币记录",
    }

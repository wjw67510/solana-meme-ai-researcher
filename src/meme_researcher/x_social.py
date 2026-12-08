from __future__ import annotations

import ipaddress
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
import math
import statistics
from typing import Any, Callable

from meme_researcher.identity import normalize_chain_address, token_identity
from urllib.parse import urlparse
from urllib.request import Request, urlopen

USER_AGENT = "solana-meme-ai-researcher/0.3 (+https://github.com/wjw67510/solana-meme-ai-researcher)"
DEFAULT_X_WATCH_HANDLES = (
    "elonmusk", "cz_binance", "VitalikButerin", "lookonchain",
    "zachxbt", "JupiterExchange", "pumpdotfun", "solana",
)
_SOLANA_ADDRESS = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")
_EVM_ADDRESS = re.compile(r"(?i)(?<![0-9a-f])0x[0-9a-f]{40}(?![0-9a-f])")


def _safe_feed_url(value: Any) -> str | None:
    url = str(value or "").strip()
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return None
        host = parsed.hostname.lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
            return None
        try:
            ip = ipaddress.ip_address(host)
            if not ip.is_global:
                return None
        except ValueError:
            # Hostnames are administrator-supplied through repository configuration.
            pass
        return url
    except (ValueError, OSError):
        return None


def load_x_watch_feeds(raw: str | None = None) -> list[dict[str, Any]]:
    """Load a small, explicit allowlist of public RSS mirror feeds; no X credentials."""
    if raw is None or not str(raw).strip():
        raw = os.getenv("X_WATCH_FEEDS_JSON")
        if not raw:
            rows = [
                {
                    "handle": handle,
                    "feed_url": f"https://hub.slarker.me/twitter/user/{handle}",
                    "fallback_urls": [
                        f"https://rsshub.stsecurity.moe/twitter/user/{handle}",
                        f"https://rsshub.rssforever.com/twitter/user/{handle}",
                    ],
                }
                for handle in DEFAULT_X_WATCH_HANDLES
            ]
        else:
            try:
                rows = json.loads(raw)
            except (TypeError, ValueError):
                return []
    else:
        try:
            rows = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
    if not isinstance(rows, list):
        return []
    feeds: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows[:30]:
        if not isinstance(row, dict):
            continue
        handle = str(row.get("handle") or "").strip().lstrip("@").lower()
        feed_url = _safe_feed_url(row.get("feed_url"))
        if not handle or not feed_url:
            continue
        key = (handle, feed_url)
        if key in seen:
            continue
        seen.add(key)
        fallback_urls = []
        for fallback in row.get("fallback_urls") or []:
            safe_fallback = _safe_feed_url(fallback)
            if safe_fallback and safe_fallback != feed_url and safe_fallback not in fallback_urls:
                fallback_urls.append(safe_fallback)
        feed_row = {"handle": handle, "feed_url": feed_url}
        if fallback_urls:
            feed_row["fallback_urls"] = fallback_urls
        feeds.append(feed_row)
    return feeds


def _entry_text(entry: ET.Element) -> tuple[str, str, str]:
    values: dict[str, str] = {}
    for node in entry.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower()
        if tag in {"title", "description", "summary", "content", "encoded", "published", "updated", "pubdate", "link"}:
            value = (node.attrib.get("href") or "".join(node.itertext())) if tag == "link" else "".join(node.itertext())
            if value and tag not in values:
                values[tag] = value
    text = " ".join(values.get(k, "") for k in ("title", "description", "summary", "content", "encoded"))
    published = values.get("published") or values.get("updated") or values.get("pubdate") or ""
    return text, values.get("link", ""), published


def _parse_published(value: str) -> datetime | None:
    value = str(value or "").strip()
    if not value:
        return None
    try:
        from email.utils import parsedate_to_datetime
        parsed = parsedate_to_datetime(value)
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
        except ValueError:
            return None


def parse_x_rss_feed(xml_text: str, handle: str, now: datetime | None = None, max_age_hours: int = 24) -> list[dict[str, Any]]:
    """Parse RSS/Atom posts. Exact contract-address matching only; ticker mentions are not enough."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now.astimezone(timezone.utc) - timedelta(hours=max(1, max_age_hours))
    entries = [node for node in root.iter() if node.tag.rsplit("}", 1)[-1].lower() in {"item", "entry"}]
    posts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries[:100]:
        body, link, published_raw = _entry_text(entry)
        published = _parse_published(published_raw)
        if published is None or published < cutoff or published > now.astimezone(timezone.utc) + timedelta(minutes=10):
            continue
        identity = link or body[:300]
        if identity in seen:
            continue
        seen.add(identity)
        addresses = sorted(set(_SOLANA_ADDRESS.findall(body)) | set(_EVM_ADDRESS.findall(body)))
        if not addresses:
            continue
        posts.append({
            "handle": handle.lstrip("@").lower(),
            "url": link,
            "published_at": published.isoformat(),
            "contract_addresses": addresses,
            "text_excerpt": re.sub(r"\s+", " ", body)[:500],
            "disclosure_flag": bool(re.search(r"(?i)\b(ad|sponsored|paid promotion|partner|affiliate)\b|广告|赞助|付费推广|合作推广", body)),
        })
    return posts


def _fetch_feed(url: str, timeout: int = 8) -> str:
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
    with urlopen(request, timeout=timeout) as response:
        payload = response.read(1_000_001)
    if len(payload) > 1_000_000:
        raise ValueError("RSS feed exceeds 1 MB safety limit")
    return payload.decode("utf-8", errors="replace")


def collect_x_mentions(
    candidates: list[dict[str, Any]],
    feeds: list[dict[str, str]] | None = None,
    fetcher: Callable[[str], str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Attach observed X-post references to candidates; never changes recommendation scores."""
    feeds = load_x_watch_feeds() if feeds is None else feeds
    fetcher = fetcher or _fetch_feed
    by_address: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []
    posts_seen = 0
    checked = 0
    feeds_successful = 0
    feed_requests_attempted = 0
    fallbacks_used = 0
    for feed in feeds[:30]:
        handle = str(feed.get("handle") or "").lstrip("@").lower()
        primary = _safe_feed_url(feed.get("feed_url"))
        urls = [primary] if primary else []
        for fallback in feed.get("fallback_urls") or []:
            safe_fallback = _safe_feed_url(fallback)
            if safe_fallback and safe_fallback not in urls:
                urls.append(safe_fallback)
        if not handle or not urls:
            continue
        checked += 1
        feed_success = False
        feed_errors = []
        for index, url in enumerate(urls):
            feed_requests_attempted += 1
            try:
                posts = parse_x_rss_feed(fetcher(url), handle, now=now)
                posts_seen += len(posts)
                for post in posts:
                    for address in post["contract_addresses"]:
                        address_key = address.lower() if address.lower().startswith("0x") else address
                        by_address.setdefault(address_key, []).append(post)
                feed_success = True
                feeds_successful += 1
                if index > 0:
                    fallbacks_used += 1
                break
            except Exception as exc:
                feed_errors.append(f"{url}: {type(exc).__name__}: {str(exc)[:100]}")
        if not feed_success:
            errors.append(f"{handle}: all RSS mirrors failed: {' | '.join(feed_errors[:3])[:240]}")
    feed_quality_status = (
        "not_configured" if not feeds else
        "unavailable" if checked and feeds_successful == 0 else
        "partial" if errors else
        "active"
    )
    matched = 0
    for candidate in candidates:
        address = normalize_chain_address(candidate.get("chain"), candidate.get("token_address"))
        mentions = by_address.get(address, [])
        # RSS entry order is provider-dependent: explicitly retain the newest post.
        unique: dict[str, dict[str, Any]] = {}
        for post in mentions:
            handle = post["handle"]
            previous = unique.get(handle)
            if previous is None or str(post.get("published_at") or "") > str(previous.get("published_at") or ""):
                unique[handle] = post
        ordered = sorted(unique.values(), key=lambda x: x.get("published_at") or "", reverse=True)
        matched += len(ordered)
        # Account-level disclosure is aggregated across every matching post in
        # this monitoring window, not only the newest post retained for display.
        disclosed_accounts = sorted({
            post["handle"] for post in mentions if post.get("disclosure_flag") is True
        })
        latest_unmarked_accounts = [
            post["handle"] for post in ordered if post.get("disclosure_flag") is not True
        ]
        unmarked_accounts = [
            handle for handle in latest_unmarked_accounts if handle not in set(disclosed_accounts)
        ]
        candidate["x_mention_count"] = None if feed_quality_status in {"unavailable", "not_configured"} else len(ordered)
        candidate["x_mention_accounts"] = [post["handle"] for post in ordered]
        candidate["x_mention_posts"] = ordered[:5]
        candidate["x_mention_latest_at"] = ordered[0]["published_at"] if ordered else None
        candidate["x_mention_disclosure_accounts"] = disclosed_accounts
        candidate["x_mention_quality"] = {
            "status": ("source_unavailable" if feed_quality_status == "unavailable" else "not_configured" if feed_quality_status == "not_configured" else "partial_coverage_with_mentions" if feed_quality_status == "partial" and ordered else "partial_coverage_no_exact_mentions" if feed_quality_status == "partial" else "exact_contract_mentions_observed" if ordered else "no_exact_contract_mention"),
            "source_status": feed_quality_status,
            "coverage_note": "全部 RSS 镜像失败或未配置时，提及数量为未知而不是0；部分源失败时只代表成功来源覆盖范围。" if feed_quality_status in {"unavailable", "not_configured", "partial"} else "所有配置的监控源均成功读取。",
            "matched_watchlist_accounts": None if feed_quality_status in {"unavailable", "not_configured"} else len(ordered),
            "disclosure_flagged_accounts": len(disclosed_accounts),
            "accounts_without_detected_disclosure_marker": len(unmarked_accounts),
            "disclosure_flagged_handles": disclosed_accounts,
            "unmarked_handles": unmarked_accounts,
            "latest_post_unmarked_handles": latest_unmarked_accounts,
            "disclosure_scope": "all_matching_posts_in_current_monitoring_window",
            "community_activity_verified": False,
            "note": "只代表配置的公开监控账号发布过精确合约地址提及；未检测到广告标记不等于自然推荐，也不证明项目社区真实活跃或账号与项目方有关。",
        }
        candidate["x_mention_status"] = "发现精确合约地址提及，需核验账号身份、披露信息与资金行为" if ordered else "未发现可匹配的监控账号合约地址提及"
    return {
        "status": (
            "not_configured" if not feeds else
            "unavailable" if checked and feeds_successful == 0 else
            "partial" if errors else
            "connected_with_fallbacks" if fallbacks_used else
            "active"
        ),
        "feeds_succeeded": feeds_successful,
        "feeds_configured": len(feeds),
        "feeds_checked": checked,
        "feeds_successful": feeds_successful,
        "feed_requests_attempted": feed_requests_attempted,
        "fallbacks_used": fallbacks_used,
        "posts_with_contract_addresses": posts_seen,
        "matched_mentions": matched,
        "errors": errors[:20],
        "note": "按主源与备用公开 RSSHub 镜像顺序尝试；只按完整合约地址匹配，不按币名/代号猜测；不增加推荐分、不构成买入信号。公开镜像可能延迟、限流或漏报；未连接 X 官方 API。" if feeds else "没有可用 X RSS 监控源；未连接 X 官方 API。",
    }



def _valid_price(value: Any) -> float | None:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if math.isfinite(price) and price > 0 else None


def summarize_x_account_performance(posts: dict[str, Any]) -> list[dict[str, Any]]:
    """Aggregate observed forward returns by source account; small samples stay unranked."""
    grouped: dict[str, dict[str, list[float]]] = {}
    post_counts: dict[str, int] = {}
    for record in posts.values():
        if not isinstance(record, dict):
            continue
        handle = str(record.get("handle") or "").lower()
        if not handle:
            continue
        post_counts[handle] = post_counts.get(handle, 0) + 1
        grouped.setdefault(handle, {})
        for horizon, observation in (record.get("forward_returns") or {}).items():
            if not isinstance(observation, dict):
                continue
            # Return percentages can be negative, so parse separately from prices.
            try:
                value = float(observation.get("return_pct"))
            except (TypeError, ValueError):
                continue
            if math.isfinite(value):
                grouped[handle].setdefault(horizon, []).append(value)
    output: list[dict[str, Any]] = []
    for handle, horizons in grouped.items():
        metrics: dict[str, Any] = {}
        for horizon in ("5m", "15m", "60m", "360m", "1440m"):
            values = horizons.get(horizon, [])
            metrics[horizon] = {
                "sample_count": len(values),
                "average_return_pct": round(sum(values) / len(values), 4) if values else None,
                "positive_rate_pct": round(sum(value > 0 for value in values) / len(values) * 100, 2) if values else None,
                "median_return_pct": round(statistics.median(values), 4) if values else None,
            }
        sample_1h = metrics["60m"]["sample_count"]
        output.append({
            "handle": handle,
            "tracked_post_count": post_counts.get(handle, 0),
            "status": "可观察（至少5个+1h样本）" if sample_1h >= 5 else "样本不足（少于5个+1h样本）",
            "horizons": metrics,
        })
    return sorted(output, key=lambda row: (
        row["horizons"]["60m"]["sample_count"] >= 5,
        row["horizons"]["60m"]["average_return_pct"] if row["horizons"]["60m"]["average_return_pct"] is not None else -1e9,
        row["horizons"]["60m"]["sample_count"],
    ), reverse=True)


def load_x_followup_targets(
    path: Path,
    limit: int = 8,
    now: datetime | None = None,
) -> list[dict[str, str]]:
    """Return unique tracked token identities still inside the 24h post window."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError, TypeError):
        return []
    posts = state.get("posts") if isinstance(state, dict) else {}
    if not isinstance(posts, dict):
        return []
    targets: dict[tuple[str, str], dict[str, str]] = {}
    for record in posts.values():
        if not isinstance(record, dict):
            continue
        chain = str(record.get("chain") or "").lower()
        address = str(record.get("token_address") or "").strip()
        published = _parse_published(str(record.get("post_published_at") or ""))
        forward = record.get("forward_returns") or {}
        if not chain or not address or published is None:
            continue
        try:
            baseline_started = datetime.fromisoformat(str(record.get("first_observed_at") or "").replace("Z", "+00:00"))
            if baseline_started.tzinfo is None:
                baseline_started = baseline_started.replace(tzinfo=timezone.utc)
            baseline_started = baseline_started.astimezone(timezone.utc)
        except (TypeError, ValueError):
            baseline_started = published
        if now - baseline_started > timedelta(hours=24) or "1440m" in forward:
            continue
        key = token_identity(chain, address)
        targets.setdefault(key, {"chain": chain, "token_address": address})
    return list(targets.values())[:max(0, min(int(limit), 50))]


def update_x_post_performance(
    candidates: list[dict[str, Any]],
    path: Path,
    now: datetime | None = None,
    price_updates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Track returns from the first scanner observation after an X post.

    This deliberately does not fabricate a price at the post timestamp. It stores
    the first observed market price as the baseline and measures later snapshots
    against that baseline.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError, TypeError):
        state = {}
    posts = state.get("posts") if isinstance(state, dict) else {}
    if not isinstance(posts, dict):
        posts = {}
    matched_records = 0
    observations_added = 0
    followup_updates_applied = 0

    def add_price_observation(record: dict[str, Any], price: float | None, published: datetime | None) -> None:
        nonlocal observations_added
        if price is None:
            return
        if _valid_price(record.get("first_observed_price_usd")) is None:
            record["first_observed_at"] = now.isoformat()
            record["first_observed_price_usd"] = price
            if published is not None:
                record["observation_delay_minutes"] = round(max(0.0, (now - published).total_seconds() / 60), 2)
        observations = record.setdefault("observations", [])
        if not observations or observations[-1].get("observed_at") != now.isoformat():
            observations.append({"observed_at": now.isoformat(), "price_usd": price})
            observations[:] = observations[-120:]
            observations_added += 1
        baseline = _valid_price(record.get("first_observed_price_usd"))
        if baseline is not None:
            try:
                first_seen = datetime.fromisoformat(record["first_observed_at"])
                if first_seen.tzinfo is None:
                    first_seen = first_seen.replace(tzinfo=timezone.utc)
                elapsed = (now - first_seen.astimezone(timezone.utc)).total_seconds() / 60
            except (KeyError, TypeError, ValueError):
                return
            forward = record.setdefault("forward_returns", {})
            for target in (5, 15, 60, 360, 1440):
                label = f"{target}m"
                if elapsed >= target and label not in forward:
                    forward[label] = {
                        "observed_at": now.isoformat(),
                        "observed_after_baseline_minutes": round(elapsed, 2),
                        "price_usd": price,
                        "return_pct": round((price / baseline - 1) * 100, 4),
                    }

    # First register any newly observed exact-contract posts.
    for candidate in candidates:
        address = str(candidate.get("token_address") or "").strip()
        chain = str(candidate.get("chain") or "").lower()
        price = _valid_price(candidate.get("price_usd"))
        for post in candidate.get("x_mention_posts") or []:
            handle = str(post.get("handle") or "").lower()
            post_url = str(post.get("url") or "").strip()
            published = _parse_published(str(post.get("published_at") or ""))
            if not address or not chain or not handle or not post_url or published is None:
                continue
            key = "|".join((*token_identity(chain, address), handle, post_url))
            record = posts.get(key)
            if not isinstance(record, dict):
                record = {
                    "chain": chain,
                    "token_address": address,
                    "handle": handle,
                    "post_url": post_url,
                    "post_published_at": published.isoformat(),
                    "first_observed_at": now.isoformat(),
                    "first_observed_price_usd": None,
                    "observation_delay_minutes": round(max(0.0, (now - published).total_seconds() / 60), 2),
                    "baseline_semantics": "first scanner observation after post; not the price at post time",
                    "observations": [],
                    "forward_returns": {},
                }
                posts[key] = record
            add_price_observation(record, price, published)
            matched_records += 1

    # Recheck tracked tokens even after they disappear from the current discovery feeds.
    # This avoids silently dropping forward outcomes when a token leaves a "latest" list.
    for update in price_updates or []:
        chain = str(update.get("chain") or "").lower()
        address = str(update.get("token_address") or "").strip()
        price = _valid_price(update.get("price_usd"))
        if not chain or not address or price is None:
            continue
        matched = False
        for record in posts.values():
            if not isinstance(record, dict):
                continue
            if str(record.get("chain") or "").lower() != chain:
                continue
            if normalize_chain_address(chain, record.get("token_address")) != normalize_chain_address(chain, address):
                continue
            published = _parse_published(str(record.get("post_published_at") or ""))
            add_price_observation(record, price, published)
            matched = True
        if matched:
            followup_updates_applied += 1

    for candidate in candidates:
        address = str(candidate.get("token_address") or "").strip()
        chain = str(candidate.get("chain") or "").lower()
        candidate_records: list[dict[str, Any]] = []
        for post in candidate.get("x_mention_posts") or []:
            handle = str(post.get("handle") or "").lower()
            post_url = str(post.get("url") or "").strip()
            key = "|".join((*token_identity(chain, address), handle, post_url))
            record = posts.get(key)
            if not isinstance(record, dict):
                continue
            candidate_records.append({
                "handle": handle,
                "post_url": post_url,
                "post_published_at": record.get("post_published_at"),
                "first_observed_at": record.get("first_observed_at"),
                "observation_delay_minutes": record.get("observation_delay_minutes"),
                "first_observed_price_usd": record.get("first_observed_price_usd"),
                "forward_returns": record.get("forward_returns", {}),
                "baseline_semantics": record.get("baseline_semantics"),
            })
        candidate["x_post_performance"] = candidate_records
    if len(posts) > 1000:
        ordered = sorted(posts.items(), key=lambda item: str((item[1] or {}).get("first_observed_at") or ""))
        posts = dict(ordered[-1000:])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps({"schema_version": 1, "posts": posts}, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return {
        "status": "tracking" if matched_records else "no_matched_posts",
        "matched_post_records": matched_records,
        "new_price_observations": observations_added,
        "followup_price_updates_applied": followup_updates_applied,
        "tracked_posts_total": len(posts),
        "account_performance": summarize_x_account_performance(posts),
        "baseline_note": "收益以首次扫描观察价为基准，不是推文发布时间的历史成交价；缺少价格时不计算。",
    }

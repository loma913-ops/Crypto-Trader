"""Keyless curated RSS/Atom news aggregator with defusedxml XXE protection and rate limiting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
import re
import time
from typing import Callable, Iterable
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as DefusedET
import httpx

from config import ConfigError, NewsConfig
from ops.clock import utc_now
from ops.rate_limit import TokenBucketRateLimiter, parse_retry_after


_TAG_RE = re.compile(r"<[^>]+>")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class NewsHeadline:
    """Normalized, sanitized news item matching a candidate asset or venue."""

    source: str
    title: str
    published_at: datetime
    matched_keywords: tuple[str, ...]


@dataclass(frozen=True)
class NewsFetchResult:
    """Aggregated feed health and filtered headlines for a single candidate check."""

    headlines: tuple[NewsHeadline, ...]
    successful_feeds: tuple[str, ...]
    failed_feeds: dict[str, str]
    all_feeds_failed: bool

    @property
    def feed_status_summary(self) -> str:
        """Compact summary string for Firestore audit logs."""
        ok = len(self.successful_feeds)
        fail = len(self.failed_feeds)
        return f"ok={ok},failed={fail}"


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _sanitize_text(raw: str, max_chars: int) -> str:
    unescaped = html.unescape(raw)
    no_tags = _TAG_RE.sub(" ", unescaped)
    no_ctrl = _CTRL_RE.sub(" ", no_tags)
    cleaned = _WS_RE.sub(" ", no_ctrl).strip()
    if len(cleaned) > max_chars:
        return cleaned[: max(1, max_chars - 3)].rstrip() + "..."
    return cleaned


def _parse_datetime(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        pass
    try:
        iso = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _child_text(elem: Element, names: Iterable[str]) -> str | None:
    target = set(names)
    for child in elem:
        if _local_tag(child.tag) in target and child.text:
            return child.text
    return None


def parse_feed_items(
    xml_text: str,
    *,
    max_headline_chars: int,
) -> list[tuple[str, str, datetime]]:
    """Safely parse RSS 2.0 or Atom XML into (title, summary, published_at_utc) tuples."""
    root = DefusedET.fromstring(xml_text)
    entries: list[tuple[str, str, datetime]] = []

    for elem in root.iter():
        tag_name = _local_tag(elem.tag)
        if tag_name not in {"item", "entry"}:
            continue
        raw_title = _child_text(elem, ("title",))
        raw_summary = _child_text(elem, ("description", "summary", "content")) or ""
        raw_date = _child_text(elem, ("pubDate", "published", "updated", "date"))
        published_at = _parse_datetime(raw_date)
        if not raw_title or published_at is None:
            continue
        title = _sanitize_text(raw_title, max_headline_chars)
        summary = _sanitize_text(raw_summary, max_headline_chars)
        if title:
            entries.append((title, summary, published_at))
    return entries


def _compile_keyword_patterns(keywords: Iterable[str]) -> list[tuple[str, re.Pattern[str]]]:
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for kw in keywords:
        clean = kw.strip()
        if not clean:
            continue
        pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(clean)}(?![A-Za-z0-9])", re.IGNORECASE)
        compiled.append((clean, pattern))
    return compiled


class NewsFetcher:
    """Rate-limited keyless RSS/Atom aggregator with partial outage tolerance."""

    def __init__(
        self,
        config: NewsConfig,
        *,
        http_client: httpx.Client | None = None,
        rate_limiter: TokenBucketRateLimiter | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        self._config = config
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=float(config.request_timeout_seconds),
            follow_redirects=True,
            headers={"Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"},
        )
        self._rate_limiter = rate_limiter or TokenBucketRateLimiter(
            requests_per_second=config.rate_limit_requests_per_second,
            burst=config.rate_limit_burst,
            sleeper=sleeper,
        )
        self._now_fn = now_fn

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> NewsFetcher:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _fetch_single_feed(self, url: str) -> str:
        self._rate_limiter.acquire()
        resp = self._client.get(url)
        if resp.status_code == 429:
            retry_after = parse_retry_after(resp.headers.get("Retry-After"))
            cooldown = retry_after if retry_after is not None else self._config.rate_limit_429_cooldown_seconds
            self._rate_limiter.penalize(cooldown)
            raise RuntimeError(f"HTTP 429 rate limited on {url}")
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code} on {url}")
        return resp.text

    def _fetch_and_parse_all_feeds(
        self,
    ) -> tuple[list[str], dict[str, str], list[tuple[str, list[tuple[str, str, datetime]]]]]:
        successful: list[str] = []
        failed: dict[str, str] = {}
        parsed_by_feed: list[tuple[str, list[tuple[str, str, datetime]]]] = []

        for feed in self._config.feeds:
            try:
                xml_text = self._fetch_single_feed(feed.url)
                parsed = parse_feed_items(
                    xml_text,
                    max_headline_chars=self._config.max_headline_chars,
                )
                successful.append(feed.name)
                parsed_by_feed.append((feed.name, parsed))
            except Exception as exc:
                failed[feed.name] = str(exc)[:200]
        return successful, failed, parsed_by_feed

    def check_feeds(self) -> NewsFetchResult:
        """Probe reachability and XML validity of all configured RSS/Atom feeds."""
        successful, failed, _ = self._fetch_and_parse_all_feeds()
        all_failed = len(successful) < self._config.min_successful_feeds
        return NewsFetchResult(
            headlines=(),
            successful_feeds=tuple(successful),
            failed_feeds=failed,
            all_feeds_failed=all_failed,
        )

    def _filter_parsed_feeds_for_asset(
        self,
        *,
        base_asset: str,
        cutoff: datetime,
        successful: list[str],
        failed: dict[str, str],
        parsed_by_feed: list[tuple[str, list[tuple[str, str, datetime]]]],
    ) -> NewsFetchResult:
        norm_asset = base_asset.upper()
        asset_kws = self._config.asset_keywords.get(norm_asset)
        if asset_kws is None:
            raise ConfigError(f"Missing news.asset_keywords configuration for asset {norm_asset!r}")
        all_keywords = list(dict.fromkeys([*asset_kws, *self._config.global_keywords]))
        patterns = _compile_keyword_patterns(all_keywords)

        matched_items: list[NewsHeadline] = []
        for feed_name, parsed in parsed_by_feed:
            for title, summary, published_at in parsed:
                if published_at < cutoff:
                    continue
                searchable = f"{title} {summary}"
                hits = tuple(kw for kw, pat in patterns if pat.search(searchable))
                if not hits:
                    continue
                matched_items.append(
                    NewsHeadline(
                        source=feed_name,
                        title=title,
                        published_at=published_at,
                        matched_keywords=hits,
                    )
                )

        matched_items.sort(key=lambda item: item.published_at, reverse=True)
        deduped: list[NewsHeadline] = []
        seen_titles: set[str] = set()
        for item in matched_items:
            key = item.title.lower()
            if key in seen_titles:
                continue
            seen_titles.add(key)
            deduped.append(item)
            if len(deduped) >= self._config.max_headlines_total:
                break

        all_failed = len(successful) < self._config.min_successful_feeds
        return NewsFetchResult(
            headlines=tuple(deduped),
            successful_feeds=tuple(successful),
            failed_feeds=failed,
            all_feeds_failed=all_failed,
        )

    def fetch_for_assets(self, base_assets: Sequence[str]) -> dict[str, NewsFetchResult]:
        """Fetch all feeds once and filter recent headlines per base asset."""
        now = self._now_fn()
        cutoff = now - timedelta(hours=self._config.lookback_hours)
        norm_assets = list(dict.fromkeys(asset.upper() for asset in base_assets))
        for norm_asset in norm_assets:
            if norm_asset not in self._config.asset_keywords:
                raise ConfigError(f"Missing news.asset_keywords configuration for asset {norm_asset!r}")

        successful, failed, parsed_by_feed = self._fetch_and_parse_all_feeds()
        return {
            norm_asset: self._filter_parsed_feeds_for_asset(
                base_asset=norm_asset,
                cutoff=cutoff,
                successful=successful,
                failed=failed,
                parsed_by_feed=parsed_by_feed,
            )
            for norm_asset in norm_assets
        }

    def fetch_for_asset(self, base_asset: str) -> NewsFetchResult:
        """Fetch recent headlines across all feeds filtered for base_asset and global keywords."""
        return self.fetch_for_assets([base_asset])[base_asset.upper()]

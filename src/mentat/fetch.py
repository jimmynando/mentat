"""Download feeds in parallel, parse them and store new articles."""

import asyncio
import hashlib
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import feedparser
import httpx

from mentat import db

TIMEOUT = 20.0  # seconds per feed
MAX_PARALLEL = 10  # downloads at the same time, to be polite to servers
USER_AGENT = "mentat/0.1"


@dataclass
class ParsedFeed:
    title: str | None
    articles: list[dict] = field(default_factory=list)


@dataclass
class FeedResult:
    feed_id: int
    url: str
    new: int = 0
    error: str | None = None


class FeedError(Exception):
    """A feed could not be downloaded or is not a valid feed."""


# --- parsing (no network) ----------------------------------------------------


def parse_feed(data: bytes) -> ParsedFeed:
    """Turn raw RSS/Atom bytes into a title and a list of normalized articles."""
    parsed = feedparser.parse(data)
    # `version` is empty when feedparser recognised no RSS/Atom format (an HTML
    # page, say). We don't rely on `bozo`: it is set even on harmless problems in
    # usable feeds, and left unset for well-formed HTML.
    if not parsed.get("version") and not parsed.entries:
        raise FeedError("not a valid RSS or Atom feed")
    return ParsedFeed(
        title=parsed.feed.get("title") or None,
        articles=[normalize_entry(entry) for entry in parsed.entries],
    )


def normalize_entry(entry) -> dict:
    """Pick the fields we store from a feedparser entry, filling in gaps."""
    title = entry.get("title") or None
    link = entry.get("link") or None
    return {
        "guid": entry.get("id") or link or _hash(title or ""),
        "title": title,
        "link": link,
        "published": _iso_date(entry),
        "content": _content(entry),
    }


def _iso_date(entry) -> str | None:
    # feedparser already converts dates to UTC struct_time.
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime(*parsed[:6], tzinfo=UTC).isoformat()


def _content(entry) -> str | None:
    # Full content (Atom <content>, RSS <content:encoded>) beats the summary.
    if contents := entry.get("content"):
        return contents[0].get("value") or None
    return entry.get("summary") or None


def _hash(text: str) -> str:
    return "sha1:" + hashlib.sha1(text.encode()).hexdigest()


# --- downloading -------------------------------------------------------------


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )


async def fetch_feed(client: httpx.AsyncClient, url: str) -> ParsedFeed:
    """Download and parse one feed. Raises FeedError with a short message."""
    try:
        response = await client.get(url)
        response.raise_for_status()
    except httpx.TimeoutException:
        raise FeedError("timed out") from None
    except httpx.HTTPStatusError as exc:
        raise FeedError(f"HTTP {exc.response.status_code}") from None
    except httpx.RequestError as exc:
        raise FeedError(f"could not connect ({type(exc).__name__})") from None
    # Parsing a big feed can take seconds (a 20 MB podcast feed: ~5 s). Doing it
    # in a worker thread keeps the event loop, and so the app's screen, responsive.
    return await asyncio.to_thread(parse_feed, response.content)


async def refresh_feeds(
    conn: sqlite3.Connection,
    feeds: Iterable[db.Feed],
    client: httpx.AsyncClient | None = None,
) -> list[FeedResult]:
    """Fetch the given feeds in parallel and store what they contain.

    Each feed's outcome is recorded in the database and returned; one broken
    feed never stops the others.
    """
    if client is None:
        async with make_client() as own_client:
            return await refresh_feeds(conn, feeds, own_client)

    limit = asyncio.Semaphore(MAX_PARALLEL)

    async def one(feed: db.Feed) -> FeedResult:
        result = FeedResult(feed.id, feed.url)
        try:
            async with limit:
                parsed = await fetch_feed(client, feed.url)
        except FeedError as exc:
            result.error = str(exc)
            db.record_fetch(conn, feed.id, error=result.error)
            return result
        result.new = db.upsert_articles(conn, feed.id, parsed.articles)
        db.record_fetch(conn, feed.id, title=parsed.title)
        return result

    return await asyncio.gather(*(one(feed) for feed in feeds))


def normalize_url(url: str) -> str:
    """Add https:// when the user leaves it out (`mentat add jvns.ca/atom.xml`)."""
    url = url.strip()
    return url if "://" in url else f"https://{url}"


async def add_and_fetch(
    conn: sqlite3.Connection,
    url: str,
    title: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> FeedResult:
    """Subscribe to a new feed and fetch it right away.

    If the first fetch fails, the feed is removed again: it's most likely a typo
    or a normal web page, and keeping it would leave a feed that never works.
    The returned result carries the error in that case.
    """
    feed_id = db.add_feed(conn, url, title)
    (result,) = await refresh_feeds(conn, [db.get_feed(conn, feed_id)], client)
    if result.error:
        db.remove_feed(conn, feed_id)
    return result


async def refresh_all(
    conn: sqlite3.Connection, client: httpx.AsyncClient | None = None
) -> list[FeedResult]:
    """Fetch every feed in the database."""
    return await refresh_feeds(conn, db.list_feeds_with_unread_counts(conn), client)

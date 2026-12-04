"""Download feeds in parallel, parse them and store new articles."""

import asyncio
import hashlib
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import urljoin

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


@dataclass
class AddResult:
    url: str  # the feed's address: the one found on the page when given a web page
    feed_id: int | None = None  # None when adding failed
    new: int = 0
    error: str | None = None
    already: bool = False  # the feed was in the list before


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


# --- auto-discovery (no network) ---------------------------------------------

FEED_TYPES = {"application/rss+xml", "application/atom+xml", "application/rdf+xml"}


class _FeedLinkParser(HTMLParser):
    """Collects the href of every <link rel="alternate" type="...feed type...">."""

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "link":
            return
        attr = {name: (value or "").strip() for name, value in attrs}
        rel = attr.get("rel", "").lower().split()  # rel can hold several words
        if "alternate" in rel and attr.get("type", "").lower() in FEED_TYPES:
            if attr.get("href"):
                self.hrefs.append(attr["href"])


def find_feed_links(html: str, base_url: str) -> list[str]:
    """The feed addresses a web page announces, in page order, made absolute.

    Sites announce their feed with a tag like
    <link rel="alternate" type="application/rss+xml" href="/feed.xml">
    in the page's <head>; that's how browsers and readers find it.
    """
    parser = _FeedLinkParser()
    parser.feed(html)
    links = [urljoin(base_url, href) for href in parser.hrefs]
    return list(dict.fromkeys(links))  # drop repeats, keep order


# --- downloading -------------------------------------------------------------


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )


async def download(client: httpx.AsyncClient, url: str) -> httpx.Response:
    """GET a URL. Raises FeedError with a short message when it fails."""
    try:
        response = await client.get(url)
        response.raise_for_status()
    except httpx.TimeoutException:
        raise FeedError("timed out") from None
    except httpx.HTTPStatusError as exc:
        raise FeedError(f"HTTP {exc.response.status_code}") from None
    except httpx.RequestError as exc:
        raise FeedError(f"could not connect ({type(exc).__name__})") from None
    return response


async def parse_in_thread(data: bytes) -> ParsedFeed:
    # Parsing a big feed can take seconds (a 20 MB podcast feed: ~5 s). Doing it
    # in a worker thread keeps the event loop, and so the app's screen, responsive.
    return await asyncio.to_thread(parse_feed, data)


async def fetch_feed(client: httpx.AsyncClient, url: str) -> ParsedFeed:
    """Download and parse one feed. Raises FeedError with a short message."""
    response = await download(client, url)
    return await parse_in_thread(response.content)


async def discover(client: httpx.AsyncClient, url: str) -> tuple[str, ParsedFeed]:
    """Fetch a feed, or the feed a web page points to. Returns (feed URL, feed).

    This lets people subscribe with a site's address (`jvns.ca`) instead of
    hunting for its feed address (`jvns.ca/atom.xml`).
    """
    response = await download(client, url)
    try:
        return url, await parse_in_thread(response.content)
    except FeedError:
        pass  # not a feed: maybe a web page that links to one
    # str(response.url) is the address after redirects, which relative links
    # in the page are relative to.
    links = find_feed_links(response.text, str(response.url))
    if not links:
        raise FeedError("not a feed, and the page doesn't link to one")
    # Pages list their main feed first (comment feeds and such come after).
    feed_url = links[0]
    return feed_url, await fetch_feed(client, feed_url)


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
) -> AddResult:
    """Subscribe to a feed, or to the feed a web page links to, and fetch it.

    Nothing is added when the fetch fails (most likely a typo, or a page
    without a feed): a feed that never works would only clutter the list.
    The returned result carries the error in that case.
    """
    if (feed_id := db.find_feed(conn, url)) is not None:
        return AddResult(url, feed_id, already=True)
    if client is None:
        async with make_client() as own_client:
            return await add_and_fetch(conn, url, title, own_client)

    try:
        feed_url, parsed = await discover(client, url)
    except FeedError as exc:
        return AddResult(url, error=str(exc))
    # The page may point to a feed we already have under its own address.
    if (feed_id := db.find_feed(conn, feed_url)) is not None:
        return AddResult(feed_url, feed_id, already=True)

    feed_id = db.add_feed(conn, feed_url, title)
    new = db.upsert_articles(conn, feed_id, parsed.articles)
    db.record_fetch(conn, feed_id, title=parsed.title)
    return AddResult(feed_url, feed_id, new=new)


async def refresh_all(
    conn: sqlite3.Connection, client: httpx.AsyncClient | None = None
) -> list[FeedResult]:
    """Fetch every feed in the database."""
    return await refresh_feeds(conn, db.list_feeds_with_unread_counts(conn), client)

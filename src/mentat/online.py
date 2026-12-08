"""Find feeds online, through Feedly's public search.

This is the one place where mentat sends something you typed to another
company: the search words go to Feedly. Setting `online_search = false` in
the settings file turns it off (see config.py).
"""

import html
import json
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from mentat import fetch
from mentat.render import plural, short_count

SEARCH_URL = "https://cloud.feedly.com/v3/search/feeds"
RESULTS = 20  # how many feeds to ask for


@dataclass(frozen=True)
class OnlineFeed:
    title: str
    url: str
    description: str  # "" when Feedly has none
    subscribers: int  # people who read it through Feedly

    @property
    def label(self) -> str:
        """The short text shown next to the name: "1.4k readers"."""
        if not self.subscribers:
            return ""
        return f"{short_count(self.subscribers)} {plural(self.subscribers, 'reader')}"


class SearchError(Exception):
    """Feedly could not be reached, or its answer made no sense."""


# --- reading Feedly's answer (no network) --------------------------------------


def parse_results(data: bytes | str) -> list[OnlineFeed]:
    """Turn Feedly's answer into feeds, in Feedly's order (most relevant first)."""
    try:
        results = json.loads(data)["results"]
    except (ValueError, KeyError, TypeError):
        raise SearchError("unexpected answer from Feedly") from None
    if not isinstance(results, list):
        raise SearchError("unexpected answer from Feedly")

    feeds: dict[str, OnlineFeed] = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        # Feedly names a feed "feed/" followed by its address.
        kind, _, url = str(item.get("feedId") or "").partition("/")
        if kind != "feed" or not url.startswith(("http://", "https://")):
            continue
        subscribers = item.get("subscribers")
        feeds.setdefault(
            url,
            OnlineFeed(
                title=_text(item.get("title")) or url,
                url=url,
                description=_text(item.get("description")),
                subscribers=subscribers if isinstance(subscribers, int) else 0,
            ),
        )
    return list(feeds.values())


def _text(value: object) -> str:
    """Plain text on one line: no &amp; codes, no runs of spaces."""
    return " ".join(html.unescape(str(value or "")).split())


# --- asking Feedly -------------------------------------------------------------


def search_url(query: str) -> str:
    return f"{SEARCH_URL}?{urlencode({'query': query, 'count': RESULTS})}"


async def search(query: str, client: httpx.AsyncClient | None = None) -> list[OnlineFeed]:
    """Ask Feedly for feeds about `query`. Raises SearchError with a short message."""
    if client is None:
        async with fetch.make_client() as own_client:
            return await search(query, own_client)
    try:
        response = await fetch.download(client, search_url(query))
    except fetch.FeedError as exc:
        raise SearchError(str(exc)) from None
    return parse_results(response.content)

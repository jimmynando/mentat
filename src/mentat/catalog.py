"""The built-in catalog of popular feeds, and searching it by topic.

The feeds come from awesome-rss-feeds (public domain); `catalog.json` is
rebuilt from that list by `scripts/build_catalog.py`.
"""

import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from urllib.parse import urlsplit


@dataclass(frozen=True)
class CatalogFeed:
    title: str
    url: str
    description: str  # "" when the list has none
    category: str  # a topic ("Programming") or a country ("Brazil")
    kind: str  # "topic" or "country": which of the two `category` is


@cache
def load() -> tuple[CatalogFeed, ...]:
    """Every feed in the catalog. Read from the package once, then remembered."""
    text = files("mentat").joinpath("catalog.json").read_text(encoding="utf-8")
    return tuple(CatalogFeed(**item) for item in json.loads(text))


# --- search ------------------------------------------------------------------


def search(query: str, feeds: Iterable[CatalogFeed] | None = None) -> list[CatalogFeed]:
    """The feeds that match every word of `query`, best matches first.

    A word matches when a word in the feed starts with it, so "pyth" finds
    "Python" while you are still typing, but "ai" doesn't find "daily".
    Capitals and accents are ignored. An empty query finds nothing.

    `feeds` is the list to search: the whole catalog unless given.
    """
    wanted = _words(query)
    if not wanted:
        return []
    scored = []
    for feed in load() if feeds is None else feeds:
        if score := _score(feed, wanted):
            scored.append((-score, feed.title.casefold(), feed))
    scored.sort(key=lambda item: item[:2])  # best score first, then by name
    return [feed for _, _, feed in scored]


def _score(feed: CatalogFeed, wanted: frozenset[str]) -> int:
    """How well a feed matches the wanted words. 0 when any of them is missing."""
    # Where a word can match, and what that is worth: a feed named after the
    # topic beats one merely filed under it, which beats a passing mention.
    places = (
        (_words(feed.title), 4),
        (_words(feed.category), 2),
        (_words(feed.description) | _words(urlsplit(feed.url).hostname or ""), 0),
    )
    total = 0
    for word in wanted:
        best = max(
            (worth + match for words, worth in places if (match := _match(word, words))),
            default=0,
        )
        if not best:
            return 0
        total += best
    return total


def _match(word: str, words: frozenset[str]) -> int:
    """2 when `word` is one of `words`, 1 when one of them starts with it, else 0."""
    if word in words:
        return 2
    return 1 if any(other.startswith(word) for other in words) else 0


@cache  # the catalog's texts never change, so split each one only once
def _words(text: str) -> frozenset[str]:
    """The words in a text, lower-cased and without accents ("Notícias" → "noticias")."""
    # NFKD splits "í" into "i" plus a separate accent mark, which is then dropped.
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return frozenset(re.findall(r"\w+", plain.casefold()))

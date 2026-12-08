"""Rebuild src/mentat/catalog.json from the awesome-rss-feeds list.

The list is public domain (CC0): https://github.com/plenaryapp/awesome-rss-feeds

    git clone https://github.com/plenaryapp/awesome-rss-feeds /tmp/awesome-rss-feeds
    uv run python scripts/build_catalog.py /tmp/awesome-rss-feeds

Every feed in the list is fetched, the same way mentat does when you subscribe.
A feed is left out when its site says it is gone or refuses us. A feed whose
site gave no answer at all is kept: that can be the network you are on (some
block sites) rather than the feed. The check takes about ten minutes and needs
the internet. Run it again now and then: the list changes, and feeds die.
"""

import asyncio
import html
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from mentat import fetch

OUTPUT = Path(__file__).parent.parent / "src" / "mentat" / "catalog.json"

SITES_AT_ONCE = 10  # sites being checked at the same time
GAP = 1.0  # seconds between two requests to the same site, to be polite
RETRY_AFTER = 30.0  # seconds before feeds that failed get their second chance
RETRY_GAP = 5.0  # the second round goes slower: busy sites need the time

# (kind, folder in the list): topics first, so a feed listed under both a topic
# and a country keeps its topic.
SOURCES = [("topic", "recommended"), ("country", "countries")]

# Several of the list's files are not valid XML (a bare & or " inside a value),
# so an XML parser rejects them. Every entry writes its attributes in the same
# order, which a pattern can read whatever the values contain.
CATEGORY = re.compile(r'text="(.*?)" title=".*?">')
FEED = re.compile(
    r'text=".*?" title="(.*?)" description="(.*?)" xmlUrl="(.*?)" type="rss" />',
    re.DOTALL,  # some descriptions run over several lines
)
TAG = re.compile(r"<[^>]+>")


def clean(text: str) -> str:
    """Plain text on one line: no &amp; codes, no HTML tags, no runs of spaces."""
    # Repeat until nothing changes: some values were escaped more than once
    # (&amp;amp;), and some hide their tags as &lt;p&gt;, which only become
    # removable after decoding.
    previous = None
    while text != previous:
        previous, text = text, TAG.sub(" ", html.unescape(text))
    return " ".join(text.split())


def read_file(path: Path, kind: str) -> list[dict]:
    feeds = []
    category = path.stem
    # Each piece is one entry: a category, or a feed inside the last category.
    for entry in path.read_text(encoding="utf-8").split("<outline ")[1:]:
        if match := FEED.match(entry):
            title, description, url = (clean(value) for value in match.groups())
            if "�" in description:  # text damaged before it reached the list
                description = ""
            feeds.append(
                {
                    # A few feeds have no name: fall back to the site's address.
                    "title": title or urlsplit(url).hostname.removeprefix("www."),
                    "url": url,
                    "description": description,
                    "category": category,
                    "kind": kind,
                }
            )
        elif match := CATEGORY.match(entry):
            category = clean(match.group(1))
        else:
            raise SystemExit(f"{path.name}: cannot read entry: {entry[:80]!r}")
    return feeds


def build(source: Path) -> list[dict]:
    feeds: dict[str, dict] = {}
    for kind, folder in SOURCES:
        for path in sorted((source / folder / "with_category").glob("*.opml")):
            for feed in read_file(path, kind):
                feeds.setdefault(feed["url"], feed)  # first listing wins
    return list(feeds.values())


# --- checking that the feeds still work ---------------------------------------


async def try_feed(client: httpx.AsyncClient, feed: dict) -> str | None:
    """Fetch a feed the way subscribing does. Returns why it failed, or None.

    When the address turns out to be a web page that links to its feed, the
    feed's own address replaces it, as it would when you subscribe.
    """
    try:
        feed["url"], _ = await fetch.discover(client, feed["url"])
    except fetch.FeedError as exc:
        return str(exc)
    return None


async def try_all(
    client: httpx.AsyncClient, feeds: list[dict], gap: float
) -> list[tuple[dict, str]]:
    """Fetch the given feeds. Returns (feed, reason) for each one that failed.

    Sites are checked side by side, but each site gets one request at a time
    with a pause in between: 40 requests at once would get us turned away.
    """
    by_site = defaultdict(list)
    for feed in feeds:
        by_site[(urlsplit(feed["url"]).hostname or "").removeprefix("www.")].append(feed)

    limit = asyncio.Semaphore(SITES_AT_ONCE)
    failed = []
    done = 0

    async def one_site(site_feeds: list[dict]) -> None:
        nonlocal done
        async with limit:
            for feed in site_feeds:
                if reason := await try_feed(client, feed):
                    failed.append((feed, reason))
                done += 1
                print(f"\r  {done} of {len(feeds)} checked", end="", flush=True)
                await asyncio.sleep(gap)

    await asyncio.gather(*(one_site(site_feeds) for site_feeds in by_site.values()))
    print()
    return failed


def no_answer(reason: str) -> bool:
    """True when a failure says nothing about the feed itself.

    A timeout, a failed connection or a server error (HTTP 5xx) can come from
    the network this runs on, or from a bad day at the site. HTTP 4xx and a
    page that isn't a feed are the site's own answer.
    """
    return reason.startswith(("timed out", "could not connect", "HTTP 5"))


async def check(
    client: httpx.AsyncClient,
    feeds: list[dict],
    gap: float = GAP,
    retry_after: float = RETRY_AFTER,
    retry_gap: float = RETRY_GAP,
) -> tuple[list[dict], list[tuple[dict, str]], list[tuple[dict, str]]]:
    """Fetch every feed and decide which to keep.

    Returns (kept, dropped, unsure). `dropped` and `unsure` pair each feed with
    the reason it failed; the unsure ones got no answer, and are kept.

    A feed is only dropped after its site turned us down twice, the second
    time a while later and more slowly: sites limit bursts of requests.
    """
    failed = await try_all(client, feeds, gap)
    unsure = [(feed, reason) for feed, reason in failed if no_answer(reason)]
    dropped = [(feed, reason) for feed, reason in failed if not no_answer(reason)]
    if dropped:
        print(f"{len(dropped)} were turned down. Trying those again in {retry_after:.0f} seconds…")
        await asyncio.sleep(retry_after)
        failed = await try_all(client, [feed for feed, _ in dropped], retry_gap)
        unsure += [(feed, reason) for feed, reason in failed if no_answer(reason)]
        dropped = [(feed, reason) for feed, reason in failed if not no_answer(reason)]

    gone = {id(feed) for feed, _ in dropped}
    kept: dict[str, dict] = {}
    for feed in feeds:
        if id(feed) not in gone:
            kept.setdefault(feed["url"], feed)  # two pages can lead to one feed
    return list(kept.values()), dropped, unsure


async def check_online(feeds: list[dict]):
    async with fetch.make_client() as client:
        return await check(client, feeds)


def report(label: str, failed: list[tuple[dict, str]]) -> None:
    """Print the feeds that failed, grouped by reason, then a count per reason."""
    for feed, reason in sorted(failed, key=lambda item: (item[1], item[0]["title"].casefold())):
        print(f"  {label}: {feed['title'][:50]} ({feed['category']}): {reason}")
    reasons = Counter(reason.split(" (")[0] for _, reason in failed)
    print(f"{len(failed)} {label}:", ", ".join(f"{n} × {why}" for why, n in reasons.most_common()))


# --- putting it together -----------------------------------------------------


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    feeds = build(Path(sys.argv[1]))
    print(f"The list has {len(feeds)} feeds. Checking each one…")
    kept, dropped, unsure = asyncio.run(check_online(feeds))
    report("dropped", dropped)
    report("kept without an answer", unsure)

    if len(unsure) > len(feeds) / 2:
        print("More than half of the feeds gave no answer: are you online? Nothing was written.")
        return 1
    # One feed per line, so a later update shows up as a readable diff.
    lines = ",\n".join(json.dumps(feed, ensure_ascii=False) for feed in kept)
    OUTPUT.write_text(f"[\n{lines}\n]\n", encoding="utf-8")
    print(f"Wrote {len(kept)} feeds to {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

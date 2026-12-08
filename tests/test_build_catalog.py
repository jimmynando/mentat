"""The script that builds the catalog: reading the source list, and checking feeds."""

import importlib.util
from pathlib import Path

import httpx
import pytest

from tests.fakes import ATOM, RSS, fake_client

# The script lives outside the package, so load it from its file.
SCRIPT = Path(__file__).parent.parent / "scripts" / "build_catalog.py"
spec = importlib.util.spec_from_file_location("build_catalog", SCRIPT)
build_catalog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_catalog)

NO_WAITING = {"gap": 0, "retry_after": 0, "retry_gap": 0}


def entry(title, url):
    return {"title": title, "url": url, "description": "", "category": "Tech", "kind": "topic"}


# --- reading the source list ---------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Tom &amp; Jerry", "Tom & Jerry"),
        ("Tom &amp;amp;amp; Jerry", "Tom & Jerry"),  # escaped more than once
        ("&lt;p&gt;Hello &lt;em&gt;there&lt;/em&gt;&lt;/p&gt;", "Hello there"),  # hidden tags
        ("  two\n\tlines  ", "two lines"),
        ("Men&apos;s &#039;style&#039;", "Men's 'style'"),
    ],
)
def test_clean(raw, expected):
    assert build_catalog.clean(raw) == expected


def test_read_file_copes_with_broken_xml(tmp_path):
    path = tmp_path / "Brazil.opml"
    path.write_text(
        """<?xml version='1.0' encoding='UTF-8' ?>
<opml version="1.0">
	<body>
		<outline text="World & Nation" title="World & Nation">
			<outline text="A "quoted" name" title="A "quoted" name" description="News & more" xmlUrl="https://a.example/feed?x=1&y=2" type="rss" />
			<outline text="" title="" description="First line
second line" xmlUrl="https://www.b.example/rss" type="rss" />
		</outline>
	</body>
</opml>""",
        encoding="utf-8",
    )
    assert build_catalog.read_file(path, "country") == [
        {
            "title": 'A "quoted" name',
            "url": "https://a.example/feed?x=1&y=2",
            "description": "News & more",
            "category": "World & Nation",
            "kind": "country",
        },
        {
            "title": "b.example",  # no name: the site's address stands in
            "url": "https://www.b.example/rss",
            "description": "First line second line",
            "category": "World & Nation",
            "kind": "country",
        },
    ]


# --- checking that the feeds still work ----------------------------------------


async def test_check_drops_feeds_their_site_says_are_gone():
    feeds = [
        entry("Works", "https://ok.example/feed"),
        entry("Gone", "https://gone.example/feed"),
        entry("Refuses us", "https://no.example/feed"),
        entry("Just a page", "https://page.example/"),
    ]
    client = fake_client(
        {
            "https://ok.example/feed": RSS,
            "https://gone.example/feed": 404,
            "https://no.example/feed": 403,
            "https://page.example/": b"<html><body>No feed here</body></html>",
        }
    )
    kept, dropped, unsure = await build_catalog.check(client, feeds, **NO_WAITING)

    assert [feed["title"] for feed in kept] == ["Works"]
    assert {feed["title"]: reason for feed, reason in dropped} == {
        "Gone": "HTTP 404",
        "Refuses us": "HTTP 403",
        "Just a page": "not a feed, and the page doesn't link to one",
    }
    assert unsure == []


async def test_check_keeps_feeds_that_gave_no_answer():
    # No answer says nothing about the feed: the network may be blocking the site.
    feeds = [
        entry("Blocked here", "https://blocked.example/feed"),
        entry("Too slow", "https://slow.example/feed"),
        entry("Server trouble", "https://broken.example/feed"),
    ]
    client = fake_client(
        {
            "https://slow.example/feed": httpx.ReadTimeout("too slow"),
            "https://broken.example/feed": 503,
        }
    )
    kept, dropped, unsure = await build_catalog.check(client, feeds, **NO_WAITING)

    assert [feed["title"] for feed in kept] == ["Blocked here", "Too slow", "Server trouble"]
    assert dropped == []
    assert {feed["title"]: reason for feed, reason in unsure} == {
        "Blocked here": "could not connect (ConnectError)",
        "Too slow": "timed out",
        "Server trouble": "HTTP 503",
    }


async def test_check_stores_the_feed_a_web_page_links_to():
    feeds = [entry("Blog", "https://blog.example")]
    client = fake_client(
        {
            "https://blog.example": b'<link rel="alternate" type="application/atom+xml" href="/atom">',
            "https://blog.example/atom": ATOM,
        }
    )
    kept, dropped, _ = await build_catalog.check(client, feeds, **NO_WAITING)
    assert [feed["url"] for feed in kept] == ["https://blog.example/atom"]
    assert dropped == []


async def test_check_lists_a_feed_once_when_two_addresses_lead_to_it():
    feeds = [entry("The feed", "https://blog.example/atom"), entry("Its page", "https://blog.example")]
    client = fake_client(
        {
            "https://blog.example": b'<link rel="alternate" type="application/atom+xml" href="/atom">',
            "https://blog.example/atom": ATOM,
        }
    )
    kept, _, _ = await build_catalog.check(client, feeds, **NO_WAITING)
    assert [feed["title"] for feed in kept] == ["The feed"]


async def test_check_gives_a_failed_feed_a_second_chance():
    requests = []

    def busy_then_fine(request):
        requests.append(str(request.url))
        if "busy" in str(request.url) and len(requests) <= 2:
            return httpx.Response(429)  # "too many requests" the first time round
        if "gone" in str(request.url):
            return httpx.Response(404)
        return httpx.Response(200, content=RSS)

    client = httpx.AsyncClient(transport=httpx.MockTransport(busy_then_fine))
    feeds = [entry("Busy", "https://busy.example/feed"), entry("Gone", "https://gone.example/feed")]
    kept, dropped, _ = await build_catalog.check(client, feeds, **NO_WAITING)

    assert [feed["title"] for feed in kept] == ["Busy"]
    assert [(feed["title"], reason) for feed, reason in dropped] == [("Gone", "HTTP 404")]
    assert requests.count("https://gone.example/feed") == 2  # tried twice, then given up on

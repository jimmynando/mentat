import httpx
import pytest

from mentat import db, fetch
from tests.fakes import ATOM, RSS, fake_client


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    yield connection
    connection.close()


# --- parsing -----------------------------------------------------------------


def test_parse_rss():
    feed = fetch.parse_feed(RSS)
    assert feed.title == "Sample RSS"
    full, no_guid, bare = feed.articles

    assert full["guid"] == "rss-1"
    assert full["link"] == "https://rss.example.com/full"
    # Content beats summary; dates are converted to UTC (10:00 -03:00 -> 13:00Z).
    assert full["content"] == "<p>The <strong>full</strong> body.</p>"
    assert full["published"] == "2026-12-02T13:00:00+00:00"

    # Without a guid, the link is used instead.
    assert no_guid["guid"] == "https://rss.example.com/no-guid"
    assert no_guid["content"] == "<p>Only a summary.</p>"

    # Without guid and link, a hash of the title keeps it stable across refreshes.
    assert bare["guid"].startswith("sha1:")
    assert bare["guid"] == fetch.parse_feed(RSS).articles[2]["guid"]
    assert bare["published"] is None
    assert bare["link"] is None


def test_parse_atom():
    feed = fetch.parse_feed(ATOM)
    assert feed.title == "Sample Atom"
    one, two = feed.articles

    assert one["guid"] == "urn:uuid:atom-1"
    assert one["content"] == "<p>Atom <em>content</em>.</p>"
    # `published` wins over `updated`, and is converted to UTC.
    assert one["published"] == "2026-12-03T07:15:00+00:00"

    # Falls back to `updated` when there is no `published`.
    assert two["published"] == "2026-11-30T00:00:00+00:00"
    assert two["content"] == "Just a summary."


@pytest.mark.parametrize(
    "data", [b"<html><body>Not a feed</body></html>", b"not xml at all", b""]
)
def test_parse_rejects_non_feed(data):
    with pytest.raises(fetch.FeedError):
        fetch.parse_feed(data)


def test_parse_accepts_empty_feed():
    empty = b'<rss version="2.0"><channel><title>Quiet</title></channel></rss>'
    feed = fetch.parse_feed(empty)
    assert feed.title == "Quiet" and feed.articles == []


# --- downloading -------------------------------------------------------------


async def test_refresh_all_stores_articles_and_titles(conn):
    rss_id = db.add_feed(conn, "https://rss.example.com/feed")
    atom_id = db.add_feed(conn, "https://atom.example.com/feed", "My Atom name")
    client = fake_client(
        {"https://rss.example.com/feed": RSS, "https://atom.example.com/feed": ATOM}
    )

    results = await fetch.refresh_all(conn, client)

    assert {r.feed_id: r.new for r in results} == {rss_id: 3, atom_id: 2}
    assert all(r.error is None for r in results)
    feeds = {f.id: f for f in db.list_feeds_with_unread_counts(conn)}
    assert feeds[rss_id].title == "Sample RSS"  # filled in from the feed
    assert feeds[atom_id].title == "My Atom name"  # user's name kept
    assert feeds[rss_id].unread == 3


async def test_second_refresh_finds_nothing_new(conn):
    db.add_feed(conn, "https://rss.example.com/feed")
    client = fake_client({"https://rss.example.com/feed": RSS})
    await fetch.refresh_all(conn, client)

    (result,) = await fetch.refresh_all(conn, client)

    assert result.new == 0


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (404, "HTTP 404"),
        (httpx.ReadTimeout("slow"), "timed out"),
        (httpx.ConnectError("refused"), "could not connect (ConnectError)"),
        (b"<html>not a feed</html>", "not a valid RSS or Atom feed"),
    ],
)
async def test_errors_are_recorded_per_feed(conn, answer, message):
    good = db.add_feed(conn, "https://rss.example.com/feed")
    bad = db.add_feed(conn, "https://broken.example.com/feed")
    client = fake_client(
        {"https://rss.example.com/feed": RSS, "https://broken.example.com/feed": answer}
    )

    results = {r.feed_id: r for r in await fetch.refresh_all(conn, client)}

    # The broken feed reports its error; the good one still works.
    assert results[bad].error == message
    assert results[good].error is None and results[good].new == 3
    feeds = {f.id: f for f in db.list_feeds_with_unread_counts(conn)}
    assert feeds[bad].last_error == message
    assert feeds[bad].last_fetched is not None


async def test_success_clears_old_error(conn):
    feed_id = db.add_feed(conn, "https://rss.example.com/feed")
    await fetch.refresh_all(conn, fake_client({"https://rss.example.com/feed": 500}))

    await fetch.refresh_all(conn, fake_client({"https://rss.example.com/feed": RSS}))

    (feed,) = db.list_feeds_with_unread_counts(conn)
    assert feed.id == feed_id and feed.last_error is None


async def test_refresh_with_no_feeds(conn):
    assert await fetch.refresh_all(conn, fake_client({})) == []


async def test_parsing_runs_off_the_main_thread(conn, monkeypatch):
    """Big feeds take seconds to parse; doing it on the main thread froze the app."""
    import threading

    threads = []
    real_parse = fetch.parse_feed

    def spy(data):
        threads.append(threading.current_thread())
        return real_parse(data)

    monkeypatch.setattr(fetch, "parse_feed", spy)
    db.add_feed(conn, "https://rss.example.com/feed")
    await fetch.refresh_all(conn, fake_client({"https://rss.example.com/feed": RSS}))

    assert threads and threads[0] is not threading.main_thread()


# --- auto-discovery ----------------------------------------------------------

PAGE = """<!doctype html>
<html><head>
  <link rel="stylesheet" href="/style.css">
  <link rel="alternate" type="application/json" href="/feed.json">
  <link rel="alternate" type="application/atom+xml" href="/atom.xml">
  <link rel="Alternate" type="Application/RSS+XML" href="https://cdn.example.com/rss">
  <link rel="alternate" type="application/atom+xml" href="atom.xml">
</head><body><a href="/other.xml">not a link tag</a></body></html>"""


def test_find_feed_links():
    assert fetch.find_feed_links(PAGE, "https://blog.example.com/posts/") == [
        "https://blog.example.com/atom.xml",  # made absolute
        "https://cdn.example.com/rss",  # case doesn't matter
        "https://blog.example.com/posts/atom.xml",  # relative to the page
    ]


def test_find_feed_links_none():
    assert fetch.find_feed_links("<html><body>hi</body></html>", "https://a.example") == []
    assert fetch.find_feed_links("", "https://a.example") == []


def page_linking_to(href: str) -> bytes:
    return f'<link rel="alternate" type="application/rss+xml" href="{href}">'.encode()


async def test_add_a_feed_directly(conn):
    client = fake_client({"https://rss.example.com/feed": RSS})
    result = await fetch.add_and_fetch(conn, "https://rss.example.com/feed", client=client)
    assert (result.url, result.new, result.error, result.already) == (
        "https://rss.example.com/feed", 3, None, False
    )
    assert db.get_feed(conn, result.feed_id).title == "Sample RSS"


async def test_add_a_web_page_subscribes_to_its_feed(conn):
    client = fake_client({
        "https://blog.example.com": page_linking_to("/feed.xml"),
        "https://blog.example.com/feed.xml": RSS,
    })
    result = await fetch.add_and_fetch(conn, "https://blog.example.com", client=client)
    assert result.url == "https://blog.example.com/feed.xml"
    assert result.new == 3 and result.error is None
    assert [f.url for f in db.list_feeds_with_unread_counts(conn)] == [result.url]


@pytest.mark.parametrize(
    "routes, message",
    [
        ({"https://blog.example.com": b"<html>no feed here</html>"}, "doesn't link to one"),
        ({"https://blog.example.com": page_linking_to("/gone.xml")}, "could not connect"),
        ({"https://blog.example.com": 404}, "HTTP 404"),
    ],
)
async def test_add_failures_keep_nothing(conn, routes, message):
    result = await fetch.add_and_fetch(conn, "https://blog.example.com", client=fake_client(routes))
    assert message in result.error
    assert result.feed_id is None
    assert db.list_feeds_with_unread_counts(conn) == []


async def test_add_existing_feed_skips_the_network(conn):
    feed_id = db.add_feed(conn, "https://rss.example.com/feed")
    result = await fetch.add_and_fetch(conn, "https://rss.example.com/feed", client=fake_client({}))
    assert result.already and result.feed_id == feed_id and result.error is None


async def test_add_page_whose_feed_we_already_have(conn):
    feed_id = db.add_feed(conn, "https://rss.example.com/feed", "Mine")
    client = fake_client({
        "https://blog.example.com": page_linking_to("https://rss.example.com/feed"),
        "https://rss.example.com/feed": RSS,
    })
    result = await fetch.add_and_fetch(conn, "https://blog.example.com", client=client)
    assert result.already and result.feed_id == feed_id
    assert len(db.list_feeds_with_unread_counts(conn)) == 1


async def test_relative_links_follow_redirects(conn):
    """A link is relative to where the page ended up, not to what was typed."""

    def handler(request: httpx.Request) -> httpx.Response:
        match str(request.url):
            case "https://old.example.com/":
                return httpx.Response(301, headers={"Location": "https://new.example.com/blog/"})
            case "https://new.example.com/blog/":
                return httpx.Response(200, content=page_linking_to("feed.xml"))
            case "https://new.example.com/blog/feed.xml":
                return httpx.Response(200, content=RSS)
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    result = await fetch.add_and_fetch(conn, "https://old.example.com/", client=client)
    assert result.url == "https://new.example.com/blog/feed.xml"

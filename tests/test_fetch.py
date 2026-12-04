from pathlib import Path

import httpx
import pytest

from rss_reader import db, fetch

FIXTURES = Path(__file__).parent / "fixtures"
RSS = (FIXTURES / "sample_rss.xml").read_bytes()
ATOM = (FIXTURES / "sample_atom.xml").read_bytes()


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    yield connection
    connection.close()


def fake_client(routes: dict) -> httpx.AsyncClient:
    """An httpx client that answers from `routes` instead of the network.

    Each value is either bytes (served with status 200), an int status code,
    or an exception to raise.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        answer = routes[str(request.url)]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, content=answer)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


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

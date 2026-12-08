"""Drive the real app with Textual's pilot (a simulated keyboard and screen)."""

import asyncio

import httpx
import pytest
from textual.content import Content

from mentat import catalog, config, db, fetch, online
from mentat.app import DEFAULT_THEME, AddFeedScreen, BusyScreen, MentatApp, SearchScreen
from mentat.catalog import CatalogFeed
from tests.fakes import ATOM, RSS, fake_client, feedly_answer

SIZE = (120, 36)


@pytest.fixture
def conn(tmp_path):
    """A database with two feeds, filled from the fixture files (no network)."""
    connection = db.connect(tmp_path / "test.db")
    for url, data in (("https://rss.example.com/feed", RSS), ("https://atom.example.com/feed", ATOM)):
        parsed = fetch.parse_feed(data)
        feed_id = db.add_feed(connection, url)
        db.upsert_articles(connection, feed_id, parsed.articles)
        db.record_fetch(connection, feed_id, title=parsed.title)
    yield connection
    connection.close()


def make_app(conn, **options):
    """The app without its startup refresh, so tests control when fetching happens."""
    return MentatApp(conn, refresh_on_start=False, **options)


def ids(app, selector):
    """The ids of the (enabled) rows in one of the lists."""
    return [o.id for o in app.query_one(selector).options if not o.disabled]


def unread(conn):
    return {f.display_title: f.unread for f in db.list_feeds_with_unread_counts(conn)}


async def test_starts_on_first_feed(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE):
        assert app.focused.id == "feeds"
        assert len(ids(app, "#feeds")) == 2
        # Feeds are sorted by name, so "Sample Atom" comes first, with 2 articles.
        assert app.query_one("#articles").border_title == "Sample Atom"
        assert len(ids(app, "#articles")) == 2


async def test_enter_opens_article_and_marks_it_read(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter")  # feed -> its articles
        assert app.focused.id == "articles"

        await pilot.press("j", "enter")  # second article
        await pilot.pause()

        assert str(app.query_one("#reader-title").content) == "Atom updated only"
        assert unread(conn)["Sample Atom"] == 1
        assert app.focused.id == "articles"  # focus stays, so j + enter reads the next


async def test_moving_highlight_does_not_mark_read(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter", "j", "k", "j")
        assert unread(conn) == {"Sample Atom": 2, "Sample RSS": 3}


async def test_j_k_switch_feeds(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("j")
        await pilot.pause()
        assert app.query_one("#articles").border_title == "Sample RSS"
        assert len(ids(app, "#articles")) == 3


async def test_ctrl_arrows_and_esc_move_between_panes(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        steps = [
            ("ctrl+right", "articles"),
            ("ctrl+down", "reader"),
            ("ctrl+up", "articles"),
            ("ctrl+left", "feeds"),
            ("ctrl+left", "feeds"),  # nothing further left
            ("tab", "articles"),
            ("ctrl+down", "reader"),
            ("ctrl+left", "feeds"),
            ("ctrl+right", "articles"),
            ("ctrl+down", "reader"),
            ("escape", "articles"),
            ("escape", "feeds"),
            ("escape", "feeds"),  # already at the top
        ]
        for key, expected in steps:
            await pilot.press(key)
            assert app.focused.id == expected, f"after {key}"


async def test_m_toggles_read(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("ctrl+right", "m")
        assert unread(conn)["Sample Atom"] == 1
        await pilot.press("m")
        assert unread(conn)["Sample Atom"] == 2


async def test_mark_all_read(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("A")
        assert unread(conn) == {"Sample Atom": 0, "Sample RSS": 3}
        assert "0 unread" in app.query_one("#articles").border_subtitle


async def test_unread_only(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter", "enter")  # read the first article
        await pilot.press("u")
        assert len(ids(app, "#articles")) == 1
        assert "unread only" in app.query_one("#articles").border_subtitle
        await pilot.press("u")
        assert len(ids(app, "#articles")) == 2


async def test_delete_asks_first(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("d", "n")
        assert len(db.list_feeds_with_unread_counts(conn)) == 2

        await pilot.press("d", "y")
        await pilot.pause()
        assert [f.title for f in db.list_feeds_with_unread_counts(conn)] == ["Sample RSS"]
        assert app.query_one("#articles").border_title == "Sample RSS"


async def test_add_feed_dialog(conn, monkeypatch):
    routes = {"https://new.example.com/feed": RSS}
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))
    db.remove_feed(conn, db.list_feeds_with_unread_counts(conn)[1].id)  # remove Sample RSS

    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a")
        await pilot.press(*"new.example.com/feed")  # https:// is added for us
        await pilot.press("enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.query_one("#articles").border_title == "Sample RSS"  # jumps to it
        assert len(ids(app, "#feeds")) == 2


async def test_add_web_page_finds_its_feed(conn, monkeypatch):
    routes = {
        "https://blog.example.com": b'<link rel="alternate" type="application/atom+xml" href="/atom">',
        "https://blog.example.com/atom": ATOM,
    }
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))
    db.remove_feed(conn, db.list_feeds_with_unread_counts(conn)[0].id)  # remove Sample Atom

    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", *"blog.example.com", "enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.query_one("#articles").border_title == "Sample Atom"
        assert "https://blog.example.com/atom" in {f.url for f in app.feeds.values()}


async def test_add_existing_feed_jumps_to_it(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", *"rss.example.com/feed", "enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.query_one("#articles").border_title == "Sample RSS"
        assert len(ids(app, "#feeds")) == 2


async def test_add_dialog_esc_cancels(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", "x", "escape")
        assert len(ids(app, "#feeds")) == 2
        assert app.focused.id == "feeds"


async def test_typing_in_dialog_does_not_trigger_shortcuts(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", "q", "d", "r", "m", "escape")  # would quit/delete/…
        assert app.is_running
        assert len(ids(app, "#feeds")) == 2
        assert unread(conn) == {"Sample Atom": 2, "Sample RSS": 3}


async def test_refresh(conn, monkeypatch):
    new_rss = RSS.replace(b"rss-1", b"rss-1-new")
    routes = {"https://rss.example.com/feed": new_rss, "https://atom.example.com/feed": 500}
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))

    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert unread(conn)["Sample RSS"] == 4
        assert app.feeds[db.list_feeds_with_unread_counts(conn)[0].id].last_error == "HTTP 500"


async def test_empty_database_shows_hint(tmp_path):
    conn = db.connect(tmp_path / "empty.db")
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        (option,) = app.query_one("#articles").options
        assert "Press a to add one" in str(option.prompt)
        await pilot.press("enter", "m", "o", "A", "d", "u")  # nothing to act on: no crash
        assert app.is_running
    conn.close()


# --- opening in the browser --------------------------------------------------


def atom_articles(conn):
    """Sample Atom's articles in the order the list shows them."""
    feed = next(f for f in db.list_feeds_with_unread_counts(conn) if f.title == "Sample Atom")
    return db.list_articles(conn, feed.id)


async def test_o_opens_the_highlighted_article_in_the_browser(conn, opened):
    first, second = atom_articles(conn)
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("o")  # from the feeds pane: the highlighted article
        assert opened == [first.link]
        assert unread(conn)["Sample Atom"] == 1  # reading it there counts as reading it

        await pilot.press("enter", "j", "o")  # from the article list
        assert opened == [first.link, second.link]
        assert unread(conn)["Sample Atom"] == 0


async def test_o_in_the_reader_opens_the_article_being_read(conn, opened):
    first, second = atom_articles(conn)
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter", "j", "enter")  # read the second article
        await pilot.press("k", "ctrl+down")  # highlight the first, then go to the reader
        assert app.focused.id == "reader"

        await pilot.press("o")
        assert opened == [second.link]


async def test_o_only_opens_web_addresses(conn, opened):
    feed = db.list_feeds_with_unread_counts(conn)[0]
    conn.execute("DELETE FROM articles WHERE feed_id = ?", (feed.id,))
    conn.commit()
    db.upsert_articles(
        conn,
        feed.id,
        [
            {"guid": "local", "title": "A local file", "link": "file:///etc/passwd"},
            {"guid": "none", "title": "No link at all"},
        ],
    )
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter", "o", "j", "o")
        assert opened == []
        assert unread(conn)[feed.display_title] == 2  # nothing was opened, so nothing was read


async def test_o_copes_when_the_article_is_not_in_the_list(conn, opened):
    first, _ = atom_articles(conn)
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter", "enter", "m")  # read the first article, then mark it unread
        await pilot.press("ctrl+left", "j")  # the list now shows the other feed
        await pilot.press("ctrl+right", "ctrl+down", "o")  # into the reader, and open it
        await pilot.pause()

        assert opened == [first.link]
        assert app.is_running
        assert unread(conn)["Sample Atom"] == 1  # marked read, though it wasn't on screen


# --- finding feeds -----------------------------------------------------------

NEW_URL = "https://new.example.com/feed"
RSS_URL = "https://rss.example.com/feed"  # already subscribed in `conn`


@pytest.fixture
def small_catalog(monkeypatch):
    """Replace the built-in catalog with a few known feeds; add more to the list."""
    feeds = [
        CatalogFeed("Real Python", NEW_URL, "Python tutorials", "Programming", "topic"),
        CatalogFeed("Sample RSS", RSS_URL, "Python news", "Tech", "topic"),
        CatalogFeed("Daily Bugle", "https://bugle.example/rss", "", "News", "topic"),
        CatalogFeed("R7", "https://r7.example/feed", "", "Brazil", "country"),
    ]
    monkeypatch.setattr(catalog, "load", lambda: feeds)
    return feeds


@pytest.fixture
def catalog_only():
    """Turn the online search off, as `online_search = false` in the settings does."""
    config.set_value("online_search", False)


@pytest.fixture
def no_delay(monkeypatch):
    """Ask Feedly almost at once instead of half a second after the last key."""
    monkeypatch.setattr(SearchScreen, "ONLINE_DELAY", 0.01)


def rows(app):
    """The ids of the rows that can be picked in the search screen's list."""
    return [o.id for o in app.screen.query_one("#results").options if not o.disabled]


def highlighted(app):
    option = app.screen.query_one("#results").highlighted_option
    return option.id if option else None


def text_of(app, selector):
    return str(app.screen.query_one(selector).content)


async def test_slash_opens_search_on_the_categories(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash")
        assert isinstance(app.screen, SearchScreen)
        assert app.focused.id == "topic"
        assert rows(app) == ["News", "Programming", "Tech", "Brazil"]  # topics, then countries
        assert highlighted(app) == "News"


async def test_search_lists_matches_as_you_type(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"pyth")
        await pilot.pause()
        assert rows(app) == [NEW_URL, RSS_URL]
        assert text_of(app, "#search-title") == "Find feeds · 2 in the catalog"
        # Below the list: the highlighted feed's address and description.
        assert text_of(app, "#search-address") == NEW_URL
        assert text_of(app, "#search-about") == "Python tutorials"

        await pilot.press("down")
        await pilot.pause()
        assert text_of(app, "#search-address") == RSS_URL


async def test_search_marks_feeds_you_already_have(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"python")
        await pilot.pause()
        markers = {
            option.id: str(option.prompt.columns[0]._cells[0])
            for option in app.screen.query_one("#results").options
        }
        assert markers == {NEW_URL: "", RSS_URL: "✓"}


async def test_search_enter_subscribes(conn, small_catalog, catalog_only, monkeypatch):
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client({NEW_URL: RSS}))
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"real", "enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert not isinstance(app.screen, SearchScreen)  # the dialog closed
        assert len(ids(app, "#feeds")) == 3
        assert app.feeds[app.feed_id].url == NEW_URL  # and the reader jumped to the feed


async def test_search_enter_on_a_feed_you_have_jumps_to_it(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"python", "down", "enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.query_one("#articles").border_title == "Sample RSS"
        assert len(ids(app, "#feeds")) == 2


async def test_search_a_broken_feed_is_not_added(conn, small_catalog, catalog_only):
    app = make_app(conn)  # the test network answers nothing: every feed is "down"
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"real", "enter")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert len(ids(app, "#feeds")) == 2


async def test_search_browse_a_category_and_come_back(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", "down", "enter")  # News -> Programming, open it
        await pilot.pause()
        assert rows(app) == [NEW_URL]
        assert text_of(app, "#search-title") == "Find feeds · Programming"

        await pilot.press("escape")  # back to the categories, where we were
        await pilot.pause()
        assert highlighted(app) == "Programming"

        await pilot.press("escape")  # and out
        assert not isinstance(app.screen, SearchScreen)
        assert app.focused.id == "feeds"


async def test_search_typing_inside_a_category_searches_everything(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", "enter", *"python")  # inside News, then type
        await pilot.pause()
        assert rows(app) == [NEW_URL, RSS_URL]

        await pilot.press("escape")  # no longer in a category: esc closes
        assert not isinstance(app.screen, SearchScreen)


async def test_search_tab_goes_back_to_the_categories(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"python", "tab")
        await pilot.pause()
        assert app.screen.query_one("#topic").value == ""
        assert rows(app) == ["News", "Programming", "Tech", "Brazil"]


async def test_search_without_matches(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"knitting")
        await pilot.pause()
        assert rows(app) == []
        (note,) = app.screen.query_one("#results").options
        assert "No feeds in the catalog match “knitting”" in str(note.prompt)

        await pilot.press("enter", "down", "pagedown")  # nothing to pick: no crash
        assert isinstance(app.screen, SearchScreen)
        assert len(ids(app, "#feeds")) == 2


async def test_search_shows_only_the_best_matches(conn, small_catalog, catalog_only):
    small_catalog += [
        CatalogFeed(f"Chess {n:02}", f"https://chess{n}.example/feed", "", "Chess", "topic")
        for n in range(60)
    ]
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"chess")
        await pilot.pause()
        assert len(rows(app)) == 50
        assert text_of(app, "#search-title") == "Find feeds · 60 in the catalog, showing the best 50"

        for _ in range(8):  # paging past the end stops on the last row
            await pilot.press("pagedown")
        assert highlighted(app) == "https://chess49.example/feed"


async def test_search_paging_up_stops_on_the_first_row(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", "down", "pageup")  # above News is only a heading
        assert highlighted(app) == "News"


async def test_typing_in_search_does_not_trigger_shortcuts(conn, small_catalog, catalog_only):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", "q", "d", "r", "m", "slash", "escape")
        assert app.is_running
        assert not isinstance(app.screen, SearchScreen)
        assert len(ids(app, "#feeds")) == 2
        assert unread(conn) == {"Sample Atom": 2, "Sample RSS": 3}


# --- finding feeds online ----------------------------------------------------

WEEKLY_URL = "https://weekly.example/feed"
PYTHON_ANSWER = feedly_answer(
    (WEEKLY_URL, "Python Weekly", 1984, "The week in Python"),
    (RSS_URL, "Sample RSS, as Feedly calls it", 50),  # the catalog lists it already
    ("https://pyfound.example/atom", "PSF News", 1),
)


def notes(app):
    """The text of the rows that can't be picked: headings and messages."""
    return [str(o.prompt) for o in app.screen.query_one("#results").options if o.disabled]


async def settle(app, pilot):
    """Let a pending online search start and finish."""
    await pilot.pause(0.05)  # longer than the shortened wait before asking Feedly
    await app.workers.wait_for_complete()
    await pilot.pause()


async def test_online_feeds_appear_under_the_catalog_ones(conn, small_catalog, no_delay, monkeypatch):
    routes = {online.search_url("python"): PYTHON_ANSWER}
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"python")
        await settle(app, pilot)

        assert rows(app) == [NEW_URL, RSS_URL, WEEKLY_URL, "https://pyfound.example/atom"]
        assert notes(app) == ["In the catalog", "Online, from Feedly"]
        assert highlighted(app) == NEW_URL  # the highlight didn't move when they arrived

        await pilot.press("down", "down")  # onto the first online feed
        await pilot.pause()
        assert text_of(app, "#search-address") == WEEKLY_URL
        assert text_of(app, "#search-about") == "The week in Python"
        last = app.screen.query_one("#results").highlighted_option.prompt
        assert str(last.columns[2]._cells[0]) == "2.0k readers"


async def test_online_feed_can_be_subscribed_to(conn, small_catalog, no_delay, monkeypatch):
    routes = {
        online.search_url("knitting"): feedly_answer(("https://yarn.example/rss", "Yarn", 7)),
        "https://yarn.example/rss": RSS,
    }
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"knitting")
        await settle(app, pilot)
        # The catalog has nothing, so the first online feed is highlighted.
        assert notes(app) == ["No feeds in the catalog match “knitting”.", "Online, from Feedly"]
        assert highlighted(app) == "https://yarn.example/rss"

        await pilot.press("enter")
        await settle(app, pilot)
        assert app.feeds[app.feed_id].url == "https://yarn.example/rss"


async def test_online_search_says_so_when_it_fails(conn, small_catalog, no_delay):
    app = make_app(conn)  # the test network doesn't know Feedly: "offline"
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"python")
        await settle(app, pilot)
        assert rows(app) == [NEW_URL, RSS_URL]  # the catalog's matches still stand
        assert notes(app)[-1] == "Could not search online: could not connect (ConnectError)"


async def test_online_search_with_nothing_new(conn, small_catalog, no_delay, monkeypatch):
    routes = {online.search_url("python"): feedly_answer((RSS_URL, "Already listed", 5))}
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"python")
        await settle(app, pilot)
        assert rows(app) == [NEW_URL, RSS_URL]
        assert notes(app)[-1] == "Nothing more found online."


async def test_online_search_waits_until_you_stop_typing(conn, small_catalog, monkeypatch):
    asked = []

    def feedly(request):
        asked.append(request.url.params["query"])
        return httpx.Response(200, content=PYTHON_ANSWER)

    monkeypatch.setattr(
        fetch, "make_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(feedly))
    )
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"python")  # six key presses, no pause after the last
        await pilot.pause()
        assert asked == []  # nothing sent yet
        assert notes(app)[-1] == "searching…"

        await pilot.pause(0.7)  # longer than the half second mentat waits
        await settle(app, pilot)
        assert asked == ["python"]  # one request, for the whole word
        assert WEEKLY_URL in rows(app)


async def test_online_results_follow_what_is_in_the_box(conn, small_catalog, no_delay, monkeypatch):
    routes = {
        online.search_url("py"): feedly_answer(("https://pypy.example/feed", "PyPy", 9)),
        online.search_url("python"): PYTHON_ANSWER,
    }
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"py")
        await settle(app, pilot)
        assert "https://pypy.example/feed" in rows(app)

        await pilot.press(*"thon")
        await settle(app, pilot)
        assert "https://pypy.example/feed" not in rows(app)  # the old answer is gone
        assert WEEKLY_URL in rows(app)

        await pilot.press("tab")  # back to the categories: nothing online there
        await settle(app, pilot)
        assert rows(app) == ["News", "Programming", "Tech", "Brazil"]


async def test_a_single_letter_is_not_sent_online(conn, small_catalog, no_delay, monkeypatch):
    async def must_not_run(query):
        raise AssertionError("the topic was sent online")

    monkeypatch.setattr(online, "search", must_not_run)
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", "p")
        await settle(app, pilot)
        assert rows(app) == [NEW_URL, RSS_URL]
        assert notes(app) == []


async def test_nothing_is_sent_when_online_search_is_off(
    conn, small_catalog, catalog_only, no_delay, monkeypatch
):
    async def must_not_run(query):
        raise AssertionError("the topic was sent online")

    monkeypatch.setattr(online, "search", must_not_run)
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("slash", *"python")
        await settle(app, pilot)
        assert rows(app) == [NEW_URL, RSS_URL]
        assert notes(app) == []


# --- the loading popup -------------------------------------------------------


@pytest.fixture
def slow_network(monkeypatch):
    """A network that takes a moment to answer, so the popup is seen while loading.

    Returns the address -> answer map to fill in (bytes, or an int status code);
    addresses not in it answer 404. Its "wait" entry is how long answers take.
    """
    routes = {"wait": 0.6}

    async def handler(request):
        await asyncio.sleep(routes["wait"])
        answer = routes.get(str(request.url), 404)
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, content=answer)

    monkeypatch.setattr(
        fetch, "make_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return routes


@pytest.fixture
def brief_news(monkeypatch):
    """Good news closes sooner, so tests don't wait long for it."""
    monkeypatch.setattr(BusyScreen, "GOOD_NEWS_SECONDS", 0.3)


def popup(app):
    """What the loading popup says (message, hint), or None when it isn't up."""
    if not isinstance(app.screen, BusyScreen):
        return None
    hint = app.screen.query_one("#busy-hint")
    return (
        str(app.screen.query_one("#busy-message").content),
        str(hint.content) if hint.display else None,
    )


async def test_adding_a_feed_locks_the_screen_until_it_is_done(conn, slow_network, brief_news):
    slow_network["https://new.example.com/feed"] = RSS.replace(b"Sample RSS", b"Brand New")
    slow_network["wait"] = 1.0  # long enough to press a row of keys meanwhile
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", *"new.example.com/feed", "enter")
        await pilot.pause(0.1)
        message, hint = popup(app)
        assert message.endswith(" Adding https://new.example.com/feed…")
        assert hint == "esc to cancel"

        await pilot.press("d", "a", "r", "slash", "ctrl+p", "q", "enter", "j")  # all locked
        assert popup(app) is not None and len(app.screen_stack) == 2
        assert app.is_running

        await app.workers.wait_for_complete()
        await pilot.pause()
        assert popup(app) == ("✓ Added Brand New (3 articles)", None)

        await pilot.pause(0.5)  # good news closes by itself
        assert popup(app) is None
        assert app.query_one("#articles").border_title == "Brand New"  # jumped to it
        assert len(ids(app, "#feeds")) == 3  # and none of those keys did anything


async def test_a_failed_add_stays_until_a_key_is_pressed(conn, brief_news):
    app = make_app(conn)  # the test network answers nothing: every feed is "down"
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", *"gone.example.com", "enter")
        await app.workers.wait_for_complete()
        await pilot.pause(0.5)  # longer than good news stays up
        message, hint = popup(app)
        assert message.startswith("! Could not add https://gone.example.com\n")
        assert "could not connect" in message
        assert hint == "press any key to close"

        await pilot.press("d")  # any key closes it, and does nothing else
        assert popup(app) is None
        assert app.focused.id == "feeds"
        assert len(ids(app, "#feeds")) == 2


async def test_adding_a_feed_you_have_says_so(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", *"rss.example.com/feed", "enter")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert popup(app) == ("✓ Already subscribed to Sample RSS", None)


async def test_esc_cancels_an_add(conn, slow_network):
    slow_network["https://new.example.com/feed"] = RSS
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", *"new.example.com/feed", "enter")
        await pilot.pause(0.1)
        await pilot.press("escape")
        assert popup(app) is None
        assert app.focused.id == "feeds"

        await pilot.pause(0.9)  # long enough for the answer to have arrived
        assert len(db.list_feeds_with_unread_counts(conn)) == 2  # nothing was added


async def test_refresh_shows_the_popup_and_reports_failures(conn, slow_network):
    slow_network["https://rss.example.com/feed"] = RSS.replace(b"rss-1", b"rss-1-new")
    slow_network["https://atom.example.com/feed"] = 500
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("r")
        await pilot.pause(0.1)
        message, hint = popup(app)
        assert message.endswith(" Fetching 2 feeds…")
        assert hint == "esc to cancel"

        await app.workers.wait_for_complete()
        await pilot.pause()
        assert popup(app) == ("! 1 new article\n  1 failed: Sample Atom", "press any key to close")

        await pilot.press("space")
        assert popup(app) is None
        assert unread(conn)["Sample RSS"] == 4


async def test_esc_cancels_a_refresh(conn, slow_network):
    slow_network["https://rss.example.com/feed"] = RSS.replace(b"rss-1", b"rss-1-new")
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("r")
        await pilot.pause(0.1)
        await pilot.press("escape")
        assert popup(app) is None
        assert not app.refreshing
        assert "refreshing" not in str(app.query_one("#status").content)
        await pilot.pause(0.9)
        assert unread(conn)["Sample RSS"] == 3  # the answer came too late to count

        await pilot.press("r")  # and refreshing again works
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert not app.refreshing
        assert unread(conn)["Sample RSS"] == 4


async def test_automatic_refresh_shows_the_popup_too(conn, slow_network, brief_news):
    slow_network["https://rss.example.com/feed"] = RSS.replace(b"rss-1", b"rss-1-new")
    slow_network["https://atom.example.com/feed"] = 500
    app = MentatApp(conn)  # the real default: refresh on start
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.1)
        assert popup(app)[0].endswith(" Fetching 2 feeds…")

        await app.workers.wait_for_complete()
        await pilot.pause()
        # Failures are left to the ! markers in the list, so this is good news.
        assert popup(app) == ("✓ 1 new article", None)
        await pilot.pause(0.5)
        assert popup(app) is None


async def test_automatic_refresh_with_nothing_new_just_closes(conn, monkeypatch):
    routes = {"https://rss.example.com/feed": RSS, "https://atom.example.com/feed": ATOM}
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert popup(app) is None
        assert app.focused.id == "feeds"


async def test_refresh_does_not_interrupt_a_dialog(conn, slow_network):
    slow_network["https://rss.example.com/feed"] = RSS.replace(b"rss-1", b"rss-1-new")
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", "x")
        app.start_refresh(quiet=True)  # as the timer does every few minutes
        await pilot.pause(0.1)
        assert isinstance(app.screen, AddFeedScreen)  # no popup over what you are typing
        assert app.refreshing

        await app.workers.wait_for_complete()
        await pilot.pause()
        assert isinstance(app.screen, AddFeedScreen)
        assert unread(conn)["Sample RSS"] == 4  # it still fetched, in the background


async def test_ctrl_q_still_quits_while_loading(conn, slow_network):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("r")
        await pilot.pause(0.1)
        assert popup(app) is not None
        await pilot.press("ctrl+q")
        await pilot.pause(0.1)
    assert app.return_code == 0  # it quit, without an error on the way out


# --- refreshing, status, errors, theme ---------------------------------------


async def test_refreshes_on_start(conn, monkeypatch):
    routes = {"https://rss.example.com/feed": RSS.replace(b"rss-1", b"rss-1-new")}
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))

    app = MentatApp(conn)  # the real default: refresh on start
    async with app.run_test(size=SIZE) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert unread(conn)["Sample RSS"] == 4
        assert str(app.query_one("#status").content) == "updated just now"


async def test_status_shows_previous_fetch_time(conn):
    conn.execute("UPDATE feeds SET last_fetched = '2026-01-01T00:00:00+00:00'")
    conn.commit()
    app = make_app(conn)
    async with app.run_test(size=SIZE):
        assert str(app.query_one("#status").content).startswith("updated ")
        assert app.last_refresh.year == 2026


async def test_second_refresh_waits_for_the_first(conn, monkeypatch):
    requests = []

    async def slow_network(request):
        requests.append(request.url)
        await asyncio.sleep(0.3)  # still downloading when r is pressed again
        return httpx.Response(200, content=RSS)

    monkeypatch.setattr(
        fetch, "make_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(slow_network))
    )
    app = make_app(conn)
    async with app.run_test(size=SIZE):
        for _ in range(3):  # like pressing r three times in a row
            app.action_refresh_feeds()
        assert app.refreshing
        assert "refreshing" in str(app.query_one("#status").content)
        await app.workers.wait_for_complete()
        assert len(requests) == 2  # one refresh of the two feeds, not three


async def test_failed_feed_is_marked(conn):
    atom = next(f for f in db.list_feeds_with_unread_counts(conn) if f.title == "Sample Atom")
    db.record_fetch(conn, atom.id, error="timed out")
    app = make_app(conn)
    async with app.run_test(size=SIZE):
        first_feed = app.query_one("#feeds").options[0].prompt
        marker = first_feed.columns[0]._cells[0]
        assert str(marker) == "!"
        assert "! timed out" in str(app.query_one("#articles").border_subtitle)


async def test_brackets_in_feed_title_are_kept(conn):
    feed = db.list_feeds_with_unread_counts(conn)[0]
    conn.execute("UPDATE feeds SET title = ? WHERE id = ?", ("My [bold]news[/] [x]", feed.id))
    conn.commit()
    app = make_app(conn)
    async with app.run_test(size=SIZE):
        shown = Content.from_markup(app.query_one("#articles").border_title).plain
        assert shown == "My [bold]news[/] [x]"


async def test_theme_is_loaded_from_config(conn):
    config.set_value("theme", "nord")
    app = make_app(conn)
    async with app.run_test(size=SIZE):
        assert app.theme == "nord"


async def test_unknown_theme_falls_back_to_default(conn):
    config.set_value("theme", "no-such-theme")
    app = make_app(conn)
    async with app.run_test(size=SIZE):
        assert app.theme == DEFAULT_THEME


async def test_changing_theme_saves_it_and_recolours(conn):
    app = make_app(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert not config.path().exists()  # starting up doesn't write settings

        app.theme = "dracula"
        await pilot.pause()

        assert config.load() == {"theme": "dracula"}
        dot = app.query_one("#feeds").options[0].prompt.columns[0]._cells[0]
        assert dot.style == app.get_css_variables()["accent"]


async def test_long_titles_stay_on_one_line(conn):
    feed = db.list_feeds_with_unread_counts(conn)[0]
    db.upsert_articles(conn, feed.id, [{"guid": "long", "title": "word " * 60}])
    app = make_app(conn)
    async with app.run_test(size=(80, 30)) as pilot:
        await pilot.pause()
        articles = app.query_one("#articles")
        assert articles.virtual_size.height == articles.option_count  # one line each

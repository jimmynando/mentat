"""Drive the real app with Textual's pilot (a simulated keyboard and screen)."""

import asyncio

import httpx
import pytest
from textual.content import Content

from mentat import config, db, fetch
from mentat.app import DEFAULT_THEME, MentatApp
from tests.fakes import ATOM, RSS, fake_client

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
        await pilot.press("enter", "m", "A", "d", "u")  # nothing to act on: no crash
        assert app.is_running
    conn.close()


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

        app.theme = "gruvbox"
        await pilot.pause()

        assert config.load() == {"theme": "gruvbox"}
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

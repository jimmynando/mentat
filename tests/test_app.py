"""Drive the real app with Textual's pilot (a simulated keyboard and screen)."""

import pytest

from mentat import db, fetch
from mentat.app import MentatApp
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


def ids(app, selector):
    """The ids of the (enabled) rows in one of the lists."""
    return [o.id for o in app.query_one(selector).options if not o.disabled]


def unread(conn):
    return {f.display_title: f.unread for f in db.list_feeds_with_unread_counts(conn)}


async def test_starts_on_first_feed(conn):
    app = MentatApp(conn)
    async with app.run_test(size=SIZE):
        assert app.focused.id == "feeds"
        assert len(ids(app, "#feeds")) == 2
        # Feeds are sorted by name, so "Sample Atom" comes first, with 2 articles.
        assert app.query_one("#articles").border_title == "Sample Atom"
        assert len(ids(app, "#articles")) == 2


async def test_enter_opens_article_and_marks_it_read(conn):
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter")  # feed -> its articles
        assert app.focused.id == "articles"

        await pilot.press("j", "enter")  # second article
        await pilot.pause()

        assert str(app.query_one("#reader-title").content) == "Atom updated only"
        assert unread(conn)["Sample Atom"] == 1
        assert app.focused.id == "articles"  # focus stays, so j + enter reads the next


async def test_moving_highlight_does_not_mark_read(conn):
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter", "j", "k", "j")
        assert unread(conn) == {"Sample Atom": 2, "Sample RSS": 3}


async def test_j_k_switch_feeds(conn):
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("j")
        await pilot.pause()
        assert app.query_one("#articles").border_title == "Sample RSS"
        assert len(ids(app, "#articles")) == 3


async def test_ctrl_arrows_and_esc_move_between_panes(conn):
    app = MentatApp(conn)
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
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("ctrl+right", "m")
        assert unread(conn)["Sample Atom"] == 1
        await pilot.press("m")
        assert unread(conn)["Sample Atom"] == 2


async def test_mark_all_read(conn):
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("A")
        assert unread(conn) == {"Sample Atom": 0, "Sample RSS": 3}
        assert "0 unread" in app.query_one("#articles").border_subtitle


async def test_unread_only(conn):
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("enter", "enter")  # read the first article
        await pilot.press("u")
        assert len(ids(app, "#articles")) == 1
        assert "unread only" in app.query_one("#articles").border_subtitle
        await pilot.press("u")
        assert len(ids(app, "#articles")) == 2


async def test_delete_asks_first(conn):
    app = MentatApp(conn)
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

    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a")
        await pilot.press(*"new.example.com/feed")  # https:// is added for us
        await pilot.press("enter")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert app.query_one("#articles").border_title == "Sample RSS"  # jumps to it
        assert len(ids(app, "#feeds")) == 2


async def test_add_dialog_esc_cancels(conn):
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", "x", "escape")
        assert len(ids(app, "#feeds")) == 2
        assert app.focused.id == "feeds"


async def test_typing_in_dialog_does_not_trigger_shortcuts(conn):
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("a", "q", "d", "r", "m", "escape")  # would quit/delete/…
        assert app.is_running
        assert len(ids(app, "#feeds")) == 2
        assert unread(conn) == {"Sample Atom": 2, "Sample RSS": 3}


async def test_refresh(conn, monkeypatch):
    new_rss = RSS.replace(b"rss-1", b"rss-1-new")
    routes = {"https://rss.example.com/feed": new_rss, "https://atom.example.com/feed": 500}
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))

    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert unread(conn)["Sample RSS"] == 4
        assert app.feeds[db.list_feeds_with_unread_counts(conn)[0].id].last_error == "HTTP 500"


async def test_empty_database_shows_hint(tmp_path):
    conn = db.connect(tmp_path / "empty.db")
    app = MentatApp(conn)
    async with app.run_test(size=SIZE) as pilot:
        (option,) = app.query_one("#articles").options
        assert "Press a to add one" in str(option.prompt)
        await pilot.press("enter", "m", "A", "d", "u")  # nothing to act on: no crash
        assert app.is_running
    conn.close()

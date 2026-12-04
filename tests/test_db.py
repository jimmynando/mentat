import pytest

from rss_reader import db


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    yield connection
    connection.close()


def article(guid, published=None, **extra):
    return {"guid": guid, "title": f"Title {guid}", "published": published, **extra}


def test_default_path_uses_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("RSS_READER_DB", str(tmp_path / "x.db"))
    assert db.default_path() == tmp_path / "x.db"


def test_default_path_uses_xdg_data_home(monkeypatch, tmp_path):
    monkeypatch.delenv("RSS_READER_DB", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert db.default_path() == tmp_path / "rss-reader" / "rss.db"


def test_connect_creates_parent_folders(tmp_path):
    path = tmp_path / "a" / "b" / "rss.db"
    db.connect(path).close()
    assert path.exists()


def test_add_feed_is_idempotent(conn):
    first = db.add_feed(conn, "https://example.com/feed")
    second = db.add_feed(conn, "https://example.com/feed")
    assert first == second
    assert len(db.list_feeds_with_unread_counts(conn)) == 1


def test_get_feed(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed", "Example")
    assert db.get_feed(conn, feed_id).title == "Example"
    assert db.get_feed(conn, feed_id + 1) is None


def test_display_title_falls_back_to_url(conn):
    db.add_feed(conn, "https://example.com/feed")
    (feed,) = db.list_feeds_with_unread_counts(conn)
    assert feed.display_title == "https://example.com/feed"


def test_feeds_sorted_by_title_case_insensitive(conn):
    db.add_feed(conn, "https://b.example", "beta")
    db.add_feed(conn, "https://a.example", "Alpha")
    titles = [f.title for f in db.list_feeds_with_unread_counts(conn)]
    assert titles == ["Alpha", "beta"]


def test_upsert_counts_only_new_articles(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed")
    assert db.upsert_articles(conn, feed_id, [article("1"), article("2")]) == 2
    assert db.upsert_articles(conn, feed_id, [article("2"), article("3")]) == 1


def test_read_state_survives_refresh(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed")
    db.upsert_articles(conn, feed_id, [article("1")])
    (a,) = db.list_articles(conn, feed_id)
    db.mark_read(conn, a.id)

    db.upsert_articles(conn, feed_id, [article("1", title="Edited title")])

    assert db.get_article(conn, a.id).read is True


def test_unread_counts(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed")
    db.upsert_articles(conn, feed_id, [article("1"), article("2"), article("3")])
    first = db.list_articles(conn, feed_id)[0]
    db.mark_read(conn, first.id)
    (feed,) = db.list_feeds_with_unread_counts(conn)
    assert feed.unread == 2


def test_feed_without_articles_has_zero_unread(conn):
    db.add_feed(conn, "https://example.com/feed")
    (feed,) = db.list_feeds_with_unread_counts(conn)
    assert feed.unread == 0


def test_list_articles_newest_first_undated_last(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed")
    db.upsert_articles(
        conn,
        feed_id,
        [
            article("old", "2026-01-01T00:00:00+00:00"),
            article("undated"),
            article("new", "2026-12-01T00:00:00+00:00"),
        ],
    )
    guids = [a.guid for a in db.list_articles(conn, feed_id)]
    assert guids == ["new", "old", "undated"]


def test_list_articles_unread_only(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed")
    db.upsert_articles(conn, feed_id, [article("1"), article("2")])
    a = db.list_articles(conn, feed_id)[0]
    db.mark_read(conn, a.id)
    unread = db.list_articles(conn, feed_id, unread_only=True)
    assert len(unread) == 1
    assert unread[0].id != a.id


def test_mark_read_toggles_back_to_unread(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed")
    db.upsert_articles(conn, feed_id, [article("1")])
    (a,) = db.list_articles(conn, feed_id)
    db.mark_read(conn, a.id)
    db.mark_read(conn, a.id, read=False)
    assert db.get_article(conn, a.id).read is False


def test_mark_all_read_only_touches_one_feed(conn):
    one = db.add_feed(conn, "https://one.example")
    two = db.add_feed(conn, "https://two.example")
    db.upsert_articles(conn, one, [article("1"), article("2")])
    db.upsert_articles(conn, two, [article("1")])

    assert db.mark_all_read(conn, one) == 2

    counts = {f.id: f.unread for f in db.list_feeds_with_unread_counts(conn)}
    assert counts == {one: 0, two: 1}


def test_remove_feed_deletes_its_articles(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed")
    db.upsert_articles(conn, feed_id, [article("1")])
    db.remove_feed(conn, feed_id)
    assert conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 0


def test_record_fetch_keeps_existing_title(conn):
    named = db.add_feed(conn, "https://named.example", "My name")
    unnamed = db.add_feed(conn, "https://unnamed.example")

    db.record_fetch(conn, named, title="Feed's own title")
    db.record_fetch(conn, unnamed, title="Feed's own title", error="timeout")

    feeds = {f.id: f for f in db.list_feeds_with_unread_counts(conn)}
    assert feeds[named].title == "My name"
    assert feeds[unnamed].title == "Feed's own title"
    assert feeds[unnamed].last_error == "timeout"
    assert feeds[unnamed].last_fetched is not None


def test_record_fetch_clears_previous_error(conn):
    feed_id = db.add_feed(conn, "https://example.com/feed")
    db.record_fetch(conn, feed_id, error="timeout")
    db.record_fetch(conn, feed_id)
    (feed,) = db.list_feeds_with_unread_counts(conn)
    assert feed.last_error is None

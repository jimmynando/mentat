from pathlib import Path

import pytest

from rss_reader import db, opml

FIXTURE = Path(__file__).parent / "fixtures" / "feeds.opml"


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    yield connection
    connection.close()


def test_parse_finds_nested_feeds_once():
    feeds = opml.parse_opml(FIXTURE.read_bytes())
    assert feeds == [
        ("https://hnrss.org/frontpage", "Hacker News"),
        ("https://jvns.ca/atom.xml", "Julia Evans"),  # only a `text` attribute
        ("https://simonwillison.net/atom/everything/", "Simon Willison"),
        ("https://lobste.rs/rss", "Lobsters"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "this is not xml",
        "<html><body>Not OPML</body></html>",
        "",
    ],
)
def test_parse_rejects_non_opml(text):
    with pytest.raises(opml.OpmlError):
        opml.parse_opml(text)


def test_parse_empty_opml():
    assert opml.parse_opml('<opml version="2.0"><body/></opml>') == []


def test_import_adds_feeds_with_titles(conn):
    assert opml.import_opml(conn, FIXTURE) == 4
    titles = {f.url: f.title for f in db.list_feeds_with_unread_counts(conn)}
    assert titles["https://jvns.ca/atom.xml"] == "Julia Evans"
    assert len(titles) == 4


def test_import_twice_adds_nothing(conn):
    opml.import_opml(conn, FIXTURE)
    assert opml.import_opml(conn, FIXTURE) == 0
    assert len(db.list_feeds_with_unread_counts(conn)) == 4


def test_import_keeps_existing_feed_name(conn):
    db.add_feed(conn, "https://hnrss.org/frontpage", "My HN")
    assert opml.import_opml(conn, FIXTURE) == 3
    titles = {f.url: f.title for f in db.list_feeds_with_unread_counts(conn)}
    assert titles["https://hnrss.org/frontpage"] == "My HN"


def test_export_then_import_round_trip(conn, tmp_path):
    db.add_feed(conn, "https://a.example/feed", "Tom & Jerry <news>")
    db.add_feed(conn, "https://b.example/feed?x=1&y=2")  # no title
    out = tmp_path / "out.opml"

    assert opml.export_opml(conn, out) == 2

    fresh = db.connect(tmp_path / "fresh.db")
    assert opml.import_opml(fresh, out) == 2
    feeds = {(f.url, f.title) for f in db.list_feeds_with_unread_counts(fresh)}
    assert feeds == {
        ("https://a.example/feed", "Tom & Jerry <news>"),
        # A feed without a title stays untitled, so a refresh can fill it in.
        ("https://b.example/feed?x=1&y=2", None),
    }
    fresh.close()


def test_export_is_standard_opml(conn, tmp_path):
    db.add_feed(conn, "https://a.example/feed", "A")
    out = tmp_path / "out.opml"
    opml.export_opml(conn, out)

    text = out.read_text(encoding="utf-8")
    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    assert '<opml version="2.0">' in text
    assert "<dateCreated>" in text
    assert 'xmlUrl="https://a.example/feed"' in text


def test_export_with_no_feeds(conn, tmp_path):
    out = tmp_path / "out.opml"
    assert opml.export_opml(conn, out) == 0
    assert opml.parse_opml(out.read_bytes()) == []

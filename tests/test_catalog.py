import re

import pytest

from mentat import catalog
from mentat.catalog import CatalogFeed


def feed(title, category="Tech", description="", url=None, kind="topic"):
    url = url or f"https://{title.casefold().replace(' ', '')}.example/feed"
    return CatalogFeed(title, url, description, category, kind)


def titles(feeds):
    return [f.title for f in feeds]


# --- the catalog that ships with mentat ---------------------------------------


def test_load_returns_the_whole_catalog():
    feeds = catalog.load()
    assert len(feeds) > 500
    assert {f.kind for f in feeds} == {"topic", "country"}
    assert catalog.load() is feeds  # read once, then remembered


def test_every_feed_is_usable():
    for f in catalog.load():
        assert f.title, f
        assert f.category, f
        assert re.match(r"https?://[^/\s]+", f.url), f


def test_no_feed_is_listed_twice():
    urls = [f.url for f in catalog.load()]
    assert len(urls) == len(set(urls))


def test_texts_are_plain():
    # The source list has HTML codes and tags in places; the build script
    # must have cleaned them all.
    leftover = re.compile(r"&#?\w+;|<\w+[^>]*>|\s{2,}|[\n\t]")
    for f in catalog.load():
        assert not leftover.search(f.title), f
        assert not leftover.search(f.description), f


def test_search_uses_the_catalog_by_default():
    assert "Brazil" in {f.category for f in catalog.search("brazil")}


def test_every_feed_is_in_one_category():
    listed = catalog.categories()
    assert sum(count for _, _, count in listed) == len(catalog.load())
    assert len({name for name, _, _ in listed}) == len(listed)


# --- browsing -----------------------------------------------------------------


@pytest.fixture
def small_catalog(monkeypatch):
    feeds = [
        feed("Zebra Times", "News"),
        feed("R7", "Brazil", kind="country"),
        feed("apple blog", "Tech"),
        feed("Bugle", "News"),
        feed("ABC", "Australia", kind="country"),
    ]
    monkeypatch.setattr(catalog, "load", lambda: feeds)


def test_categories_lists_topics_then_countries(small_catalog):
    assert catalog.categories() == [
        ("News", "topic", 2),
        ("Tech", "topic", 1),
        ("Australia", "country", 1),
        ("Brazil", "country", 1),
    ]


def test_in_category_sorts_by_name(small_catalog):
    assert titles(catalog.in_category("News")) == ["Bugle", "Zebra Times"]
    assert catalog.in_category("Knitting") == []


# --- search -------------------------------------------------------------------


FEEDS = [
    feed("Real Python", "Programming", "Tutorials for every level"),
    feed("Planet Mozilla", "Tech", "Posts about Firefox, Rust and Python"),
    feed("Daily Bugle", "News", "Headlines from New York"),
    feed("R7 - Notícias", "Brazil", kind="country"),
    feed("Top Stories", "News", url="https://rss.nytimes.com/HomePage.xml"),
]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("mozilla", ["Planet Mozilla"]),  # in the title
        ("programming", ["Real Python"]),  # in the category
        ("headlines", ["Daily Bugle"]),  # in the description
        ("nytimes", ["Top Stories"]),  # in the address
    ],
)
def test_search_looks_everywhere(query, expected):
    assert titles(catalog.search(query, FEEDS)) == expected


@pytest.mark.parametrize("query", ["PYTHON", "Python", "  python  "])
def test_search_ignores_capitals_and_spaces(query):
    assert titles(catalog.search(query, FEEDS)) == ["Real Python", "Planet Mozilla"]


@pytest.mark.parametrize("query", ["noticias", "notícias", "NOTÍCIAS"])
def test_search_ignores_accents(query):
    assert titles(catalog.search(query, FEEDS)) == ["R7 - Notícias"]


def test_search_matches_the_start_of_a_word():
    assert titles(catalog.search("pyth", FEEDS)) == ["Real Python", "Planet Mozilla"]


def test_search_does_not_match_the_middle_of_a_word():
    assert catalog.search("ai", FEEDS) == []  # "Daily" must not count
    assert catalog.search("thon", FEEDS) == []


def test_search_needs_every_word():
    assert titles(catalog.search("rust python", FEEDS)) == ["Planet Mozilla"]
    assert catalog.search("python cooking", FEEDS) == []


def test_search_word_order_does_not_matter():
    assert titles(catalog.search("python real", FEEDS)) == ["Real Python"]


@pytest.mark.parametrize("query", ["", "   ", "?!"])
def test_search_without_words_finds_nothing(query):
    assert catalog.search(query, FEEDS) == []


def test_search_ranks_title_then_category_then_description():
    feeds = [
        feed("Mentioned", "Tech", "Sometimes about chess"),
        feed("Filed", "Chess"),
        feed("Chess Daily", "Sports"),
    ]
    assert titles(catalog.search("chess", feeds)) == ["Chess Daily", "Filed", "Mentioned"]


def test_search_ranks_a_whole_word_above_the_start_of_one():
    feeds = [feed("Google Blog"), feed("The Go Blog")]
    assert titles(catalog.search("go", feeds)) == ["The Go Blog", "Google Blog"]


def test_search_orders_equal_matches_by_name():
    feeds = [feed("zebra news"), feed("Apple News"), feed("mango news")]
    assert titles(catalog.search("news", feeds)) == ["Apple News", "mango news", "zebra news"]

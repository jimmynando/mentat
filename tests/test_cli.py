import io

import pytest
from rich.console import Console

from mentat import catalog, cli, config, db, fetch, online
from mentat.catalog import CatalogFeed
from tests.fakes import ATOM, FIXTURES, RSS, fake_client, feedly_answer

RSS_URL = "https://rss.example.com/feed"
ATOM_URL = "https://atom.example.com/feed"


@pytest.fixture
def network(monkeypatch):
    """URL -> answer map that replaces the internet for these tests."""
    routes = {RSS_URL: RSS, ATOM_URL: ATOM}
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client(routes))
    return routes


@pytest.fixture
def run(tmp_path, monkeypatch, network):
    """Run `mentat ARGS...` against a temporary database; returns (code, stdout, stderr)."""
    monkeypatch.setenv("MENTAT_DB", str(tmp_path / "test.db"))

    def _run(*args):
        out = Console(record=True, width=200, file=io.StringIO())
        err = Console(record=True, width=200, file=io.StringIO())
        monkeypatch.setattr(cli, "out", out)
        monkeypatch.setattr(cli, "err", err)
        code = cli.main(list(args))
        return code, out.export_text(), err.export_text()

    return _run


def feeds(tmp_path):
    conn = db.connect(tmp_path / "test.db")
    try:
        return db.list_feeds_with_unread_counts(conn)
    finally:
        conn.close()


# --- add ---------------------------------------------------------------------


def test_add_fetches_and_names_the_feed(run, tmp_path):
    code, out, _ = run("add", RSS_URL)
    assert code == 0
    assert "Added Sample RSS (3 articles)" in out
    (feed,) = feeds(tmp_path)
    assert feed.title == "Sample RSS" and feed.unread == 3


def test_add_adds_https_when_missing(run, tmp_path):
    assert run("add", "rss.example.com/feed")[0] == 0
    assert feeds(tmp_path)[0].url == RSS_URL


def test_add_with_own_title(run, tmp_path):
    code, out, _ = run("add", RSS_URL, "--title", "My [news]")
    assert code == 0
    assert "Added My [news]" in out  # brackets aren't swallowed as Rich markup
    assert feeds(tmp_path)[0].title == "My [news]"


def test_add_twice(run, tmp_path):
    run("add", RSS_URL)
    code, out, _ = run("add", RSS_URL)
    assert code == 0
    assert "Already subscribed" in out
    assert len(feeds(tmp_path)) == 1


def test_add_rejects_a_broken_feed(run, network, tmp_path):
    network["https://web.example.com/"] = b"<html><body>Just a page</body></html>"
    code, _, err = run("add", "https://web.example.com/")
    assert code == 1
    assert "doesn't link to one" in err
    assert feeds(tmp_path) == []  # not kept


def test_add_finds_the_feed_of_a_web_page(run, network, tmp_path):
    network["https://blog.example.com"] = (
        b'<html><head><link rel="alternate" type="application/rss+xml" '
        b'href="https://rss.example.com/feed"></head></html>'
    )
    code, out, _ = run("add", "blog.example.com")
    assert code == 0
    assert f"Found a feed at {RSS_URL}" in out
    assert "Added Sample RSS (3 articles)" in out
    assert [f.url for f in feeds(tmp_path)] == [RSS_URL]


# --- search ------------------------------------------------------------------


@pytest.fixture
def small_catalog(monkeypatch):
    """Replace the built-in catalog with a few known feeds; add more to the list."""
    feeds = [
        CatalogFeed("Real Python", "https://realpython.example/feed", "", "Programming", "topic"),
        CatalogFeed("Sample RSS", RSS_URL, "Python news", "Tech", "topic"),
        CatalogFeed("Daily Bugle", "https://bugle.example/rss", "", "News", "topic"),
    ]
    monkeypatch.setattr(catalog, "load", lambda: feeds)
    return feeds


@pytest.fixture
def catalog_only():
    """Turn the online search off, as `online_search = false` in the settings does."""
    config.set_value("online_search", False)


def test_search_lists_matches_with_their_addresses(run, small_catalog, catalog_only):
    code, out, _ = run("search", "python")
    assert code == 0
    lines = [line.strip() for line in out.splitlines()]
    assert lines == [
        "Real Python · Programming",
        "https://realpython.example/feed",
        "Sample RSS · Tech",
        RSS_URL,
        "",
        "Subscribe to one with mentat add ADDRESS.",
    ]


def test_search_takes_several_words_without_quotes(run, small_catalog, catalog_only):
    code, out, _ = run("search", "python", "real")
    assert code == 0
    assert "Real Python" in out and "Sample RSS" not in out


def test_search_without_matches(run, small_catalog, catalog_only):
    code, out, _ = run("search", "knitting")
    assert code == 0
    assert "No feeds in the catalog match knitting" in out
    assert "Know the site? Subscribe with mentat add ADDRESS" in out


def test_search_marks_feeds_you_already_have(run, small_catalog, catalog_only):
    run("add", RSS_URL)
    _, out, _ = run("search", "python")
    assert "✓ Sample RSS · Tech" in out
    assert "✓ Real Python" not in out
    assert "✓ marks feeds you already have" in out


def test_search_shows_the_best_twenty_unless_asked_for_all(run, small_catalog, catalog_only):
    small_catalog += [
        CatalogFeed(f"Chess {n:02}", f"https://chess{n}.example/feed", "", "Chess", "topic")
        for n in range(25)
    ]
    _, out, _ = run("search", "chess")
    assert "Chess 19" in out and "Chess 20" not in out
    assert "Showing the best 20 of 25" in out

    _, out, _ = run("search", "chess", "--all")
    assert "Chess 24" in out
    assert "Showing the best" not in out


def test_search_prints_names_and_addresses_as_they_are(run, small_catalog, catalog_only):
    long_url = "https://long.example/" + "a" * 300 + "/feed[1]"
    small_catalog.append(CatalogFeed("Odd [name]", long_url, "", "Tech", "topic"))
    _, out, _ = run("search", "odd")
    assert "Odd [name] · Tech" in out  # brackets aren't swallowed as Rich markup
    assert long_url in out  # in one piece, so it can be copied


# --- search, with online results ---------------------------------------------

WEEKLY_URL = "https://weekly.example/feed"


def test_search_adds_online_feeds_under_the_catalog_ones(run, network, small_catalog):
    network[online.search_url("python")] = feedly_answer(
        (WEEKLY_URL, "Python Weekly", 1984),
        (RSS_URL, "Sample RSS, as Feedly calls it", 50),  # the catalog lists it already
    )
    code, out, _ = run("search", "python")
    assert code == 0
    assert [line.strip() for line in out.splitlines()] == [
        "In the catalog",
        "Real Python · Programming",
        "https://realpython.example/feed",
        "Sample RSS · Tech",
        RSS_URL,
        "",
        "Online, from Feedly",
        "Python Weekly · 2.0k readers",
        WEEKLY_URL,
        "",
        "Subscribe to one with mentat add ADDRESS.",
    ]


def test_search_finds_online_what_the_catalog_lacks(run, network, small_catalog):
    network[online.search_url("knitting")] = feedly_answer(("https://yarn.example/rss", "Yarn", 7))
    code, out, _ = run("search", "knitting")
    assert code == 0
    assert "No feeds in the catalog match knitting" in out
    assert "Yarn · 7 readers" in out
    assert "Subscribe to one with mentat add ADDRESS" in out


def test_search_marks_online_feeds_you_already_have(run, network, small_catalog):
    network[online.search_url("sample")] = feedly_answer((ATOM_URL, "Sample Atom", 3))
    run("add", ATOM_URL)
    _, out, _ = run("search", "sample")
    assert "✓ Sample Atom · 3 readers" in out
    assert "✓ marks feeds you already have" in out


def test_search_says_so_when_online_search_fails(run, small_catalog):
    code, out, _ = run("search", "python")  # the test network doesn't know Feedly: "offline"
    assert code == 0
    assert "Real Python · Programming" in out  # the catalog's matches still stand
    assert "Could not search online: could not connect" in out


def test_search_with_nothing_found_anywhere(run, network, small_catalog):
    network[online.search_url("knitting")] = feedly_answer()
    code, out, _ = run("search", "knitting")
    assert code == 0
    assert "No feeds in the catalog match knitting" in out
    assert "Nothing more found online" in out
    assert "Know the site? Subscribe with mentat add ADDRESS" in out


def test_search_asks_nobody_when_online_search_is_off(run, small_catalog, catalog_only, monkeypatch):
    async def must_not_run(query):
        raise AssertionError("the topic was sent online")

    monkeypatch.setattr(online, "search", must_not_run)
    code, out, _ = run("search", "python")
    assert code == 0
    assert "Feedly" not in out


# --- import / export ---------------------------------------------------------


def test_import(run, tmp_path):
    code, out, _ = run("import", str(FIXTURES / "feeds.opml"))
    assert code == 0
    assert "Imported 4 new feeds" in out
    assert "mentat refresh" in out
    assert len(feeds(tmp_path)) == 4


def test_import_missing_file(run, tmp_path):
    code, _, err = run("import", str(tmp_path / "nope.opml"))
    assert code == 1
    assert "No such file" in err


def test_import_invalid_file(run, tmp_path):
    bad = tmp_path / "bad.opml"
    bad.write_text("not xml")
    code, _, err = run("import", str(bad))
    assert code == 1
    assert "not a valid OPML file" in err


def test_export(run, tmp_path):
    run("add", RSS_URL)
    out_file = tmp_path / "out.opml"
    code, out, _ = run("export", str(out_file))
    assert code == 0
    assert "Exported 1 feed to" in out
    assert RSS_URL in out_file.read_text()


def test_export_to_missing_folder(run, tmp_path):
    code, _, err = run("export", str(tmp_path / "no" / "such" / "dir.opml"))
    assert code == 1
    assert "Could not write" in err


# --- list / refresh ----------------------------------------------------------


def test_list_empty(run):
    code, out, _ = run("list")
    assert code == 0
    assert "No feeds yet" in out


def test_list_shows_counts_and_errors(run, network):
    run("add", RSS_URL)
    run("add", ATOM_URL)
    network[ATOM_URL] = 503
    run("refresh")

    code, out, _ = run("list")

    assert code == 0
    rss_line = next(line for line in out.splitlines() if "Sample RSS" in line)
    atom_line = next(line for line in out.splitlines() if "Sample Atom" in line)
    assert rss_line.split()[0] == "3" and "✓" in rss_line
    assert "✗ HTTP 503" in atom_line


def test_refresh_reports_each_feed(run, network):
    run("add", RSS_URL)
    run("add", ATOM_URL)
    network[RSS_URL] = RSS.replace(b"rss-1", b"rss-1-new")  # one new article
    network[ATOM_URL] = 404

    code, out, _ = run("refresh")

    assert code == 0
    assert "✓ Sample RSS: 1 new" in out
    assert "✗ Sample Atom: HTTP 404" in out
    assert "1 new article, 1 feed failed" in out


def test_refresh_without_feeds(run):
    assert "No feeds yet" in run("refresh")[1]


# --- no command --------------------------------------------------------------


def test_no_command_opens_the_reader(run, monkeypatch):
    from mentat.app import MentatApp

    started = []
    monkeypatch.setattr(MentatApp, "run", lambda self: started.append(self.interval))
    assert run("--interval", "5")[0] == 0
    assert started == [5]  # the app ran (without opening a real screen)


def test_interval_must_be_positive(run):
    with pytest.raises(SystemExit) as exc:
        run("--interval", "0")
    assert exc.value.code == 2  # argparse's "bad arguments" code


def test_version(run, capsys):
    with pytest.raises(SystemExit) as exc:
        run("--version")
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == "mentat 0.1.0"

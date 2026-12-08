import json

import httpx
import pytest

from mentat import online
from mentat.online import OnlineFeed
from tests.fakes import fake_client, feedly_answer

# --- reading Feedly's answer ---------------------------------------------------


def test_parse_results():
    answer = feedly_answer(
        ("https://weekly.example/feed", "Python Weekly", 1984, "News &amp; articles,\n every week"),
        ("http://pyfound.example/atom", "PSF News", 1),
    )
    assert online.parse_results(answer) == [
        OnlineFeed("Python Weekly", "https://weekly.example/feed", "News & articles, every week", 1984),
        OnlineFeed("PSF News", "http://pyfound.example/atom", "", 1),
    ]


@pytest.mark.parametrize(
    ("subscribers", "label"),
    [(0, ""), (1, "1 reader"), (950, "950 readers"), (1984, "2.0k readers"), (3_200_000, "3.2M readers")],
)
def test_label_shows_how_many_readers(subscribers, label):
    assert OnlineFeed("A feed", "https://a.example/feed", "", subscribers).label == label


def test_parse_copes_with_missing_and_odd_fields():
    answer = json.dumps(
        {
            "results": [
                {"feedId": "feed/https://bare.example/rss"},  # no title, no numbers
                {"feedId": "feed/https://bare.example/rss", "title": "The same feed again"},
                {"feedId": "topic/python", "title": "Not a feed"},
                {"feedId": "feed/ftp://files.example/feed", "title": "Not a web address"},
                {"title": "No address at all"},
                "not even an entry",
                {"feedId": "feed/https://odd.example/rss", "title": None, "subscribers": "many"},
            ]
        }
    )
    assert online.parse_results(answer) == [
        OnlineFeed("https://bare.example/rss", "https://bare.example/rss", "", 0),
        OnlineFeed("https://odd.example/rss", "https://odd.example/rss", "", 0),
    ]


@pytest.mark.parametrize(
    "answer",
    [b"<html>Service unavailable</html>", b"", b"[]", b'{"success": true}', b'{"results": "none"}'],
)
def test_parse_rejects_answers_that_make_no_sense(answer):
    with pytest.raises(online.SearchError, match="unexpected answer"):
        online.parse_results(answer)


# --- asking Feedly -------------------------------------------------------------


def test_search_url_carries_the_words_safely():
    assert online.search_url("c++ & rust") == (
        "https://cloud.feedly.com/v3/search/feeds?query=c%2B%2B+%26+rust&count=20"
    )


async def test_search_returns_feedly_feeds():
    answer = feedly_answer(("https://weekly.example/feed", "Python Weekly", 1984))
    client = fake_client({online.search_url("python"): answer})
    assert await online.search("python", client) == [
        OnlineFeed("Python Weekly", "https://weekly.example/feed", "", 1984)
    ]


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.ConnectError("no network"), "could not connect"),
        (httpx.ReadTimeout("too slow"), "timed out"),
        (429, "HTTP 429"),
        (b"not json", "unexpected answer from Feedly"),
    ],
)
async def test_search_reports_what_went_wrong(answer, message):
    client = fake_client({online.search_url("python"): answer})
    with pytest.raises(online.SearchError, match=message):
        await online.search("python", client)


async def test_search_is_offline_in_tests_by_default():
    # conftest.py replaces the network, so no test can reach the real Feedly.
    with pytest.raises(online.SearchError, match="could not connect"):
        await online.search("python")

from datetime import UTC, datetime, timedelta

import pytest

from mentat import render

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def ago(**delta) -> str:
    return (NOW - timedelta(**delta)).isoformat()


@pytest.mark.parametrize(
    ("iso", "expected"),
    [
        (None, ""),
        (ago(seconds=30), "now"),
        ((NOW + timedelta(minutes=5)).isoformat(), "now"),  # slightly in the future
        (ago(minutes=5), "5m"),
        (ago(hours=2, minutes=59), "2h"),
        (ago(days=3), "3d"),
        (ago(days=29), "29d"),
    ],
)
def test_relative_age(iso, expected):
    assert render.relative_age(iso, NOW) == expected


def test_relative_age_older_shows_month_or_year():
    assert render.relative_age("2026-06-15T12:00:00+00:00", NOW) == "Jun 15"
    assert render.relative_age("2024-06-15T12:00:00+00:00", NOW) == "2024"


def test_full_date():
    assert render.full_date("2026-06-15T12:00:00+00:00") == "Jun 15, 2026"
    assert render.full_date(None) == ""


def test_html_to_markdown():
    html = (
        '<h2>Title</h2><p>Some <strong>bold</strong> and a <a href="https://x.example">link</a>.'
        '<img src="cat.png" alt="a cat"></p><pre><code>print("hi")</code></pre>'
    )
    md = render.html_to_markdown(html)
    assert "## Title" in md
    assert "**bold**" in md
    assert "[link](https://x.example)" in md
    assert "cat.png" not in md  # images are dropped
    assert 'print("hi")' in md


def test_html_to_markdown_handles_empty_and_plain_text():
    assert render.html_to_markdown(None) == ""
    assert render.html_to_markdown("Just text.") == "Just text."


def test_reading_minutes():
    assert render.reading_minutes("") == 1
    assert render.reading_minutes("word " * 230 * 4) == 4


@pytest.mark.parametrize(
    ("count", "expected"),
    [(0, "0"), (999, "999"), (1000, "1.0k"), (1984, "2.0k"), (12_345, "12.3k"), (2_100_000, "2.1M")],
)
def test_short_count(count, expected):
    assert render.short_count(count) == expected

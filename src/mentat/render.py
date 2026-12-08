"""Turn stored article data into text for the screen: Markdown, dates, reading time."""

from datetime import UTC, datetime

import html2text

WORDS_PER_MINUTE = 230


def html_to_markdown(html: str | None) -> str:
    """Convert article HTML to Markdown for Textual's Markdown widget."""
    if not html:
        return ""
    converter = html2text.HTML2Text()
    converter.body_width = 0  # don't hard-wrap; the widget wraps to the pane width
    converter.ignore_images = True  # a terminal can't show them
    converter.unicode_snob = True  # keep “curly quotes” and é instead of ASCII look-alikes
    return converter.handle(html).strip()


def reading_minutes(text: str) -> int:
    return max(1, round(len(text.split()) / WORDS_PER_MINUTE))


def relative_age(iso: str | None, now: datetime | None = None) -> str:
    """A short age for the article list: "now", "5m", "2h", "3d", "Oct 3", "2024"."""
    if not iso:
        return ""
    when = datetime.fromisoformat(iso)
    now = now or datetime.now(UTC)
    seconds = (now - when).total_seconds()
    if seconds < 60:
        return "now"  # also covers dates slightly in the future
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h"
    if seconds < 30 * 86400:
        return f"{int(seconds // 86400)}d"
    local = when.astimezone()
    if local.year == now.astimezone().year:
        return f"{local:%b} {local.day}"
    return str(local.year)


def full_date(iso: str | None) -> str:
    """A full date for the reader header, in local time: "Dec 3, 2026"."""
    if not iso:
        return ""
    local = datetime.fromisoformat(iso).astimezone()
    return f"{local:%b} {local.day}, {local.year}"


def plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"


def short_count(count: int) -> str:
    """A big number in little space: "950", "1.4k", "2.1M"."""
    if count < 1000:
        return str(count)
    if count < 1_000_000:
        return f"{count / 1000:.1f}k"
    return f"{count / 1_000_000:.1f}M"

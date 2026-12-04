"""OPML import and export (the standard file format for feed lists)."""

import sqlite3
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path

from rss_reader import db


class OpmlError(Exception):
    """The file is not a readable OPML file."""


# --- text <-> feed list (no files, no database) -------------------------------


def parse_opml(text: str | bytes) -> list[tuple[str, str | None]]:
    """Return (url, title) for every feed in an OPML document.

    Feeds inside folders (nested <outline> elements) are included; folders
    themselves are skipped. A URL listed twice is only returned once.
    """
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise OpmlError(f"not a valid OPML file ({exc})") from None
    if root.tag != "opml":
        raise OpmlError("not a valid OPML file (no <opml> element)")

    feeds: dict[str, str | None] = {}
    for outline in root.iter("outline"):
        url = (outline.get("xmlUrl") or "").strip()
        if url and url not in feeds:
            title = outline.get("title") or outline.get("text") or None
            # A "title" that is just the URL means the feed had no name, so
            # leave it empty and let the first refresh fill in the real one.
            feeds[url] = None if title == url else title
    return list(feeds.items())


def to_opml(feeds: Iterable[db.Feed]) -> str:
    """Build an OPML 2.0 document listing the given feeds."""
    root = ET.Element("opml", version="2.0")
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = "rss-reader feeds"
    ET.SubElement(head, "dateCreated").text = format_datetime(datetime.now(UTC))
    body = ET.SubElement(root, "body")
    for feed in feeds:
        ET.SubElement(
            body,
            "outline",
            type="rss",
            text=feed.display_title,
            title=feed.display_title,
            xmlUrl=feed.url,
        )
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
        root, encoding="unicode"
    ) + "\n"


# --- files <-> database ------------------------------------------------------


def import_opml(conn: sqlite3.Connection, path: Path | str) -> int:
    """Add every feed listed in an OPML file. Returns how many were new."""
    feeds = parse_opml(Path(path).read_bytes())
    existing = {feed.url for feed in db.list_feeds_with_unread_counts(conn)}
    for url, title in feeds:
        db.add_feed(conn, url, title)
    return sum(1 for url, _ in feeds if url not in existing)


def export_opml(conn: sqlite3.Connection, path: Path | str) -> int:
    """Write all feeds to an OPML file. Returns how many were written."""
    feeds = db.list_feeds_with_unread_counts(conn)
    Path(path).write_text(to_opml(feeds), encoding="utf-8")
    return len(feeds)

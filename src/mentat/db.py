"""SQLite storage: schema and queries."""

import os
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    id           INTEGER PRIMARY KEY,
    url          TEXT NOT NULL UNIQUE,
    title        TEXT,
    last_fetched TEXT,
    last_error   TEXT
);

CREATE TABLE IF NOT EXISTS articles (
    id        INTEGER PRIMARY KEY,
    feed_id   INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
    guid      TEXT NOT NULL,
    title     TEXT,
    link      TEXT,
    published TEXT,
    content   TEXT,
    read      INTEGER NOT NULL DEFAULT 0,
    UNIQUE (feed_id, guid)
);

CREATE INDEX IF NOT EXISTS articles_by_feed ON articles(feed_id, published);
"""


@dataclass(frozen=True)
class Feed:
    id: int
    url: str
    title: str | None
    last_fetched: str | None
    last_error: str | None
    unread: int = 0

    @property
    def display_title(self) -> str:
        return self.title or self.url


@dataclass(frozen=True)
class Article:
    id: int
    feed_id: int
    guid: str
    title: str | None
    link: str | None
    published: str | None
    content: str | None
    read: bool


def default_path() -> Path:
    """Where the database lives: $MENTAT_DB, else the XDG data folder."""
    if override := os.environ.get("MENTAT_DB"):
        return Path(override)
    data_home = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(data_home) / "mentat" / "mentat.db"


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open (and create if needed) the database."""
    path = Path(path) if path is not None else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- feeds -------------------------------------------------------------------


def add_feed(conn: sqlite3.Connection, url: str, title: str | None = None) -> int:
    """Add a feed and return its id. Adding a URL twice returns the existing id."""
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO feeds (url, title) VALUES (?, ?)", (url, title)
        )
    return conn.execute("SELECT id FROM feeds WHERE url = ?", (url,)).fetchone()["id"]


def find_feed(conn: sqlite3.Connection, url: str) -> int | None:
    """The id of the feed with this exact address, or None."""
    row = conn.execute("SELECT id FROM feeds WHERE url = ?", (url,)).fetchone()
    return row["id"] if row else None


def remove_feed(conn: sqlite3.Connection, feed_id: int) -> None:
    """Delete a feed and (through the foreign key) all of its articles."""
    with conn:
        conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))


def list_feeds_with_unread_counts(conn: sqlite3.Connection) -> list[Feed]:
    rows = conn.execute(
        """
        SELECT f.*, COUNT(a.id) AS unread
        FROM feeds f
        LEFT JOIN articles a ON a.feed_id = f.id AND a.read = 0
        GROUP BY f.id
        ORDER BY COALESCE(f.title, f.url) COLLATE NOCASE
        """
    ).fetchall()
    return [Feed(**dict(row)) for row in rows]


def get_feed(conn: sqlite3.Connection, feed_id: int) -> Feed | None:
    return next((f for f in list_feeds_with_unread_counts(conn) if f.id == feed_id), None)


def record_fetch(
    conn: sqlite3.Connection,
    feed_id: int,
    *,
    title: str | None = None,
    error: str | None = None,
) -> None:
    """Save the result of a fetch: when it happened, any error, and the feed's title.

    The title is only filled in when the feed has none yet, so a name the user
    picked is never overwritten.
    """
    with conn:
        conn.execute(
            """
            UPDATE feeds
            SET last_fetched = ?, last_error = ?, title = COALESCE(title, ?)
            WHERE id = ?
            """,
            (_now(), error, title, feed_id),
        )


# --- articles ----------------------------------------------------------------


def upsert_articles(
    conn: sqlite3.Connection, feed_id: int, articles: Iterable[Mapping]
) -> int:
    """Store new articles and return how many were new.

    Articles already stored (same feed and guid) are left alone, so their read
    state survives a refresh.
    """
    rows = [
        (
            feed_id,
            a["guid"],
            a.get("title"),
            a.get("link"),
            a.get("published"),
            a.get("content"),
        )
        for a in articles
    ]
    with conn:
        before = conn.total_changes
        conn.executemany(
            """
            INSERT OR IGNORE INTO articles (feed_id, guid, title, link, published, content)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        return conn.total_changes - before


def list_articles(
    conn: sqlite3.Connection, feed_id: int, *, unread_only: bool = False
) -> list[Article]:
    """A feed's articles, newest first (undated ones last)."""
    query = "SELECT * FROM articles WHERE feed_id = ?"
    if unread_only:
        query += " AND read = 0"
    query += " ORDER BY published IS NULL, published DESC, id DESC"
    return [_article(row) for row in conn.execute(query, (feed_id,))]


def get_article(conn: sqlite3.Connection, article_id: int) -> Article | None:
    row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
    return _article(row) if row else None


def mark_read(conn: sqlite3.Connection, article_id: int, read: bool = True) -> None:
    with conn:
        conn.execute(
            "UPDATE articles SET read = ? WHERE id = ?", (int(read), article_id)
        )


def mark_all_read(conn: sqlite3.Connection, feed_id: int) -> int:
    """Mark every article in a feed as read and return how many changed."""
    with conn:
        cur = conn.execute(
            "UPDATE articles SET read = 1 WHERE feed_id = ? AND read = 0", (feed_id,)
        )
    return cur.rowcount


def _article(row: sqlite3.Row) -> Article:
    data = dict(row)
    data["read"] = bool(data["read"])
    return Article(**data)

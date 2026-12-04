"""Command-line entry point: `rss` opens the TUI; subcommands manage feeds."""

import argparse
import asyncio
import sqlite3
from importlib.metadata import version
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from rss_reader import db, fetch, opml

out = Console(highlight=False)
err = Console(stderr=True, highlight=False)


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rss",
        description="A terminal RSS reader. Run without a command to open the reader.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('rss-reader')}"
    )
    parser.add_argument(
        "--interval",
        type=positive_int,
        default=15,
        metavar="MIN",
        help="refresh feeds every MIN minutes while the reader is open (default: 15)",
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    add = commands.add_parser("add", help="add a feed and fetch it")
    add.add_argument("url", help="the feed's address, e.g. https://jvns.ca/atom.xml")
    add.add_argument("--title", help="your own name for the feed")

    import_ = commands.add_parser("import", help="add the feeds listed in an OPML file")
    import_.add_argument("file", type=Path)

    export = commands.add_parser("export", help="save your feed list as an OPML file")
    export.add_argument("file", type=Path)

    commands.add_parser("list", help="show your feeds and their unread counts")
    commands.add_parser("refresh", help="fetch all feeds now")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command is None:
        return run_tui(args.interval)

    conn = db.connect()
    try:
        return COMMANDS[args.command](conn, args)
    finally:
        conn.close()


def run_tui(interval: int) -> int:
    out.print("The reader screen isn't built yet. For now, try `rss --help`.")
    return 0


# --- commands ----------------------------------------------------------------


def cmd_add(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    url = normalize_url(args.url)
    if any(feed.url == url for feed in db.list_feeds_with_unread_counts(conn)):
        out.print(f"Already subscribed to {escape(url)}")
        return 0

    feed_id = db.add_feed(conn, url, args.title)
    with out.status(f"Fetching {escape(url)}…"):
        (result,) = asyncio.run(fetch.refresh_feeds(conn, [db.get_feed(conn, feed_id)]))

    if result.error:
        # Don't keep a feed we've never been able to read: it's most likely a typo
        # or a normal web page.
        db.remove_feed(conn, feed_id)
        err.print(f"[red]✗[/] Could not add {escape(url)}: {escape(result.error)}")
        return 1

    feed = db.get_feed(conn, feed_id)
    out.print(
        f"[green]✓[/] Added [bold]{escape(feed.display_title)}[/] "
        f"({result.new} {plural(result.new, 'article')})"
    )
    return 0


def cmd_import(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    try:
        added = opml.import_opml(conn, args.file)
    except FileNotFoundError:
        err.print(f"[red]✗[/] No such file: {escape(str(args.file))}")
        return 1
    except opml.OpmlError as exc:
        err.print(f"[red]✗[/] {escape(str(args.file))}: {escape(str(exc))}")
        return 1

    out.print(f"[green]✓[/] Imported {added} new {plural(added, 'feed')}")
    if added:
        out.print("  Run [bold]rss refresh[/] to fetch their articles.")
    return 0


def cmd_export(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    try:
        count = opml.export_opml(conn, args.file)
    except OSError as exc:
        err.print(f"[red]✗[/] Could not write {escape(str(args.file))}: {exc.strerror}")
        return 1
    out.print(f"[green]✓[/] Exported {count} {plural(count, 'feed')} to {escape(str(args.file))}")
    return 0


def cmd_list(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    feeds = db.list_feeds_with_unread_counts(conn)
    if not feeds:
        out.print("No feeds yet. Add one with [bold]rss add URL[/].")
        return 0

    table = Table(box=None, pad_edge=False, header_style="dim")
    table.add_column("Unread", justify="right")
    table.add_column("Feed", style="bold")
    table.add_column("Address", style="dim", overflow="fold")
    table.add_column("Status")
    for feed in feeds:
        if feed.last_error:
            status = f"[red]✗ {escape(feed.last_error)}[/]"
        elif feed.last_fetched:
            status = "[green]✓[/]"
        else:
            status = "[dim]not fetched yet[/]"
        table.add_row(
            f"[cyan]{feed.unread}[/]" if feed.unread else "[dim]0[/]",
            escape(feed.display_title),
            escape(feed.url),
            status,
        )
    out.print(table)
    return 0


def cmd_refresh(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    feeds = db.list_feeds_with_unread_counts(conn)
    if not feeds:
        out.print("No feeds yet. Add one with [bold]rss add URL[/].")
        return 0

    with out.status(f"Fetching {len(feeds)} {plural(len(feeds), 'feed')}…"):
        results = asyncio.run(fetch.refresh_feeds(conn, feeds))

    titles = {feed.id: feed.display_title for feed in db.list_feeds_with_unread_counts(conn)}
    for result in sorted(results, key=lambda r: titles[r.feed_id].casefold()):
        title = escape(titles[result.feed_id])
        if result.error:
            out.print(f"[red]✗[/] {title}: [red]{escape(result.error)}[/]")
        else:
            out.print(f"[green]✓[/] {title}: {result.new} new")

    new = sum(r.new for r in results)
    failed = sum(1 for r in results if r.error)
    summary = f"{new} new {plural(new, 'article')}"
    if failed:
        summary += f", {failed} {plural(failed, 'feed')} failed"
    out.print(f"\n[bold]{summary}[/]")
    return 0


COMMANDS = {
    "add": cmd_add,
    "import": cmd_import,
    "export": cmd_export,
    "list": cmd_list,
    "refresh": cmd_refresh,
}


# --- helpers -----------------------------------------------------------------


def normalize_url(url: str) -> str:
    """Add https:// when the user leaves it out (`rss add jvns.ca/atom.xml`)."""
    url = url.strip()
    return url if "://" in url else f"https://{url}"


def plural(count: int, word: str) -> str:
    return word if count == 1 else f"{word}s"


if __name__ == "__main__":
    raise SystemExit(main())

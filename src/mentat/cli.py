"""Command-line entry point: `mentat` opens the TUI; subcommands manage feeds."""

import argparse
import asyncio
import sqlite3
from importlib.metadata import version
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from mentat import catalog, config, db, fetch, online, opml
from mentat.render import plural

out = Console(highlight=False)
err = Console(stderr=True, highlight=False)

SEARCH_LIMIT = 20  # matches `mentat search` shows unless asked for all of them


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mentat",
        description="A terminal RSS reader. Run without a command to open the reader.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('mentat')}"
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

    search = commands.add_parser("search", help="find feeds about a topic")
    search.add_argument("topic", nargs="+", help="one or more words, e.g. python")
    search.add_argument(
        "--all", action="store_true", help=f"show every catalog match, not just the best {SEARCH_LIMIT}"
    )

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
    from mentat.app import MentatApp  # imported here so other commands start faster

    conn = db.connect()
    try:
        MentatApp(conn, interval=interval).run()
    finally:
        conn.close()
    return 0


# --- commands ----------------------------------------------------------------


def cmd_add(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    url = fetch.normalize_url(args.url)
    with out.status(f"Fetching {escape(url)}…"):
        result = asyncio.run(fetch.add_and_fetch(conn, url, args.title))

    if result.error:
        err.print(f"[red]✗[/] Could not add {escape(url)}: {escape(result.error)}")
        return 1

    feed = db.get_feed(conn, result.feed_id)
    if result.already:
        out.print(f"Already subscribed to {escape(feed.display_title)}")
        return 0
    if result.url != url:
        out.print(f"Found a feed at {escape(result.url)}")
    out.print(
        f"[green]✓[/] Added [bold]{escape(feed.display_title)}[/] "
        f"({result.new} {plural(result.new, 'article')})"
    )
    return 0


def cmd_search(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    topic = " ".join(args.topic)
    subscribed = {feed.url for feed in db.list_feeds_with_unread_counts(conn)}
    ask_online = config.online_search()

    # First the catalog: instant, and nothing leaves this machine.
    found = catalog.search(topic)
    shown = found if args.all else found[:SEARCH_LIMIT]
    if found:
        if ask_online:
            out.print("[dim]In the catalog[/]")
        print_feeds(shown, subscribed)
        if len(shown) < len(found):
            out.print(
                f"  Showing the best {len(shown)} of {len(found)}. "
                "Add a word to narrow them down, or see them all with [bold]--all[/]."
            )
    else:
        out.print(f"No feeds in the catalog match [bold]{escape(topic)}[/].")

    # Then Feedly, for what the catalog lacks. A failure here is not fatal:
    # the catalog's matches above still stand.
    more: list[online.OnlineFeed] = []
    if ask_online:
        out.print("\n[dim]Online, from Feedly[/]")
        try:
            with out.status("Searching online…"):
                answer = asyncio.run(online.search(topic))
        except online.SearchError as exc:
            out.print(f"  [yellow]Could not search online: {escape(str(exc))}[/]")
        else:
            listed = {feed.url for feed in found}
            more = [feed for feed in answer if feed.url not in listed]
            if more:
                print_feeds(more, subscribed)
            else:
                out.print("  Nothing more found online.")

    listed_feeds = [*shown, *more]
    out.print()
    if not listed_feeds:
        out.print("Know the site? Subscribe with [bold]mentat add ADDRESS[/].")
        return 0
    if any(feed.url in subscribed for feed in listed_feeds):
        out.print("[green]✓[/] marks feeds you already have.")
    out.print("Subscribe to one with [bold]mentat add ADDRESS[/].")
    return 0


def print_feeds(
    feeds: list[catalog.CatalogFeed] | list[online.OnlineFeed], subscribed: set[str]
) -> None:
    # Two lines per feed rather than a table: a table has to break long
    # addresses into pieces, and they are here to be copied into `mentat add`.
    for feed in feeds:
        mark = "[green]✓[/]" if feed.url in subscribed else " "
        label = f" [dim]· {escape(feed.label)}[/]" if feed.label else ""
        out.print(f"{mark} [bold]{escape(feed.title)}[/]{label}", no_wrap=True, overflow="ellipsis")
        out.print(f"    {escape(feed.url)}", soft_wrap=True)  # never cut or wrapped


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
        out.print("  Run [bold]mentat refresh[/] to fetch their articles.")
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
        out.print("No feeds yet. Add one with [bold]mentat add URL[/].")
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
        out.print("No feeds yet. Add one with [bold]mentat add URL[/].")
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
    "search": cmd_search,
    "import": cmd_import,
    "export": cmd_export,
    "list": cmd_list,
    "refresh": cmd_refresh,
}


# --- helpers -----------------------------------------------------------------


if __name__ == "__main__":
    raise SystemExit(main())

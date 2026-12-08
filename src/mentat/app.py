"""The Textual app: screens, widgets and key bindings."""

import sqlite3
import textwrap
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from datetime import UTC, datetime

from rich.table import Table
from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Footer, Input, Label, Markdown, OptionList, Static
from textual.widgets.option_list import Option, OptionDoesNotExist
from textual.worker import Worker, get_current_worker

from mentat import catalog, config, db, fetch, online, render
from mentat.render import plural

DEFAULT_THEME = "gruvbox"

# Where ctrl+arrow goes from each pane. The screen is a grid:
#   Feeds | Articles
#         | Reader
NEIGHBOURS = {
    ("feeds", "right"): "articles",
    ("articles", "left"): "feeds",
    ("articles", "down"): "reader",
    ("reader", "left"): "feeds",
    ("reader", "up"): "articles",
}
# Where esc goes: one level back up.
PARENT = {"reader": "articles", "articles": "feeds"}

PLACEHOLDER = "Pick an article and press **enter** to read it."
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SEARCH_ROWS = 50  # most catalog feeds the search screen lists at once
ONLINE_STATUS = "online-status"  # id of the row that says how the online search is going


# --- widgets -----------------------------------------------------------------


class VimOptionList(OptionList):
    """An OptionList that also moves with j/k and jumps with g/G."""

    BINDINGS = [
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
        Binding("g", "first", show=False),
        Binding("G", "last", show=False),
    ]


class ReaderPane(VerticalScroll):
    """The article pane: scrolls with j/k, g/G and space."""

    BINDINGS = [
        Binding("j", "scroll_down", show=False),
        Binding("k", "scroll_up", show=False),
        Binding("g", "scroll_home", show=False),
        Binding("G", "scroll_end", show=False),
        Binding("space", "page_down", show=False),
    ]


class AddFeedScreen(ModalScreen[str | None]):
    """Asks for a feed or website address. Returns it, or None when cancelled."""

    BINDINGS = [Binding("escape", "cancel", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Add a feed", classes="dialog-title")
            yield Input(placeholder="a website (jvns.ca) or a feed address", id="url")
            yield Label("enter to add · esc to cancel", classes="dialog-hint")

    @on(Input.Submitted)
    def submit(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SearchScreen(ModalScreen[str | None]):
    """Find a feed by topic, or by browsing the catalog's categories.

    Returns the address of the chosen feed, or None when closed.

    The cursor stays in the text box the whole time, like in the command
    palette: typing searches, and the arrow keys move through the list below.
    Catalog matches appear at once; online ones (from Feedly) follow shortly
    after you stop typing, unless `ask_online` is off.
    """

    ONLINE_DELAY = 0.5  # seconds without typing before Feedly is asked
    ONLINE_MIN = 2  # shortest topic worth sending

    BINDINGS = [
        Binding("escape", "back", show=False),
        Binding("tab", "browse", show=False),
        Binding("down", "list('cursor_down')", show=False),
        Binding("up", "list('cursor_up')", show=False),
        Binding("pagedown", "list('page_down')", show=False),
        Binding("pageup", "list('page_up')", show=False),
    ]

    def __init__(self, subscribed: set[str], ask_online: bool = True) -> None:
        super().__init__()
        self.subscribed = subscribed  # addresses of the feeds you already have
        self.ask_online = ask_online  # may the topic be sent to Feedly?
        self.category: str | None = None  # the category being browsed, if any
        # The listed feeds, by address.
        self.shown: dict[str, catalog.CatalogFeed | online.OnlineFeed] = {}
        self.online_timer = None  # counts down to the next online search

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="search"):
            yield Label("Find feeds", classes="dialog-title", id="search-title", markup=False)
            yield Input(placeholder="a topic, e.g. security", id="topic")
            yield OptionList(id="results")
            yield Static(id="search-address", markup=False)
            yield Static(id="search-about", markup=False)
            yield Label(classes="dialog-hint", id="search-hint", markup=False)

    def on_mount(self) -> None:
        self.query_one("#results").can_focus = False  # keep the cursor in the text box
        self.show_rows()

    # --- filling the list ------------------------------------------------------

    def show_rows(self) -> None:
        """Fill the list with search results, a category's feeds, or the categories."""
        self.cancel_online()  # whatever was being searched for is out of date now
        topic = self.query_one("#topic", Input).value.strip()
        go_online = self.ask_online and len(topic) >= self.ONLINE_MIN
        title = "Find feeds"
        if topic:
            found = catalog.search(topic)
            options = self.feed_options(found, topic)
            hint = "enter subscribe · tab browse categories · esc close"
            if found:
                title += f" · {len(found)} in the catalog"
            if len(found) > SEARCH_ROWS:
                title += f", showing the best {SEARCH_ROWS}"
            if go_online:
                if found:
                    options.insert(0, self.note("In the catalog"))
                options += [self.note("Online, from Feedly"), self.note("searching…", ONLINE_STATUS)]
        elif self.category:
            options = self.feed_options(catalog.in_category(self.category))
            title += f" · {self.category}"
            hint = "enter subscribe · esc back to categories"
        else:
            options = self.category_options()
            hint = "type a topic, or pick a category · enter open · esc close"

        self.query_one("#search-title", Label).update(title)
        self.query_one("#search-hint", Label).update(hint)
        self.show_details(None)
        results = self.query_one("#results", OptionList)
        results.set_options(options)
        # Headings and notes are disabled rows: start on the first real one.
        results.highlighted = next(
            (index for index, option in enumerate(options) if not option.disabled), None
        )
        if topic and go_online:
            # Wait until the typing pauses, so not every key press goes to Feedly.
            self.online_timer = self.set_timer(
                self.ONLINE_DELAY, partial(self.search_online, topic)
            )

    def feed_options(self, feeds: list[catalog.CatalogFeed], topic: str = "") -> list[Option]:
        """Rows for search results (`topic` given) or for one category's feeds."""
        self.shown = {feed.url: feed for feed in feeds[:SEARCH_ROWS]}
        if not feeds:
            return [self.note(f"No feeds in the catalog match “{topic}”.")]
        # Inside a category the label would repeat the title on every row.
        return [self.feed_option(feed, feed.label if topic else "") for feed in self.shown.values()]

    def feed_option(self, feed: catalog.CatalogFeed | online.OnlineFeed, label: str) -> Option:
        have = feed.url in self.subscribed
        name = Text(feed.title, style="dim" if have else "")
        return Option(self.row("✓" if have else "", name, label), id=feed.url)

    def category_options(self) -> list[Option]:
        self.shown = {}
        options = []
        heading = None
        for name, kind, count in catalog.categories():
            if kind != heading:
                heading = kind
                options.append(self.note("Topics" if kind == "topic" else "Countries"))
            options.append(Option(self.row("", Text(name), str(count)), id=name))
        return options

    def row(self, marker: str, name: Text, aside: str) -> Table:
        """One line of the list: a marker, a name, and dim text at the right edge."""
        row = Table.grid(expand=True, padding=(0, 1, 0, 0))
        row.add_column(width=1)
        row.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        row.add_column(justify="right", no_wrap=True)
        row.add_row(Text(marker, style=self.app.color("success")), name, Text(aside, style="dim"))
        return row

    def note(self, text: str, id: str | None = None) -> Option:
        """A line that can't be picked: a heading, or a message."""
        return Option(Text(text, style="dim"), id=id, disabled=True)

    # --- online results ---------------------------------------------------------

    def cancel_online(self) -> None:
        """Drop an online search that is waiting to start or still under way."""
        if self.online_timer is not None:
            self.online_timer.stop()
            self.online_timer = None
        self.workers.cancel_group(self, "online")

    @work(group="online", exclusive=True)
    async def search_online(self, topic: str) -> None:
        """Ask Feedly, then add its feeds under the catalog's without moving the highlight."""
        results = self.query_one("#results", OptionList)
        try:
            found = await online.search(topic)
        except online.SearchError as exc:
            problem = Text(f"Could not search online: {exc}", style=self.app.color("warning"))
            results.replace_option_prompt(ONLINE_STATUS, problem)
            return
        new = [feed for feed in found if feed.url not in self.shown]  # not already listed
        if not new:
            results.replace_option_prompt(
                ONLINE_STATUS, Text("Nothing more found online.", style="dim")
            )
            return
        self.shown.update({feed.url: feed for feed in new})
        results.remove_option(ONLINE_STATUS)
        results.add_options(self.feed_option(feed, feed.label) for feed in new)
        if results.highlighted is None:  # the catalog had nothing to highlight
            results.action_first()

    def show_details(self, feed: catalog.CatalogFeed | online.OnlineFeed | None) -> None:
        """Below the list: the highlighted feed's address and what it is about."""
        about = textwrap.shorten(feed.description, 130, placeholder="…") if feed else ""
        self.query_one("#search-address", Static).update(feed.url if feed else "")
        self.query_one("#search-about", Static).update(about)

    # --- keys ------------------------------------------------------------------

    @on(Input.Changed)
    def typed(self) -> None:
        self.category = None  # typing always searches the whole catalog
        self.show_rows()

    @on(Input.Submitted)
    def entered(self) -> None:
        self.query_one("#results", OptionList).action_select()

    @on(OptionList.OptionHighlighted)
    def highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.show_details(self.shown.get(event.option.id))

    @on(OptionList.OptionSelected)
    def chosen(self, event: OptionList.OptionSelected) -> None:
        if event.option.id in self.shown:
            self.dismiss(event.option.id)  # a feed: hand back its address
        else:
            self.category = event.option.id
            self.show_rows()

    def action_list(self, move: str) -> None:
        """Pass a movement key on to the list."""
        results = self.query_one("#results", OptionList)
        getattr(results, f"action_{move}")()
        if results.highlighted is None:
            # A page that ends on a heading or note leaves nothing highlighted:
            # stop on the nearest row that can be picked instead.
            results.action_last() if move.endswith("down") else results.action_first()

    def action_browse(self) -> None:
        """Back to the list of categories, from wherever you are."""
        self.category = None
        self.query_one("#topic", Input).value = ""
        self.show_rows()

    def action_back(self) -> None:
        if self.category is None:
            self.dismiss(None)
            return
        # Out of a category: back to the list, on the category you came from.
        came_from, self.category = self.category, None
        self.show_rows()
        results = self.query_one("#results", OptionList)
        results.highlighted = results.get_option_index(came_from)


class ConfirmScreen(ModalScreen[bool]):
    """A yes/no question. Returns True only for "y"."""

    BINDINGS = [
        Binding("y", "answer(True)", show=False),
        Binding("n,escape", "answer(False)", show=False),
    ]

    def __init__(self, question: str) -> None:
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.question, classes="dialog-title", markup=False)
            yield Label("y to delete · n to cancel", classes="dialog-hint")

    def action_answer(self, answer: bool) -> None:
        self.dismiss(answer)


class BusyScreen(ModalScreen[None]):
    """Locks the screen while something loads, then says how it went.

    While loading it shows a spinner, and esc cancels. When the work is done
    the app calls `finish()`: with no text the box just closes, good news
    shows for a moment and closes by itself, and a problem stays until a key
    is pressed.
    """

    GOOD_NEWS_SECONDS = 1.5  # how long a success message stays up

    def __init__(self, message: str, on_cancel: Callable[[], object]) -> None:
        super().__init__()
        self.message = message
        self.on_cancel = on_cancel  # stops the work when esc is pressed
        self.working = True
        self.frame = 0

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(id="busy-message", markup=False)
            yield Label("esc to cancel", classes="dialog-hint", id="busy-hint", markup=False)

    def on_mount(self) -> None:
        self.spinner = self.set_interval(0.1, self.spin)
        self.spin()

    def spin(self) -> None:
        self.frame = (self.frame + 1) % len(SPINNER)
        self.query_one("#busy-message", Static).update(
            Text.assemble((SPINNER[self.frame], self.app.accent()), " ", self.message)
        )

    def finish(self, text: str | None = None, *, problem: bool = False) -> None:
        """The work is over: close, or show `text` as good news or as a problem."""
        self.working = False
        self.spinner.stop()
        if text is None:
            self.close()
            return
        mark, colour = ("!", "error") if problem else ("✓", "success")
        self.query_one("#busy-message", Static).update(
            Text.assemble((mark, f"bold {self.app.color(colour)}"), " ", text)
        )
        hint = self.query_one("#busy-hint", Label)
        if problem:
            hint.update("press any key to close")
        else:
            hint.display = False
            self.set_timer(self.GOOD_NEWS_SECONDS, self.close)

    def close(self) -> None:
        if self.is_current:  # not closed already, by a key or by the timer
            self.dismiss()

    def on_key(self, event: events.Key) -> None:
        event.stop()
        if not self.working:
            self.close()  # any key puts the result away
        elif event.key == "escape":
            self.working = False
            self.on_cancel()
            self.close()


# --- the app -----------------------------------------------------------------


class MentatApp(App):
    CSS_PATH = "app.tcss"
    TITLE = "mentat"

    BINDINGS = [
        Binding("r", "refresh_feeds", "Refresh"),
        Binding("a", "add_feed", "Add"),
        Binding("slash", "search_feeds", "Find"),
        Binding("d", "delete_feed", "Delete"),
        Binding("o", "open_in_browser", "Open"),
        Binding("m", "toggle_read", "Read/unread"),
        Binding("A", "mark_all_read", "All read"),
        Binding("u", "toggle_unread_only", "Unread"),
        Binding("q", "quit", "Quit"),
        Binding("ctrl+left", "move('left')", show=False),
        Binding("ctrl+right", "move('right')", show=False),
        Binding("ctrl+up", "move('up')", show=False),
        Binding("ctrl+down", "move('down')", show=False),
        Binding("escape", "back", show=False),
    ]

    def __init__(
        self, conn: sqlite3.Connection, interval: int = 15, refresh_on_start: bool = True
    ) -> None:
        super().__init__()
        self.conn = conn
        self.interval = interval  # minutes between automatic refreshes
        self.refresh_on_start = refresh_on_start
        self.feeds: dict[int, db.Feed] = {}
        self.feed_id: int | None = None
        self.open_article_id: int | None = None
        self.unread_only = False
        self.refreshing = False
        self.refresh_job: Worker[None] | None = None  # the refresh that is running
        self.last_refresh: datetime | None = None
        self.spinner_frame = 0
        self.saved_theme = DEFAULT_THEME

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """While the loading popup is up, every key is locked except quitting."""
        if isinstance(self.screen, BusyScreen):
            return action == "quit"
        return True

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield VimOptionList(id="feeds", classes="pane")
            with Vertical():
                yield VimOptionList(id="articles", classes="pane")
                with ReaderPane(id="reader", classes="pane"):
                    yield Static(id="reader-title", markup=False)
                    yield Static(id="reader-meta", markup=False)
                    yield Markdown(PLACEHOLDER, id="reader-body")
        with Horizontal(id="bottom-bar"):
            yield Footer()
            yield Static(id="status", markup=False)

    def on_mount(self) -> None:
        self.load_theme()
        self.query_one("#feeds").border_title = "Feeds"
        self.set_header(None, None)
        self.reload()
        self.query_one("#feeds").focus()

        # When the feeds were last fetched, even if that was in an earlier session.
        fetched = [f.last_fetched for f in self.feeds.values() if f.last_fetched]
        if fetched:
            self.last_refresh = datetime.fromisoformat(max(fetched))
        self.spinner = self.set_interval(0.1, self.spin, pause=True)
        self.set_interval(30, self.update_status)  # keep "2m ago" current
        self.set_interval(self.interval * 60, lambda: self.start_refresh(quiet=True))
        self.update_status()
        if self.refresh_on_start:
            self.start_refresh(quiet=True)

    # --- loading data into the panes ------------------------------------------

    def reload(self) -> None:
        """Re-read feeds and articles from the database, keeping the selection."""
        feeds = db.list_feeds_with_unread_counts(self.conn)
        self.feeds = {feed.id: feed for feed in feeds}
        if self.feed_id not in self.feeds:
            self.feed_id = feeds[0].id if feeds else None

        feed_list = self.query_one("#feeds", OptionList)
        feed_list.set_options(Option(self.feed_prompt(f), id=str(f.id)) for f in feeds)
        if self.feed_id is not None:
            feed_list.highlighted = feed_list.get_option_index(str(self.feed_id))
        self.load_articles()

    def load_articles(self) -> None:
        article_list = self.query_one("#articles", OptionList)
        previous = article_list.highlighted_option
        previous_id = previous.id if previous else None

        articles = (
            db.list_articles(self.conn, self.feed_id, unread_only=self.unread_only)
            if self.feed_id is not None
            else []
        )
        now = datetime.now(UTC)
        article_list.set_options(
            Option(self.article_prompt(a, now), id=str(a.id)) for a in articles
        )
        if articles:
            ids = {str(a.id) for a in articles}
            article_list.highlighted = (
                article_list.get_option_index(previous_id) if previous_id in ids else 0
            )
        else:
            article_list.add_option(Option(Text(self.empty_hint(), style="dim"), disabled=True))
        self.update_titles()

    def refresh_counts(self) -> None:
        """Redraw the unread counts after something was marked read or unread."""
        feed_list = self.query_one("#feeds", OptionList)
        for feed in db.list_feeds_with_unread_counts(self.conn):
            self.feeds[feed.id] = feed
            feed_list.replace_option_prompt(str(feed.id), self.feed_prompt(feed))
        self.update_titles()

    def update_titles(self) -> None:
        # Content(...) is plain text: a feed called "My [news]" must not be read
        # as Textual markup.
        articles = self.query_one("#articles")
        feed = self.feeds.get(self.feed_id)
        articles.border_title = Content(feed.display_title if feed else "Articles")

        parts: list[str | tuple[str, str]] = []
        if feed and feed.last_error:
            parts += [(f"! {feed.last_error}", self.color("error")), " · "]
        if feed:
            parts.append(f"{feed.unread} unread")
        if self.unread_only:
            parts.append(" · unread only")
        articles.border_subtitle = Content.assemble(*parts)

    def empty_hint(self) -> str:
        if not self.feeds:
            return "No feeds yet. Press a to add one, or / to find some."
        if self.unread_only:
            return "No unread articles. Press u to show all."
        return "No articles yet. Press r to refresh."

    # --- how rows look ---------------------------------------------------------

    def color(self, name: str) -> str:
        """A colour from the active theme, e.g. "accent" or "error"."""
        return self.get_css_variables()[name]

    def accent(self) -> str:
        return self.color("accent")

    def feed_prompt(self, feed: db.Feed) -> Table:
        row = Table.grid(expand=True, padding=(0, 1, 0, 0))
        row.add_column(width=1)
        row.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        row.add_column(justify="right")
        if feed.last_error:
            marker = Text("!", style=f"bold {self.color('error')}")
        elif feed.unread:
            marker = Text("●", style=self.accent())
        else:
            marker = Text("")
        if feed.unread:
            row.add_row(
                marker,
                Text(feed.display_title, style="bold"),
                Text(str(feed.unread), style=self.accent()),
            )
        else:
            row.add_row(marker, Text(feed.display_title, style="dim"), "")
        return row

    def article_prompt(self, article: db.Article, now: datetime) -> Text:
        # One line of plain text rather than a table like feed rows: a feed can
        # have thousands of articles, and text is ~4x cheaper to draw.
        age = render.relative_age(article.published, now).ljust(6)
        title = article.title or "(untitled)"
        if article.read:
            parts = ["  ", (age, "dim"), " ", (title, "dim")]
        else:
            parts = [("● ", self.accent()), age, " ", (title, "bold")]
        return Text.assemble(*parts, no_wrap=True, overflow="ellipsis")

    # --- selecting things -------------------------------------------------------

    @on(OptionList.OptionHighlighted, "#feeds")
    def feed_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        feed_id = int(event.option.id)
        if feed_id != self.feed_id:
            self.feed_id = feed_id
            self.load_articles()

    @on(OptionList.OptionSelected, "#feeds")
    def feed_selected(self) -> None:
        self.query_one("#articles").focus()

    @on(OptionList.OptionSelected, "#articles")
    async def article_selected(self, event: OptionList.OptionSelected) -> None:
        await self.open_article(int(event.option.id))

    async def open_article(self, article_id: int) -> None:
        article = db.get_article(self.conn, article_id)
        if article is None:
            return
        if not article.read:
            db.mark_read(self.conn, article.id)
            article = replace(article, read=True)
            self.redraw_article(article)
            self.refresh_counts()
        self.open_article_id = article.id
        await self.show_article(article)

    def redraw_article(self, article: db.Article) -> None:
        try:
            self.query_one("#articles", OptionList).replace_option_prompt(
                str(article.id), self.article_prompt(article, datetime.now(UTC))
            )
        except OptionDoesNotExist:
            pass  # the list is showing another feed, or hides read articles

    async def show_article(self, article: db.Article) -> None:
        body = render.html_to_markdown(article.content)
        feed = self.feeds.get(article.feed_id)
        meta = [
            feed.display_title if feed else "",
            render.full_date(article.published),
            f"{render.reading_minutes(body)} min read" if body else "",
        ]
        if article.link:
            body += f"\n\n---\n\n[Read it on the website]({article.link})"

        self.set_header(article.title or "(untitled)", " · ".join(m for m in meta if m))
        await self.query_one("#reader-body", Markdown).update(body or "*This article has no text.*")
        self.query_one("#reader").scroll_home(animate=False)

    async def clear_reader(self) -> None:
        self.open_article_id = None
        self.set_header(None, None)
        await self.query_one("#reader-body", Markdown).update(PLACEHOLDER)

    def set_header(self, title: str | None, meta: str | None) -> None:
        """Fill the reader's title and meta lines, or hide them when there's no article."""
        for widget_id, text in (("#reader-title", title), ("#reader-meta", meta)):
            widget = self.query_one(widget_id, Static)
            widget.update(text or "")
            widget.display = text is not None

    # --- moving between panes ----------------------------------------------------

    def current_pane(self) -> str | None:
        if self.focused is None:
            return None
        for node in self.focused.ancestors_with_self:
            if node.id in ("feeds", "articles", "reader"):
                return node.id
        return None

    def action_move(self, direction: str) -> None:
        if target := NEIGHBOURS.get((self.current_pane(), direction)):
            self.query_one(f"#{target}").focus()

    def action_back(self) -> None:
        if target := PARENT.get(self.current_pane()):
            self.query_one(f"#{target}").focus()

    # --- actions on articles -----------------------------------------------------

    def current_article(self) -> db.Article | None:
        """The article an action is about: the one being read when you are in
        the reader, otherwise the highlighted one in the list."""
        if self.current_pane() == "reader" and self.open_article_id is not None:
            return db.get_article(self.conn, self.open_article_id)
        option = self.query_one("#articles", OptionList).highlighted_option
        if option is None or option.id is None:
            return None
        return db.get_article(self.conn, int(option.id))

    def action_open_in_browser(self) -> None:
        article = self.current_article()
        if article is None:
            return
        # Only web addresses: a feed could also carry file: or javascript: links,
        # and those are not for a browser to be handed blindly.
        if not (article.link or "").startswith(("http://", "https://")):
            self.notify("This article has no web address.", severity="warning")
            return
        self.open_url(article.link)
        self.notify(f"Opening {article.link} in your browser…", timeout=3, markup=False)
        if not article.read:  # reading it in the browser counts as reading it
            db.mark_read(self.conn, article.id)
            self.redraw_article(replace(article, read=True))
            self.refresh_counts()

    def action_toggle_read(self) -> None:
        option = self.query_one("#articles", OptionList).highlighted_option
        if option is None or option.id is None:
            return
        article = db.get_article(self.conn, int(option.id))
        db.mark_read(self.conn, article.id, read=not article.read)
        self.redraw_article(replace(article, read=not article.read))
        self.refresh_counts()

    def action_mark_all_read(self) -> None:
        if self.feed_id is None:
            return
        changed = db.mark_all_read(self.conn, self.feed_id)
        self.load_articles()
        self.refresh_counts()
        if changed:
            self.notify(f"Marked {changed} {plural(changed, 'article')} read")

    def action_toggle_unread_only(self) -> None:
        self.unread_only = not self.unread_only
        self.load_articles()

    # --- actions on feeds --------------------------------------------------------

    def action_add_feed(self) -> None:
        def added(url: str | None) -> None:
            if url:
                self.add_feed(url)

        self.push_screen(AddFeedScreen(), added)

    def action_search_feeds(self) -> None:
        def chosen(url: str | None) -> None:
            if url:
                self.add_feed(url)

        subscribed = {feed.url for feed in self.feeds.values()}
        self.push_screen(SearchScreen(subscribed, ask_online=config.online_search()), chosen)

    @work(group="add")
    async def add_feed(self, url: str) -> None:
        url = fetch.normalize_url(url)
        busy = BusyScreen(f"Adding {url}…", partial(self.workers.cancel_group, self, "add"))
        await self.push_screen(busy)
        result = await fetch.add_and_fetch(self.conn, url)
        if result.error:
            busy.finish(f"Could not add {url}\n  {result.error}", problem=True)
            return
        self.feed_id = result.feed_id  # jump to it, new or not
        self.reload()
        feed = self.feeds[result.feed_id]
        if result.already:
            busy.finish(f"Already subscribed to {feed.display_title}")
            return
        found = f" from {result.url}" if result.url != url else ""
        busy.finish(
            f"Added {feed.display_title}{found} ({result.new} {plural(result.new, 'article')})"
        )

    def action_delete_feed(self) -> None:
        feed = self.feeds.get(self.feed_id)
        if feed is None:
            return

        async def answered(confirmed: bool | None) -> None:
            if not confirmed:
                return
            open_article = db.get_article(self.conn, self.open_article_id or 0)
            db.remove_feed(self.conn, feed.id)
            if open_article and open_article.feed_id == feed.id:
                await self.clear_reader()
            self.reload()
            self.notify(f"Deleted {feed.display_title}", markup=False)

        self.push_screen(ConfirmScreen(f"Delete “{feed.display_title}”?"), answered)

    # --- refreshing --------------------------------------------------------------

    def action_refresh_feeds(self) -> None:
        self.start_refresh(quiet=False)

    def start_refresh(self, quiet: bool) -> None:
        """Fetch all feeds, unless a refresh is already running.

        The loading popup locks the screen meanwhile. When a dialog is open
        (you may be typing in it) the refresh runs in the background instead,
        with only the corner text to show for it.

        quiet=True is for automatic refreshes: they only speak up when there's
        something new, and leave errors to the ! markers in the feed list.
        """
        if self.refreshing:
            return
        if not self.feeds:
            if not quiet:
                self.notify("No feeds yet. Press a to add one.")
            return
        self.refreshing = True
        self.spinner.resume()
        self.update_status()
        self.refresh_job = self.refresh_worker(quiet, popup=len(self.screen_stack) == 1)

    @work(group="refresh")
    async def refresh_worker(self, quiet: bool, popup: bool) -> None:
        busy = None
        if popup:
            count = len(self.feeds)
            busy = BusyScreen(f"Fetching {count} {plural(count, 'feed')}…", self.cancel_refresh)
            await self.push_screen(busy)
        try:
            results = await fetch.refresh_all(self.conn)
        finally:
            # After esc, cancel_refresh() has tidied up already, and a new
            # refresh may be running by now: leave its state alone.
            if self.refresh_job is get_current_worker():
                self.refreshing = False
                self.spinner.pause()
        self.last_refresh = datetime.now(UTC)
        self.reload()
        self.update_status()

        new = sum(r.new for r in results)
        failed = [r for r in results if r.error]
        problem = bool(failed) and not quiet
        message = f"{new} new {plural(new, 'article')}"
        if problem:
            names = ", ".join(self.feeds[r.feed_id].display_title for r in failed)
            message += f"\n  {len(failed)} failed: {names}"
        if quiet and not new:
            message = None  # nothing worth saying
        if busy is not None:
            busy.finish(message, problem=problem)
        elif message:
            self.notify(
                message, severity="warning" if problem else "information", markup=False
            )

    def cancel_refresh(self) -> None:
        """Stop a refresh half-way (esc in the popup). What it fetched so far is kept."""
        self.workers.cancel_group(self, "refresh")
        self.refresh_job = None
        self.refreshing = False
        self.spinner.pause()
        self.reload()
        self.update_status()

    def spin(self) -> None:
        self.spinner_frame = (self.spinner_frame + 1) % len(SPINNER)
        self.update_status()

    def update_status(self) -> None:
        """The corner text: a spinner while fetching, otherwise how fresh things are."""
        if self.refreshing:
            text = f"{SPINNER[self.spinner_frame]} refreshing…"
        elif self.last_refresh:
            age = render.relative_age(self.last_refresh.isoformat())
            text = "updated just now" if age == "now" else f"updated {age} ago"
        else:
            text = ""
        self.query_one("#status", Static).update(text)

    # --- theme -------------------------------------------------------------------

    def load_theme(self) -> None:
        """Use the theme saved last time, and save it again whenever it changes."""
        saved = config.load().get("theme")
        if saved in self.available_themes:
            self.saved_theme = saved
        self.theme = self.saved_theme
        self.theme_changed_signal.subscribe(self, self.theme_changed)

    def theme_changed(self, theme) -> None:
        self.reload()  # rows carry their own colours, so redraw them
        if theme.name != self.saved_theme:
            self.saved_theme = theme.name
            config.set_value("theme", theme.name)

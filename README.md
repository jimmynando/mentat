# mentat

A good-looking terminal RSS reader, built with Python and [Textual](https://textual.textualize.io/).

![mentat showing a feed list, an article list and an open article](docs/screenshot.svg)

- Feeds, articles and the article itself side by side, with the article rendered as Markdown
- Read/unread tracking stored locally, so it works offline
- Refreshes on start and every 15 minutes while open
- Subscribe with a site's address: mentat finds its feed for you
- Find feeds by topic: press `/` in the reader, or run `mentat search`. Matches come from a built-in catalog of ~700 popular feeds, then from an online search
- OPML import and export, to move your feed list from or to another reader
- 20+ colour themes; your choice is remembered

## Install

You need [uv](https://docs.astral.sh/uv/) and Python 3.14.

```bash
git clone git@github.com:jimmynando/mentat.git
cd mentat
uv sync
uv run mentat
```

`uv run mentat` works from inside the project folder. To have a plain `mentat` command everywhere:

```bash
uv tool install -e .        # -e: runs your checkout, so code changes apply right away
uv tool uninstall mentat    # to remove it again
```

## Usage

```bash
mentat                      # open the reader
mentat --interval 30        # … refreshing every 30 minutes instead of 15

mentat add jvns.ca          # subscribe to a site's feed (https:// is optional)
mentat add jvns.ca/atom.xml # … or give the feed address yourself
mentat search python        # find feeds about a topic: the catalog first, then online
mentat search news --all    # … every catalog match, not just the best 20
mentat import feeds.opml    # subscribe to every feed in an OPML file
mentat export feeds.opml    # save your feed list as OPML
mentat list                 # feeds, unread counts and errors
mentat refresh              # fetch everything now
mentat --version
```

Given a normal web page, `mentat add` (and `a` in the reader) looks for the feed the page announces in a `<link rel="alternate">` tag, the same tag browsers use, and subscribes to that. It refuses an address with no working feed, so typos don't end up in your list.

`mentat search` first looks through the catalog that ships with mentat: every word you give has to match, in the feed's name, category, description or site address. Then it asks Feedly's public search for more, which is where niche topics like `rust` are found. It prints each feed with its address, ready for `mentat add`. See [Online search and your privacy](#online-search-and-your-privacy) for what is sent and how to turn it off.

## Keys

**Moving around**

| Key | Does |
|---|---|
| `ctrl+←` `ctrl+→` `ctrl+↑` `ctrl+↓` | move to the pane in that direction |
| `tab` / `shift+tab` | next / previous pane |
| `enter` | feed → its articles; article → open it (and mark it read) |
| `esc` | back up one pane |
| `j` / `k` or `↓` / `↑` | next / previous row; scroll in the reader |
| `g` / `G` | first / last row; top / bottom of the article |
| `space` | page down in the reader |

Moving the highlight doesn't mark anything read: only opening an article does, here with `enter` or in your browser with `o`.

**Actions**

| Key | Does |
|---|---|
| `r` | refresh all feeds |
| `a` | add a feed |
| `/` | find feeds by topic (see below) |
| `d` | delete the highlighted feed (asks first) |
| `o` | open the article in your web browser (and mark it read) |
| `m` | toggle read / unread |
| `A` | mark the whole feed read |
| `u` | show unread only / show all |
| `ctrl+p` | command palette, e.g. "Theme" to change the theme |
| `q` | quit |

A red `!` next to a feed means its last refresh failed; the reason is shown at the bottom of the article list.

**While mentat is loading**

Adding a feed and refreshing (with `r`, when mentat starts, and every 15 minutes) open a small box that says what is being fetched. Nothing else responds until it is done, so a key can't land on a list that is about to change.

- `esc` cancels. What was already fetched is kept; a feed that was being added is not added.
- Good news ("Added …", "3 new articles") shows for a moment and closes by itself. An automatic refresh that finds nothing new closes without a word.
- A problem ("Could not add …", "1 failed: …") stays until you press a key.
- `ctrl+q` still quits.

If a dialog is open when an automatic refresh is due, it runs in the background instead, so it never interrupts your typing.

**Finding feeds (`/`)**

The cursor stays in the text box, so you just type: matches from the catalog appear as you go, and matches from the online search are added under them half a second after you stop typing. With the box empty you get the catalog's categories to browse instead.

| Key | Does |
|---|---|
| `↓` / `↑`, `pgdn` / `pgup` | move through the list |
| `enter` | on a feed: subscribe to it; on a category: open it |
| `tab` | clear the box and go back to the categories |
| `esc` | leave a category, or close |

A `✓` marks feeds you already have; `enter` on one jumps to it. The highlighted feed's address and description are shown under the list. Online feeds show how many people read them through Feedly.

## Where your data lives

| What | Where | Override with |
|---|---|---|
| Feeds and articles | `~/.local/share/mentat/mentat.db` (SQLite) | `MENTAT_DB` |
| Settings (theme, online search) | `~/.config/mentat/config.toml` | `MENTAT_CONFIG` |

`$XDG_DATA_HOME` and `$XDG_CONFIG_HOME` are respected when set.

## Online search and your privacy

Searching for feeds is the one place where mentat sends something you typed to another company. The topic in the search box (or after `mentat search`) goes to Feedly's public search at `cloud.feedly.com`, which, like any website you visit, also sees your IP address. No account is involved, and nothing else is sent: not your feed list, not what you read.

- In the reader, the topic is sent half a second after you stop typing, and only when it has two letters or more.
- Browsing the catalog's categories sends nothing.
- When Feedly can't be reached, the catalog's matches are still shown, with a note saying the online search failed.

To keep searches on your machine, add this line to the settings file (create the file if it isn't there):

```toml
online_search = false
```

Feedly's search is not an officially documented service, so it could change or stop working. The catalog keeps working either way.

## Development

```bash
uv run pytest               # all tests; offline (~50 s)
```

Tests never touch your real database, settings or the internet: `tests/conftest.py` points them at temporary files and a fake network.

| Module | Job |
|---|---|
| `db.py` | SQLite schema and queries |
| `fetch.py` | download feeds in parallel, parse RSS/Atom, find a site's feed, store new articles |
| `opml.py` | OPML import/export |
| `catalog.py`, `catalog.json` | the built-in catalog of popular feeds, and searching it |
| `online.py` | the online feed search (Feedly) |
| `render.py` | HTML → Markdown, dates, reading time |
| `config.py` | the settings file |
| `cli.py` | the `mentat` command and its subcommands |
| `app.py`, `app.tcss` | the Textual app and its styles |

The catalog is built from [awesome-rss-feeds](https://github.com/plenaryapp/awesome-rss-feeds) (public domain). The build fetches every feed in that list and leaves out the ones whose site says they are gone or refuses automated readers. A feed whose site gave no answer at all is kept, because that can be your network blocking the site rather than a dead feed. It needs the internet and takes about ten minutes. Run it now and then, to pick up changes to the list and to drop feeds that have died:

```bash
git clone https://github.com/plenaryapp/awesome-rss-feeds /tmp/awesome-rss-feeds
uv run python scripts/build_catalog.py /tmp/awesome-rss-feeds   # rewrites src/mentat/catalog.json
```

Work happens on a short branch per change, merged into `main` through a pull request.

# mentat

A good-looking terminal RSS reader, built with Python and [Textual](https://textual.textualize.io/).

![mentat showing a feed list, an article list and an open article](docs/screenshot.svg)

- Feeds, articles and the article itself side by side, with the article rendered as Markdown
- Read/unread tracking stored locally, so it works offline
- Refreshes on start and every 15 minutes while open
- Subscribe with a site's address: mentat finds its feed for you
- Find feeds in a built-in catalog of ~700 popular ones: press `/` in the reader, or run `mentat search`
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
mentat search python        # find feeds about a topic in the built-in catalog
mentat search news --all    # … every match, not just the best 20
mentat import feeds.opml    # subscribe to every feed in an OPML file
mentat export feeds.opml    # save your feed list as OPML
mentat list                 # feeds, unread counts and errors
mentat refresh              # fetch everything now
mentat --version
```

Given a normal web page, `mentat add` (and `a` in the reader) looks for the feed the page announces in a `<link rel="alternate">` tag, the same tag browsers use, and subscribes to that. It refuses an address with no working feed, so typos don't end up in your list.

`mentat search` looks through the catalog that ships with mentat, so it works offline and nothing you type leaves your machine. It prints each match with its address, ready for `mentat add`. Every word you give has to match, in the feed's name, category, description or site address.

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

Moving the highlight doesn't mark anything read: only opening an article does.

**Actions**

| Key | Does |
|---|---|
| `r` | refresh all feeds |
| `a` | add a feed |
| `/` | find feeds in the catalog (see below) |
| `d` | delete the highlighted feed (asks first) |
| `m` | toggle read / unread |
| `A` | mark the whole feed read |
| `u` | show unread only / show all |
| `ctrl+p` | command palette, e.g. "Theme" to change the theme |
| `q` | quit |

A red `!` next to a feed means its last refresh failed; the reason is shown at the bottom of the article list.

**Finding feeds (`/`)**

The cursor stays in the text box, so you just type: matches from the catalog appear as you go. With the box empty you get the catalog's categories to browse instead.

| Key | Does |
|---|---|
| `↓` / `↑`, `pgdn` / `pgup` | move through the list |
| `enter` | on a feed: subscribe to it; on a category: open it |
| `tab` | clear the box and go back to the categories |
| `esc` | leave a category, or close |

A `✓` marks feeds you already have; `enter` on one jumps to it. The highlighted feed's address and description are shown under the list.

## Where your data lives

| What | Where | Override with |
|---|---|---|
| Feeds and articles | `~/.local/share/mentat/mentat.db` (SQLite) | `MENTAT_DB` |
| Settings (theme) | `~/.config/mentat/config.toml` | `MENTAT_CONFIG` |

`$XDG_DATA_HOME` and `$XDG_CONFIG_HOME` are respected when set.

## Development

```bash
uv run pytest               # all tests; offline and fast (~25 s)
```

Tests never touch your real database, settings or the internet: `tests/conftest.py` points them at temporary files and a fake network.

| Module | Job |
|---|---|
| `db.py` | SQLite schema and queries |
| `fetch.py` | download feeds in parallel, parse RSS/Atom, find a site's feed, store new articles |
| `opml.py` | OPML import/export |
| `catalog.py`, `catalog.json` | the built-in catalog of popular feeds, and searching it |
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

## Roadmap

Ideas for later:

- **Search for feeds by topic**: press `/` in the reader (or run `mentat search python`), type a topic, and subscribe to a result with `enter`. With an empty search, browse by category.
  - Results come first from a built-in catalog of ~700 popular feeds from [awesome-rss-feeds](https://github.com/plenaryapp/awesome-rss-feeds) (public domain). It is instant, works offline and is private.
  - Then from an online search (Feedly's public search), for niche topics the catalog lacks. This sends your search words to Feedly, so there will be a setting to turn it off.
  - Planned in four steps: the catalog (done), `mentat search` (done), the search screen (done), then online results.
- **Open in browser**: an `o` key that opens the current article in your web browser.

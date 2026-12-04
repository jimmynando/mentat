# mentat

A good-looking terminal RSS reader, built with Python and [Textual](https://textual.textualize.io/).

![mentat showing a feed list, an article list and an open article](docs/screenshot.svg)

- Feeds, articles and the article itself side by side, with the article rendered as Markdown
- Read/unread tracking stored locally, so it works offline
- Refreshes on start and every 15 minutes while open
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

mentat add jvns.ca/atom.xml # subscribe (https:// is optional); fetched right away
mentat import feeds.opml    # subscribe to every feed in an OPML file
mentat export feeds.opml    # save your feed list as OPML
mentat list                 # feeds, unread counts and errors
mentat refresh              # fetch everything now
mentat --version
```

`mentat add` refuses an address that isn't a working feed (a normal web page, say), so typos don't end up in your list.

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
| `d` | delete the highlighted feed (asks first) |
| `m` | toggle read / unread |
| `A` | mark the whole feed read |
| `u` | show unread only / show all |
| `ctrl+p` | command palette, e.g. "Theme" to change the theme |
| `q` | quit |

A red `!` next to a feed means its last refresh failed; the reason is shown at the bottom of the article list.

## Where your data lives

| What | Where | Override with |
|---|---|---|
| Feeds and articles | `~/.local/share/mentat/mentat.db` (SQLite) | `MENTAT_DB` |
| Settings (theme) | `~/.config/mentat/config.toml` | `MENTAT_CONFIG` |

`$XDG_DATA_HOME` and `$XDG_CONFIG_HOME` are respected when set.

## Development

```bash
uv run pytest               # all tests; offline and fast (~10 s)
```

Tests never touch your real database, settings or the internet: `tests/conftest.py` points them at temporary files and a fake network.

| Module | Job |
|---|---|
| `db.py` | SQLite schema and queries |
| `fetch.py` | download feeds in parallel, parse RSS/Atom, store new articles |
| `opml.py` | OPML import/export |
| `render.py` | HTML → Markdown, dates, reading time |
| `config.py` | the settings file |
| `cli.py` | the `mentat` command and its subcommands |
| `app.py`, `app.tcss` | the Textual app and its styles |

Work happens on a short branch per change, merged into `main` through a pull request.

## Roadmap

Ideas for later:

- **Feed auto-discovery**: `mentat add jvns.ca` finds the site's feed address on its own (from the `<link rel="alternate">` tag in the page), so you don't have to hunt for `/feed` or `/atom.xml`.
- **Open in browser**: an `o` key that opens the current article in your web browser.

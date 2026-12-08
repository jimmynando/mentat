# Plan: search for feeds by topic

Planned on 2026-12-04. All four steps are done: the catalog, `mentat search`, the search screen and online search. Finished on 2026-12-08. How it works now is described in the [README](../README.md#usage).

**The idea:** press `/` in the reader (or `mentat search python` in the terminal), type a topic, see matching feeds, and press `enter` on one to subscribe.

## Where the feeds come from

There is no official "Google for RSS", so mentat needs a source of feeds. Two were checked, and both work:

| | **A. Built-in catalog** | **B. Online search (Feedly)** |
|---|---|---|
| What | A list of ~700 popular feeds, sorted into categories (Tech, Science, News, Food…) and countries, shipped inside mentat | Ask Feedly's public search, the same one their app uses |
| Source | [awesome-rss-feeds](https://github.com/plenaryapp/awesome-rss-feeds): public domain (CC0), still updated (last change Oct 2026) | `cloud.feedly.com/v3/search/feeds?query=…`: tested, works with no account |
| Good | Instant, works offline, private, never breaks | Finds almost anything, even niche topics, and shows how popular each feed is |
| Bad | Only covers what's on the list; goes stale until we update it | Not officially documented, so it could change or stop working. Your search words go to Feedly. Results mix languages (the "python" test returned Japanese and Russian feeds) |

**Recommendation: both, in this order.** The built-in catalog comes first: it's reliable and also gives you something to browse with no idea in mind. Online search is added on top for anything the catalog lacks. If Feedly ever stops working, the catalog still does.

## How it would look

```
╭─ Find feeds ───────────────────────────────────────────╮
│ python▏                                                │
│                                                        │
│ In the catalog                                         │
│ ● Real Python            realpython.com      Tech      │
│ ✓ Simon Willison         simonwillison.net   Tech      │  ← already subscribed
│ Online                                                 │
│   Python Software Foundation News   1.4k readers       │
│   Awesome Python Weekly             2.0k readers       │
│                                                        │
│ enter subscribe · tab browse categories · esc close    │
╰────────────────────────────────────────────────────────╯
```

- **Empty search box:** a list of categories to browse.
- **Typing:** catalog matches appear right away. Online results arrive half a second after you stop typing, so mentat doesn't send a request on every key press.
- **Subscribing:** `enter` reuses the existing `add_and_fetch`, so the checks for broken feeds and already-subscribed feeds still apply.

## Steps

One branch and PR each.

1. **Catalog:** add the curated list as a data file in the package, plus `catalog.py` to load and search it. Tests. **Done:** 837 feeds in 41 topics and 25 countries. It is broad rather than deep: `security` finds 22 feeds and `news` 293, but `python` finds 1 and `rust` and `linux` none, so online search (step 4) matters for niche topics. **Cleaned up on 2026-12-08:** about one feed in five could not be subscribed to, so the build script now fetches every feed and leaves out the ones whose site says they are gone or refuses mentat. That dropped 150 feeds and left 687 (`security` now finds 18, `news` 233). 52 feeds that gave no answer were kept, because the network the check ran on blocks some sites.
2. **`mentat search <topic>`:** prints a table of matches with their addresses (`mentat add` then subscribes). The easiest place to check that results are useful. **Done:** shows the best 20 matches (`--all` for the rest) and marks feeds you already have. It prints two lines per feed instead of a table, because a table breaks long addresses into pieces that can't be copied.
3. **Search screen in the reader:** the `/` dialog above, catalog only. **Done**, with three changes from the sketch: the site column became a line under the list showing the highlighted feed's address and description; the list shows the best 50 matches, with the total in the title; and `enter` closes the dialog and jumps to the new feed, the same as adding with `a`.
4. **Online search:** Feedly results in both the CLI and the screen, with a clear error when offline, and a setting to turn it off for anyone who doesn't want searches leaving their machine. **Done:** `online.py` asks Feedly for 20 feeds; both the CLI and the screen list them under the catalog's matches, with reader counts, and leave out feeds the catalog already listed. In the screen the topic is sent half a second after the typing stops and only from two letters up. A failure shows as one line ("Could not search online: …") and the catalog's matches stay. `online_search = false` in the settings file turns it off. Results are not filtered by language.

## Decide when we start

- Is it OK for searches to go to Feedly (step 4)? Or keep it to the catalog only? **Yes** (decided 2026-12-08), on by default, with the setting to turn it off.
- Should the `a` dialog also search when you type a word rather than an address? That would make `a` the one place to add anything. Simpler to use, but slightly more "magic". **For now, no:** `a` takes addresses and `/` searches. Revisit after using the screen for a while.

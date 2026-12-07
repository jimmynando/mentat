"""Rebuild src/mentat/catalog.json from the awesome-rss-feeds list.

The list is public domain (CC0): https://github.com/plenaryapp/awesome-rss-feeds

    git clone https://github.com/plenaryapp/awesome-rss-feeds /tmp/awesome-rss-feeds
    uv run python scripts/build_catalog.py /tmp/awesome-rss-feeds

Run it again whenever you want to pick up changes made to the list.
"""

import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

OUTPUT = Path(__file__).parent.parent / "src" / "mentat" / "catalog.json"

# (kind, folder in the list): topics first, so a feed listed under both a topic
# and a country keeps its topic.
SOURCES = [("topic", "recommended"), ("country", "countries")]

# Several of the list's files are not valid XML (a bare & or " inside a value),
# so an XML parser rejects them. Every entry writes its attributes in the same
# order, which a pattern can read whatever the values contain.
CATEGORY = re.compile(r'text="(.*?)" title=".*?">')
FEED = re.compile(
    r'text=".*?" title="(.*?)" description="(.*?)" xmlUrl="(.*?)" type="rss" />',
    re.DOTALL,  # some descriptions run over several lines
)
TAG = re.compile(r"<[^>]+>")


def clean(text: str) -> str:
    """Plain text on one line: no &amp; codes, no HTML tags, no runs of spaces."""
    # Repeat until nothing changes: some values were escaped more than once
    # (&amp;amp;), and some hide their tags as &lt;p&gt;, which only become
    # removable after decoding.
    previous = None
    while text != previous:
        previous, text = text, TAG.sub(" ", html.unescape(text))
    return " ".join(text.split())


def read_file(path: Path, kind: str) -> list[dict]:
    feeds = []
    category = path.stem
    # Each piece is one entry: a category, or a feed inside the last category.
    for entry in path.read_text(encoding="utf-8").split("<outline ")[1:]:
        if match := FEED.match(entry):
            title, description, url = (clean(value) for value in match.groups())
            if "�" in description:  # text damaged before it reached the list
                description = ""
            feeds.append(
                {
                    # A few feeds have no name: fall back to the site's address.
                    "title": title or urlsplit(url).hostname.removeprefix("www."),
                    "url": url,
                    "description": description,
                    "category": category,
                    "kind": kind,
                }
            )
        elif match := CATEGORY.match(entry):
            category = clean(match.group(1))
        else:
            raise SystemExit(f"{path.name}: cannot read entry: {entry[:80]!r}")
    return feeds


def build(source: Path) -> list[dict]:
    feeds: dict[str, dict] = {}
    for kind, folder in SOURCES:
        for path in sorted((source / folder / "with_category").glob("*.opml")):
            for feed in read_file(path, kind):
                feeds.setdefault(feed["url"], feed)  # first listing wins
    return list(feeds.values())


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    feeds = build(Path(sys.argv[1]))
    # One feed per line, so a later update shows up as a readable diff.
    lines = ",\n".join(json.dumps(feed, ensure_ascii=False) for feed in feeds)
    OUTPUT.write_text(f"[\n{lines}\n]\n", encoding="utf-8")
    print(f"Wrote {len(feeds)} feeds to {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

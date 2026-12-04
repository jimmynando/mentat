# mentat

A good-looking terminal RSS reader, built with Python and Textual.

> Work in progress. Install and usage instructions will come once the first version is ready.

## Roadmap

Ideas for after the first version:

- **Feed auto-discovery**: `mentat add jvns.ca` finds the site's feed address on its own (from the `<link rel="alternate">` tag in the page), so you don't have to hunt for `/feed` or `/atom.xml`.
- **Open in browser**: an `o` key that opens the current article in your web browser.
- **Install globally**: `uv tool install -e .` so the `mentat` command works from any folder.

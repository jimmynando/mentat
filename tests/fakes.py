"""Shared test helpers: sample feeds and a fake network."""

import json
from pathlib import Path

import httpx

FIXTURES = Path(__file__).parent / "fixtures"
RSS = (FIXTURES / "sample_rss.xml").read_bytes()
ATOM = (FIXTURES / "sample_atom.xml").read_bytes()


def feedly_answer(*feeds: tuple) -> bytes:
    """What Feedly's search would send back for (address, title, subscribers[, description])."""
    results = []
    for url, title, subscribers, *description in feeds:
        results.append(
            {
                "feedId": f"feed/{url}",
                "title": title,
                "subscribers": subscribers,
                "description": description[0] if description else "",
            }
        )
    return json.dumps({"results": results}).encode()


def fake_client(routes: dict) -> httpx.AsyncClient:
    """An httpx client that answers from `routes` instead of the network.

    Each value is either bytes (served with status 200), an int status code,
    or an exception to raise. Addresses not in `routes` fail to connect.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        answer = routes.get(str(request.url), httpx.ConnectError("offline in tests"))
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, content=answer)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))

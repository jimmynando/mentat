"""Safety nets that apply to every test automatically."""

import webbrowser

import pytest

from mentat import fetch
from tests.fakes import fake_client


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Keep tests away from your real data, settings, the internet and your browser.

    - the database and config file point into a temporary folder
    - the network is replaced by one where every address fails to connect;
      tests that need feeds install their own fake routes on top of this
    - nothing is opened in a real web browser (see the `opened` fixture)
    """
    monkeypatch.setenv("MENTAT_DB", str(tmp_path / "default.db"))
    monkeypatch.setenv("MENTAT_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client({}))
    monkeypatch.setattr(webbrowser, "open", lambda url, *args, **kwargs: True)


@pytest.fixture
def opened(monkeypatch):
    """The addresses that would have been opened in the web browser, in order."""
    urls = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *args, **kwargs: urls.append(url) or True)
    return urls

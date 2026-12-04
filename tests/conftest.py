"""Safety nets that apply to every test automatically."""

import pytest

from mentat import fetch
from tests.fakes import fake_client


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Keep tests away from your real data, settings and the internet.

    - the database and config file point into a temporary folder
    - the network is replaced by one where every address fails to connect;
      tests that need feeds install their own fake routes on top of this
    """
    monkeypatch.setenv("MENTAT_DB", str(tmp_path / "default.db"))
    monkeypatch.setenv("MENTAT_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(fetch, "make_client", lambda: fake_client({}))

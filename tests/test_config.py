from mentat import config


def test_path_uses_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("MENTAT_CONFIG", str(tmp_path / "c.toml"))
    assert config.path() == tmp_path / "c.toml"


def test_path_uses_xdg_config_home(monkeypatch, tmp_path):
    monkeypatch.delenv("MENTAT_CONFIG")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.path() == tmp_path / "mentat" / "config.toml"


def test_missing_file_means_no_settings():
    assert config.load() == {}


def test_broken_file_means_no_settings():
    config.path().write_text("theme = [unclosed")
    assert config.load() == {}


def test_set_value_round_trip_and_keeps_other_keys(monkeypatch, tmp_path):
    monkeypatch.setenv("MENTAT_CONFIG", str(tmp_path / "new" / "folder" / "config.toml"))
    config.set_value("interval", 30)
    config.set_value("theme", 'nord "quoted" \\ é')
    assert config.load() == {"interval": 30, "theme": 'nord "quoted" \\ é'}


def test_online_search_is_on_unless_turned_off():
    assert config.online_search() is True
    config.set_value("online_search", False)
    assert config.online_search() is False
    assert config.path().read_text() == "online_search = false\n"  # as you would type it
    config.set_value("online_search", True)
    assert config.online_search() is True

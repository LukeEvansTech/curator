"""Every setting the app reads, and the value it ends up with for the same environment."""

# pylint: disable=redefined-outer-name,missing-function-docstring  # pytest fixtures, one-line tests

import pytest
from curator import config

NAMES = [
    "CURATOR_DATA",
    "CURATOR_PUBLIC_URL",
    "CURATOR_TZ",
    "APP_VERSION",
    "RADARR_URL",
    "RADARR_API_KEY",
    "SONARR_URL",
    "SONARR_API_KEY",
    "RADARR_LINK_URL",
    "SONARR_LINK_URL",
    "CURATOR_ALLOW_SCHEDULE",
    "CURATOR_RECYCLE_DAYS",
    "CURATOR_STALE_DAYS",
    "CURATOR_PRICE_IN_PER_MTOK",
    "CURATOR_PRICE_OUT_PER_MTOK",
    "CURATOR_MAX_PUBLISH_BYTES",
    # Read by fieldkit's Common but never by this app.
    "CURATOR_SMTP_PORT",
    "CURATOR_SMTP_HOST",
    "APPRISE_URLS",
]


@pytest.fixture
def load(tmp_path, monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)

    def _load(**env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return config.load()

    return _load


def test_defaults_with_nothing_set(load, tmp_path):
    s = load()
    assert s.data_dir.as_posix() == "data"
    assert s.db_path.as_posix() == "data/curator.db"
    assert (tmp_path / "data").is_dir()
    assert (s.public_url, s.timezone, s.version) == ("", "Europe/London", "0.0.0-dev")
    assert (s.radarr_url, s.radarr_key, s.sonarr_url, s.sonarr_key) == ("", "", "", "")
    assert (s.radarr_link, s.sonarr_link) == ("", "")
    assert s.allow_schedule == "23 */6 * * *"
    assert (s.recycle_days, s.stale_days, s.max_publish_bytes) == (14, 8, 16 * 1024 * 1024)
    assert (s.price_in, s.price_out) == (4.0, 20.0)
    assert s.link("/x") == "/x"


def test_each_variable_is_read(load, tmp_path):
    s = load(
        CURATOR_DATA=str(tmp_path / "d"),
        CURATOR_PUBLIC_URL="https://c.example/",
        CURATOR_TZ="UTC",
        APP_VERSION="1.2.3",
        RADARR_URL="http://r/",
        RADARR_API_KEY="rk",
        SONARR_URL="http://s/",
        SONARR_API_KEY="sk",
        RADARR_LINK_URL="https://r.example/",
        SONARR_LINK_URL="https://s.example/",
        CURATOR_ALLOW_SCHEDULE="5 * * * *",
        CURATOR_RECYCLE_DAYS="3",
        CURATOR_STALE_DAYS="2",
        CURATOR_PRICE_IN_PER_MTOK="1.5",
        CURATOR_PRICE_OUT_PER_MTOK="7",
        CURATOR_MAX_PUBLISH_BYTES="1024",
    )
    assert s.data_dir == tmp_path / "d" and s.data_dir.is_dir()
    assert s.db_path == tmp_path / "d" / "curator.db"
    assert (s.public_url, s.timezone, s.version) == ("https://c.example", "UTC", "1.2.3")
    assert s.link("/x") == "https://c.example/x"
    assert (s.radarr_url, s.radarr_key, s.sonarr_url, s.sonarr_key) == (
        "http://r",
        "rk",
        "http://s",
        "sk",
    )
    assert (s.radarr_link, s.sonarr_link) == ("https://r.example", "https://s.example")
    assert s.key("film") == "rk" and s.key("tv") == "sk" and s.key("x") == ""
    assert s.link_base("film") == "https://r.example"
    assert s.allow_schedule == "5 * * * *"
    assert (s.recycle_days, s.stale_days, s.max_publish_bytes) == (3, 2, 1024)
    assert (s.price_in, s.price_out) == (1.5, 7.0)


def test_values_are_stripped(load):
    s = load(RADARR_API_KEY="  k  ", CURATOR_PUBLIC_URL=" https://c.example/ ", CURATOR_TZ=" UTC ")
    assert (s.radarr_key, s.public_url, s.timezone) == ("k", "https://c.example", "UTC")


def test_empty_numbers_fall_back_to_the_default(load):
    s = load(CURATOR_RECYCLE_DAYS=" ", CURATOR_PRICE_IN_PER_MTOK="", CURATOR_MAX_PUBLISH_BYTES="")
    assert (s.recycle_days, s.price_in, s.max_publish_bytes) == (14, 4.0, 16 * 1024 * 1024)


@pytest.mark.parametrize(
    "name", ["CURATOR_RECYCLE_DAYS", "CURATOR_STALE_DAYS", "CURATOR_MAX_PUBLISH_BYTES"]
)
def test_a_malformed_int_stops_the_app_at_start(load, name):
    with pytest.raises(ValueError):
        load(**{name: "soon"})


@pytest.mark.parametrize("name", ["CURATOR_PRICE_IN_PER_MTOK", "CURATOR_PRICE_OUT_PER_MTOK"])
def test_a_malformed_float_stops_the_app_at_start(load, name):
    with pytest.raises(ValueError):
        load(**{name: "cheap"})


def test_an_empty_string_with_a_non_empty_default_stays_empty(load):
    # The app's own reading: set-but-empty is not "unset" for these four.
    s = load(
        CURATOR_DATA="",
        CURATOR_TZ="",
        APP_VERSION="",
        CURATOR_ALLOW_SCHEDULE="",
    )
    assert s.data_dir.as_posix() == "."
    assert (s.timezone, s.version, s.allow_schedule) == ("", "", "")


def test_an_empty_string_for_an_empty_default_is_empty(load):
    s = load(RADARR_URL="", CURATOR_PUBLIC_URL="", RADARR_LINK_URL="  ")
    assert (s.radarr_url, s.public_url, s.radarr_link) == ("", "", "")


def test_a_missing_data_dir_is_made_with_its_parents(load, tmp_path):
    s = load(CURATOR_DATA=str(tmp_path / "a" / "b"))
    assert s.data_dir.is_dir()


def test_an_unusable_data_dir_stops_the_app_at_start(load, tmp_path):
    (tmp_path / "file").write_text("x")
    with pytest.raises(OSError):
        load(CURATOR_DATA=str(tmp_path / "file" / "sub"))


def test_an_empty_data_dir_creates_nothing_when_data_is_a_file(load, tmp_path):
    (tmp_path / "data").write_text("x")
    s = load(CURATOR_DATA="")
    assert s.data_dir.as_posix() == "."
    assert sorted(p.name for p in tmp_path.iterdir()) == ["data"]
    assert (tmp_path / "data").is_file()


def test_a_non_numeric_smtp_port_is_ignored(load):
    assert load(CURATOR_SMTP_PORT="abc") == load()


def test_variables_the_app_never_read_change_nothing(load):
    base = load()
    other = load(
        CURATOR_SMTP_HOST="mail.example",
        APPRISE_URLS="json://secret@example",
    )
    assert other == base


def test_a_secret_is_not_in_the_repr(load):
    s = load(RADARR_API_KEY="radarr-secret", SONARR_API_KEY="sonarr-secret", APPRISE_URLS="x://tok")
    shown = repr(s)
    assert "radarr-secret" not in shown and "sonarr-secret" not in shown and "tok" not in shown

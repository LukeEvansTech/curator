"""The command that removes one phone from the alerts, by the start of its token."""

# pylint: disable=missing-function-docstring
import pytest
from curator import __main__ as cli
from fieldkit import push

FIRST, TWIN, OTHER = "ab" * 32, "ab" * 4 + "ef" * 28, "cd" * 32


@pytest.fixture
def phones(env, monkeypatch):
    """Three registered phones, two of which start alike; gives the tokens still held."""
    _, db, _, _, _ = env
    monkeypatch.setattr(cli.logs, "setup", lambda: None)
    for token in (FIRST, TWIN, OTHER):
        push.register(db, token, "production")
    return lambda: {r["token"] for r in db.all("SELECT token FROM fk_devices")}


def test_a_new_phone_can_be_listed_and_removed_before_any_alert(env, monkeypatch, capsys):
    _, db, _, _, _ = env
    monkeypatch.setattr(cli.logs, "setup", lambda: None)
    monkeypatch.setenv("CURATOR_TZ", "UTC")
    push.register(db, OTHER, "sandbox", now=1767409445)
    assert cli.main(["push-phones"]) == 0
    line = capsys.readouterr().out
    assert line == "cdcdcdcd  sandbox  last seen 2026-01-03 03:04 UTC\n"
    assert cli.main(["push-forget", line.split()[0]]) == 0
    assert capsys.readouterr().out == "removed\n"
    assert cli.main(["push-phones"]) == 0
    assert capsys.readouterr().out == "No phone is registered.\n"


def test_the_command_removes_the_one_phone(phones, capsys):
    assert cli.main(["push-forget", "cdcdcdcd"]) == 0
    assert capsys.readouterr().out == "removed\n"
    assert phones() == {FIRST, TWIN}


@pytest.mark.parametrize(
    "device, why",
    [
        ("abababab", "2 phones start with that"),
        ("ffff", "no phone starts with that"),
        ("", "no device given"),
    ],
)
def test_a_start_that_names_no_single_phone_removes_none(phones, capsys, device, why):
    assert cli.main(["push-forget", device]) == 1
    assert why in capsys.readouterr().out
    assert phones() == {FIRST, TWIN, OTHER}

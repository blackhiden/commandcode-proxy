"""Tests for .env loading — the regression that caused
"No API key configured" while a populated .env existed."""

from __future__ import annotations

import os

from app.config import load_env_file, load_env_files, load_settings


def test_load_env_file_parses_basics(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# a comment\n"
        "\n"
        "COMMAND_CODE_API_KEY=user_abc\n"
        "QUOTED='single value'\n"
        'DOUBLE="double value"\n'
        "export EXPORTED=yes\n"
        "EMPTY=\n"
        "NOEQUALS\n"
    )
    values = load_env_file(env_file)
    assert values["COMMAND_CODE_API_KEY"] == "user_abc"
    assert values["QUOTED"] == "single value"
    assert values["DOUBLE"] == "double value"
    assert values["EXPORTED"] == "yes"
    assert values["EMPTY"] == ""
    assert "NOEQUALS" not in values


def test_load_env_file_missing_returns_empty(tmp_path):
    assert load_env_file(tmp_path / "nope.env") == {}


def test_settings_pick_up_dotenv(tmp_path, monkeypatch):
    """The reported bug: a populated .env must be honoured."""
    env_file = tmp_path / ".env"
    env_file.write_text("COMMAND_CODE_API_KEY=user_from_dotenv\n")

    for name in ("COMMAND_CODE_API_KEY", "COMMAND_CODE_API_KEYS", "COMMAND_CODE_KEYS_FILE"):
        monkeypatch.delenv(name, raising=False)

    settings = load_settings(env_file=str(env_file))
    assert settings.api_key == "user_from_dotenv"
    assert settings.problems() == []
    assert str(env_file) in settings.env_files_read


def test_real_env_beats_dotenv(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("COMMAND_CODE_API_KEY=user_from_file\n")

    monkeypatch.setenv("COMMAND_CODE_API_KEY", "user_from_env")
    settings = load_settings(env_file=str(env_file))
    assert settings.api_key == "user_from_env"


def test_missing_everything_is_reported_with_diagnostics(monkeypatch):
    for name in ("COMMAND_CODE_API_KEY", "COMMAND_CODE_API_KEYS", "COMMAND_CODE_KEYS_FILE"):
        monkeypatch.delenv(name, raising=False)

    settings = load_settings(env={})
    problems = settings.problems()
    assert any("No API key configured" in p for p in problems)
    # the diagnostic line must explain where it looked
    assert any("cwd=" in p and ".env read=" in p for p in problems)


def test_api_keys_list_satisfies_config(monkeypatch):
    settings = load_settings(env={"COMMAND_CODE_API_KEYS": "a:user_1,b:user_2"})
    assert settings.has_any_key()
    assert settings.problems() == []


def test_keys_file_satisfies_config(tmp_path):
    keys_file = tmp_path / "keys.txt"
    keys_file.write_text("user_x\n")
    settings = load_settings(env={"COMMAND_CODE_KEYS_FILE": str(keys_file)})
    assert settings.has_any_key()
    assert settings.problems() == []


def test_cli_identity_defaults_match_latest_cli():
    settings = load_settings(env={"COMMAND_CODE_API_KEY": "user_k"})
    assert settings.cli_version == "1.96.2"
    assert settings.cli_surface == "cli"
    assert settings.taste_learning is True
    assert settings.cmd_zdr is False
    assert settings.oss_primary_provider == ""


def test_cli_identity_overrides_from_env():
    settings = load_settings(
        env={
            "COMMAND_CODE_API_KEY": "user_k",
            "COMMANDCODE_CLI_VERSION": "1.96.2",
            "COMMANDCODE_CLI_SURFACE": "rpc",
            "COMMANDCODE_TASTE_LEARNING": "false",
            "CMD_ZDR": "1",
            "OSS_PRIMARY_PROVIDER": "anthropic",
        }
    )
    assert settings.cli_version == "1.96.2"
    assert settings.cli_surface == "rpc"
    assert settings.taste_learning is False
    assert settings.cmd_zdr is True
    assert settings.oss_primary_provider == "anthropic"

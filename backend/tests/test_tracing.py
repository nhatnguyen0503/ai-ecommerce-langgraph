"""configure_tracing: on only with a flag AND a key; never leaks the key into logs."""

import os

import pytest
from pydantic import SecretStr

from app.config import Settings
from app.tracing import configure_tracing

TRACING_VARS = ("LANGSMITH_TRACING", "LANGSMITH_ENDPOINT", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT")


@pytest.fixture(autouse=True)
def restore_env(monkeypatch):
    """Whatever a test writes to os.environ is undone afterwards."""
    for name in TRACING_VARS:
        monkeypatch.setenv(name, "unset-before-test")
        monkeypatch.delenv(name)


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)  # ignore the developer's .env


def test_tracing_is_off_by_default():
    assert configure_tracing(settings()) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_flag_without_a_key_keeps_tracing_off():
    assert configure_tracing(settings(langsmith_tracing=True)) is False
    assert "LANGSMITH_API_KEY" not in os.environ


def test_flag_and_key_turn_tracing_on(caplog):
    caplog.set_level("INFO")
    on = configure_tracing(
        settings(langsmith_tracing=True, langsmith_api_key=SecretStr("lsv2-test-key"))
    )

    assert on is True
    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGSMITH_ENDPOINT"] == "https://eu.api.smith.langchain.com"
    assert "lsv2-test-key" not in caplog.text  # the key never reaches the logs

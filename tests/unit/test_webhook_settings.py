"""Webhook settings and the `queue` CLI command."""

import io
from pathlib import Path

import pytest

from zoho_odoo_sync import cli
from zoho_odoo_sync.odoo.errors import ConfigError
from zoho_odoo_sync.settings import load_webhook_settings
from zoho_odoo_sync.webhook.queue import JobQueue

KEYS = ("WEBHOOK_TOKEN", "WEBHOOK_HOST", "WEBHOOK_PORT", "WEBHOOK_QUEUE")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)


def write_env(tmp_path, text):
    env = tmp_path / ".env"
    env.write_text(text)
    return env


def test_defaults_and_relative_queue_path(tmp_path):
    s = load_webhook_settings(write_env(tmp_path, "WEBHOOK_TOKEN=" + "a" * 32), root=tmp_path)
    assert (s.host, s.port, s.queue_path) == ("127.0.0.1", 8765, tmp_path / "var/webhook_queue.sqlite3")
    assert "a" * 32 not in repr(s)


@pytest.mark.parametrize("token", ["", "short"])
def test_token_required_and_long(tmp_path, token):
    with pytest.raises(ConfigError, match="WEBHOOK_TOKEN"):
        load_webhook_settings(write_env(tmp_path, f"WEBHOOK_TOKEN={token}"))


def test_queue_tools_need_no_token(tmp_path):
    s = load_webhook_settings(write_env(tmp_path, "WEBHOOK_QUEUE=/x/q.db"), require_token=False)
    assert s.queue_path == Path("/x/q.db")


def test_bad_port(tmp_path):
    with pytest.raises(ConfigError, match="WEBHOOK_PORT"):
        load_webhook_settings(write_env(tmp_path, "WEBHOOK_TOKEN=" + "a" * 32 + "\nWEBHOOK_PORT=abc"))


def test_queue_command_lists_dead_letters_and_retries(tmp_path):
    path = tmp_path / "q.sqlite3"
    q = JobQueue(path)
    q.enqueue("items", "7")
    q.failed(q.claim(), "uom_id: unexpected value 'box'", permanent=True)
    q.close()
    env = write_env(tmp_path, f"WEBHOOK_QUEUE={path}")

    out = io.StringIO()
    assert cli.show_queue(env, out=out) == 1
    assert "items 7 after 1 attempt(s): uom_id" in out.getvalue()

    out = io.StringIO()
    assert cli.show_queue(env, retry_dead=True, out=out) == 0
    assert "Re-queued 1" in out.getvalue() and "1 pending" in out.getvalue()


def test_serve_refuses_without_token(tmp_path, monkeypatch, capsys):
    from tests.unit.test_cli import ENV, env_file

    path = env_file(tmp_path, monkeypatch, ENV)
    assert cli.main(["serve", "--db", "intelligenz_dev"], env_file=path) == 2
    assert "WEBHOOK_TOKEN" in capsys.readouterr().err

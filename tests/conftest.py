import pytest
import requests
from click.testing import CliRunner

import book_agent.db as db_module
import book_agent.display as display_module
import book_agent.ollama_client as ollama_module
from book_agent.db import init_db


@pytest.fixture(autouse=True)
def no_ollama(monkeypatch):
    """Tests never reach a real Ollama: any un-mocked call behaves as 'Ollama is down'."""
    def _refuse(*args, **kwargs):
        raise requests.ConnectionError("network disabled in tests")

    monkeypatch.setattr(ollama_module.requests, "post", _refuse)


@pytest.fixture(autouse=True)
def wide_console(monkeypatch):
    """Render rich tables wide enough that cell text isn't truncated in assertions."""
    monkeypatch.setattr(display_module.console, "_width", 200)


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """Redirect the SQLite DB to a temp directory so tests never touch ~/.book-agent."""
    monkeypatch.setattr(db_module, "DB_DIR", tmp_path)
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "books.db")
    init_db()


@pytest.fixture
def runner():
    return CliRunner()

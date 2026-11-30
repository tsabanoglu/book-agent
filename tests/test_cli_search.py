"""CLI tests for auto-embedding, `embed`, and `search --semantic` (Ollama mocked)."""
from unittest.mock import patch

import pytest

import book_agent.db as db_module
import book_agent.embeddings as emb
from book_agent.main import cli
from tests.fake_embed import fake_embed


@pytest.fixture
def fake_ollama(monkeypatch):
    monkeypatch.setattr(emb, "embed", fake_embed)


def _add_book(runner, title="Valis", author="Philip K. Dick"):
    runner.invoke(cli, ["book", "add", title, "--author", author])


def _embedding_count():
    conn = db_module.get_connection()
    n = conn.execute("SELECT COUNT(*) FROM entry_embeddings").fetchone()[0]
    conn.close()
    return n


# ── auto-embed on add / edit ───────────────────────────────────────────────


def test_add_embeds_when_ollama_available(tmp_db, runner, fake_ollama):
    _add_book(runner)
    result = runner.invoke(cli, ["add", "quote", "Valis", "--content", "The empire never ended"])
    assert result.exit_code == 0
    assert "Not embedded" not in result.output
    assert _embedding_count() == 1


def test_add_without_ollama_saves_and_hints(tmp_db, runner):
    _add_book(runner)
    result = runner.invoke(cli, ["add", "quote", "Valis", "--content", "The empire never ended"])
    assert result.exit_code == 0
    assert "Added quote" in result.output
    assert "book-agent embed" in result.output
    assert _embedding_count() == 0


def test_edit_reembeds_changed_content(tmp_db, runner, fake_ollama):
    _add_book(runner)
    runner.invoke(cli, ["add", "quote", "Valis", "--content", "alone"])
    conn = db_module.get_connection()
    before = conn.execute("SELECT content_hash FROM entry_embeddings").fetchone()[0]
    conn.close()

    result = runner.invoke(cli, ["edit", "1", "--content", "the empire"])
    assert result.exit_code == 0

    conn = db_module.get_connection()
    after = conn.execute("SELECT content_hash FROM entry_embeddings").fetchone()[0]
    conn.close()
    assert after != before


def test_edit_without_ollama_still_updates(tmp_db, runner):
    _add_book(runner)
    runner.invoke(cli, ["add", "quote", "Valis", "--content", "old"])
    result = runner.invoke(cli, ["edit", "1", "--content", "new"])
    assert result.exit_code == 0
    assert "Updated" in result.output
    assert "book-agent embed" in result.output

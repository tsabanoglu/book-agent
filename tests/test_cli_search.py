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


# ── embed backfill ─────────────────────────────────────────────────────────


def _add_entries_offline(runner, *contents):
    """Add entries while Ollama is 'down' so they start without embeddings."""
    for c in contents:
        runner.invoke(cli, ["add", "quote", "Valis", "--content", c])


def test_embed_backfills_missing(tmp_db, runner, monkeypatch):
    _add_book(runner)
    _add_entries_offline(runner, "one", "two", "three")
    assert _embedding_count() == 0

    monkeypatch.setattr(emb, "embed", fake_embed)
    result = runner.invoke(cli, ["embed"])
    assert result.exit_code == 0
    assert "Embedded 3/3" in result.output
    assert _embedding_count() == 3

    result = runner.invoke(cli, ["embed"])
    assert "already embedded" in result.output


def test_embed_all_reembeds_everything(tmp_db, runner, fake_ollama):
    _add_book(runner)
    _add_entries_offline(runner, "one", "two")
    result = runner.invoke(cli, ["embed", "--all"])
    assert "Embedded 2/2" in result.output


def test_embed_picks_up_book_rename(tmp_db, runner, fake_ollama):
    _add_book(runner)
    _add_entries_offline(runner, "one")
    runner.invoke(cli, ["book", "edit", "Valis", "--author", "PKD"])
    result = runner.invoke(cli, ["embed"])
    assert "Embedded 1/1" in result.output


def test_embed_without_ollama(tmp_db, runner):
    _add_book(runner)
    _add_entries_offline(runner, "one")
    result = runner.invoke(cli, ["embed"])
    assert result.exit_code == 0
    assert "Stopped after 0/1" in result.output
    assert "not running" in result.output

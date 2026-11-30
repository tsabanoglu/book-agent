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


# ── search --semantic ──────────────────────────────────────────────────────


def _seed(runner):
    _add_book(runner, "Masumiyet Müzesi", "Orhan Pamuk")
    _add_book(runner, "Valis", "Philip K. Dick")
    runner.invoke(cli, ["add", "quote", "Masumiyet Müzesi",
                        "--content", "Şehirde herkes yalnız.", "--page", "42"])
    runner.invoke(cli, ["add", "note", "Masumiyet Müzesi", "--content", "Ekmek ve yalnızlık"])
    runner.invoke(cli, ["add", "quote", "Valis", "--content", "The empire never ended"])


def test_semantic_search_cross_language(tmp_db, runner, fake_ollama):
    _seed(runner)
    result = runner.invoke(cli, ["search", "--semantic", "Einsamkeit in der Großstadt"])
    assert result.exit_code == 0
    lines = result.output.splitlines()
    first = next(i for i, l in enumerate(lines) if "Şehirde herkes yalnız" in l)
    empire = next(i for i, l in enumerate(lines) if "empire never ended" in l)
    assert first < empire
    assert "Masumiyet Müzesi" in result.output
    assert "42" in result.output


def test_semantic_search_filters(tmp_db, runner, fake_ollama):
    _seed(runner)
    result = runner.invoke(cli, ["search", "--semantic", "lonely", "--type", "note"])
    assert "Ekmek ve yalnızlık" in result.output
    assert "Şehirde" not in result.output

    result = runner.invoke(cli, ["search", "--semantic", "lonely", "--book", "Valis"])
    assert "empire" in result.output
    assert "Şehirde" not in result.output


def test_semantic_search_vector_mode_and_limit(tmp_db, runner, fake_ollama):
    _seed(runner)
    result = runner.invoke(cli, ["search", "--mode", "vector", "lonely", "--limit", "1"])
    assert "(vector)" in result.output
    assert "Words" not in result.output
    assert "empire" not in result.output


def test_semantic_search_unknown_book(tmp_db, runner, fake_ollama):
    result = runner.invoke(cli, ["search", "--semantic", "x", "--book", "Nope"])
    assert "Book not found" in result.output


def test_semantic_search_without_ollama(tmp_db, runner):
    _seed(runner)
    result = runner.invoke(cli, ["search", "--semantic", "lonely"])
    assert result.exit_code == 0
    assert "needs Ollama" in result.output


def test_semantic_search_hints_about_unembedded(tmp_db, runner, monkeypatch):
    _seed(runner)  # added while Ollama is down
    monkeypatch.setattr(emb, "embed", fake_embed)
    result = runner.invoke(cli, ["search", "--semantic", "empire"])
    assert "run 'book-agent embed' first" in result.output
    assert "empire never ended" in result.output  # hybrid keyword part still finds it


def test_plain_search_unchanged_and_filterable(tmp_db, runner):
    _seed(runner)
    result = runner.invoke(cli, ["search", "empire"])
    assert "The empire never ended" in result.output
    result = runner.invoke(cli, ["search", "yalnız", "--type", "note"])
    assert "Ekmek" in result.output and "Şehirde" not in result.output


def test_semantic_search_finds_entry_by_its_context(tmp_db, runner, fake_ollama):
    _add_book(runner)
    runner.invoke(cli, ["add", "quote", "Valis", "--content", "Mysterious line about pink light",
                        "--context", "this is about feeling alone"])
    runner.invoke(cli, ["add", "quote", "Valis", "--content", "The empire never ended"])
    result = runner.invoke(cli, ["search", "--mode", "vector", "lonely", "--limit", "1"])
    assert "pink light" in result.output
    assert "empire" not in result.output

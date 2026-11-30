"""Unit tests for embedding storage and ranking (Ollama is mocked)."""
import numpy as np
import pytest

import book_agent.db as db_module
import book_agent.embeddings as emb
from tests.fake_embed import fake_embed, fake_vector


@pytest.fixture
def fake_ollama(monkeypatch):
    calls = []

    def _embed(texts, model="bge-m3"):
        calls.append(list(texts))
        return fake_embed(texts, model)

    monkeypatch.setattr(emb, "embed", _embed)
    return calls


@pytest.fixture
def conn(tmp_db):
    c = db_module.get_connection()
    yield c
    c.close()


def _book(conn, title, author=None):
    cur = conn.execute("INSERT INTO books (title, author) VALUES (?, ?)", (title, author))
    return cur.lastrowid


def _entry(conn, book_id, content, entry_type="quote", tags=None, page=None):
    cur = conn.execute(
        "INSERT INTO entries (book_id, entry_type, content, page, tags, created_at) "
        "VALUES (?, ?, ?, ?, ?, 'now')",
        (book_id, entry_type, content, page, tags),
    )
    conn.commit()
    return cur.lastrowid


# ── text, hashing, blobs ───────────────────────────────────────────────────


def test_build_embed_text_includes_context_book_author_tags():
    text = emb.build_embed_text(
        "Ein Satz", "reminds me of moving to Berlin", "Berlin Alexanderplatz", "Döblin", "city,modernity"
    )
    assert "Ein Satz" in text
    assert "reminds me of moving to Berlin" in text
    assert "Berlin Alexanderplatz" in text
    assert "Döblin" in text
    assert "city,modernity" in text


def test_build_embed_text_optional_parts():
    assert emb.build_embed_text("x", None, "T", None, None) == "x\nBook: T"
    assert emb.build_embed_text("x", "  ", "T", None, None) == "x\nBook: T"


def test_expanded_is_not_embedded(conn, fake_ollama):
    b = _book(conn, "Valis")
    e = _entry(conn, b, "one")
    conn.execute("UPDATE entries SET expanded = 'Gnosticism is...' WHERE id = ?", (e,))
    emb.embed_entry(conn, e)
    assert "Gnosticism" not in fake_ollama[0][0]
    conn.execute("UPDATE entries SET expanded = 'changed' WHERE id = ?", (e,))
    assert emb.entries_needing_embedding(conn) == []


def test_changed_context_marks_stale(conn, fake_ollama):
    b = _book(conn, "Valis")
    e = _entry(conn, b, "one")
    emb.embed_entry(conn, e)
    conn.execute("UPDATE entries SET context = 'why this matters' WHERE id = ?", (e,))
    assert [r["id"] for r in emb.entries_needing_embedding(conn)] == [e]
    emb.embed_entry(conn, e)
    assert "Note: why this matters" in fake_ollama[-1][0]


def test_blob_roundtrip_is_normalised_float32():
    vec = emb.from_blob(emb.to_blob([3.0, 4.0]))
    assert vec.dtype == np.float32
    assert np.allclose(vec, [0.6, 0.8])


# ── staleness ──────────────────────────────────────────────────────────────


def test_missing_entries_need_embedding(conn, fake_ollama):
    b = _book(conn, "Valis")
    _entry(conn, b, "one")
    _entry(conn, b, "two")
    assert len(emb.entries_needing_embedding(conn)) == 2


def test_embedded_entry_is_up_to_date(conn, fake_ollama):
    b = _book(conn, "Valis")
    e = _entry(conn, b, "one")
    assert emb.embed_entry(conn, e) is True
    assert emb.entries_needing_embedding(conn) == []
    assert emb.embed_entry(conn, e) is False  # no second call
    assert len(fake_ollama) == 1


def test_changed_content_marks_stale(conn, fake_ollama):
    b = _book(conn, "Valis")
    e = _entry(conn, b, "one")
    emb.embed_entry(conn, e)
    conn.execute("UPDATE entries SET content = 'changed' WHERE id = ?", (e,))
    assert [r["id"] for r in emb.entries_needing_embedding(conn)] == [e]


def test_changed_book_title_marks_stale(conn, fake_ollama):
    b = _book(conn, "Valis")
    e = _entry(conn, b, "one")
    emb.embed_entry(conn, e)
    conn.execute("UPDATE books SET author = 'PKD' WHERE id = ?", (b,))
    assert [r["id"] for r in emb.entries_needing_embedding(conn)] == [e]


def test_changed_model_marks_stale(conn, fake_ollama):
    b = _book(conn, "Valis")
    e = _entry(conn, b, "one")
    emb.embed_entry(conn, e, model="bge-m3")
    assert emb.entries_needing_embedding(conn, model="bge-m3") == []
    assert len(emb.entries_needing_embedding(conn, model="other-model")) == 1


def test_force_returns_everything(conn, fake_ollama):
    b = _book(conn, "Valis")
    e = _entry(conn, b, "one")
    emb.embed_entry(conn, e)
    assert len(emb.entries_needing_embedding(conn, force=True)) == 1


def test_embed_rows_batches_and_upserts(conn, fake_ollama):
    b = _book(conn, "Valis")
    for i in range(5):
        _entry(conn, b, f"entry {i}")
    rows = emb.entries_needing_embedding(conn)
    progress = list(emb.embed_rows(conn, rows, batch_size=2))
    assert progress == [2, 4, 5]
    assert [len(c) for c in fake_ollama] == [2, 2, 1]
    assert conn.execute("SELECT COUNT(*) FROM entry_embeddings").fetchone()[0] == 5

    list(emb.embed_rows(conn, emb.entries_needing_embedding(conn, force=True)))
    assert conn.execute("SELECT COUNT(*) FROM entry_embeddings").fetchone()[0] == 5


# ── keyword scoring ────────────────────────────────────────────────────────


def test_fold_handles_german_and_turkish():
    assert emb.tokenize("Großstadt İstanbul ŞEHİR ılık") == ["grossstadt", "istanbul", "sehir", "ilik"]


def test_keyword_score_prefers_rare_words():
    docs = [
        {"der", "benjamin", "passagen"},
        {"der", "stadt"},
        {"der", "nacht"},
    ]
    scores = emb.keyword_scores("der Benjamin", docs)
    assert scores[0] > 0.8          # has the rare name
    assert scores[1] < 0.2          # only the filler word
    assert scores[1] == scores[2]


def test_keyword_prefix_match():
    assert emb.keyword_scores("Benjamin", [{"benjamins"}])[0] == 1.0
    assert emb.keyword_scores("in", [{"insel"}])[0] == 0.0  # short words must match exactly


# ── ranking ────────────────────────────────────────────────────────────────


def _embed_all(conn):
    list(emb.embed_rows(conn, emb.entries_needing_embedding(conn)))


def test_cross_language_semantic_match(conn, fake_ollama):
    b = _book(conn, "Masumiyet Müzesi", "Orhan Pamuk")
    lonely = _entry(conn, b, "Şehirde herkes yalnız, yalnızlık bir alışkanlık.", page=42)
    _entry(conn, b, "Ekmek sıcaktı.")
    _embed_all(conn)

    q = "Einsamkeit in der Großstadt"
    results = emb.search(conn, q, fake_vector(q), mode="vector")
    assert results[0].row["id"] == lonely
    assert results[0].cosine - results[1].cosine > 0.5


def test_hybrid_boosts_exact_names(conn, fake_ollama):
    b = _book(conn, "Essays")
    named = _entry(conn, b, "Benjamin walks through the empire of arcades")
    themed = _entry(conn, b, "The empire never ended, empire everywhere")
    _embed_all(conn)

    q = "Benjamin empire"
    vec = fake_vector(q)
    vector_only = emb.search(conn, q, vec, mode="vector")
    hybrid = emb.search(conn, q, vec, mode="hybrid")
    assert hybrid[0].row["id"] == named
    assert hybrid[0].keyword > 0
    # hybrid score is cosine + bonus, never lower than cosine
    for r in hybrid:
        assert r.score >= r.cosine
    assert {r.row["id"] for r in vector_only} == {named, themed}


def test_hybrid_includes_unembedded_keyword_matches(conn, fake_ollama):
    b = _book(conn, "Essays")
    _entry(conn, b, "Benjamin on Baudelaire")  # never embedded
    q = "Benjamin"
    hybrid = emb.search(conn, q, fake_vector(q), mode="hybrid")
    assert len(hybrid) == 1 and hybrid[0].cosine is None
    assert emb.search(conn, q, fake_vector(q), mode="vector") == []


def test_search_filters_by_type_and_book(conn, fake_ollama):
    b1 = _book(conn, "A")
    b2 = _book(conn, "B")
    _entry(conn, b1, "alone in the city", entry_type="quote")
    note = _entry(conn, b1, "alone again", entry_type="note")
    other = _entry(conn, b2, "alone elsewhere", entry_type="quote")
    _embed_all(conn)
    q = "lonely"
    vec = fake_vector(q)

    assert [r.row["id"] for r in emb.search(conn, q, vec, entry_type="note")] == [note]
    assert [r.row["id"] for r in emb.search(conn, q, vec, book_id=b2)] == [other]


def test_search_ignores_vectors_from_other_model(conn, fake_ollama):
    b = _book(conn, "A")
    e = _entry(conn, b, "alone")
    emb.embed_entry(conn, e, model="old-model")
    q = "lonely"
    assert emb.search(conn, q, fake_vector(q), mode="vector", model="bge-m3") == []


def test_search_limit(conn, fake_ollama):
    b = _book(conn, "A")
    for i in range(5):
        _entry(conn, b, f"alone {i}")
    _embed_all(conn)
    q = "lonely"
    assert len(emb.search(conn, q, fake_vector(q), limit=3)) == 3

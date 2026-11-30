"""The migration must be additive and safe on an existing database."""
import sqlite3

import book_agent.db as db_module
from book_agent.db import init_db

OLD_SCHEMA = """
CREATE TABLE books (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, author TEXT,
    started_at TEXT, finished_at TEXT, status TEXT NOT NULL DEFAULT 'reading',
    format TEXT, read_type TEXT
);
CREATE TABLE entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT, book_id INTEGER NOT NULL REFERENCES books(id),
    entry_type TEXT NOT NULL, content TEXT NOT NULL, page INTEGER, context TEXT,
    expanded TEXT, tags TEXT, created_at TEXT NOT NULL
);
INSERT INTO books (title, author) VALUES ('Valis', 'Philip K. Dick');
INSERT INTO entries (book_id, entry_type, content, created_at)
VALUES (1, 'quote', 'The empire never ended', '2026-01-01T00:00:00');
"""


def _use_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_DIR", tmp_path)
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "books.db")


def test_migration_keeps_existing_data(tmp_path, monkeypatch):
    _use_db(tmp_path, monkeypatch)
    raw = sqlite3.connect(tmp_path / "books.db")
    raw.executescript(OLD_SCHEMA)
    raw.close()

    init_db()
    init_db()  # idempotent

    conn = db_module.get_connection()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "entry_embeddings" in tables
    assert conn.execute("SELECT title FROM books").fetchone()["title"] == "Valis"
    assert conn.execute("SELECT content FROM entries").fetchone()["content"] == "The empire never ended"
    assert conn.execute("SELECT COUNT(*) FROM entry_embeddings").fetchone()[0] == 0
    conn.close()


def test_deleting_entry_removes_its_embedding(tmp_db):
    conn = db_module.get_connection()
    conn.execute("INSERT INTO books (title) VALUES ('Valis')")
    conn.execute("INSERT INTO entries (book_id, entry_type, content, created_at) VALUES (1, 'quote', 'x', 'now')")
    conn.execute(
        "INSERT INTO entry_embeddings (entry_id, model, content_hash, dim, vector, created_at) "
        "VALUES (1, 'm', 'h', 1, x'00000000', 'now')"
    )
    conn.execute("DELETE FROM entries WHERE id = 1")
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM entry_embeddings").fetchone()[0] == 0
    conn.close()

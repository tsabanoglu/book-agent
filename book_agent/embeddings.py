"""Embedding storage and semantic / hybrid ranking for entries.

Vectors are stored L2-normalised as float32 bytes in `entry_embeddings`, so
cosine similarity is a plain dot product. At personal-library scale (a few
thousand entries) loading every vector into numpy per search is instant.
"""
import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from book_agent.config import EMBED_MODEL, KEYWORD_WEIGHT
from book_agent.ollama_client import embed

ENTRY_WITH_BOOK = (
    "SELECT e.*, b.title AS book_title, b.author AS book_author "
    "FROM entries e JOIN books b ON e.book_id = b.id"
)


# ── what gets embedded ─────────────────────────────────────────────────────


def build_embed_text(
    content: str,
    context: str | None,
    book_title: str,
    author: str | None,
    tags: str | None,
) -> str:
    """Entry text plus the reader's context note, book/author and tags.

    `context` is where the reader writes why an entry matters, so it carries
    much of what they'll search for. `expanded` (Ollama-generated background)
    is deliberately left out: it describes the reference in general terms and
    would pull results towards encyclopaedic similarity rather than the reader's own reading.
    """
    parts = [content.strip()]
    if context and context.strip():
        parts.append(f"Note: {context.strip()}")
    book = f"Book: {book_title}" + (f" — {author}" if author else "")
    parts.append(book)
    if tags:
        parts.append(f"Tags: {tags}")
    return "\n".join(parts)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _row_text(row) -> str:
    return build_embed_text(
        row["content"], row["context"], row["book_title"], row["book_author"], row["tags"]
    )


# ── vector (de)serialisation ───────────────────────────────────────────────


def _normalise(vec) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32)
    norm = np.linalg.norm(arr)
    return arr / norm if norm > 0 else arr


def to_blob(vec) -> bytes:
    return _normalise(vec).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


# ── keeping embeddings up to date ──────────────────────────────────────────


def entries_needing_embedding(conn, force: bool = False, model: str = EMBED_MODEL) -> list:
    """Entries with no embedding, an embedding from another model, or outdated text."""
    rows = conn.execute(
        "SELECT e.*, b.title AS book_title, b.author AS book_author, "
        "ee.model AS emb_model, ee.content_hash AS emb_hash "
        "FROM entries e JOIN books b ON e.book_id = b.id "
        "LEFT JOIN entry_embeddings ee ON ee.entry_id = e.id "
        "ORDER BY e.id"
    ).fetchall()
    if force:
        return rows
    return [
        r for r in rows
        if r["emb_model"] != model or r["emb_hash"] != content_hash(_row_text(r))
    ]


def store_embedding(conn, entry_id: int, text: str, vector, model: str = EMBED_MODEL):
    blob = to_blob(vector)
    conn.execute(
        "INSERT INTO entry_embeddings (entry_id, model, content_hash, dim, vector, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(entry_id) DO UPDATE SET model = excluded.model, "
        "content_hash = excluded.content_hash, dim = excluded.dim, "
        "vector = excluded.vector, created_at = excluded.created_at",
        (entry_id, model, content_hash(text), len(blob) // 4, blob, datetime.now().isoformat()),
    )


def embed_rows(conn, rows, batch_size: int = 16, model: str = EMBED_MODEL):
    """Embed and store rows in batches, committing each batch. Yields rows done so far.

    Raises EmbeddingError if Ollama fails; batches already stored are kept.
    """
    done = 0
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        texts = [_row_text(r) for r in batch]
        vectors = embed(texts, model=model)
        for row, text, vec in zip(batch, texts, vectors):
            store_embedding(conn, row["id"], text, vec, model=model)
        conn.commit()
        done += len(batch)
        yield done


def embed_entry(conn, entry_id: int, model: str = EMBED_MODEL) -> bool:
    """Embed one entry if it's missing or stale. Returns True if a new vector was stored."""
    row = conn.execute(
        f"{ENTRY_WITH_BOOK} WHERE e.id = ?", (entry_id,)
    ).fetchone()
    if row is None:
        return False
    text = _row_text(row)
    current = conn.execute(
        "SELECT model, content_hash FROM entry_embeddings WHERE entry_id = ?", (entry_id,)
    ).fetchone()
    if current and current["model"] == model and current["content_hash"] == content_hash(text):
        return False
    (vector,) = embed([text], model=model)
    store_embedding(conn, entry_id, text, vector, model=model)
    conn.commit()
    return True


def embed_query(query: str, model: str = EMBED_MODEL) -> np.ndarray:
    """Embed a search query with the same model as the entries. Raises EmbeddingError."""
    (vector,) = embed([query], model=model)
    return _normalise(vector)


def count_embedded(conn, model: str = EMBED_MODEL) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM entry_embeddings WHERE model = ?", (model,)
    ).fetchone()[0]


# ── keyword scoring ────────────────────────────────────────────────────────


def _fold(text: str) -> str:
    """Lowercase and strip accents so 'Großstadt' ~ 'grossstadt', 'Şehir' ~ 'sehir'."""
    text = text.replace("ı", "i").replace("İ", "i").casefold()
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def tokenize(text: str | None) -> list[str]:
    return re.findall(r"\w+", _fold(text)) if text else []


def _token_matches(q: str, doc_tokens: set[str]) -> bool:
    # Exact word, or prefix for words of 4+ chars ("Benjamin" -> "Benjamins").
    if q in doc_tokens:
        return True
    return len(q) >= 4 and any(t.startswith(q) for t in doc_tokens)


def _doc_tokens(row) -> set[str]:
    fields = ("content", "context", "expanded", "tags", "book_title", "book_author")
    tokens: set[str] = set()
    for f in fields:
        tokens.update(tokenize(row[f]))
    return tokens


def keyword_scores(query: str, docs: list[set[str]]) -> list[float]:
    """IDF-weighted share of query words present in each doc, in [0, 1].

    IDF is computed over the candidate set, so filler words that appear
    everywhere ("der", "the", "bir") count for little and rare words
    (names like "Benjamin") count for a lot — without a per-language stopword list.
    """
    q_tokens = list(dict.fromkeys(tokenize(query)))
    if not q_tokens or not docs:
        return [0.0] * len(docs)
    n = len(docs)
    matches = [[_token_matches(q, d) for d in docs] for q in q_tokens]
    idf = []
    for row in matches:
        df = sum(row)
        idf.append(math.log(1 + (n - df + 0.5) / (df + 0.5)))
    total = sum(idf)
    scores = []
    for i in range(n):
        hit = sum(w for w, m in zip(idf, matches) if m[i])
        scores.append(hit / total if total > 0 else 0.0)
    return scores


# ── search ─────────────────────────────────────────────────────────────────


@dataclass
class SearchResult:
    row: object
    score: float
    cosine: float | None
    keyword: float


def search(
    conn,
    query: str,
    query_vector,
    mode: str = "hybrid",
    entry_type: str | None = None,
    book_id: int | None = None,
    limit: int = 10,
    model: str = EMBED_MODEL,
    keyword_weight: float = KEYWORD_WEIGHT,
) -> list[SearchResult]:
    """Rank entries by meaning (mode='vector') or meaning + keywords (mode='hybrid').

    Hybrid scoring: score = cosine + keyword_weight * keyword_score

    - cosine is the similarity between query and entry embeddings (bge-m3
      puts related text roughly in 0.4–0.8, unrelated below that).
    - keyword_score (0–1) is the IDF-weighted share of query words found in
      the entry, its context/expansion/tags, or its book title/author.

    The keyword part is a bonus, never a penalty: a German query that shares
    no words with a Turkish quote keeps its full semantic score, so
    cross-language results are unaffected, while an exact name like
    "Benjamin" lifts entries that actually contain it above ones that are
    merely about similar things. We add rather than fuse ranks (e.g. RRF)
    because LIKE-style matching has no meaningful order of its own, and
    keeping raw cosine makes the displayed score easy to read.
    """
    sql = (
        "SELECT e.*, b.title AS book_title, b.author AS book_author, "
        "ee.vector AS vector, ee.model AS emb_model "
        "FROM entries e JOIN books b ON e.book_id = b.id "
        "LEFT JOIN entry_embeddings ee ON ee.entry_id = e.id "
        "WHERE 1 = 1"
    )
    params: list = []
    if entry_type:
        sql += " AND e.entry_type = ?"
        params.append(entry_type)
    if book_id is not None:
        sql += " AND e.book_id = ?"
        params.append(book_id)
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return []

    qvec = _normalise(query_vector)
    cosines: list[float | None] = []
    for r in rows:
        if r["vector"] is None or r["emb_model"] != model:
            cosines.append(None)
            continue
        vec = from_blob(r["vector"])
        cosines.append(float(vec @ qvec) if vec.shape == qvec.shape else None)

    if mode == "hybrid":
        kws = keyword_scores(query, [_doc_tokens(r) for r in rows])
    else:
        kws = [0.0] * len(rows)

    results = []
    for r, cos, kw in zip(rows, cosines, kws):
        if cos is None and kw == 0:
            continue  # nothing to rank it by
        score = (cos or 0.0) + keyword_weight * kw
        results.append(SearchResult(row=r, score=score, cosine=cos, keyword=kw))

    results.sort(key=lambda res: res.score, reverse=True)
    return results[:limit]

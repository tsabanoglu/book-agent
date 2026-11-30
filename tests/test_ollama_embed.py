"""Tests for the Ollama embedding client (HTTP is always mocked)."""
from unittest.mock import MagicMock

import pytest
import requests

import book_agent.ollama_client as oc


def _response(status=200, payload=None):
    resp = MagicMock()
    resp.status_code = status
    resp.ok = 200 <= status < 300
    resp.json.return_value = payload or {}
    return resp


def test_embed_returns_vectors(monkeypatch):
    calls = []

    def fake_post(url, json, timeout):
        calls.append((url, json))
        return _response(payload={"embeddings": [[0.1, 0.2], [0.3, 0.4]]})

    monkeypatch.setattr(oc.requests, "post", fake_post)
    assert oc.embed(["a", "b"], model="bge-m3") == [[0.1, 0.2], [0.3, 0.4]]
    url, body = calls[0]
    assert url.endswith("/api/embed")
    assert body == {"model": "bge-m3", "input": ["a", "b"]}


def test_embed_empty_input_makes_no_request(monkeypatch):
    monkeypatch.setattr(oc.requests, "post", MagicMock(side_effect=AssertionError("called")))
    assert oc.embed([]) == []


def test_embed_ollama_down():
    # the autouse no_ollama fixture makes requests.post raise ConnectionError
    with pytest.raises(oc.EmbeddingError, match="not running"):
        oc.embed(["a"])


def test_embed_model_missing(monkeypatch):
    monkeypatch.setattr(oc.requests, "post", lambda *a, **k: _response(404))
    with pytest.raises(oc.EmbeddingError, match="ollama pull bge-m3"):
        oc.embed(["a"], model="bge-m3")


def test_embed_wrong_count(monkeypatch):
    monkeypatch.setattr(oc.requests, "post", lambda *a, **k: _response(payload={"embeddings": [[1.0]]}))
    with pytest.raises(oc.EmbeddingError):
        oc.embed(["a", "b"])


def test_embed_timeout(monkeypatch):
    def boom(*a, **k):
        raise requests.Timeout("slow")
    monkeypatch.setattr(oc.requests, "post", boom)
    with pytest.raises(oc.EmbeddingError, match="failed"):
        oc.embed(["a"])

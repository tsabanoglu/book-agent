"""Central settings for Ollama models and semantic search."""
import os

OLLAMA_BASE_URL = os.environ.get("BOOK_AGENT_OLLAMA_URL", "http://localhost:11434")

# Text generation (tags, expansions) and image text extraction
MODEL = "phi3"
VISION_MODEL = "minicpm-v"

# Embeddings for semantic search. Changing this marks every stored vector as
# stale; run `book-agent embed` afterwards to re-embed.
EMBED_MODEL = os.environ.get("BOOK_AGENT_EMBED_MODEL", "bge-m3")

# Hybrid search: score = cosine + KEYWORD_WEIGHT * keyword_score
# (see book_agent/embeddings.py for the reasoning)
KEYWORD_WEIGHT = 0.25

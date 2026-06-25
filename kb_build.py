"""Build and persist the LOCAL Chroma profile knowledge base.

Run once (and re-run whenever profile docs change):

    uv run python kb_build.py

Embeddings are computed locally via Ollama (nomic-embed-text) — no profile text
or PII is ever sent to a cloud API. Ollama must be running with the model pulled
(`ollama pull nomic-embed-text`). The Chroma store persists under ./data/chroma
so it survives server restarts.

Imported by profile_fit_server.py so both share ONE collection definition —
same name, same embedding function, same distance space.
"""
import glob
import os

import httpx
import chromadb
from chromadb import EmbeddingFunction, Embeddings

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
PROFILE_DIR = os.path.join(DATA_DIR, "profile")
CHROMA_DIR = os.path.join(DATA_DIR, "chroma")
COLLECTION_NAME = "profile"
OLLAMA_EMBED_URL = "http://localhost:11434/api/embed"
EMBED_MODEL = "nomic-embed-text"


class _OllamaEmbedder(EmbeddingFunction):
    """Calls the local Ollama embed endpoint — no extra packages, uses httpx."""
    def __call__(self, input: list[str]) -> Embeddings:
        resp = httpx.post(
            OLLAMA_EMBED_URL,
            json={"model": EMBED_MODEL, "input": input},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["embeddings"]


_embedding_fn = _OllamaEmbedder()


def get_client() -> chromadb.api.ClientAPI:
    """Open the persistent Chroma client rooted at ./data/chroma."""
    return chromadb.PersistentClient(path=CHROMA_DIR)


def get_collection():
    """Get-or-create the profile collection with the shared local embedder.

    Cosine distance maps to similarity via: similarity = 1 - distance.
    """
    return get_client().get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=_embedding_fn,
        metadata={"hnsw:space": "cosine"},
    )


def _chunk_markdown(text: str) -> list[str]:
    """One chunk per meaningful line — headings and HTML comments are dropped."""
    chunks = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#") or stripped.startswith("<!--"):
            continue
        cleaned = stripped.lstrip("-* ").strip()
        if len(cleaned) >= 8:
            chunks.append(cleaned)
    return chunks


def build() -> int:
    """Rebuild the profile collection from data/profile/*.md. Returns chunk count."""
    files = sorted(glob.glob(os.path.join(PROFILE_DIR, "*.md")))
    if not files:
        raise FileNotFoundError(
            f"No profile sources found in {PROFILE_DIR}. Add data/profile/*.md first."
        )

    client = get_client()
    try:
        client.delete_collection(COLLECTION_NAME)
    except Exception:
        pass  # collection may not exist yet — fine

    collection = get_collection()

    ids, docs, metas = [], [], []
    for path in files:
        ptype = os.path.splitext(os.path.basename(path))[0].lower()
        source = os.path.basename(path)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for i, chunk in enumerate(_chunk_markdown(text)):
            ids.append(f"{source}::{i}")
            docs.append(chunk)
            metas.append({"source": source, "type": ptype})

    if not docs:
        raise ValueError("Profile sources contained no indexable text.")

    collection.add(ids=ids, documents=docs, metadatas=metas)
    return len(ids)


if __name__ == "__main__":
    n = build()
    print(f"Indexed {n} profile chunks into '{COLLECTION_NAME}' at {CHROMA_DIR}")

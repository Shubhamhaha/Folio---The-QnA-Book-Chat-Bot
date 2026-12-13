"""
RAG (Retrieval-Augmented Generation) service for Chroma and Atlas.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, List, Dict, Optional, Tuple

from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.utils.qa_tracing import qa_span
from app.utils.database import update_book

if TYPE_CHECKING:
    import chromadb
    from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)

# Singleton instances
_chroma_client: Optional[chromadb.PersistentClient] = None
_collection: Optional[chromadb.Collection] = None
_embedding_model: Optional[SentenceTransformer] = None

COLLECTION_NAME = "book_chunks"
CHUNK_SIZE = 300       # tokens approx (words)
CHUNK_OVERLAP = 50     # overlapping words between chunks


def _get_embedding_model() -> SentenceTransformer:
    """Lazy-load the sentence transformer model."""
    global _embedding_model
    if _embedding_model is None:
        from sentence_transformers import SentenceTransformer

        logger.info("Loading SentenceTransformer model (all-MiniLM-L6-v2)...")
        _embedding_model = SentenceTransformer("all-MiniLM-L6-v2")
        logger.info("✅ Embedding model loaded.")
    return _embedding_model


def _get_chroma_collection() -> chromadb.Collection:
    """Lazy-init ChromaDB client and collection."""
    global _chroma_client, _collection

    if _collection is None:
        import chromadb
        from chromadb.config import Settings as ChromaSettings

        _chroma_client = chromadb.PersistentClient(
            path=settings.CHROMA_DB_PATH,
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        _collection = _chroma_client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        logger.info(f"✅ ChromaDB collection '{COLLECTION_NAME}' ready.")

    return _collection


def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> List[str]:
    """
    Split text into overlapping word-based chunks.
    This is a sliding window strategy for better context retrieval.
    """
    words = text.split()
    if not words:
        return []

    chunks = []
    start = 0

    while start < len(words):
        end = min(start + chunk_size, len(words))
        chunk = " ".join(words[start:end])
        if chunk.strip():
            chunks.append(chunk)
        if end >= len(words):
            break
        start += chunk_size - overlap  # slide with overlap

    return chunks


def build_book_text(book: Dict) -> str:
    """
    Combine book fields into a rich text document for embedding.
    Includes AI insights if available for richer semantic content.
    """
    parts = []

    if book.get("title"):
        parts.append(f"Title: {book['title']}")
    if book.get("author"):
        parts.append(f"Author: {book['author']}")
    if book.get("genre"):
        parts.append(f"Genre: {book['genre']}")
    if book.get("rating") is not None:
        parts.append(f"Catalog rating: {book['rating']} / 5")
    if book.get("reviews_count") is not None:
        parts.append(f"Review count: {book['reviews_count']}")
    if book.get("description"):
        parts.append(f"Description: {book['description']}")

    insights = book.get("ai_insights") or {}
    if insights.get("summary"):
        parts.append(f"Summary: {insights['summary']}")
    if insights.get("genre_classification"):
        parts.append(f"Genre Classification: {insights['genre_classification']}")
    if insights.get("key_themes"):
        themes = ", ".join(insights["key_themes"])
        parts.append(f"Key Themes: {themes}")
    if insights.get("sentiment"):
        parts.append(f"Tone/Sentiment: {insights['sentiment']}")

    return "\n".join(parts)


def store_book_embeddings(book: Dict) -> bool:
    """
    Chunk a book's text and store embeddings in the configured index.
    Returns True on success.
    """
    try:
        book_id = book.get("id") or str(book.get("_id", ""))
        full_text = build_book_text(book)

        if not full_text.strip():
            logger.warning(f"No text to embed for book {book_id}")
            return False

        chunks = chunk_text(full_text)
        if not chunks:
            return False

        if settings.FOLIO_RETRIEVAL == "atlas":
            from app.services.atlas_rag import store

            store(book, chunks)
            return True

        collection = _get_chroma_collection()
        model = _get_embedding_model()

        # Delete existing chunks for this book (re-indexing)
        try:
            existing = collection.get(where={"book_id": book_id})
            if existing["ids"]:
                collection.delete(ids=existing["ids"])
        except Exception:
            pass

        # Generate embeddings
        embeddings = model.encode(chunks, show_progress_bar=False).tolist()

        # Prepare ChromaDB data
        ids = [f"{book_id}_chunk_{i}" for i in range(len(chunks))]
        metadatas = [
            {
                "book_id": book_id,
                "title": book.get("title", ""),
                "author": book.get("author", ""),
                "genre": book.get("genre", "") or "",
                "chunk_index": i,
            }
            for i in range(len(chunks))
        ]

        collection.add(
            ids=ids,
            embeddings=embeddings,
            documents=chunks,
            metadatas=metadatas,
        )

        logger.info(
            f"Stored {len(chunks)} chunks for '{book.get('title')}' (id={book_id})"
        )
        return True

    except Exception as e:
        logger.error("Failed to store embeddings for book %s (%s)", book.get("id"), type(e).__name__)
        return False


async def index_book(book: dict):
    try:
        if await run_in_threadpool(store_book_embeddings, book):
            await update_book(book["id"], {"embedding_stored": True})
    except Exception:
        logger.exception("Background processing failed for book %s", book.get("id"))


def search_similar_chunks(
    query: str,
    n_results: int = 5,
    book_id_filter: Optional[str] = None,
) -> List[Dict]:
    with qa_span("folio.qa.retrieve", run_type="retriever", requested_chunks=n_results,
                 backend=settings.FOLIO_RETRIEVAL) as metrics:
        chunks = _search_similar_chunks(query, n_results, book_id_filter, metrics)
        metrics.update(
            chunk_count=len(chunks),
            book_ids=[chunk["book_id"] for chunk in chunks],
            scores=[chunk["score"] for chunk in chunks],
        )
        return chunks


def _search_similar_chunks(query, n_results, book_id_filter, metrics) -> List[Dict]:
    """
    Perform semantic similarity search.
    Returns list of {book_id, title, author, text, score} dicts.

    Args:
        query: User question string.
        n_results: Number of top chunks to return.
        book_id_filter: If set, restrict search to a single book.
    """
    try:
        if settings.FOLIO_RETRIEVAL == "atlas":
            from app.services.atlas_rag import search

            return search(query, n_results, book_id_filter)

        collection = _get_chroma_collection()
        model = _get_embedding_model()

        # Encode query
        query_embedding = model.encode([query], show_progress_bar=False).tolist()

        # Optional filter
        where_clause = {"book_id": book_id_filter} if book_id_filter else None

        results = collection.query(
            query_embeddings=query_embedding,
            n_results=min(n_results, collection.count() or 1),
            where=where_clause,
            include=["documents", "metadatas", "distances"],
        )

        chunks = []
        if results["ids"] and results["ids"][0]:
            for doc, meta, dist in zip(
                results["documents"][0],
                results["metadatas"][0],
                results["distances"][0],
            ):
                # Convert cosine distance → similarity score
                similarity = 1.0 - dist
                chunks.append(
                    {
                        "book_id": meta.get("book_id", ""),
                        "title": meta.get("title", "Unknown"),
                        "author": meta.get("author", "Unknown"),
                        "text": doc,
                        "score": round(similarity, 4),
                    }
                )

        return chunks

    except Exception as e:
        metrics["error_type"] = type(e).__name__
        logger.error("Similarity search failed (%s)", type(e).__name__)
        return []


def get_book_embedding(book_id: str) -> Optional[List[float]]:
    """
    Return the averaged embedding vector for a book (for inter-book similarity).
    """
    try:
        collection = _get_chroma_collection()
        results = collection.get(
            where={"book_id": book_id},
            include=["embeddings"],
        )
        if results["embeddings"] is not None and len(results["embeddings"]):
            import numpy as np
            avg = np.mean(results["embeddings"], axis=0).tolist()
            return avg
    except Exception as e:
        logger.error(f"Failed to get embedding for {book_id}: {e}")
    return None


def find_similar_books(book_id: str, all_book_ids: List[str], n: int = 5) -> List[Tuple[str, float]]:
    """
    Find the most similar books to a given book using average embeddings.
    Returns list of (book_id, similarity_score) tuples.
    """
    if settings.FOLIO_RETRIEVAL == "atlas":
        from app.services.atlas_rag import book_embeddings

        atlas_embeddings = book_embeddings([book_id, *all_book_ids])
        load_embedding = atlas_embeddings.get
    else:
        load_embedding = get_book_embedding
    source_emb = load_embedding(book_id)
    if not source_emb:
        return []

    import numpy as np

    source_vec = np.array(source_emb)
    similarities = []

    for bid in all_book_ids:
        if bid == book_id:
            continue
        emb = load_embedding(bid)
        if not emb:
            continue
        target_vec = np.array(emb)
        # Cosine similarity
        score = float(
            np.dot(source_vec, target_vec)
            / (np.linalg.norm(source_vec) * np.linalg.norm(target_vec) + 1e-10)
        )
        similarities.append((bid, score))

    similarities.sort(key=lambda x: x[1], reverse=True)
    return similarities[:n]


def get_collection_stats() -> Dict:
    """Return stats about the configured search index."""
    try:
        if settings.FOLIO_RETRIEVAL == "atlas":
            from app.services.atlas_rag import stats

            return stats()

        collection = _get_chroma_collection()
        return {"total_chunks": collection.count(), "status": "ok"}
    except Exception as e:
        return {"total_chunks": 0, "status": type(e).__name__}

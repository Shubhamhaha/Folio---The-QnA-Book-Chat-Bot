"""Library embeddings and vector search for the diskless Folio deployment."""

from threading import Lock

import numpy as np
from pymongo import ReplaceOne, timeout

from app.config import settings
from app.utils.database import get_db


COLLECTION_NAME = "folio_minilm_chunks"
INDEX_NAME = "folio_minilm_vectors"
DIMENSIONS = 384
MAX_TOKENS = 256
INFERENCE_BATCH = 4
INDEX_DEFINITION = {"fields": [
    {"type": "vector", "path": "vector", "numDimensions": DIMENSIONS, "similarity": "cosine"},
    {"type": "filter", "path": "book_id"},
]}

_inference_lock = Lock()
_write_lock = Lock()
_encoder = None


def embed(texts: list[str]) -> list[list[float]]:
    from onnxruntime import InferenceSession, SessionOptions
    from tokenizers import Tokenizer

    global _encoder
    vectors = []
    with _inference_lock:
        if _encoder is None:
            model_dir = settings.FOLIO_EMBEDDING_DIR
            tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
            tokenizer.enable_truncation(max_length=MAX_TOKENS)
            tokenizer.enable_padding()
            options = SessionOptions()
            options.intra_op_num_threads = 1
            options.inter_op_num_threads = 1
            options.enable_cpu_mem_arena = False
            session = InferenceSession(str(model_dir / "model.onnx"), options, providers=["CPUExecutionProvider"])
            _encoder = tokenizer, session
        tokenizer, session = _encoder
        input_names = [item.name for item in session.get_inputs()]
        for start in range(0, len(texts), INFERENCE_BATCH):
            batch = tokenizer.encode_batch(texts[start:start + INFERENCE_BATCH])
            mask = np.array([item.attention_mask for item in batch], dtype=np.int64)
            inputs = {
                "input_ids": np.array([item.ids for item in batch], dtype=np.int64),
                "attention_mask": mask,
                "token_type_ids": np.array([item.type_ids for item in batch], dtype=np.int64),
            }
            hidden = session.run(["last_hidden_state"], {name: inputs[name] for name in input_names})[0]
            weights = mask[:, :, None].astype(np.float32)
            pooled = (hidden * weights).sum(axis=1) / weights.sum(axis=1).clip(min=1)
            pooled /= np.linalg.norm(pooled, axis=1, keepdims=True).clip(min=1e-12)
            vectors.extend(pooled.tolist())
    return vectors


def _collection():
    # Motor already owns this thread-safe PyMongo client. RAG calls run outside the event loop.
    return get_db().delegate[COLLECTION_NAME]


async def ensure_index(database) -> None:
    collection = database[COLLECTION_NAME]
    await collection.create_index("book_id")
    indexes = collection.aggregate([{"$listSearchIndexes": {"name": INDEX_NAME}}])
    if not await indexes.to_list(length=1):
        await database.command({
            "createSearchIndexes": COLLECTION_NAME,
            "indexes": [{"name": INDEX_NAME, "type": "vectorSearch", "definition": INDEX_DEFINITION}],
        })


def store(book: dict, chunks: list[str]) -> None:
    book_id = book.get("id") or str(book["_id"])
    metadata = {"book_id": book_id, "title": book.get("title", ""), "author": book.get("author", "")}
    with _write_lock:
        vectors = embed(chunks)
        operations = []
        for index, (text, vector) in enumerate(zip(chunks, vectors, strict=True)):
            key = f"{book_id}:{index}"
            document = {"_id": key, **metadata, "chunk_index": index, "text": text, "vector": vector}
            operations.append(ReplaceOne({"_id": key}, document, upsert=True))
        with timeout(10):
            collection = _collection()
            collection.bulk_write(operations, ordered=True)
            collection.delete_many({"book_id": book_id, "chunk_index": {"$gte": len(chunks)}})


def search(query: str, limit: int, book_id: str | None) -> list[dict]:
    if not query.strip() or limit < 1:
        return []
    vector_search = {
        "index": INDEX_NAME, "path": "vector", "queryVector": embed([query])[0],
        "numCandidates": min(10_000, max(100, limit * 20)), "limit": limit,
    }
    if book_id:
        vector_search["filter"] = {"book_id": book_id}
    project = {
        "_id": 0, "book_id": 1, "title": 1, "author": 1, "text": 1,
        "score": {"$meta": "vectorSearchScore"},
    }
    with timeout(6):
        chunks = list(_collection().aggregate([{"$vectorSearch": vector_search}, {"$project": project}]))
    for chunk in chunks:
        # Atlas returns (1 + cosine similarity) / 2. Existing ranking expects cosine similarity.
        chunk["score"] = round(2 * chunk["score"] - 1, 4)
    return chunks


def book_embeddings(book_ids: list[str]) -> dict[str, list[float]]:
    with timeout(6):
        rows = _collection().find({"book_id": {"$in": book_ids}}, {"_id": 0, "book_id": 1, "vector": 1})
        totals = {}
        counts = {}
        for row in rows:
            book_id = row["book_id"]
            totals.setdefault(book_id, np.zeros(DIMENSIONS, dtype=np.float64))
            totals[book_id] += row["vector"]
            counts[book_id] = counts.get(book_id, 0) + 1
    return {book_id: (total / counts[book_id]).tolist() for book_id, total in totals.items()}


def stats() -> dict:
    with timeout(1.8):
        collection = _collection()
        index = next(collection.list_search_indexes(name=INDEX_NAME), {})
        if not index.get("queryable"):
            return {"total_chunks": 0, "status": "vector index unavailable"}
        return {"total_chunks": collection.estimated_document_count(), "status": "ok"}

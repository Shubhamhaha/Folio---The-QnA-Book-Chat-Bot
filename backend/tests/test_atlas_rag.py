import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call, patch

import httpx
import numpy as np

from app.config import settings
from app.services import atlas_rag, rag_service
from main import app


class AtlasRagTests(unittest.TestCase):
    def test_scoped_search_uses_expected_filter_and_cosine_scale(self):
        collection = Mock()
        collection.aggregate.return_value = [
            {"book_id": "book", "title": "A title", "author": "An author", "text": "Evidence", "score": 0.725}
        ]
        vector = [0.2] * atlas_rag.DIMENSIONS
        with patch.object(settings, "FOLIO_RETRIEVAL", "atlas"), patch.object(
            atlas_rag, "_collection", return_value=collection
        ), patch.object(atlas_rag, "embed", return_value=[vector]):
            results = rag_service.search_similar_chunks("find evidence", 8, "book")

        query, projection = collection.aggregate.call_args.args[0]
        self.assertEqual(query["$vectorSearch"]["filter"], {"book_id": "book"})
        self.assertEqual(query["$vectorSearch"]["queryVector"], vector)
        self.assertEqual(query["$vectorSearch"]["limit"], 8)
        self.assertEqual(projection["$project"]["score"], {"$meta": "vectorSearchScore"})
        self.assertEqual(results[0]["score"], 0.45)

    def test_reindex_cleans_stale_chunks_only_after_upsert_succeeds(self):
        collection = Mock()
        vector = [0.3] * atlas_rag.DIMENSIONS
        with patch.object(atlas_rag, "_collection", return_value=collection), patch.object(
            atlas_rag, "embed", return_value=[vector]
        ):
            collection.bulk_write.side_effect = RuntimeError("interrupted")
            with self.assertRaises(RuntimeError):
                atlas_rag.store({"id": "book"}, ["text"])
            collection.delete_many.assert_not_called()

            collection.reset_mock(side_effect=True)
            atlas_rag.store({"id": "book"}, ["text"])
        self.assertEqual(collection.mock_calls[0][0], "bulk_write")
        self.assertEqual(collection.mock_calls[1], call.delete_many({"book_id": "book", "chunk_index": {"$gte": 1}}))

    def test_nonqueryable_index_blocks_readiness(self):
        collection = Mock()
        collection.list_search_indexes.return_value = iter([{"queryable": False}])
        with patch.object(atlas_rag, "_collection", return_value=collection):
            self.assertNotEqual(atlas_rag.stats()["status"], "ok")
        collection.estimated_document_count.assert_not_called()

    @unittest.skipUnless(
        (Path(settings.FOLIO_EMBEDDING_DIR) / "model.onnx").exists(), "ONNX export is installed in the free image"
    )
    def test_pinned_onnx_embeddings_are_normalized_and_preserve_topic_similarity(self):
        vectors = np.array(atlas_rag.embed([
            "A detective searches for clues to solve the murder.",
            "The investigator examines evidence to uncover the killer.",
            "Bread rises after yeast ferments the dough.",
        ]))
        self.assertEqual(vectors.shape, (3, atlas_rag.DIMENSIONS))
        np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-6)
        self.assertGreater(vectors[0] @ vectors[1], vectors[0] @ vectors[2])


class AtlasReadinessTests(unittest.IsolatedAsyncioTestCase):
    async def test_readiness_reports_atlas_separately_from_mongodb(self):
        with patch.object(settings, "FOLIO_RETRIEVAL", "atlas"), patch(
            "app.utils.database.get_db"
        ) as database, patch.object(rag_service, "get_collection_stats", return_value={"status": "index building"}):
            database.return_value.command = AsyncMock()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get("/api/health/ready")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable", "mongodb": "ok", "atlas_vector_search": "unavailable"})

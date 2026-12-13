"""Load the baseline corpus into an explicitly isolated MongoDB database."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path

from evals.baseline import load_suite


async def seed():
    from app.config import settings

    if settings.FOLIO_PRODUCTION or settings.DATABASE_NAME != "folio_phase0_eval":
        raise SystemExit("Use an isolated evaluation service with DATABASE_NAME=folio_phase0_eval.")
    if settings.FOLIO_RETRIEVAL == "chroma" and Path(settings.CHROMA_DB_PATH).name != "chroma_phase0_eval":
        raise SystemExit("Set CHROMA_DB_PATH=./chroma_phase0_eval for Chroma evaluations.")

    from app.services.rag_service import store_book_embeddings
    from app.utils.database import connect_db, disconnect_db, get_db

    fixtures, _ = load_suite()
    await connect_db()
    try:
        collection = get_db().books
        urls = [book["book_url"] for book in fixtures.values()]
        if await collection.count_documents({"book_url": {"$nin": urls}}):
            raise SystemExit("Evaluation database contains other books. Use an empty evaluation database.")
        for fixture in fixtures.values():
            book = {key: value for key, value in fixture.items() if key != "key"}
            criteria = {"book_url": book["book_url"]}
            await collection.update_one(
                criteria,
                {"$set": {**book, "embedding_stored": False},
                 "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
                upsert=True,
            )
            stored = await collection.find_one(criteria)
            oid = stored.pop("_id")
            stored["id"] = str(oid)
            if not await asyncio.to_thread(store_book_embeddings, stored):
                raise SystemExit(f"Failed to embed fixture book: {book['title']}")
            await collection.update_one({"_id": oid}, {"$set": {"embedding_stored": True}})
        print(f"Seeded and indexed {len(fixtures)} baseline books.")
    finally:
        await disconnect_db()


if __name__ == "__main__":
    asyncio.run(seed())

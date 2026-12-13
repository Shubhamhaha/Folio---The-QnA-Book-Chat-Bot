"""
MongoDB connection and CRUD helpers using Motor (async).
"""

import motor.motor_asyncio
import logging
import re
from bson import ObjectId
from pymongo import TEXT
from pymongo.errors import DuplicateKeyError
from typing import Optional, List, Dict, Any
from datetime import datetime

from app.config import settings

logger = logging.getLogger(__name__)

# Global client
client: Optional[motor.motor_asyncio.AsyncIOMotorClient] = None
db = None


async def connect_db():
    """Create MongoDB connection on startup."""
    global client, db
    client = motor.motor_asyncio.AsyncIOMotorClient(settings.MONGODB_URL)
    db = client[settings.DATABASE_NAME]

    # Create indexes for faster queries
    await db.books.create_index("title")
    await db.books.create_index("author")
    await db.books.create_index("genre")
    await db.books.create_index("created_at")
    await db.books.create_index("open_library_edition.id", unique=True, sparse=True)
    indexes = await db.books.index_information()
    if not any("weights" in index for index in indexes.values()):
        await db.books.create_index(
            [("title", TEXT), ("author", TEXT), ("genre", TEXT), ("description", TEXT)],
            name="book_qa_text", weights={"title": 12, "author": 8, "genre": 4, "description": 1},
        )
    await db.users.create_index("google_subject", unique=True)
    await db.oauth_logins.create_index("expires_at", expireAfterSeconds=0)
    await db.user_sessions.create_index("expires_at", expireAfterSeconds=0)
    await db.shelf_items.create_index([("user_id", 1), ("updated_at", -1)])
    await db.recommendation_feedback.create_index([("user_id", 1), ("updated_at", -1)])
    await db.chat_threads.create_index([("user_id", 1), ("updated_at", -1)])
    if settings.FOLIO_RETRIEVAL == "atlas":
        from app.services.atlas_rag import ensure_index

        await ensure_index(db)
    logger.info("Connected to MongoDB: %s", settings.DATABASE_NAME)


async def disconnect_db():
    """Close MongoDB connection on shutdown."""
    global client
    if client:
        client.close()
        print("MongoDB connection closed.")


def get_db():
    """Return the database instance."""
    return db


def doc_to_dict(doc: Dict) -> Dict:
    """Convert MongoDB document to JSON-serializable dict."""
    if doc is None:
        return None
    doc["id"] = str(doc.pop("_id"))
    return doc


# ── Books CRUD ──────────────────────────────────────────────────────────────

async def create_book(book_data: Dict) -> Dict:
    """Insert a new book document."""
    book_data["created_at"] = datetime.utcnow()
    book_data["embedding_stored"] = False
    result = await db.books.insert_one(book_data)
    created = await db.books.find_one({"_id": result.inserted_id})
    return doc_to_dict(created)


async def import_open_library_edition(book: Dict) -> tuple[Dict, bool]:
    """Add a single canonical edition to the shared library."""
    criteria = {"open_library_edition.id": book["open_library_edition"]["id"]}
    inserted = False
    try:
        result = await db.books.update_one(
            criteria,
            {"$setOnInsert": {**book, "created_at": datetime.utcnow(), "embedding_stored": False}},
            upsert=True,
        )
        inserted = result.upserted_id is not None
    except DuplicateKeyError:
        # Another request inserted this edition between our lookup and upsert.
        pass
    return doc_to_dict(await db.books.find_one(criteria)), inserted


async def get_book_by_id(book_id: str) -> Optional[Dict]:
    """Fetch a single book by its ID."""
    try:
        doc = await db.books.find_one({"_id": ObjectId(book_id)})
        return doc_to_dict(doc) if doc else None
    except Exception:
        return None


async def get_books_by_ids(book_ids: list[str]) -> dict[str, Dict]:
    ids = [ObjectId(book_id) for book_id in book_ids if ObjectId.is_valid(book_id)]
    books = [doc_to_dict(doc) async for doc in db.books.find({"_id": {"$in": ids}})]
    return {book["id"]: book for book in books}


async def search_qa_books(terms: str, limit: int = 12) -> list[Dict]:
    if not terms:
        return []
    cursor = db.books.find(
        {"$text": {"$search": terms}}, {"text_score": {"$meta": "textScore"}}
    ).sort([("text_score", {"$meta": "textScore"}), ("_id", 1)]).limit(limit)
    return [doc_to_dict(doc) async for doc in cursor]


async def get_top_rated_books(limit: int = 5) -> list[Dict]:
    cursor = db.books.find({"rating": {"$type": "number"}}).sort([("rating", -1), ("_id", 1)]).limit(limit)
    return [doc_to_dict(doc) async for doc in cursor]


async def recommendation_candidates(
    excluded: set[str], genres: set[str] | None = None, authors: set[str] | None = None, limit: int = 48,
) -> list[Dict]:
    query: dict = {"_id": {"$nin": [ObjectId(book_id) for book_id in excluded if ObjectId.is_valid(book_id)]}}
    preferences = []
    for field, values in (("genre", genres), ("author", authors)):
        if values:
            preferences.append({field: {"$in": [re.compile(rf"^{re.escape(value)}$", re.I) for value in values]}})
    if preferences:
        query["$or"] = preferences
    cursor = db.books.find(query).sort([("rating", -1), ("created_at", -1), ("_id", 1)]).limit(limit)
    return [doc_to_dict(doc) async for doc in cursor]


async def get_book_by_isbn(isbn: str) -> Optional[Dict]:
    field = "isbn_13" if len(isbn) == 13 else "isbn_10"
    record = await db.books.find_one({f"open_library_edition.{field}": isbn}, sort=[("_id", 1)])
    return doc_to_dict(record)


async def get_books_up_to_pages(max_pages: int, genre: str | None = None, limit: int = 5) -> list[Dict]:
    query = {
        "open_library_edition.page_count": {"$gt": 0, "$lte": max_pages},
        "$nor": [{"open_library_edition.page_count": 1, "open_library_edition.physical_format": {"$in": [None, ""]}}],
    }
    if genre:
        query["genre"] = genre
    cursor = db.books.find(query).sort([("open_library_edition.page_count", 1), ("_id", 1)]).limit(limit)
    return [doc_to_dict(doc) async for doc in cursor]


async def get_book_by_url(url: str) -> Optional[Dict]:
    """Fetch a book by its source URL (deduplication)."""
    doc = await db.books.find_one({"book_url": url})
    return doc_to_dict(doc) if doc else None


async def get_all_books(
    page: int = 1,
    page_size: int = 20,
    genre: Optional[str] = None,
    search: Optional[str] = None,
) -> Dict:
    """List books with pagination, optional genre/search filter."""
    query: Dict[str, Any] = {}

    if genre:
        query["genre"] = {"$regex": genre, "$options": "i"}

    if search:
        query["$or"] = [
            {"title": {"$regex": search, "$options": "i"}},
            {"author": {"$regex": search, "$options": "i"}},
        ]

    total = await db.books.count_documents(query)
    skip = (page - 1) * page_size

    cursor = db.books.find(query).sort("created_at", -1).skip(skip).limit(page_size)
    books = [doc_to_dict(doc) async for doc in cursor]

    return {"books": books, "total": total, "page": page, "page_size": page_size}


async def update_book(book_id: str, update_data: Dict) -> Optional[Dict]:
    """Partially update a book document."""
    try:
        await db.books.update_one(
            {"_id": ObjectId(book_id)}, {"$set": update_data}
        )
        return await get_book_by_id(book_id)
    except Exception:
        return None


async def get_books_by_genre(genre: str, exclude_id: str, limit: int = 5) -> List[Dict]:
    """Get books in the same genre, excluding a given book."""
    try:
        cursor = db.books.find(
            {
                "genre": {"$regex": genre, "$options": "i"},
                "_id": {"$ne": ObjectId(exclude_id)},
            }
        ).limit(limit)
        return [doc_to_dict(doc) async for doc in cursor]
    except Exception:
        return []


async def get_genres() -> List[str]:
    """Return distinct genre values."""
    return await db.books.distinct("genre")


async def get_book_count() -> int:
    """Return total number of books."""
    return await db.books.count_documents({})

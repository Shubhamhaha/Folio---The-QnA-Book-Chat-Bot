"""Private shelves, preferences, search history and saved Q&A."""

from asyncio import TimeoutError as AsyncTimeoutError, wait_for
from datetime import timedelta
from time import perf_counter
from uuid import uuid4

from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.models.account import (
    AccountUser, ChatCreate, ChatDetails, ChatMemory, ChatQuestion, ChatSummary, ChatTurn,
    Preferences, RememberedBook, SearchHistoryItem, SearchHistoryRequest, ShelfItem, ShelfUpdate,
    PersonalRecommendations, RecommendationFeedback,
)
from app.routers.auth import now, prevent_csrf, public_user, require_user
from app.services.chat_workflow import Context, run_chat
from app.services.personal_recommendations import recommend_for
from app.utils.database import get_book_by_id, get_books_by_ids, get_db
from app.utils.qa_tracing import report_qa


def no_cache(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/me", tags=["My account"], dependencies=[Depends(no_cache)])
write = [Depends(prevent_csrf)]


@router.put("/preferences", response_model=AccountUser, dependencies=write)
async def preferences(payload: Preferences, user=Depends(require_user)):
    updated = await get_db().users.find_one_and_update(
        {"_id": user["_id"]}, {"$set": {"preferences": payload.model_dump()}},
        return_document=ReturnDocument.AFTER,
    )
    return public_user(updated)


@router.get("/shelf", response_model=list[ShelfItem])
async def shelf(user=Depends(require_user)):
    records = [
        row async for row in get_db().shelf_items.find({"user_id": user["_id"]}).sort("updated_at", -1)
    ]
    books = await get_books_by_ids([row["book_id"] for row in records])
    return [
        ShelfItem(book=books[row["book_id"]], status=row["status"], updated_at=row["updated_at"])
        for row in records if row["book_id"] in books
    ]


@router.put("/shelf/{book_id}", response_model=ShelfItem, dependencies=write)
async def store_shelf_item(book_id: str, payload: ShelfUpdate, user=Depends(require_user)):
    book = await get_book_by_id(book_id)
    if not book:
        raise HTTPException(404, "Book not found.")
    book_id = book["id"]
    selector = {"_id": f"{user['_id']}:{book_id}", "user_id": user["_id"]}
    updated = now()
    changes = {"$set": {"status": payload.status, "updated_at": updated, "book_id": book_id}}
    try:
        await get_db().shelf_items.update_one(selector, changes, upsert=True)
    except DuplicateKeyError:
        await get_db().shelf_items.update_one(selector, changes)
    return ShelfItem(book=book, status=payload.status, updated_at=updated)


@router.delete("/shelf/{book_id}", status_code=204, dependencies=write)
async def delete_shelf_item(book_id: str, user=Depends(require_user)):
    await get_db().shelf_items.delete_one({"user_id": user["_id"], "book_id": book_id})


@router.get("/recommendations", response_model=PersonalRecommendations)
async def recommendations(limit: int = Query(12, ge=1, le=24), user=Depends(require_user)):
    return await recommend_for(user, limit)


@router.put("/recommendations/{book_id}", status_code=204, dependencies=write)
async def save_recommendation_feedback(book_id: str, payload: RecommendationFeedback, user=Depends(require_user)):
    book = await get_book_by_id(book_id)
    if not book:
        raise HTTPException(404, "Book not found.")
    selector = {"_id": f"{user['_id']}:{book['id']}", "user_id": user["_id"]}
    updates = {"$set": {"book_id": book["id"], "action": payload.action, "updated_at": now()}}
    feedback = get_db().recommendation_feedback
    try:
        await feedback.update_one(selector, updates, upsert=True)
    except DuplicateKeyError:
        await feedback.update_one(selector, updates)


@router.delete("/recommendations/{book_id}", status_code=204, dependencies=write)
async def clear_recommendation_feedback(book_id: str, user=Depends(require_user)):
    await get_db().recommendation_feedback.delete_one({"user_id": user["_id"], "book_id": book_id})


@router.get("/search-history", response_model=list[SearchHistoryItem])
async def search_history(user=Depends(require_user)):
    record = await get_db().users.find_one({"_id": user["_id"]}, {"search_history": 1})
    return list(reversed(record.get("search_history") or []))


@router.post("/search-history", status_code=204, dependencies=write)
async def store_search(payload: SearchHistoryRequest, user=Depends(require_user)):
    item = SearchHistoryItem(**payload.model_dump(), searched_at=now()).model_dump()
    await get_db().users.update_one(
        {"_id": user["_id"], "preferences.save_search_history": True},
        {"$push": {"search_history": {"$each": [item], "$slice": -50}}},
    )


@router.delete("/search-history", status_code=204, dependencies=write)
async def clear_search_history(user=Depends(require_user)):
    await get_db().users.update_one({"_id": user["_id"]}, {"$unset": {"search_history": ""}})


def _chat_selector(thread_id, user):
    if not ObjectId.is_valid(thread_id):
        raise HTTPException(404, "Chat not found.")
    return {"_id": ObjectId(thread_id), "user_id": user["_id"]}


def _summary(record):
    return {"id": str(record["_id"]), "title": record["title"], "updated_at": record["updated_at"]}


@router.get("/chats", response_model=list[ChatSummary])
async def chats(user=Depends(require_user)):
    cursor = get_db().chat_threads.find({"user_id": user["_id"]}, {"turns": 0}).sort("updated_at", -1)
    return [_summary(record) async for record in cursor]


@router.post("/chats", response_model=ChatSummary, status_code=201, dependencies=write)
async def create_chat(payload: ChatCreate, user=Depends(require_user)):
    record = {"user_id": user["_id"], "title": payload.title, "updated_at": now(), "turns": []}
    await get_db().chat_threads.insert_one(record)
    return _summary(record)


@router.get("/chats/{thread_id}", response_model=ChatDetails)
async def get_chat(thread_id: str, user=Depends(require_user)):
    record = await get_db().chat_threads.find_one(_chat_selector(thread_id, user))
    if not record:
        raise HTTPException(404, "Chat not found.")
    memory = _chat_memory(record)
    return ChatDetails(
        **_summary(record), turns=record.get("turns") or [], scope=memory.scope, page_limit=memory.page_limit,
    )


@router.delete("/chats/{thread_id}", status_code=204, dependencies=write)
async def delete_chat(thread_id: str, user=Depends(require_user)):
    selector = _chat_selector(thread_id, user)
    store = get_db().chat_threads
    result = await store.delete_one({**selector, **_available()})
    if not result.deleted_count:
        if await store.find_one(selector, {"_id": 1}):
            raise HTTPException(409, "Wait for Folio to finish the current chat turn.")
        raise HTTPException(404, "Chat not found.")


def _available():
    return {"$or": [{"turn_lease": {"$exists": False}}, {"turn_lease.expires_at": {"$lte": now()}}]}


def _chat_memory(record):
    if record.get("memory"):
        return ChatMemory.model_validate(record["memory"])
    for turn in reversed(record.get("turns") or []):
        refs = {
            source["book_id"]: RememberedBook(book_id=source["book_id"], title=source["title"])
            for source in turn["response"].get("sources", [])
            if not source.get("source_kind") and not source.get("reader_path")
        }
        if refs:
            return ChatMemory(books=list(refs.values())[:5])
    return ChatMemory()


@router.post("/chats/{thread_id}/ask", response_model=ChatTurn, dependencies=write)
async def ask_in_chat(
    thread_id: str, payload: ChatQuestion, request: Request, background_tasks: BackgroundTasks,
    user=Depends(require_user),
):
    started = perf_counter()
    selector = _chat_selector(thread_id, user)
    store = get_db().chat_threads
    turn_id = str(payload.turn_id)
    lease_id = str(uuid4())
    locked = await store.find_one_and_update(
        {**selector, **_available(), "turns.id": {"$ne": turn_id}},
        {"$set": {"turn_lease": {"id": lease_id, "expires_at": now() + timedelta(minutes=3)}}},
        projection={"memory": 1, "turns": {"$slice": -8}},
        return_document=ReturnDocument.AFTER,
    )
    if not locked:
        previous = await store.find_one(selector, {"turns": {"$elemMatch": {"id": turn_id}}})
        if not previous:
            raise HTTPException(404, "Chat not found.")
        if previous.get("turns"):
            return previous["turns"][0]
        raise HTTPException(409, "Folio is already answering in this chat. Please try again shortly.")

    owner = {**selector, "turn_lease.id": lease_id}
    try:
        reply, memory = await wait_for(
            run_chat(payload, _chat_memory(locked), Context(
                library=request.app.state.open_library, user_id=user["_id"],
                preferences=public_user(user).preferences, background_tasks=background_tasks, timestamp=now(),
                reader_qa=getattr(request.app.state, "reader_qa", None),
                wikipedia_qa=getattr(request.app.state, "wikipedia_qa", None),
            )),
            timeout=155 if payload.reader_edition else 90,
        )
        complete = ChatTurn(
            id=turn_id, response=reply, created_at=now(), scope=memory.scope, page_limit=memory.page_limit,
        )
        result = await store.update_one(
            owner,
            {"$push": {"turns": {"$each": [complete.model_dump()], "$slice": -100}},
             "$set": {"updated_at": complete.created_at, "memory": memory.model_dump()},
             "$unset": {"turn_lease": ""}},
        )
        if not result.matched_count:
            raise HTTPException(409, "This chat changed while Folio was answering. Please try again.")
        report_qa("saved", started, reply)
        return complete
    except AsyncTimeoutError as exc:
        report_qa("saved", started, outcome="timeout")
        raise HTTPException(504, "Folio ran out of time looking up those books. Please try again.") from exc
    finally:
        await store.update_one(owner, {"$unset": {"turn_lease": ""}})

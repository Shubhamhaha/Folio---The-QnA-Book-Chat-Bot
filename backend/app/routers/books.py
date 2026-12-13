"""
Books API Router
Endpoints:
  GET  /api/books/          - list all books (paginated)
  GET  /api/books/{id}      - book detail
  GET  /api/books/{id}/recommendations - related books
  GET  /api/books/genres    - list distinct genres
  POST /api/books/scrape    - trigger scraping pipeline
  POST /api/books/ask       - RAG Q&A
"""

import logging
from typing import Optional
from time import perf_counter
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks, Request
from starlette.concurrency import run_in_threadpool

from app.models.schemas import (
    BookListResponse,
    BookResponse,
    ScrapeRequest,
    ScrapeResponse,
    QuestionRequest,
    QuestionResponse,
    RecommendationResponse,
)
from app.config import settings
from app.routers.auth import require_hosted_write_access
from app.utils.database import (
    get_all_books,
    get_book_by_id,
    create_book,
    get_book_by_url,
    get_books_by_genre,
    get_genres,
    get_book_count,
)
from app.services.scraper import scrape_books
from app.services.llm_service import (
    get_recommendation_reason,
    get_llm_model_name,
)
from app.services.rag_service import (
    index_book,
    find_similar_books,
)
from app.services.qa_service import answer_question
from app.services.source_routing import use_wikipedia_for
from app.utils.qa_tracing import capture_model_usage, qa_span, report_qa

router = APIRouter(prefix="/api/books", tags=["Books"])
logger = logging.getLogger(__name__)


# ── GET /api/books/ ──────────────────────────────────────────────────────────

@router.get("/", response_model=BookListResponse)
async def list_books(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    genre: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
):
    """List all books with optional filtering and pagination."""
    result = await get_all_books(page=page, page_size=page_size, genre=genre, search=search)
    return result


# ── GET /api/books/genres ────────────────────────────────────────────────────

@router.get("/genres")
async def list_genres():
    """Return all distinct genres in the database."""
    genres = await get_genres()
    return {"genres": sorted([g for g in genres if g])}


# ── GET /api/books/stats ─────────────────────────────────────────────────────

@router.get("/stats")
async def get_stats():
    """Return high-level stats about the book database."""
    from app.services.rag_service import get_collection_stats
    total = await get_book_count()
    genres = await get_genres()
    rag_stats = await run_in_threadpool(get_collection_stats)
    return {
        "total_books": total,
        "total_genres": len([g for g in genres if g]),
        "rag_chunks": rag_stats.get("total_chunks", 0),
        "llm_model": get_llm_model_name(),
        "scrape_available": not settings.FOLIO_PRODUCTION,
    }


# ── GET /api/books/{id} ───────────────────────────────────────────────────────

@router.get("/{book_id}", response_model=BookResponse)
async def get_book(book_id: str):
    """Get full details of a single book by ID."""
    book = await get_book_by_id(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


# ── GET /api/books/{id}/recommendations ──────────────────────────────────────

@router.get("/{book_id}/recommendations", response_model=list[RecommendationResponse])
async def get_recommendations(book_id: str, limit: int = Query(default=5, ge=1, le=10)):
    """
    Get book recommendations.
    Strategy:
      1. Try vector-based similarity search first.
      2. Fall back to genre-based matching.
    """
    book = await get_book_by_id(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    recommendations = []

    # Attempt vector similarity
    try:
        all_books_data = await get_all_books(page=1, page_size=200)
        all_ids = [b["id"] for b in all_books_data["books"] if b["id"] != book_id]

        similar = await run_in_threadpool(find_similar_books, book_id, all_ids, limit)

        for sim_id, score in similar:
            sim_book = await get_book_by_id(sim_id)
            if not sim_book:
                continue
            reason = get_recommendation_reason(book, sim_book)
            recommendations.append(
                RecommendationResponse(
                    book_id=sim_id,
                    title=sim_book.get("title", ""),
                    author=sim_book.get("author", ""),
                    genre=sim_book.get("genre"),
                    rating=sim_book.get("rating"),
                    cover_image=sim_book.get("cover_image"),
                    reason=reason,
                    similarity_score=score,
                )
            )
    except Exception as e:
        logger.warning("Vector recommendations unavailable (%s), falling back to genre", type(e).__name__)

    # Fill remaining with genre-based if needed
    if len(recommendations) < limit and book.get("genre"):
        genre_books = await get_books_by_genre(
            book["genre"], book_id, limit=limit - len(recommendations)
        )
        existing_ids = {r.book_id for r in recommendations}
        for gb in genre_books:
            if gb["id"] not in existing_ids:
                reason = get_recommendation_reason(book, gb)
                recommendations.append(
                    RecommendationResponse(
                        book_id=gb["id"],
                        title=gb.get("title", ""),
                        author=gb.get("author", ""),
                        genre=gb.get("genre"),
                        rating=gb.get("rating"),
                        cover_image=gb.get("cover_image"),
                        reason=reason,
                        similarity_score=0.5,
                    )
                )

    return recommendations[:limit]


# ── POST /api/books/scrape ────────────────────────────────────────────────────

@router.post("/scrape", response_model=ScrapeResponse)
async def scrape_and_store(request: ScrapeRequest, background_tasks: BackgroundTasks):
    """
    Trigger book scraping pipeline.
    1. Scrape books from the web
    2. Store new books in MongoDB
    3. Store embeddings in ChromaDB without waiting on an LLM call per book
    """
    if settings.FOLIO_PRODUCTION:
        raise HTTPException(403, "Hosted Folio imports books through Discover.")
    logger.info(f"Scrape triggered: max_pages={request.max_pages}")

    scraped_books = await run_in_threadpool(
        scrape_books,
        request.max_pages,
        request.genre_filter,
        request.url,
    )

    if not scraped_books:
        raise HTTPException(
            status_code=502,
            detail=(
                "The book source returned no books. Check the source URL and "
                "genre filter, then try again."
            ),
        )

    added = 0
    for raw_book in scraped_books:
        # Deduplicate by URL
        existing = await get_book_by_url(raw_book.get("book_url", ""))
        if existing:
            continue

        # Save to MongoDB
        created = await create_book(raw_book)
        added += 1

        # Index without making an LLM request per book; imports should not hit
        # provider rate limits or wait on dozens of sequential generations.
        background_tasks.add_task(index_book, created)

    return ScrapeResponse(
        message=f"Scraping complete. {added} new books added.",
        books_scraped=len(scraped_books),
        books_added=added,
    )


# ── POST /api/books/ask ───────────────────────────────────────────────────────

@router.post("/ask", response_model=QuestionResponse, dependencies=[Depends(require_hosted_write_access)])
async def ask_question(payload: QuestionRequest, request: Request):
    started = perf_counter()
    with qa_span("folio.qa", root=True, book_scoped=bool(payload.book_id or payload.reader_edition)) as metrics:
        with capture_model_usage() as usage:
            if use_wikipedia_for(payload):
                response = await request.app.state.wikipedia_qa.answer(payload)
            elif payload.reader_edition:
                response = await request.app.state.reader_qa.answer(payload)
            else:
                response = await answer_question(payload)
        if usage.calls:
            response.model_usage = usage
        metrics.update(
            model=response.model_used, source_count=len(response.sources), outcome=response.outcome,
        )
        report_qa("direct", started, response)
        return response

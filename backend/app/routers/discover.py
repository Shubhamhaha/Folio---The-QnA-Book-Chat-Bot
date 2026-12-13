"""Discovery endpoints for public Open Library records."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query, Request

from app.config import settings
from app.models.schemas import (
    BookResponse,
    DiscoveryField,
    DiscoveryImport,
    DiscoveryResults,
    DiscoveryWorkDetails,
)
from app.services.rag_service import index_book
from app.routers.auth import require_hosted_write_access
from app.utils.database import import_open_library_edition

router = APIRouter(prefix="/api/discover", tags=["Discover"])


@router.get("/search", response_model=DiscoveryResults)
async def search(
    request: Request,
    q: str = Query(min_length=2, max_length=160),
    field: DiscoveryField = "all",
    page: int = Query(1, ge=1, le=80),
):
    query = q.strip()
    if len(query) < 2:
        raise HTTPException(422, "Enter at least two characters.")
    try:
        result = await request.app.state.open_library.search(query, field, page)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if page == 80:
        result.has_next = False
    return result


@router.get("/works/{work_id}", response_model=DiscoveryWorkDetails)
async def details(
    request: Request,
    work_id: str = Path(pattern=r"^OL[0-9]+W$"),
    edition_id: str | None = Query(None, pattern=r"^OL[0-9]+M$"),
):
    return await request.app.state.open_library.details(work_id, edition_id)


@router.post("/import", response_model=BookResponse, dependencies=[Depends(require_hosted_write_access)])
async def import_edition(payload: DiscoveryImport, request: Request, background_tasks: BackgroundTasks):
    record = await request.app.state.open_library.import_record(payload.work_id, payload.edition_id)
    book, created = await import_open_library_edition(record)
    if created or (settings.FOLIO_RETRIEVAL == "atlas" and not book.get("embedding_stored")):
        background_tasks.add_task(index_book, book)
    return book

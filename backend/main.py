"""
Book Intelligence Platform - FastAPI Application
Main entry point with lifespan, CORS, and router registration.
"""

import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
import httpx
import logging
from app.routers import books   # or wherever your file is

from app.config import settings
from app.utils.database import connect_db, disconnect_db
from app.utils.qa_tracing import flush_qa_traces
from app.utils.web_hosting import FolioWeb
from app.routers.books import router as books_router
from app.routers.account import router as account_router
from app.routers.auth import router as auth_router
from app.routers.discover import router as discover_router
from app.routers.archive_reader import InternetArchive, router as archive_reader_router
from app.routers.reader import EbookReader, router as reader_router
from app.services.reader_qa import ReaderQA
from app.services.wikipedia_qa import WikipediaQA
from app.services.open_library import BASE_URL, DiscoveryNotFound, DiscoveryUnavailable, OpenLibrary

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)
# Outbound request URLs can contain reader searches and OAuth query parameters.
logging.getLogger("httpx").setLevel(logging.WARNING)


class RedactAPIQueryStrings(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, version, status = record.args
            if isinstance(path, str) and path.startswith("/api/"):
                record.args = (client, method, path.split("?", 1)[0], version, status)
        return True


logging.getLogger("uvicorn.access").addFilter(RedactAPIQueryStrings())


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Handle startup and shutdown events."""
    # Startup
    logger.info("🚀 Starting Book Intelligence Platform...")
    await connect_db()
    contact = settings.OPEN_LIBRARY_CONTACT_EMAIL.strip()
    user_agent = f"Folio Book Discovery ({contact})" if contact else "Folio Book Discovery"
    async with httpx.AsyncClient(
        base_url=BASE_URL, timeout=8, follow_redirects=True, headers={"User-Agent": user_agent},
    ) as http:
        app.state.open_library = OpenLibrary(http)
        app.state.ebook_reader = EbookReader(http)
        app.state.internet_archive = InternetArchive(http)
        app.state.reader_qa = ReaderQA(app.state.ebook_reader, app.state.internet_archive)
        app.state.wikipedia_qa = WikipediaQA(http, app.state.ebook_reader, app.state.internet_archive)
        logger.info("✅ Application ready.")
        try:
            yield
        finally:
            logger.info("Shutting down...")
            await disconnect_db()
            await run_in_threadpool(flush_qa_traces)


app = FastAPI(
    title="Book Intelligence Platform",
    description="AI-powered book discovery with RAG and LLM insights",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if settings.FOLIO_PRODUCTION else "/docs",
    redoc_url=None if settings.FOLIO_PRODUCTION else "/redoc",
    openapi_url=None if settings.FOLIO_PRODUCTION else "/openapi.json",
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routers
app.include_router(books_router)
app.include_router(discover_router)
app.include_router(reader_router)
app.include_router(archive_reader_router)
app.include_router(auth_router)
app.include_router(account_router)


@app.exception_handler(DiscoveryUnavailable)
async def discovery_unavailable(_request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(DiscoveryNotFound)
async def discovery_not_found(_request, exc):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


async def root():
    return {
        "name": "Book Intelligence Platform",
        "version": "1.0.0",
        "docs": "/docs",
    }


@app.get("/api/health/live", tags=["Health"])
async def live():
    return {"status": "alive"}


async def dependency_health():
    from app.utils.database import get_db
    from app.services.rag_service import get_collection_stats

    async def mongodb():
        try:
            await asyncio.wait_for(get_db().command("ping"), timeout=2)
            return "ok"
        except Exception:
            return "unavailable"

    async def retrieval():
        try:
            stats = await asyncio.wait_for(run_in_threadpool(get_collection_stats), timeout=2)
            return "ok" if stats.get("status") == "ok" else "unavailable"
        except Exception:
            return "unavailable"

    mongo_status, retrieval_status = await asyncio.gather(mongodb(), retrieval())
    dependency = "atlas_vector_search" if settings.FOLIO_RETRIEVAL == "atlas" else "chromadb"
    return {"mongodb": mongo_status, dependency: retrieval_status}


@app.get("/api/health/ready", tags=["Health"])
async def ready(response: Response):
    dependencies = await dependency_health()
    healthy = all(state == "ok" for state in dependencies.values())
    if not healthy:
        response.status_code = 503
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ready" if healthy else "unavailable", **dependencies}


@app.get("/health", tags=["Health"])
@app.get("/api/health", tags=["Health"])
async def health_check(response: Response):
    """Report dependency status and the active QA configuration."""
    from app.services.llm_service import get_llm_model_name, get_qa_profile

    state = await ready(response)
    return {
        **state,
        "status": "healthy" if state["status"] == "ready" else "unavailable",
        "llm_provider": settings.LLM_PROVIDER,
        "llm_model": get_llm_model_name(),
        "qa_profile": get_qa_profile(),
    }


if settings.FOLIO_STATIC_DIR:
    app.mount("/", FolioWeb(directory=settings.FOLIO_STATIC_DIR, html=True), name="web")
else:
    app.add_api_route("/", root, methods=["GET"], tags=["Health"])

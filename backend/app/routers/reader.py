"""Read available Project Gutenberg ebooks inside Folio."""

import asyncio
import csv
import gzip
import io
import re
import time
import unicodedata
from collections import OrderedDict
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx
from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

CATALOG_URL = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz"
MIRROR = "https://mirror.cs.odu.edu"
TEXT_MIRROR = f"{MIRROR}/gutenberg-epub"
MAX_TEXT_BYTES = 8 * 1024 * 1024
MAX_PDF_BYTES = 32 * 1024 * 1024
RDF = {
    "pg": "http://www.gutenberg.org/2009/pgterms/",
    "dc": "http://purl.org/dc/terms/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
}

router = APIRouter(prefix="/api/reader", tags=["Reader"])


class Ebook(BaseModel):
    id: int
    title: str
    author: str
    language: str


class ReadableEbook(Ebook):
    text: str


class EbookFormats(Ebook):
    text_available: bool
    pdf_available: bool


def pdf_mirror_url(url: str, ebook_id: int) -> str | None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"https", "http"} or parsed.netloc not in {"www.gutenberg.org", "gutenberg.org"}:
        return None
    path = re.fullmatch(
        rf"/(files|cache/epub)/{ebook_id}/([A-Za-z0-9][A-Za-z0-9._-]*[.][Pp][Dd][Ff])",
        parsed.path,
    )
    if not path:
        return None
    filename = path.group(2)
    if path.group(1) == "cache/epub":
        return f"{TEXT_MIRROR}/{ebook_id}/{filename}"
    digits = "/".join(str(ebook_id)[:-1]) or "0"
    return f"{MIRROR}/gutenberg/{digits}/{ebook_id}/{filename}"


def parse_record(content: bytes, ebook_id: int) -> tuple[Ebook | None, bool, str | None]:
    root = ElementTree.fromstring(content)
    record = root.find("pg:ebook", RDF)
    about = f"{{{RDF['rdf']}}}about"
    if record is None or record.get(about) != f"ebooks/{ebook_id}":
        raise ValueError("Unexpected ebook record")
    title = record.findtext("dc:title", default="", namespaces=RDF).strip()
    authors = record.findall("dc:creator/pg:agent/pg:name", RDF)
    languages = record.findall("dc:language/rdf:Description/rdf:value", RDF)
    book = Ebook(
        id=ebook_id,
        title=title,
        author="; ".join(author.text.strip() for author in authors if author.text) or "Unknown",
        language=",".join(language.text.strip() for language in languages if language.text),
    ) if title else None
    if record.findtext("dc:rights", default="", namespaces=RDF).strip().casefold() != "public domain in the usa.":
        return book, False, None
    text_available = False
    pdf_url = None
    for file in record.findall("dc:hasFormat/pg:file", RDF):
        mimes = {
            (value.text or "").partition(";")[0].strip().lower()
            for value in file.findall("dc:format/rdf:Description/rdf:value", RDF)
        }
        text_available = text_available or "text/plain" in mimes
        if pdf_url is None and "application/pdf" in mimes:
            pdf_url = pdf_mirror_url(file.get(about, ""), ebook_id)
    return book, text_available, pdf_url


def search_words(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(char for char in normalized if not unicodedata.combining(char))
    return re.findall(r"[^\W_]+", plain)


def read_catalog(body: bytes) -> dict[int, Ebook]:
    with gzip.GzipFile(fileobj=io.BytesIO(body)) as archive:
        data = archive.read(64 * 1024 * 1024 + 1)
    if len(data) > 64 * 1024 * 1024:
        raise ValueError("Ebook catalog is too large")
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    if not {"Text#", "Type", "Title", "Authors", "Language"}.issubset(rows.fieldnames or ()):
        raise ValueError("Unexpected ebook catalog format")
    books = {}
    for row in rows:
        if row["Type"] != "Text" or not row["Text#"].isdigit() or not row["Title"]:
            continue
        ebook_id = int(row["Text#"])
        books[ebook_id] = Ebook(
            id=ebook_id, title=row["Title"], author=row["Authors"], language=row["Language"]
        )
    return books


class EbookReader:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.catalog = {}
        self.index = []
        self.refresh_at = 0
        self.catalog_lock = asyncio.Lock()
        self.format_cache = OrderedDict()

    async def load_catalog(self):
        if time.monotonic() < self.refresh_at:
            return
        async with self.catalog_lock:
            if time.monotonic() < self.refresh_at:
                return
            try:
                response = await self.http.get(CATALOG_URL, timeout=35, follow_redirects=False)
                response.raise_for_status()
                self.catalog, self.index = await run_in_threadpool(self.build_index, response.content)
            except (httpx.HTTPError, OSError, ValueError, EOFError, csv.Error) as exc:
                if not self.catalog:
                    raise HTTPException(503, "The ebook catalog is temporarily unavailable.") from exc
                self.refresh_at = time.monotonic() + 300
            else:
                self.refresh_at = time.monotonic() + 86400

    @staticmethod
    def build_index(content):
        catalog = read_catalog(content)
        if not catalog:
            raise ValueError("Empty ebook catalog")
        index = []
        for book in catalog.values():
            title_words = search_words(book.title)
            index.append((book, title_words, set(title_words), set(search_words(book.author))))
        return catalog, index

    async def search(self, title: str, author: str) -> list[Ebook]:
        title_words = search_words(title)
        author_terms = set(search_words(author))
        if sum(map(len, title_words)) + sum(map(len, author_terms)) < 2:
            raise HTTPException(422, "Enter at least two letters or numbers in the title or author.")
        await self.load_catalog()
        title_terms = set(title_words)
        matches = [
            (words != title_words if title_words else False, len(words), book.title.casefold(), book.id)
            for book, words, titles, authors in self.index
            if title_terms <= titles and author_terms <= authors
        ]
        return [self.catalog[match[-1]] for match in sorted(matches)[:30]]

    async def get_book(self, ebook_id: int) -> Ebook:
        book = self.catalog.get(ebook_id)
        if book:
            return book
        book, _, _ = await self.get_record(ebook_id)
        if book:
            return book
        await self.load_catalog()
        if ebook_id not in self.catalog:
            raise HTTPException(404, "This ebook could not be found.")
        return self.catalog[ebook_id]

    async def get_record(self, ebook_id: int) -> tuple[Ebook | None, bool, str | None]:
        cached = self.format_cache.get(ebook_id)
        if cached and time.monotonic() < cached[0]:
            self.format_cache.move_to_end(ebook_id)
            return cached[1]
        url = f"{TEXT_MIRROR}/{ebook_id}/pg{ebook_id}.rdf"
        try:
            source = await self.http.get(url, timeout=12, follow_redirects=False)
            if source.status_code == 404:
                return None, False, None
            source.raise_for_status()
            record = parse_record(source.content, ebook_id)
        except (httpx.HTTPError, ValueError, ElementTree.ParseError) as exc:
            raise HTTPException(503, "Folio could not verify the ebook's availability. Try again.") from exc
        self.format_cache[ebook_id] = time.monotonic() + 300, record
        self.format_cache.move_to_end(ebook_id)
        if len(self.format_cache) > 256:
            self.format_cache.popitem(last=False)
        return record

    async def formats(self, ebook_id: int) -> EbookFormats:
        book = await self.get_book(ebook_id)
        _, text_available, pdf_url = await self.get_record(ebook_id)
        return EbookFormats(**book.model_dump(), text_available=text_available, pdf_available=bool(pdf_url))

    async def fetch_file(self, url: str, mime: str, limit: int) -> bytes:
        try:
            body = bytearray()
            async with self.http.stream("GET", url, timeout=25, follow_redirects=False) as source:
                if source.status_code == 404:
                    raise HTTPException(404, "This file is currently unavailable from the ebook mirror.")
                source.raise_for_status()
                media_type = source.headers.get("content-type", "").partition(";")[0].strip().lower()
                if media_type != mime:
                    raise HTTPException(502, "The ebook mirror returned an unexpected file type.")
                async for chunk in source.aiter_bytes():
                    if len(body) + len(chunk) > limit:
                        raise HTTPException(413, "This ebook exceeds Folio's reader size limit.")
                    body.extend(chunk)
        except httpx.HTTPError as exc:
            raise HTTPException(503, "The ebook file is temporarily unavailable.") from exc
        return bytes(body)

    async def read(self, ebook_id: int) -> ReadableEbook:
        book = await self.get_book(ebook_id)
        _, text_available, _ = await self.get_record(ebook_id)
        if not text_available:
            raise HTTPException(404, "An eligible plain-text edition is unavailable for this book.")
        body = await self.fetch_file(f"{TEXT_MIRROR}/{ebook_id}/pg{ebook_id}.txt", "text/plain", MAX_TEXT_BYTES)
        try:
            text = body.decode("utf-8-sig")
        except UnicodeError as exc:
            raise HTTPException(502, "The ebook text could not be decoded.") from exc
        if not text.strip():
            raise HTTPException(502, "The ebook mirror returned an empty file.")
        return ReadableEbook(**book.model_dump(), text=text)

    async def read_pdf(self, ebook_id: int) -> bytes:
        await self.get_book(ebook_id)
        _, _, url = await self.get_record(ebook_id)
        if not url:
            raise HTTPException(404, "A verified free PDF is unavailable for this edition.")
        body = await self.fetch_file(url, "application/pdf", MAX_PDF_BYTES)
        if not body.startswith(b"%PDF-") or not body.rstrip().endswith(b"%%EOF"):
            raise HTTPException(502, "The ebook mirror did not return a complete PDF.")
        return body


@router.get("/search", response_model=list[Ebook])
async def search_ebooks(request: Request, title: str = Query("", max_length=160),
                        author: str = Query("", max_length=160)):
    return await request.app.state.ebook_reader.search(title, author)


@router.get("/books/{ebook_id}", response_model=ReadableEbook)
async def open_ebook(request: Request, ebook_id: int = Path(ge=1, le=9999999)):
    return await request.app.state.ebook_reader.read(ebook_id)


@router.get("/books/{ebook_id}/formats", response_model=EbookFormats)
async def ebook_formats(request: Request, ebook_id: int = Path(ge=1, le=9999999)):
    return await request.app.state.ebook_reader.formats(ebook_id)


@router.get("/books/{ebook_id}/pdf", response_class=Response, responses={200: {"content": {"application/pdf": {}}}})
async def open_pdf(request: Request, ebook_id: int = Path(ge=1, le=9999999)):
    body = await request.app.state.ebook_reader.read_pdf(ebook_id)
    return Response(body, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="gutenberg-{ebook_id}.pdf"',
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
    })

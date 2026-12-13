"""Open Library catalog search and edition metadata."""

import asyncio
import re
import time
from collections import OrderedDict

import httpx

from app.models.schemas import DiscoveryResults, DiscoveryWorkDetails, OpenLibraryEdition, OpenLibraryWork

BASE_URL = "https://openlibrary.org"
PAGE_SIZE = 12
SEARCH_FIELDS = "key,title,author_name,first_publish_year,cover_i,edition_count"


class DiscoveryUnavailable(Exception):
    pass


class DiscoveryNotFound(Exception):
    pass


def normalize_isbn(value: str) -> str:
    isbn = re.sub(r"[-\s]", "", value).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]", isbn):
        digits = [10 if char == "X" else int(char) for char in isbn]
        if sum(digit * (10 - index) for index, digit in enumerate(digits)) % 11 == 0:
            return isbn
    if re.fullmatch(r"97[89][0-9]{10}", isbn):
        if sum(int(char) * (1 if index % 2 == 0 else 3) for index, char in enumerate(isbn)) % 10 == 0:
            return isbn
    raise ValueError("Enter a valid ISBN-10 or ISBN-13.")


def _record_id(value: object, suffix: str) -> str | None:
    prefix = "/works/" if suffix == "W" else "/books/"
    identifier = value.removeprefix(prefix) if isinstance(value, str) else ""
    return identifier if re.fullmatch(rf"OL[0-9]+{suffix}", identifier) else None


def _work(record: dict) -> OpenLibraryWork | None:
    work_id = _record_id(record.get("key"), "W")
    if not work_id or not record.get("title"):
        return None
    cover = record.get("cover_i")
    return OpenLibraryWork(
        id=work_id,
        title=record["title"],
        authors=record.get("author_name") or [],
        first_publish_year=record.get("first_publish_year"),
        edition_count=record.get("edition_count"),
        cover_image=f"https://covers.openlibrary.org/b/id/{cover}-M.jpg?default=false" if cover else None,
        source_url=f"{BASE_URL}/works/{work_id}",
    )


def _edition(record: dict) -> OpenLibraryEdition | None:
    edition_id = _record_id(record.get("key"), "M")
    if not edition_id or not record.get("title"):
        return None
    physical_format = record.get("physical_format")
    return OpenLibraryEdition(
        id=edition_id,
        title=record["title"],
        page_count=edition_page_count(record.get("number_of_pages"), physical_format),
        physical_format=physical_format if isinstance(physical_format, str) else None,
        languages=[
            code for item in (record.get("languages") or [])
            if isinstance(item, dict) and isinstance(item.get("key"), str)
            and re.fullmatch(r"[a-z]{2,3}", code := item["key"].removeprefix("/languages/"))
        ],
        publish_date=record.get("publish_date"),
        isbn_10=record.get("isbn_10") or [],
        isbn_13=record.get("isbn_13") or [],
        source_url=f"{BASE_URL}/books/{edition_id}",
    )


def edition_page_count(pages: object, physical_format: str | None) -> int | None:
    """Keep written-edition lengths, including legacy records when they are unambiguous."""
    media = physical_format.strip() if isinstance(physical_format, str) else ""
    if not isinstance(pages, int) or isinstance(pages, bool) or pages < 1:
        return None
    if re.search(r"\b(?:audio(?:\s*book)?|cd(?:-rom)?|mp3|cassette)\b", media, re.I):
        return None
    if pages == 1 and not media:
        return None
    return pages


class OpenLibrary:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.cache = OrderedDict()
        self.lock = asyncio.Lock()
        self.next_request = 0.0

    async def _get(self, path: str, **params) -> dict:
        cache_key = path, tuple(sorted(params.items()))
        try:
            await asyncio.wait_for(self.lock.acquire(), timeout=10)
        except asyncio.TimeoutError as exc:
            raise DiscoveryUnavailable("Open Library search is busy. Please try again.") from exc
        try:
            cached = self.cache.get(cache_key)
            if cached and time.monotonic() < cached[0]:
                self.cache.move_to_end(cache_key)
                return cached[1]
            await asyncio.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + 1.05
            response = await self.http.get(path, params=params)
            if response.status_code == 404:
                raise DiscoveryNotFound("This Open Library record could not be found.")
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Unexpected Open Library response")
            self.cache[cache_key] = time.monotonic() + 300, payload
            self.cache.move_to_end(cache_key)
            if len(self.cache) > 256:
                self.cache.popitem(last=False)
            return payload
        except (httpx.HTTPError, ValueError) as exc:
            raise DiscoveryUnavailable("Open Library is temporarily unavailable. Please try again.") from exc
        finally:
            self.lock.release()

    async def search(self, query: str, field: str, page: int) -> DiscoveryResults:
        if field == "isbn":
            isbn = normalize_isbn(query)
            try:
                record = await self._get(f"/isbn/{isbn}.json")
            except DiscoveryNotFound:
                return DiscoveryResults(works=[], page=1, has_next=False)
            edition = _edition(record)
            works = []
            for reference in record.get("works", [])[:3]:
                work_id = _record_id(reference.get("key"), "W")
                if work_id:
                    work = await self._find_work(work_id)
                    work.matched_edition_id = edition.id if edition else None
                    works.append(work)
            return DiscoveryResults(works=works, page=1, has_next=False)

        if field in {"title", "author"}:
            search = {field: query}
        else:
            # Escape Lucene special characters for literal text lookups.
            escaped = re.sub(r'([+\-!(){}\[\]^"~*?:\\/&|])', r"\\\1", query)
            search = {"q": f'subject:"{escaped}"' if field == "subject" else escaped}
        payload = await self._get("/search.json", **search, page=page, limit=PAGE_SIZE, fields=SEARCH_FIELDS)
        works = [work for record in payload.get("docs", []) if (work := _work(record))]
        total = payload.get("numFound", payload.get("num_found", 0))
        return DiscoveryResults(works=works, page=page, has_next=page * PAGE_SIZE < total)

    async def _find_work(self, work_id: str) -> OpenLibraryWork:
        matches = await self._get("/search.json", q=f'key:"/works/{work_id}"', limit=1, fields=SEARCH_FIELDS)
        for record in matches.get("docs", []):
            work = _work(record)
            if work and work.id == work_id:
                return work
        record = await self._get(f"/works/{work_id}.json")
        work = _work(record)
        if work and work.id == work_id:
            return work
        raise DiscoveryNotFound("This Open Library work could not be found.")

    async def details(self, work_id: str, edition_id: str | None = None) -> DiscoveryWorkDetails:
        work = await self._find_work(work_id)
        record = await self._get(f"/works/{work_id}.json")
        description = record.get("description")
        if isinstance(description, dict):
            description = description.get("value")
        editions = await self.list_editions(work_id)
        if edition_id:
            matched = await self.get_edition(work_id, edition_id)
            work.matched_edition_id = matched.id
            editions = [matched, *(edition for edition in editions if edition.id != matched.id)]
        return DiscoveryWorkDetails(
            work=work, description=description.strip() if isinstance(description, str) else None, editions=editions
        )

    async def list_editions(self, work_id: str) -> list[OpenLibraryEdition]:
        payload = await self._get(f"/works/{work_id}/editions.json", limit=8)
        return [edition for entry in payload.get("entries", []) if (edition := _edition(entry))]

    async def get_edition(self, work_id: str, edition_id: str) -> OpenLibraryEdition:
        record = await self._get(f"/books/{edition_id}.json")
        edition = _edition(record)
        works = {_record_id(reference.get("key"), "W") for reference in record.get("works", [])}
        if not edition or edition.id != edition_id or work_id not in works:
            raise DiscoveryNotFound("This edition could not be verified for the selected work.")
        return edition

    async def import_record(self, work_id: str, edition_id: str) -> dict:
        edition = await self.get_edition(work_id, edition_id)
        work = await self._find_work(work_id)
        record = await self._get(f"/works/{work_id}.json")
        description = record.get("description")
        if isinstance(description, dict):
            description = description.get("value")
        return {
            "title": edition.title,
            "author": ", ".join(work.authors) or "Unknown",
            "description": description.strip() if isinstance(description, str) else None,
            "book_url": edition.source_url,
            "cover_image": work.cover_image,
            "open_library_work": work.model_dump(exclude={"matched_edition_id"}),
            "open_library_edition": edition.model_dump(),
        }

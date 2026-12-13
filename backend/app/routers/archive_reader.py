"""Find Internet Archive editions and open explicitly unrestricted PDFs."""

import re
from urllib.parse import quote, urljoin, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from app.routers.reader import search_words

ARCHIVE = "https://archive.org"
IDENTIFIER = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$"
MAX_PDF_SIZE = 64 * 1024 * 1024
PDF_FORMATS = ("Text PDF", "PDF", "Image Container PDF", "Grayscale PDF")
RESTRICTED_COLLECTIONS = {"inlibrary", "printdisabled", "lendinglibrary", "browserlending"}
RESTRICTED_FLAGS = {"access-restricted-item", "is_dark", "restricted", "private", "noindex"}

router = APIRouter(prefix="/api/reader/archive", tags=["Reader"])


class ArchiveEdition(BaseModel):
    id: str
    title: str
    author: str
    year: str


class ArchiveAvailability(ArchiveEdition):
    pdf_available: bool
    rights_label: str = ""


def values(value) -> list[str]:
    if isinstance(value, list):
        return [str(entry) for entry in value if isinstance(entry, (str, int))]
    return [str(value)] if isinstance(value, (str, int)) else []


def edition_from(record: dict) -> ArchiveEdition | None:
    identifier = record.get("identifier", "")
    titles = values(record.get("title"))
    if not isinstance(identifier, str) or not re.fullmatch(IDENTIFIER, identifier) or not titles:
        return None
    dates = values(record.get("year") or record.get("date"))
    return ArchiveEdition(
        id=identifier, title=titles[0], author="; ".join(values(record.get("creator"))),
        year=dates[0][:4] if dates else "",
    )


def flagged(record: dict, names: set[str]) -> bool:
    return any(
        value.strip().lower() not in {"", "false", "0", "no"}
        for name in names
        for value in values(record.get(name))
    )


def open_rights(metadata: dict) -> str:
    statuses = {value.strip().upper() for value in values(metadata.get("possible-copyright-status"))}
    if statuses and statuses != {"NOT_IN_COPYRIGHT"}:
        return ""
    for url in values(metadata.get("licenseurl")):
        parsed = urlsplit(url)
        if parsed.scheme not in {"https", "http"} or parsed.netloc.lower() not in {
            "creativecommons.org", "www.creativecommons.org"
        }:
            continue
        if re.fullmatch(r"/publicdomain/(mark|zero)/1\.0/?", parsed.path):
            return "Public domain or CC0"
        license_type = re.fullmatch(r"/licenses/(by|by-sa)/[1-4]\.0/?", parsed.path)
        if license_type:
            return "Creative Commons " + license_type.group(1).upper()
    return "Marked out of copyright" if statuses else ""


def eligible_pdf(payload: dict) -> tuple[str, str]:
    item = payload.get("metadata", {})
    collections = {value.casefold() for value in values(item.get("collection"))}
    if (flagged(payload, RESTRICTED_FLAGS) or flagged(item, RESTRICTED_FLAGS)
            or collections & RESTRICTED_COLLECTIONS or item.get("mediatype") != "texts"):
        return "", ""
    rights = open_rights(item)
    if not rights:
        return "", ""
    candidates = []
    for file in payload.get("files", []):
        if not isinstance(file, dict):
            continue
        name = file.get("name", "")
        mime = file.get("format")
        size = str(file.get("size", ""))
        if (not isinstance(name, str) or not re.fullmatch(r"[^/\\\x00-\x1f]+\.pdf", name, flags=re.I)
                or re.search(r"encrypted|(?:^|[_. -])(?:preview|sample|lcp)(?:[_. -]|$)", name, re.I)
                or mime not in PDF_FORMATS or flagged(file, RESTRICTED_FLAGS)
                or not size.isascii() or not size.isdigit() or not 0 < int(size) <= MAX_PDF_SIZE):
            continue
        candidates.append((PDF_FORMATS.index(mime), int(size), name))
    return (rights, min(candidates)[-1]) if candidates else ("", "")


def archive_download_host(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme == "https" and bool(re.fullmatch(
        r"(?:archive\.org|(?:ia|dn)[0-9]+(?:\.[a-z0-9-]+)*\.archive\.org)", parsed.netloc, re.I
    ))


def archive_query(title: str, author: str) -> str:
    # Escape by construction: only Unicode word tokens enter the field clauses.
    clauses = []
    for field, term in (("title", title), ("creator", author)):
        words = search_words(term)
        if words:
            quoted = " AND ".join(f'"{word}"' for word in words)
            clauses.append(f"{field}:({quoted})")
    if not clauses:
        raise HTTPException(422, "Enter a title or an author to search Internet Archive.")
    formats = " OR ".join(f'"{name}"' for name in PDF_FORMATS)
    return " AND ".join(["mediatype:texts", *clauses, f"format:({formats})", "NOT access-restricted-item:true"])


class InternetArchive:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    async def search(self, title: str, author: str) -> list[ArchiveEdition]:
        query = archive_query(title, author)
        fields = ("identifier", "title", "creator", "year", "date")
        params = [
            ("q", query), ("output", "json"), ("rows", "30"), ("sort[]", "downloads desc"),
            *[("fl[]", field) for field in fields],
        ]
        try:
            response = await self.http.get(
                f"{ARCHIVE}/advancedsearch.php", params=params, timeout=12, follow_redirects=False
            )
            response.raise_for_status()
            docs = response.json()["response"]["docs"]
            return [edition for doc in docs if (edition := edition_from(doc))]
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise HTTPException(503, "Internet Archive search is temporarily unavailable.") from exc

    async def item(self, identifier: str) -> tuple[ArchiveAvailability, str]:
        try:
            response = await self.http.get(
                f"{ARCHIVE}/metadata/{identifier}", timeout=12, follow_redirects=False
            )
            if response.status_code == 404:
                raise HTTPException(404, "This Internet Archive edition could not be found.")
            response.raise_for_status()
            payload = response.json()
            edition = edition_from(payload.get("metadata", {}))
            if edition is None or edition.id != identifier:
                raise HTTPException(404, "This Internet Archive edition could not be found.")
            rights, filename = eligible_pdf(payload)
            return ArchiveAvailability(
                **edition.model_dump(), pdf_available=bool(filename), rights_label=rights
            ), filename
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(503, "Folio couldn’t verify this Internet Archive edition.") from exc

    async def read_pdf(self, identifier: str) -> bytes:
        _, filename = await self.item(identifier)
        if not filename:
            raise HTTPException(404, "Folio couldn’t verify an unrestricted PDF for this edition.")
        url = f"{ARCHIVE}/download/{identifier}/{quote(filename, safe='')}"
        try:
            for _ in range(4):
                if not archive_download_host(url):
                    break
                async with self.http.stream("GET", url, timeout=30, follow_redirects=False) as source:
                    if source.is_redirect:
                        url = urljoin(url, source.headers["Location"])
                        continue
                    if source.status_code in {401, 403, 404, 451}:
                        raise HTTPException(404, "Internet Archive does not provide a public download for this file.")
                    source.raise_for_status()
                    media_type = source.headers.get("content-type", "").partition(";")[0].strip().lower()
                    if media_type not in {"application/pdf", "application/octet-stream"}:
                        raise HTTPException(502, "Internet Archive did not return a PDF.")
                    body = bytearray()
                    async for chunk in source.aiter_bytes():
                        if len(body) + len(chunk) > MAX_PDF_SIZE:
                            raise HTTPException(413, "This PDF exceeds Folio’s reader size limit.")
                        body.extend(chunk)
                    if body.startswith(b"%PDF-") and body.rstrip().endswith(b"%%EOF"):
                        return bytes(body)
                    break
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise HTTPException(503, "The Internet Archive PDF is temporarily unavailable.") from exc
        raise HTTPException(502, "Folio couldn’t retrieve a complete Internet Archive PDF.")


@router.get("/search", response_model=list[ArchiveEdition])
async def search(request: Request, title: str = Query("", max_length=160),
                 author: str = Query("", max_length=160)):
    return await request.app.state.internet_archive.search(title, author)


@router.get("/items/{identifier}", response_model=ArchiveAvailability)
async def item(request: Request, identifier: str = Path(pattern=IDENTIFIER)):
    edition, _ = await request.app.state.internet_archive.item(identifier)
    return edition


@router.get("/items/{identifier}/pdf", response_class=Response, responses={200: {"content": {"application/pdf": {}}}})
async def pdf(request: Request, identifier: str = Path(pattern=IDENTIFIER)):
    body = await request.app.state.internet_archive.read_pdf(identifier)
    return Response(body, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="{identifier}.pdf"',
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
    })

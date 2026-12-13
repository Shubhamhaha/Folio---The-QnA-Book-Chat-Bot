import unittest

import httpx
from fastapi import HTTPException

from app.routers.archive_reader import InternetArchive, eligible_pdf


BOOK_ID = "prideprejudice00aust"
BOOK = {
    "identifier": BOOK_ID,
    "title": "Pride and prejudice",
    "creator": ["Austen, Jane"],
    "mediatype": "texts",
    "possible-copyright-status": "NOT_IN_COPYRIGHT",
}
PDF_FILE = {"name": "Pride and Prejudice.pdf", "format": "Text PDF", "size": "25"}
PDF = b"%PDF-1.4\nsample\n%%EOF\n"


class ArchiveReaderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.record = {"metadata": dict(BOOK), "files": [dict(PDF_FILE)]}
        self.redirect = "https://dn790002.ca.archive.org/scan.pdf"

        def respond(request):
            self.requests.append(request.url)
            if request.url.path == "/advancedsearch.php":
                return httpx.Response(200, json={"response": {"docs": [BOOK]}})
            if request.url.path == f"/metadata/{BOOK_ID}":
                return httpx.Response(200, json=self.record)
            if request.url.path.startswith("/download/"):
                return httpx.Response(302, headers={"Location": self.redirect})
            if request.url.host == "dn790002.ca.archive.org":
                return httpx.Response(200, content=PDF, headers={"Content-Type": "application/pdf"})
            return httpx.Response(404)

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.addAsyncCleanup(client.aclose)
        self.archive = InternetArchive(client)

    async def test_search_uses_title_and_creator(self):
        results = await self.archive.search("Pride and Prejudice", "Jane Austen")
        self.assertEqual([book.id for book in results], [BOOK_ID])
        query = self.requests[0].params["q"]
        self.assertIn('title:("pride" AND "and" AND "prejudice")', query)
        self.assertIn('creator:("jane" AND "austen")', query)

    async def test_available_pdf_follows_archive_storage_redirect(self):
        edition, _ = await self.archive.item(BOOK_ID)
        self.assertTrue(edition.pdf_available)
        self.assertEqual(await self.archive.read_pdf(BOOK_ID), PDF)
        self.assertEqual(self.requests[-1].host, "dn790002.ca.archive.org")

    async def test_borrow_only_items_never_request_the_file(self):
        self.record["metadata"]["access-restricted-item"] = True
        edition, _ = await self.archive.item(BOOK_ID)
        self.assertFalse(edition.pdf_available)
        with self.assertRaises(HTTPException) as call:
            await self.archive.read_pdf(BOOK_ID)
        self.assertEqual(call.exception.status_code, 404)
        self.assertTrue(all(url.path.startswith("/metadata/") for url in self.requests))

    async def test_private_and_encrypted_files_stay_unavailable(self):
        self.record["files"] = [
            {**PDF_FILE, "private": "true"}, {**PDF_FILE, "name": "book_encrypted.pdf"},
        ]
        self.assertEqual(eligible_pdf(self.record), ("", ""))

    async def test_public_file_without_recognized_rights_stays_source_only(self):
        self.record["metadata"].pop("possible-copyright-status")
        edition, _ = await self.archive.item(BOOK_ID)
        self.assertFalse(edition.pdf_available)

    async def test_redirect_to_unrelated_domain_is_not_fetched(self):
        self.redirect = "https://example.invalid/file.pdf"
        with self.assertRaises(HTTPException) as call:
            await self.archive.read_pdf(BOOK_ID)
        self.assertEqual(call.exception.status_code, 502)
        self.assertTrue(all(url.host == "archive.org" for url in self.requests))

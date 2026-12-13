import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.services.open_library import DiscoveryNotFound, DiscoveryUnavailable, OpenLibrary, edition_page_count, normalize_isbn


WORK = {"key": "/works/OL12W", "title": "The Example", "author_name": ["Example Author"], "edition_count": 2}
EDITION = {
    "key": "/books/OL13M",
    "title": "The Example",
    "number_of_pages": 208,
    "isbn_13": ["9780140328721"],
    "works": [{"key": "/works/OL12W"}],
}


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_normalizes_and_checks_isbn(self):
        self.assertEqual(normalize_isbn("978-0-140-32872-1"), "9780140328721")
        self.assertEqual(normalize_isbn("080442957x"), "080442957X")
        with self.assertRaises(ValueError):
            normalize_isbn("978-0-140-32872-2")

    def test_audio_and_ambiguous_one_page_entries_have_no_written_length(self):
        self.assertIsNone(edition_page_count(1, "audio cd"))
        self.assertIsNone(edition_page_count(160, "Audiobook"))
        self.assertIsNone(edition_page_count(1, None))
        self.assertEqual(edition_page_count(208, "Paperback"), 208)

    async def test_paginates_and_reuses_cached_search(self):
        def respond(request):
            self.assertEqual(request.url.path, "/search.json")
            self.assertEqual(request.url.params["title"], "The Example")
            self.assertEqual(request.url.params["page"], "2")
            return httpx.Response(200, json={"numFound": 25, "docs": [WORK]})

        async with httpx.AsyncClient(base_url="https://openlibrary.org", transport=httpx.MockTransport(respond)) as http:
            service = OpenLibrary(http)
            with patch.object(http, "get", wraps=http.get) as get:
                first = await service.search("The Example", "title", 2)
                second = await service.search("The Example", "title", 2)
            self.assertEqual(first, second)
            self.assertTrue(first.has_next)
            self.assertEqual(first.works[0].id, "OL12W")
            self.assertEqual(get.call_count, 1)

    async def test_isbn_matches_an_edition_and_keeps_metadata_separate(self):
        async with httpx.AsyncClient(base_url="https://openlibrary.org") as http:
            service = OpenLibrary(http)
            payloads = [EDITION, {"docs": [WORK]}, {"docs": [WORK]},
                        {"description": {"value": "Work description."}}, {"entries": []}, EDITION]
            with patch.object(service, "_get", AsyncMock(side_effect=payloads)) as get:
                result = await service.search("978-0-140-32872-1", "isbn", 1)
                detail = await service.details(result.works[0].id, result.works[0].matched_edition_id)
            self.assertEqual(get.call_args_list[0].args, ("/isbn/9780140328721.json",))
            self.assertEqual(detail.work.id, "OL12W")
            self.assertEqual(detail.work.matched_edition_id, "OL13M")
            self.assertEqual(detail.description, "Work description.")
            self.assertEqual(detail.editions[0].page_count, 208)
            self.assertEqual(detail.editions[0].isbn_13, ["9780140328721"])

    async def test_rejects_an_edition_for_a_different_work(self):
        async with httpx.AsyncClient(base_url="https://openlibrary.org") as http:
            service = OpenLibrary(http)
            with patch.object(service, "_get", AsyncMock(return_value=EDITION)):
                with self.assertRaises(DiscoveryNotFound):
                    await service.get_edition("OL14W", "OL13M")

    async def test_external_rate_limits_become_a_recoverable_error(self):
        transport = httpx.MockTransport(lambda _: httpx.Response(429))
        async with httpx.AsyncClient(base_url="https://openlibrary.org", transport=transport) as http:
            with self.assertRaises(DiscoveryUnavailable):
                await OpenLibrary(http).search("example", "all", 1)

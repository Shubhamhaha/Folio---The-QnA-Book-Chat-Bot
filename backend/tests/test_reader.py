import gzip
import unittest

import httpx
from fastapi import HTTPException

from app.routers.reader import CATALOG_URL, EbookReader, MIRROR, TEXT_MIRROR

CATALOG = gzip.compress(
    "Text#,Type,Title,Authors,Language\n"
    '1,Text,Pride and Prejudice,"Austen, Jane",en\n'
    '2,Text,Pride and Prejudice,"Different, Author",en\n'
    '3,Text,Persuasion,"Austen, Jane",en\n'.encode()
)
RECORD_URL = f"{TEXT_MIRROR}/1/pg1.rdf"
PDF_URL = f"{MIRROR}/gutenberg/0/1/1-pdf.pdf"
PDF = b"%PDF-1.4\nexample\n%%EOF\n"


def record(rights, pdf_url):
    return f"""
    <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
        xmlns:pg="http://www.gutenberg.org/2009/pgterms/" xmlns:dc="http://purl.org/dc/terms/">
      <pg:ebook rdf:about="ebooks/1">
        <dc:title>Pride and Prejudice</dc:title>
        <dc:creator><pg:agent><pg:name>Austen, Jane</pg:name></pg:agent></dc:creator>
        <dc:language><rdf:Description><rdf:value>en</rdf:value></rdf:Description></dc:language>
        <dc:rights>{rights}</dc:rights>
        <dc:hasFormat><pg:file>
          <dc:format><rdf:Description><rdf:value>text/plain; charset=utf-8</rdf:value></rdf:Description></dc:format>
        </pg:file></dc:hasFormat>
        <dc:hasFormat><pg:file rdf:about="{pdf_url}">
          <dc:format><rdf:Description><rdf:value>application/pdf</rdf:value></rdf:Description></dc:format>
        </pg:file></dc:hasFormat>
      </pg:ebook>
    </rdf:RDF>
    """


class ReaderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.rights = "Public domain in the USA."
        self.pdf_url = "https://www.gutenberg.org/files/1/1-pdf.pdf"
        self.pdf = PDF
        self.text = "Chapter I\r\n\r\nFull text and license."

        def respond(request):
            url = str(request.url.copy_with(query=None))
            self.requests.append(url)
            if url == CATALOG_URL:
                return httpx.Response(200, content=CATALOG)
            if url == RECORD_URL:
                return httpx.Response(200, text=record(self.rights, self.pdf_url))
            if url == f"{TEXT_MIRROR}/1/pg1.txt":
                return httpx.Response(200, text=self.text, headers={"content-type": "text/plain"})
            if url == PDF_URL:
                return httpx.Response(200, content=self.pdf, headers={"content-type": "application/pdf"})
            return httpx.Response(404)

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.addAsyncCleanup(client.aclose)
        self.reader = EbookReader(client)

    async def test_combines_title_and_author_and_caches_catalog(self):
        matches = await self.reader.search("Pride and Prejudice", "Jane Austén")
        self.assertEqual([book.id for book in matches], [1])
        self.assertEqual(len(await self.reader.search("Pride", "")), 2)
        self.assertEqual(self.requests.count(CATALOG_URL), 1)

    async def test_reads_source_text_including_license_from_mirror(self):
        book = await self.reader.read(1)
        self.assertEqual((book.title, book.author, book.language), ("Pride and Prejudice", "Austen, Jane", "en"))
        self.assertEqual(book.text, self.text)
        self.assertEqual(self.requests, [RECORD_URL, f"{TEXT_MIRROR}/1/pg1.txt"])

    async def test_unknown_rights_never_requests_the_files(self):
        self.rights = ""
        formats = await self.reader.formats(1)
        self.assertFalse(formats.text_available)
        self.assertFalse(formats.pdf_available)
        for read in (self.reader.read, self.reader.read_pdf):
            with self.assertRaises(HTTPException) as error:
                await read(1)
            self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(self.requests, [RECORD_URL])

    async def test_source_pdf_is_delivered_from_the_mirror(self):
        formats = await self.reader.formats(1)
        self.assertTrue(formats.pdf_available)
        self.assertEqual(await self.reader.read_pdf(1), PDF)
        self.assertEqual(self.requests, [RECORD_URL, PDF_URL])

    async def test_unrecognized_pdf_location_does_not_fetch_file(self):
        self.pdf_url = "https://example.org/files/1/1-pdf.pdf"
        self.assertFalse((await self.reader.formats(1)).pdf_available)
        self.assertEqual(self.requests, [RECORD_URL])

    async def test_truncated_pdf_is_rejected(self):
        self.pdf = b"%PDF-1.4\n"
        with self.assertRaises(HTTPException) as error:
            await self.reader.read_pdf(1)
        self.assertEqual(error.exception.status_code, 502)

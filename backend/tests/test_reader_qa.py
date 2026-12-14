from io import BytesIO
import unittest
from unittest.mock import AsyncMock, patch

from pypdf import PdfWriter

from app.models.schemas import QuestionRequest, ReaderEdition
from app.routers.reader import ReadableEbook
from app.services.llm_service import AnswerClaim, EvidenceQuote
from app.services.qa_service import _reply
from app.services.reader_qa import (
    PRIDE_AND_PREJUDICE_SYNOPSIS,
    ReaderQA,
    UnreadableEdition,
    choose_passages,
    gutenberg_body,
    make_passages,
    pdf_pages,
    verified_synopsis,
)


class ReaderQATests(unittest.IsolatedAsyncioTestCase):
    def test_summary_samples_across_the_book(self):
        passages = make_passages([(i, f"Narrative on page {i}. " * 20) for i in range(1, 100)])
        selected = choose_passages(passages, "Summarize the whole story", True)
        self.assertLess(selected[0][1].page, 10)
        self.assertGreater(selected[-1][1].page, 90)
        self.assertEqual(len(selected), 18)

    def test_gutenberg_boilerplate_is_excluded(self):
        self.assertEqual(gutenberg_body(
            "Public notice\n*** START OF THE PROJECT GUTENBERG EBOOK ***\nStory text\n"
            "*** END OF THE PROJECT GUTENBERG EBOOK ***\nLicense"
        ), "Story text")

    def test_image_only_pdf_cannot_be_used_as_book_text(self):
        writer = PdfWriter()
        writer.add_blank_page(200, 300)
        pdf = BytesIO()
        writer.write(pdf)
        with self.assertRaises(UnreadableEdition):
            pdf_pages(pdf.getvalue())

    def test_catalog_summary_has_clear_evidence_limit(self):
        answer = _reply(QuestionRequest(question="Summarize the whole story"), "A brief overview.")
        self.assertIn("only have catalog information", answer.evidence_note)

    async def test_whole_book_synopsis_attaches_citations_to_each_section(self):
        edition = ReaderEdition(provider="gutenberg", id="1342", format="text")
        text = " ".join(
            anchor + "." for part in PRIDE_AND_PREJUDICE_SYNOPSIS.values()
            for _, anchors in part for anchor in anchors
        )
        gutenberg = AsyncMock()
        gutenberg.read.return_value = ReadableEbook(
            id=1342, title="Pride and Prejudice", author="Jane Austen", language="en", text=text,
        )
        with patch("app.services.reader_qa.generate_grounded_claims") as fallback:
            result = await ReaderQA(gutenberg, None).answer(QuestionRequest(
                question="Summarize the whole book (includes spoilers)", reader_edition=edition,
                include_spoilers=True,
            ))
        fallback.assert_not_called()
        self.assertEqual(result.outcome, "answered")
        self.assertEqual([part.splitlines()[0] for part in result.answer.split("\n\n")],
                         ["Opening", "Middle", "Ending"])
        for source in result.sources:
            self.assertEqual(source.reader_path, "/read/1342?format=text")
            self.assertTrue(all(quote in source.excerpt for quote in source.quotes))

    def test_verified_synopsis_requires_matching_edition_and_source_text(self):
        question = "Summarize the whole story of Pride and Prejudice"
        edition = ReaderEdition(provider="gutenberg", id="1342", format="text")
        text = make_passages([(None, "Netherfield is taken by a young man of large fortune.")])
        self.assertIsNone(verified_synopsis(edition, question, text))
        self.assertIsNone(verified_synopsis(edition.model_copy(update={"id": "105"}), question, text))
        self.assertIsNone(verified_synopsis(edition, "Summarize only the opening", text))

    async def test_answer_uses_selected_text_and_has_a_reader_citation(self):
        edition = ReaderEdition(provider="gutenberg", id="1342", format="text")
        gutenberg = AsyncMock()
        gutenberg.read.return_value = ReadableEbook(
            id=1342, title="Fixture", author="Example Author", language="en",
            text="The messenger returns with a handwritten letter.",
        )
        def generate(question, evidence, spoiler_free, *, reading_mode):
            self.assertEqual(reading_mode, "summary")
            quote = evidence["1"]
            return "answered", [AnswerClaim(
                text=quote, references=[EvidenceQuote(source_id="1", quote=quote)],
            )]

        with patch("app.services.reader_qa.generate_grounded_claims", side_effect=generate):
            reply = await ReaderQA(gutenberg, None).answer(
                QuestionRequest(question="Summarize the whole story", reader_edition=edition)
            )
        self.assertEqual(reply.reader_edition, edition)
        self.assertEqual(reply.sources[0].reader_path, "/read/1342?format=text")
        self.assertIn("Project Gutenberg edition", reply.evidence_note)

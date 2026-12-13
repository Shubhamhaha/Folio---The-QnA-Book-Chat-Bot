from io import BytesIO
import unittest
from unittest.mock import AsyncMock, patch

from pypdf import PdfWriter

from app.models.schemas import QuestionRequest, ReaderEdition
from app.routers.reader import ReadableEbook
from app.services.llm_service import AnswerClaim, EvidenceQuote
from app.services.qa_service import _reply
from app.services.reader_qa import ReaderQA, UnreadableEdition, choose_passages, gutenberg_body, make_passages, pdf_pages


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

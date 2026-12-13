import json
import unittest
from unittest.mock import AsyncMock, patch

from app.models.schemas import QuestionRequest
from app.services.llm_service import clear_ai_cache, generate_grounded_claims
from app.services.qa_service import _explicit_books, _make_evidence, answer_question


BOOK = {"id": "book1", "title": "Stone Lanterns", "author": "Unknown", "rating": 2}


class CatalogRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_rating_uses_only_that_book(self):
        with patch("app.services.qa_service.get_book_by_id", AsyncMock(return_value=BOOK)):
            with patch("app.services.qa_service.get_top_rated_books", AsyncMock()) as ranked:
                reply = await answer_question(QuestionRequest(question="What is the rating of this book?", book_id="book1"))
        ranked.assert_not_awaited()
        self.assertEqual(reply.answer, "Stone Lanterns — 2/5 [1]")
        self.assertEqual([source.book_id for source in reply.sources], ["book1"])

    async def test_followup_without_context_requests_clarification(self):
        with patch("app.services.qa_service.search_qa_books", AsyncMock(return_value=[])):
            with patch("app.services.qa_service.search_similar_chunks") as vector:
                reply = await answer_question(QuestionRequest(question="What about the second one?"))
        vector.assert_not_called()
        self.assertEqual(reply.outcome, "clarification_needed")
        self.assertEqual(reply.sources, [])

    async def test_exact_edition_page_lookup(self):
        book = {**BOOK, "open_library_edition": {"page_count": 141}}
        with patch("app.services.qa_service.get_book_by_id", AsyncMock(return_value=book)):
            reply = await answer_question(QuestionRequest(question="How many pages is this book?", book_id="book1"))
        self.assertEqual(reply.answer, "Stone Lanterns — 141 pages [1]")

    async def test_page_constraint_uses_only_known_eligible_counts(self):
        candidates = [
            {**BOOK, "open_library_edition": {"page_count": 200}},
            {**BOOK, "id": "book2", "title": "The Limit", "open_library_edition": {"page_count": 300}},
            {**BOOK, "id": "book3", "title": "Unknown Length"},
        ]
        with patch("app.services.qa_service.search_qa_books", AsyncMock(return_value=[])):
            with patch("app.services.qa_service.get_genres", AsyncMock(return_value=["Mystery"])):
                with patch("app.services.qa_service.get_books_up_to_pages", AsyncMock(return_value=candidates)) as query:
                    reply = await answer_question(QuestionRequest(question="Find a mystery under 300 pages"))
        query.assert_awaited_once_with(299, "Mystery")
        self.assertEqual([source.book_id for source in reply.sources], ["book1"])

    async def test_unscoped_length_question_disambiguates_editions(self):
        editions = [
            {**BOOK, "id": "a", "open_library_edition": {"id": "OL1M", "page_count": 141}},
            {**BOOK, "id": "b", "open_library_edition": {"id": "OL2M", "page_count": 171}},
        ]
        with patch("app.services.qa_service.search_qa_books", AsyncMock(return_value=editions)):
            reply = await answer_question(QuestionRequest(question="How many pages is Stone Lanterns?"))
        self.assertEqual(reply.outcome, "clarification_needed")
        self.assertEqual([source.book_id for source in reply.sources], ["a", "b"])

    def test_quoted_short_title_and_longest_overlapping_title(self):
        short_title = {"id": "book2", "title": "It"}
        shorter_title = {"id": "book3", "title": "Lanterns"}
        matches = _explicit_books('Compare "It" with Stone Lanterns.', [shorter_title, BOOK, short_title])
        self.assertEqual(matches, [short_title, BOOK])

    def test_prevents_legacy_ai_summary_from_becoming_evidence(self):
        book = {**BOOK, "description": "A collection of poems.", "ai_insights": {"summary": "Unverified plot."}}
        retrieved = {"book1": {"text": "Summary: Unverified plot.", "score": 0.99}}
        source = _make_evidence([book], retrieved)[0]
        self.assertIn("A collection of poems.", source.excerpt)
        self.assertNotIn("Unverified", source.excerpt)
        self.assertIsNone(source.relevance_score)


class GroundingTests(unittest.TestCase):
    def setUp(self):
        clear_ai_cache()
        self.addCleanup(clear_ai_cache)

    def test_excludes_invented_quote_unknown_id_and_unsupported_number(self):
        claimed = {
            "claims": [
                {"text": "It follows Nila.", "references": [{"source_id": "1", "quote": "follows Nila"}]},
                {"text": "It is set in Paris.", "references": [{"source_id": "1", "quote": "set in Paris"}]},
                {"text": "It follows Nila.", "references": [{"source_id": "2", "quote": "follows Nila"}]},
                {"text": "It has 200 pages.", "references": [{"source_id": "1", "quote": "follows Nila"}]},
            ]
        }
        with patch("app.services.llm_service._invoke_llm", return_value=json.dumps(claimed)):
            outcome, claims = generate_grounded_claims("What is this about?", {"1": "The book follows Nila."})
        self.assertEqual(outcome, "answered")
        self.assertEqual([claim.text for claim in claims], ["It follows Nila."])

    def test_invalid_output_abstains(self):
        with patch("app.services.llm_service._invoke_llm", return_value="I made up an answer."):
            self.assertEqual(generate_grounded_claims("What happens?", {"1": "A text."}), ("insufficient_evidence", []))

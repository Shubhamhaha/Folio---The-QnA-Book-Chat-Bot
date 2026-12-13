import unittest
from unittest.mock import patch

import httpx

from app.models.schemas import QuestionRequest
from app.services.llm_service import AnswerClaim, EvidenceQuote
from app.services.wikipedia_qa import API, WikipediaQA, search_terms


class WikipediaQATests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.pages = [
            {"pageid": 8, "index": 3, "title": "Other Romanticism", "extract": "A later movement."},
            {"pageid": 62, "index": 2, "title": "Romanticism (disambiguation)",
             "pageprops": {"disambiguation": ""}, "extract": "Romanticism may refer to various concepts."},
            {"pageid": 11, "index": 1, "title": "Romanticism", "extract": "Romanticism was an artistic movement."},
        ]

        def respond(request):
            self.requests.append(request)
            self.assertEqual(str(request.url.copy_with(query=None)), API)
            return httpx.Response(200, json={"query": {"pages": self.pages}})

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.addAsyncCleanup(client.aclose)
        self.wiki = WikipediaQA(client, None, None)

    def test_search_terms_use_the_named_topic_or_scoped_work(self):
        self.assertEqual(search_terms("What is literary Romanticism?"), "literary Romanticism")
        self.assertEqual(search_terms("Who was the author of this novel?", "Pride and Prejudice", "Jane Austen"), "Jane Austen")
        self.assertEqual(search_terms("What was the historical context of this book?", "Pride and Prejudice"), "Pride and Prejudice")

    async def test_lookup_preserves_search_rank_omits_disambiguation_and_caches(self):
        pages = await self.wiki.lookup("Romanticism")
        self.assertEqual([page["pageid"] for page in pages], [11, 8])
        await self.wiki.lookup("Romanticism")
        self.assertEqual(len(self.requests), 1)

    async def test_answer_cites_the_wikipedia_article_used(self):
        claim = AnswerClaim(text="Romanticism was an artistic movement.", references=[
            EvidenceQuote(source_id="1", quote="was an artistic movement"),
        ])
        with patch("app.services.wikipedia_qa.generate_grounded_claims", return_value=("answered", [claim])) as model:
            answer = await self.wiki.answer(QuestionRequest(question="What is Romanticism?", use_wikipedia=True))
        self.assertEqual(model.call_args.kwargs["reading_mode"], "wikipedia")
        self.assertEqual(answer.sources[0].source_kind, "wikipedia")
        self.assertEqual(answer.sources[0].source_url, "https://en.wikipedia.org/?curid=11")
        self.assertEqual(answer.answer, "Romanticism was an artistic movement. [1]")

    async def test_insufficient_evidence_preserves_article_links(self):
        with patch("app.services.wikipedia_qa.generate_grounded_claims", return_value=("insufficient_evidence", [])):
            answer = await self.wiki.answer(QuestionRequest(question="What is Romanticism?", use_wikipedia=True))
        self.assertEqual(answer.outcome, "insufficient_evidence")
        self.assertTrue(answer.sources[0].source_url.startswith("https://en.wikipedia.org/"))

from datetime import datetime, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from bson import ObjectId
from fastapi import BackgroundTasks
from langsmith import Client
from langsmith.run_trees import RunTree

from app.models.account import ChatMemory, ChatQuestion, Preferences, RememberedBook
from app.config import settings
from app.models.schemas import DiscoveryResults, DiscoveryWorkDetails, OpenLibraryEdition, OpenLibraryWork
from app.routers.account import _chat_memory
from app.services.chat_workflow import Context, run_chat


def question(text, scope=None):
    return ChatQuestion(question=text, turn_id=uuid4(), scope=scope)


def record(work_id, edition_id, title, pages):
    work = OpenLibraryWork(id=work_id, title=title, source_url=f"https://openlibrary.org/works/{work_id}")
    edition = OpenLibraryEdition(
        id=edition_id, title=title, page_count=pages, source_url=f"https://openlibrary.org/books/{edition_id}",
        languages=["eng"],
    )
    return work, edition


class ChatWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def context(self, library=None):
        return Context(library=library, user_id=ObjectId(), preferences=Preferences(), background_tasks=BackgroundTasks(),
                       timestamp=datetime.now(timezone.utc))

    async def test_external_shortlist_compare_and_save_uses_exact_edition(self):
        long_work, long = record("OL1W", "OL2M", "Longer Tale", 240)
        short_work, short = record("OL3W", "OL4M", "Shorter Tale", 110)
        library = SimpleNamespace(
            search=AsyncMock(return_value=DiscoveryResults(works=[long_work, short_work], page=1, has_next=False)),
            list_editions=AsyncMock(side_effect=[[long], [short]]),
            details=AsyncMock(side_effect=[
                DiscoveryWorkDetails(work=long_work, editions=[long]),
                DiscoveryWorkDetails(work=short_work, editions=[short]),
                DiscoveryWorkDetails(work=long_work, editions=[long]),
                DiscoveryWorkDetails(work=short_work, editions=[short]),
            ]),
            import_record=AsyncMock(return_value={"verified": True}),
        )
        shelf = AsyncMock()
        context = self.context(library)
        result, memory = await run_chat(question("Find a mystery under 300 pages", "discover"), ChatMemory(), context)
        self.assertEqual(result.book_options[1].page_count, 110)
        self.assertEqual(result.book_options[1].edition_languages, ["eng"])
        self.assertEqual(memory.page_limit, 299)
        restored = ChatMemory.model_validate(memory.model_dump())
        result, compared = await run_chat(question("Can you compare the first two?"), restored, context)
        self.assertEqual(result.options_format, "comparison")
        self.assertEqual([book.edition_id for book in compared.books], ["OL2M", "OL4M"])
        book = {"id": str(ObjectId()), "title": short.title, "open_library_edition": short.model_dump()}
        with patch("app.services.chat_workflow.import_open_library_edition", AsyncMock(return_value=(book, False))), patch(
            "app.services.chat_workflow.get_db", return_value=SimpleNamespace(shelf_items=SimpleNamespace(update_one=shelf)),
        ):
            result, _ = await run_chat(question("Save the shorter one"), compared, context)
        self.assertTrue(result.shelf_saved)
        library.import_record.assert_awaited_once_with("OL3W", "OL4M")
        self.assertEqual(shelf.await_args.args[0]["user_id"], context.user_id)
        self.assertEqual(shelf.await_args.args[1]["$setOnInsert"]["status"], "want_to_read")

    async def test_missing_reference_and_page_limit_clear(self):
        context = self.context()
        state = ChatMemory(page_limit=250)
        response, _ = await run_chat(question("What about the second one?"), state, context)
        self.assertEqual(response.outcome, "clarification_needed")
        response, state = await run_chat(question("Remove the page limit"), state, context)
        self.assertIsNone(state.page_limit)
        self.assertEqual(response.answer, "The page limit has been cleared.")

    async def test_shortest_save_with_unknown_page_count_never_writes(self):
        state = ChatMemory(books=[
            RememberedBook(book_id="one", title="Known length"),
            RememberedBook(book_id="two", title="Missing length"),
        ])
        records = {
            "one": {"id": "one", "title": "Known length", "open_library_edition": {"page_count": 140}},
            "two": {"id": "two", "title": "Missing length"},
        }
        with patch("app.services.chat_workflow.get_books_by_ids", AsyncMock(return_value=records)), patch(
            "app.services.chat_workflow.get_db"
        ) as database:
            response, _ = await run_chat(question("Save the shorter one"), state, self.context())
        self.assertEqual(response.outcome, "clarification_needed")
        database.assert_not_called()

    def test_existing_saved_chat_can_restore_book_references(self):
        memory = _chat_memory({"turns": [{"response": {"sources": [{"book_id": "abc", "title": "A book"}]}}]})
        self.assertEqual(memory.books[0].book_id, "abc")

    async def test_graph_tracing_does_not_upload_the_chat_state(self):
        recorded = []
        with patch.multiple(settings, FOLIO_LANGSMITH_TRACING=True, LANGSMITH_API_KEY="fixture-key"), patch(
            "app.utils.qa_tracing._client", return_value=Client(api_url="http://127.0.0.1:1", auto_batch_tracing=False),
        ), patch.object(RunTree, "post", autospec=True), patch.object(
            RunTree, "patch", autospec=True, side_effect=recorded.append,
        ):
            await run_chat(question("What about the second one? private fixture text"), ChatMemory(), self.context())
        self.assertEqual([span.name for span in recorded], ["folio.chat"])
        self.assertNotIn("private fixture text", json.dumps([run.inputs for run in recorded]))

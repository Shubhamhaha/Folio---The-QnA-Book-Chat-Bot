import unittest

from app.models.schemas import QuestionRequest, ReaderEdition
from app.services.source_routing import use_wikipedia_for


class SourceRoutingTests(unittest.TestCase):
    edition = ReaderEdition(provider="gutenberg", id="1342", format="text")

    def test_auto_uses_wikipedia_for_literary_and_historical_background(self):
        for question in (
            "What is literary Romanticism?",
            "Who was Jane Austen?",
            "Compare Romanticism and literary realism.",
            "What happened during the Industrial Revolution?",
        ):
            with self.subTest(question=question):
                self.assertTrue(use_wikipedia_for(QuestionRequest(question=question)))

    def test_auto_keeps_story_and_passage_questions_in_folio(self):
        for question in (
            "Summarize the whole story.",
            "What happens to the protagonist?",
            "Who was Elizabeth Bennet?",
            "Quote the opening chapter.",
            "Explain the historical context of the ending.",
        ):
            with self.subTest(question=question):
                self.assertFalse(use_wikipedia_for(QuestionRequest(question=question, reader_edition=self.edition)))

    def test_selected_book_can_still_route_background_to_wikipedia(self):
        request = QuestionRequest(
            question="What is the historical context of this story?", reader_edition=self.edition
        )
        self.assertTrue(use_wikipedia_for(request))

    def test_auto_preserves_shelf_and_book_discovery_actions(self):
        for question in (
            "Save this book about Romanticism to my shelf.",
            "Find books about the Regency era.",
            "Find an edition on Open Library about Victorian literature.",
        ):
            with self.subTest(question=question):
                self.assertFalse(use_wikipedia_for(QuestionRequest(question=question)))
        self.assertFalse(use_wikipedia_for(QuestionRequest(question="What is literary Romanticism?"), discovery=True))

    def test_manual_source_selection_overrides_auto(self):
        self.assertFalse(use_wikipedia_for(QuestionRequest(question="What is Romanticism?", source_mode="folio")))
        self.assertTrue(use_wikipedia_for(QuestionRequest(question="Summarize the story.", source_mode="wikipedia")))
        self.assertTrue(use_wikipedia_for(QuestionRequest(question="What is Romanticism?", use_wikipedia=True)))

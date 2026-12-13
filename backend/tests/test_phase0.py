import json
import unittest
from unittest.mock import patch

from langchain_core.messages import AIMessage
from langsmith import Client
from langsmith.run_trees import RunTree
from langsmith.utils import tracing_is_enabled

from app.config import settings
from app.services.llm_service import _invoke_llm
from app.utils.qa_tracing import qa_span
from evals.baseline import load_suite, score_case


class TracingTests(unittest.TestCase):
    def setUp(self):
        self.recorded = []
        with_key = patch.multiple(settings, FOLIO_LANGSMITH_TRACING=True, LANGSMITH_API_KEY="test-token")
        post = patch.object(RunTree, "post", autospec=True)
        capture = patch.object(RunTree, "patch", autospec=True, side_effect=self.recorded.append)
        client = Client(api_url="http://127.0.0.1:1", auto_batch_tracing=False)
        local_client = patch("app.utils.qa_tracing._client", return_value=client)
        for mock in (with_key, post, capture, local_client):
            mock.start()
            self.addCleanup(mock.stop)

    def test_model_span_has_usage_and_keeps_content_private(self):
        class Model:
            def invoke(self, messages):
                if tracing_is_enabled():
                    raise AssertionError("Automatic LangChain tracing must be disabled.")
                return AIMessage(
                    content="private answer",
                    usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
                )

        with patch("app.services.llm_service._get_llm", return_value=(Model(), "test-model")):
            with qa_span("folio.qa", root=True, book_scoped=False):
                answer = _invoke_llm("private system prompt", "private question")

        self.assertEqual(answer, "private answer")
        spans = {span.name: span for span in self.recorded}
        child = spans["folio.qa.model"]
        self.assertEqual(child.parent_run_id, spans["folio.qa"].id)
        self.assertEqual(child.outputs["usage_metadata"]["total_tokens"], 10)
        self.assertNotIn("private", json.dumps([{
            "inputs": span.inputs, "outputs": span.outputs, "error": span.error,
        } for span in self.recorded]))

    def test_failure_keeps_type_and_preserves_original_error(self):
        with self.assertRaisesRegex(ValueError, "private provider payload"):
            with qa_span("folio.qa", root=True):
                raise ValueError("private provider payload")
        self.assertEqual(self.recorded[0].error, "ValueError")

    def test_disabled_flag_sends_no_trace(self):
        with patch.object(settings, "FOLIO_LANGSMITH_TRACING", False):
            with qa_span("folio.qa", root=True):
                pass
        self.assertEqual(self.recorded, [])


class BaselineTests(unittest.TestCase):
    def test_fixture_loads_and_detects_rating_scope_leak(self):
        books, cases = load_suite()
        self.assertEqual(len(cases), 32)
        self.assertEqual(len(books), 6)
        case = next(case for case in cases if case["id"] == "scoped-rating")
        checks = score_case(case, {
            "answer": "The Clockmaker's Clue — 5/5.",
            "sources": [{"book_id": "clock-id"}],
            "model_used": "Catalog ratings",
        }, {"stone": "stone-id"})
        self.assertFalse(checks["scope_respected"])
        self.assertFalse(checks["expected_sources"])
        self.assertTrue(checks["response_available"])

    def test_provider_error_is_not_answer_abstention(self):
        checks = score_case({"expected_outcome": "abstained"}, {
            "answer": "I couldn't generate an answer right now because the AI service encountered an error.",
            "sources": [], "model_used": "test-model",
        }, {})
        self.assertFalse(checks["response_available"])
        self.assertFalse(checks["abstention_signal"])


if __name__ == "__main__":
    unittest.main()

import unittest
from unittest.mock import patch

from langchain_core.messages import AIMessage
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.services.llm_service import _invoke_llm, _model_selection, get_qa_profile
from app.utils.qa_tracing import capture_model_usage
from evals.baseline import load_suite
from evals.compare import comparison_markdown


class ModelProfileTests(unittest.IsolatedAsyncioTestCase):
    def test_strict_provider_cannot_fall_back_to_other_provider(self):
        with patch.multiple(
            settings, LLM_PROVIDER="gemini", GEMINI_API_KEY="", GROQ_API_KEY="test",
            FOLIO_LLM_STRICT_PROVIDER=False,
        ):
            self.assertEqual(_model_selection()[0], "groq")
            with patch.object(settings, "FOLIO_LLM_STRICT_PROVIDER", True):
                with self.assertRaises(ValueError):
                    _model_selection()

    def test_profile_reports_model_and_prompt_without_keys(self):
        with patch.multiple(
            settings, LLM_PROVIDER="groq", GROQ_MODEL="test-model",
            GROQ_API_KEY="private-key", FOLIO_QA_PROMPT_VARIANT="concise",
        ):
            profile = get_qa_profile()
        self.assertEqual(profile["model"], "test-model")
        self.assertIn("concise", profile["prompt_version"])
        self.assertNotIn("private-key", str(profile))

    async def test_model_usage_crosses_worker_thread_and_is_request_scoped(self):
        class Model:
            def invoke(self, _messages):
                return AIMessage(content="fixture reply", usage_metadata={
                    "input_tokens": 17, "output_tokens": 5, "total_tokens": 22,
                })

        with patch("app.services.llm_service._get_llm", return_value=(Model(), "fixture-model")):
            with capture_model_usage() as first:
                await run_in_threadpool(_invoke_llm, "fixture", "test")
            with capture_model_usage() as second:
                self.assertEqual(second.calls, 0)
        self.assertEqual(first.model_dump(), {
            "calls": 1, "calls_with_usage": 1, "input_tokens": 17, "output_tokens": 5,
        })


class EvaluationTests(unittest.TestCase):
    def test_held_out_cases_do_not_change_base_suite(self):
        _, baseline = load_suite()
        _, extended = load_suite(include_holdout=True)
        self.assertEqual(extended[:32], baseline)
        self.assertEqual(sum(case.get("split") == "held_out" for case in extended), 8)

    def test_compare_refuses_different_fixtures_and_reports_model_cohort(self):
        case = {
            "id": "test", "passed": True, "checks": {"response_available": True},
            "elapsed_ms": 42, "split": "held_out",
            "model_usage": {"calls": 1, "calls_with_usage": 1, "input_tokens": 7, "output_tokens": 2},
        }
        profile = {"name": "standard", "model": "fixture", "prompt_variant": "standard"}
        baseline = {"dataset_fingerprint": "same", "profile": profile, "cases": [case]}
        candidate = {**baseline, "profile": {**profile, "name": "concise", "prompt_variant": "concise"}}
        self.assertIn("7 / 2", comparison_markdown([baseline, candidate]))
        with self.assertRaises(ValueError):
            comparison_markdown([baseline, {**candidate, "dataset_fingerprint": "different"}])

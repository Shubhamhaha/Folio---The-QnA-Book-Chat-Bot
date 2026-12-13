"""Opt-in, metadata-only LangSmith spans for the Q&A endpoint."""

import logging
import json
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from time import perf_counter

from langsmith import Client, trace, tracing_context
from langsmith.run_helpers import get_current_run_tree

from app.config import settings
from app.models.schemas import ModelUsage, QuestionResponse

logger = logging.getLogger(__name__)
QA_VERSION = "folio-qa-phase2"
_usage = ContextVar[ModelUsage | None]("folio_model_usage", default=None)


def report_qa(channel: str, started: float, reply: QuestionResponse | None = None, *, outcome: str = "error"):
    """Write only operational metadata to hosted logs."""
    usage = (reply.model_usage if reply else None) or ModelUsage()
    logger.info("qa_result %s", json.dumps({
        "channel": channel,
        "outcome": reply.outcome if reply else outcome,
        "duration_ms": round((perf_counter() - started) * 1000),
        "source_count": len(reply.sources) if reply else 0,
        "model_calls": usage.calls,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "release": settings.RENDER_GIT_COMMIT[:12] or "local",
    }))


@contextmanager
def capture_model_usage():
    usage = ModelUsage()
    token = _usage.set(usage)
    try:
        yield usage
    finally:
        _usage.reset(token)


def model_usage_meter() -> ModelUsage | None:
    return _usage.get()


@lru_cache(maxsize=1)
def _client():
    try:
        return Client(api_key=settings.LANGSMITH_API_KEY, api_url=settings.LANGSMITH_ENDPOINT)
    except Exception as exc:
        logger.warning("Could not configure Q&A tracing (%s)", type(exc).__name__)
        return None


@contextmanager
def qa_span(name, *, run_type="chain", root=False, **inputs):
    """Accept only telemetry fields. Raw prompts and catalog text stay out of spans."""
    metrics = {}
    if not (
        settings.FOLIO_LANGSMITH_TRACING
        and settings.LANGSMITH_API_KEY
        and (root or get_current_run_tree() is not None)
    ):
        yield metrics
        return

    client = _client()
    if client is None:
        yield metrics
        return

    failure = None
    with tracing_context(enabled=True, parent=False if root else None):
        with trace(
            name,
            run_type=run_type,
            client=client,
            project_name=settings.LANGSMITH_PROJECT,
            inputs=inputs,
            metadata={"qa_version": QA_VERSION, "release": settings.RENDER_GIT_COMMIT[:12] or "local"},
        ) as span:
            try:
                yield metrics
            except BaseException as exc:
                # SDK error traces normally include exception text and stack frames.
                failure = exc
                span.end(outputs=metrics, error=type(exc).__name__)
            else:
                span.end(outputs=metrics)
    if failure is not None:
        raise failure


def flush_qa_traces():
    if _client.cache_info().currsize:
        client = _client()
        if client is not None:
            try:
                client.flush()
            except Exception as exc:
                logger.warning("Could not flush Q&A traces (%s)", type(exc).__name__)

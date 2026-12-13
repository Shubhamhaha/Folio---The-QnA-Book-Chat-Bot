import tempfile
import unittest
from time import perf_counter
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from app.config import Settings
from app.models.schemas import QuestionResponse
from app.utils.qa_tracing import report_qa
from app.utils.web_hosting import FolioWeb
from main import app


class HostingTests(unittest.IsolatedAsyncioTestCase):
    async def test_unavailable_database_returns_503_without_error_details(self):
        ping = AsyncMock(side_effect=RuntimeError("private connection detail"))
        with patch("app.utils.database.get_db") as database, patch(
            "app.services.rag_service.get_collection_stats", return_value={"status": "ok"},
        ):
            database.return_value.command = ping
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                ready = await client.get("/api/health/ready")
                live = await client.get("/api/health/live")
        self.assertEqual(live.status_code, 200)
        self.assertEqual(ready.status_code, 503)
        self.assertEqual(ready.json(), {"status": "unavailable", "mongodb": "unavailable", "chromadb": "ok"})

    async def test_ready_when_both_storage_dependencies_are_available(self):
        with patch("app.utils.database.get_db") as database, patch(
            "app.services.rag_service.get_collection_stats", return_value={"status": "ok"},
        ):
            database.return_value.command = AsyncMock()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/health/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")

    async def test_frontend_deep_link_keeps_api_and_asset_errors_as_404(self):
        with tempfile.TemporaryDirectory() as web:
            Path(web, "index.html").write_text("Folio test app", encoding="utf-8")
            frontend = FastAPI()
            frontend.mount("/", FolioWeb(directory=web, html=True))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=frontend), base_url="http://test") as client:
                self.assertEqual((await client.get("/read/archive/example.with.dots")).text, "Folio test app")
                self.assertEqual((await client.get("/api/missing")).status_code, 404)
                self.assertEqual((await client.get("/assets/missing.js")).status_code, 404)

    def test_render_origin_drives_oauth_callback_and_allowed_origins(self):
        with tempfile.TemporaryDirectory() as web:
            Path(web, "index.html").write_text("Folio test app", encoding="utf-8")
            settings = Settings(
                _env_file=None, FOLIO_PRODUCTION=True, FOLIO_STATIC_DIR=web,
                FOLIO_APP_URL="http://127.0.0.1:5174", RENDER_EXTERNAL_URL="https://folio.example",
            )
        self.assertEqual(settings.origins_list, ["https://folio.example"])
        self.assertEqual(settings.GOOGLE_OIDC_REDIRECT_URI, "https://folio.example/api/auth/google/callback")

    def test_qa_operational_log_excludes_user_question_and_answer(self):
        reply = QuestionResponse(question="Never log this question", answer="Never log this answer",
                                 sources=[], model_used="test")
        with self.assertLogs("app.utils.qa_tracing", level="INFO") as recorded:
            report_qa("direct", perf_counter(), reply)
        self.assertIn('"outcome": "answered"', recorded.output[0])
        self.assertNotIn("Never log", recorded.output[0])

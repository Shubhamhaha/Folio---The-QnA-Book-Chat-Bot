import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.routers import account, auth


class AccountRouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(auth.router)
        app.include_router(account.router)
        self.api = TestClient(app, follow_redirects=False)
        self.addCleanup(self.api.close)

    def test_anonymous_catalog_user_has_no_private_access(self):
        session = self.api.get("/api/auth/session")
        self.assertIsNone(session.json()["user"])
        self.assertEqual(session.headers["Cache-Control"], "no-store")
        for path in ("shelf", "chats", "search-history"):
            self.assertEqual(self.api.get(f"/api/me/{path}").status_code, 401)

    def test_private_writes_require_a_trusted_origin(self):
        for origin in ("https://other.example.test", "null"):
            reply = self.api.post("/api/auth/logout", headers={"Origin": origin})
            self.assertEqual(reply.status_code, 403)
        self.assertEqual(self.api.post("/api/auth/logout").status_code, 403)

    def test_token_nonce_mismatch_does_not_create_an_account(self):
        database = SimpleNamespace(
            oauth_logins=SimpleNamespace(find_one_and_delete=AsyncMock(return_value={
                "nonce": "expected-nonce", "verifier": "test-verifier",
            })),
            users=SimpleNamespace(find_one_and_update=AsyncMock()),
        )
        with patch.multiple(
            settings, GOOGLE_OIDC_CLIENT_ID="test-client", GOOGLE_OIDC_CLIENT_SECRET=SecretStr("test-secret"),
            GOOGLE_OIDC_REDIRECT_URI="http://127.0.0.1:8002/api/auth/google/callback",
            FOLIO_APP_URL="http://127.0.0.1:5174",
        ), patch.object(auth, "get_db", return_value=database), patch.object(auth, "exchange_google", AsyncMock(
            return_value={"nonce": "wrong-nonce", "email_verified": True, "sub": "test", "email": "test@example.test"},
        )):
            result = self.api.get("/api/auth/google/callback?state=some-state&code=test", headers={
                "Cookie": "folio_login=browser-token",
            })
        self.assertTrue(result.headers["location"].endswith("?auth=failed"))
        database.users.find_one_and_update.assert_not_awaited()
        self.assertNotIn("folio_session", result.headers.get("Set-Cookie", ""))

    def test_account_timestamps_match_mongo_precision(self):
        self.assertEqual(auth.now().microsecond % 1000, 0)

"""Google OpenID Connect and Folio's cookie-based sessions."""

from base64 import urlsafe_b64encode
from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import verify_oauth2_token
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.models.account import AccountUser, Preferences, SessionResponse
from app.utils.database import get_db

router = APIRouter(prefix="/api/auth", tags=["Sign-in"])
SESSION_COOKIE = "folio_session"
LOGIN_COOKIE = "folio_login"
CALLBACK_PATH = "/api/auth/google/callback"
LOGIN_SECONDS = 600
SESSION_SECONDS = 14 * 24 * 60 * 60


def now():
    stamp = datetime.now(timezone.utc)
    # Match BSON precision so the first response and a stored retry agree.
    return stamp.replace(microsecond=stamp.microsecond // 1000 * 1000)


def fingerprint(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def _safe_origin(url: str) -> bool:
    origin = urlsplit(url)
    return bool(origin.hostname and (
        origin.scheme == "https"
        or (origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1", "::1"})
    ))


def google_enabled() -> bool:
    return bool(
        settings.GOOGLE_OIDC_CLIENT_ID
        and settings.GOOGLE_OIDC_CLIENT_SECRET.get_secret_value()
        and _safe_origin(settings.GOOGLE_OIDC_REDIRECT_URI)
        and _safe_origin(settings.FOLIO_APP_URL)
        and urlsplit(settings.GOOGLE_OIDC_REDIRECT_URI).path == CALLBACK_PATH
    )


def _cookie(response, name, token, *, path, max_age):
    response.set_cookie(
        name, token, max_age=max_age, path=path, httponly=True, samesite="lax",
        secure=settings.GOOGLE_OIDC_REDIRECT_URI.startswith("https://"),
    )


def _account_page(error=None):
    url = settings.FOLIO_APP_URL.rstrip("/") + "/account"
    if error:
        url += "?" + urlencode({"auth": error})
    return RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def prevent_csrf(request: Request):
    if request.headers.get("origin") not in settings.origins_list:
        raise HTTPException(403, "This request did not come from the configured Folio app.")


def public_user(user: dict) -> AccountUser:
    return AccountUser(
        id=str(user["_id"]), name=user["name"], email=user["email"],
        preferences=Preferences.model_validate(user.get("preferences") or {}),
    )


async def current_user(request: Request) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    db = get_db()
    session = await db.user_sessions.find_one({"_id": fingerprint(token), "expires_at": {"$gt": now()}})
    if not session:
        return None
    return await db.users.find_one({"_id": session["user_id"]}, {"search_history": 0})


async def require_user(user=Depends(current_user)) -> dict:
    if not user:
        raise HTTPException(401, "Sign in to access your Folio account.")
    return user


async def require_hosted_write_access(request: Request):
    if settings.FOLIO_PRODUCTION:
        if not await current_user(request):
            raise HTTPException(401, "Sign in to use this feature on hosted Folio.")
        prevent_csrf(request)


@router.get("/session", response_model=SessionResponse)
async def session_info(response: Response, user=Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"
    return SessionResponse(sign_in_enabled=google_enabled(), user=public_user(user) if user else None)


@router.get("/google/start")
async def start_login():
    if not google_enabled():
        raise HTTPException(503, "Google sign-in has not been configured.")

    state, browser_token, nonce, verifier = (token_urlsafe(32) for _ in range(4))
    await get_db().oauth_logins.insert_one({
        "_id": fingerprint(state), "browser": fingerprint(browser_token), "nonce": nonce,
        "verifier": verifier, "expires_at": now() + timedelta(seconds=LOGIN_SECONDS),
    })
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = urlencode({
        "client_id": settings.GOOGLE_OIDC_CLIENT_ID, "redirect_uri": settings.GOOGLE_OIDC_REDIRECT_URI,
        "response_type": "code", "scope": "openid email profile", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account",
    })
    response = RedirectResponse(
        f"https://accounts.google.com/o/oauth2/v2/auth?{query}", status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    _cookie(response, LOGIN_COOKIE, browser_token, path=CALLBACK_PATH, max_age=LOGIN_SECONDS)
    return response


async def exchange_google(code: str, verifier: str) -> dict:
    async with httpx.AsyncClient(timeout=8) as transport:
        response = await transport.post("https://oauth2.googleapis.com/token", data={
            "grant_type": "authorization_code", "code": code, "code_verifier": verifier,
            "client_id": settings.GOOGLE_OIDC_CLIENT_ID,
            "client_secret": settings.GOOGLE_OIDC_CLIENT_SECRET.get_secret_value(),
            "redirect_uri": settings.GOOGLE_OIDC_REDIRECT_URI,
        })
        response.raise_for_status()
        token = response.json()["id_token"]
    verify_request = partial(GoogleRequest(), timeout=8)
    return await run_in_threadpool(
        verify_oauth2_token, token, verify_request, settings.GOOGLE_OIDC_CLIENT_ID,
    )


@router.get("/google/callback")
async def complete_login(
    request: Request, state: str = "", code: str = "", error: str = "",
):
    if not google_enabled():
        return _account_page("unavailable")
    browser_token = request.cookies.get(LOGIN_COOKIE)
    if not browser_token or not state:
        return _account_page("expired")
    db = get_db()
    flow = await db.oauth_logins.find_one_and_delete({
        "_id": fingerprint(state), "browser": fingerprint(browser_token), "expires_at": {"$gt": now()},
    })
    if not flow:
        return _account_page("expired")

    response = _account_page()
    if error or not code:
        response = _account_page("cancelled")
    else:
        try:
            claims = await exchange_google(code, flow["verifier"])
            nonce = claims.get("nonce")
            if not isinstance(nonce, str) or not compare_digest(nonce.encode(), flow["nonce"].encode()):
                raise ValueError("Invalid token nonce")
            if claims.get("email_verified") not in (True, "true") or not claims.get("email") or not claims.get("sub"):
                raise ValueError("Google identity could not be verified")
        except (GoogleAuthError, httpx.HTTPError, ValueError, TypeError, KeyError):
            response = _account_page("failed")
        else:
            identity = {"google_subject": claims["sub"]}
            profile = {"name": claims.get("name") or claims["email"], "email": claims["email"]}
            try:
                user = await db.users.find_one_and_update(
                    identity,
                    {"$set": profile, "$setOnInsert": {"preferences": Preferences().model_dump(), "created_at": now()}},
                    upsert=True, return_document=ReturnDocument.AFTER,
                )
            except DuplicateKeyError:
                user = await db.users.find_one(identity)
            prior_session = request.cookies.get(SESSION_COOKIE)
            if prior_session:
                await db.user_sessions.delete_one({"_id": fingerprint(prior_session)})
            token = token_urlsafe(32)
            await db.user_sessions.insert_one({
                "_id": fingerprint(token), "user_id": user["_id"],
                "expires_at": now() + timedelta(seconds=SESSION_SECONDS),
            })
            _cookie(response, SESSION_COOKIE, token, path="/", max_age=SESSION_SECONDS)

    response.delete_cookie(LOGIN_COOKIE, path=CALLBACK_PATH)
    return response


@router.post("/logout", status_code=204, dependencies=[Depends(prevent_csrf)])
async def logout(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await get_db().user_sessions.delete_one({"_id": fingerprint(token)})
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(SESSION_COOKIE)
    return response

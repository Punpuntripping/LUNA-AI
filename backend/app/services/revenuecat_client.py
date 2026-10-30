"""RevenueCat REST API v1 — ``GET /v1/subscribers/{app_user_id}`` (the truth re-read).

`.claude/plans/mobile/08_phase4b_build_spec.md` §2.2 "Truth" + §2.4 + §2.5.

Why v1 and not v2: RevenueCat's own webhook guide tells you to call
``GET /subscribers`` after every webhook ("That way, the customer's information
is always in the same format", research §D5), no deprecation notice exists for
v1 (research §E2), and v1 needs only the secret ``sk_…`` key — v2 additionally
needs a project id and a v2 key. Base URL and auth header per research §E1:
``https://api.revenuecat.com/v1`` with ``Authorization: Bearer sk_…``.

Shape (research §E1): ``{"request_date", "request_date_ms", "subscriber":
{"entitlements", "subscriptions", "non_subscriptions", …}}``. ``subscriptions``
is keyed by product id — for Play WITHOUT the base plan (``pro``, with the plan
in ``product_plan_identifier``) — and ``period_type`` / ``store`` are lowercase
there. ``store_transaction_id`` may be a number for Apple. Parsing all that is
``store_purchase_service``'s job; this module only fetches.

⚠ It is "Get **or Create** Customer": a GET for an id RevenueCat has never seen
creates an empty customer. We only ever ask for ids we resolved to a real
``users`` row (webhook) or the caller's own ``users.user_id`` (app-sync).

Rules:
* one ``httpx.AsyncClient`` per call, ``HTTP_TIMEOUT_S`` per attempt and ONE
  retry on a 5xx / timeout / transport error (spec §2.2 asks for exactly that)
  — two attempts stay far inside RevenueCat's 60 s webhook budget;
* 429 is NOT retried here (the caller's own retry — RevenueCat's redelivery or
  the app's next sync — is the back-off);
* **never log the key or the body** — log lines carry the status code and the
  attempt number only. The app user id is our UUID, not PII, but it is not
  logged here either (the caller logs ids).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional
from urllib.parse import quote

import httpx

from shared.config import get_settings

logger = logging.getLogger(__name__)

REVENUECAT_API_BASE = "https://api.revenuecat.com/v1"

# Per attempt. Two attempts + the backoff stay < 25 s — well inside RevenueCat's
# 60 s webhook timeout (research §D4) even with the DB work after it.
HTTP_TIMEOUT_S = 10.0
RETRIES = 1
RETRY_BACKOFF_S = 0.5

# RevenueCat app user ids are ≤ 100 chars in practice; ours are UUIDs.
MAX_APP_USER_ID_LEN = 200


class RevenueCatError(Exception):
    """A non-retryable answer (4xx other than 429, non-JSON body, bad id)."""

    def __init__(self, message: str, *, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class RevenueCatUnavailable(RevenueCatError):
    """5xx / 429 / timeout / transport failure after the retry — try again later."""


class RevenueCatUnconfigured(RevenueCatError):
    """``REVENUECAT_SECRET_API_KEY`` is not set."""


def is_configured() -> bool:
    return bool((get_settings().REVENUECAT_SECRET_API_KEY or "").strip())


def _new_http_client() -> httpx.AsyncClient:
    """One place to build the client, so tests can swap in a MockTransport."""
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT_S, follow_redirects=False)


def _valid_app_user_id(app_user_id: str) -> bool:
    if not isinstance(app_user_id, str):
        return False
    value = app_user_id.strip()
    if not value or len(value) > MAX_APP_USER_ID_LEN:
        return False
    return all(ch.isprintable() and not ch.isspace() for ch in value)


async def get_subscriber(app_user_id: str) -> dict:
    """``GET /v1/subscribers/{app_user_id}`` → the full JSON body (a dict with a
    ``subscriber`` object).

    Raises ``RevenueCatUnconfigured`` (no key), ``RevenueCatUnavailable``
    (5xx / 429 / timeout after the one retry) or ``RevenueCatError`` (anything
    else that is not a usable 200).
    """
    key = (get_settings().REVENUECAT_SECRET_API_KEY or "").strip()
    if not key:
        raise RevenueCatUnconfigured("REVENUECAT_SECRET_API_KEY is not set")
    if not _valid_app_user_id(app_user_id):
        raise RevenueCatError("malformed app_user_id")

    url = f"{REVENUECAT_API_BASE}/subscribers/{quote(app_user_id.strip(), safe='')}"
    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
    }

    for attempt in range(RETRIES + 1):
        try:
            async with _new_http_client() as client:
                response = await client.get(url, headers=headers)
        except httpx.HTTPError as exc:  # connect / timeout / protocol
            if attempt < RETRIES:
                logger.warning(
                    "RevenueCat GET subscriber: transport error on attempt %d (%s) — retrying",
                    attempt + 1, type(exc).__name__,
                )
                await asyncio.sleep(RETRY_BACKOFF_S)
                continue
            raise RevenueCatUnavailable(
                f"transport error after {attempt + 1} attempts: {type(exc).__name__}"
            ) from exc

        status = response.status_code
        if status >= 500:
            if attempt < RETRIES:
                logger.warning(
                    "RevenueCat GET subscriber: HTTP %d on attempt %d — retrying",
                    status, attempt + 1,
                )
                await asyncio.sleep(RETRY_BACKOFF_S)
                continue
            raise RevenueCatUnavailable(f"HTTP {status}", status=status)
        if status == 429:
            raise RevenueCatUnavailable("HTTP 429 (rate limited)", status=status)
        if status in (401, 403):
            # OUR key is wrong or lacks permission — a config problem.
            logger.error("RevenueCat rejected our secret API key (HTTP %d)", status)
            raise RevenueCatError(f"HTTP {status}", status=status)
        if status != 200:
            raise RevenueCatError(f"HTTP {status}", status=status)

        try:
            body = response.json()
        except ValueError as exc:
            raise RevenueCatError("non-JSON body", status=status) from exc
        if not isinstance(body, dict) or not isinstance(body.get("subscriber"), dict):
            raise RevenueCatError("body has no subscriber object", status=status)
        return body

    raise RevenueCatUnavailable("exhausted retries")  # pragma: no cover

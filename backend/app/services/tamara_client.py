"""Tamara — the HTTP client and the webhook token check (no DB, no money rules).

`.claude/plans/tamara_bnpl.md`. Everything that decides what a Tamara order
MEANS for our books lives in ``tamara_service``; this module only talks to
Tamara and proves a webhook came from it. It imports nothing from
``payment_service`` so that module can call ``refund_order`` without a cycle.

The API (docs.tamara.co, read 2026-12-12):

    POST /checkout                              open a checkout session → order_id + checkout_url
    GET  /orders/{order_id}                     the order — the ONLY evidence we act on
    POST /orders/{order_id}/authorise           approved → authorised (must happen within 72h)
    POST /payments/capture                      authorised → fully_captured (Tamara then settles to us)
    POST /payments/simplified-refund/{order_id} refund part or all of a captured order
    POST /pre-checkout/v1/eligibility           is this customer + amount eligible (advisory)

Bearer ``TAMARA_API_TOKEN``. The HOST is the mode: ``api.tamara.co`` moves real
money, ``api-sandbox.tamara.co`` does not, and an order from one is simply not
fetchable on the other.

Two rules carried over from the Moyasar client, for the same reasons:
  * only GETs retry — a duplicated POST (capture, refund) is worse than a
    failed one; the caller re-reads the order and decides again;
  * every id that reaches a URL path is checked as a UUID first.
"""
from __future__ import annotations

import asyncio
import logging
import uuid as uuid_module
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import quote, urlparse

import httpx
import jwt

from shared.config import get_settings

logger = logging.getLogger(__name__)

HTTP_TIMEOUT_S = 15.0
GET_RETRIES = 2
# Tamara's own advice for the pre-check: never hold the page up on it.
ELIGIBILITY_TIMEOUT_S = 2.0
LIVE_HOST = "api.tamara.co"
# The issuer Tamara stamps in every tamaraToken (decoded from their example).
TOKEN_ISSUER = "Tamara"


class TamaraError(Exception):
    """Any failure talking to Tamara. ``status``/``payload`` carry its reply."""

    def __init__(self, message: str, *, status: Optional[int] = None, payload: Any = None):
        super().__init__(message)
        self.status = status
        self.payload = payload

    @property
    def error_codes(self) -> list[str]:
        """Tamara's ``errors[].error_code`` values, when the reply had any."""
        body = self.payload if isinstance(self.payload, dict) else {}
        out: list[str] = []
        for err in body.get("errors") or []:
            if isinstance(err, dict) and err.get("error_code"):
                out.append(str(err["error_code"]))
        return out


class TamaraNotFound(TamaraError):
    """404 — the order does not exist for OUR token (other mode / forged id)."""


class TamaraConflict(TamaraError):
    """409 — the order cannot move to the asked status (already captured,
    expired, canceled …). Never a reason to retry the same POST: re-read the
    order and act on what it says."""


class TamaraUnavailable(TamaraError):
    """Transport failure / 5xx — retryable, not the caller's fault."""


class TamaraUnconfigured(TamaraError):
    """TAMARA_API_TOKEN is unset — fail closed."""


# ── config ────────────────────────────────────────────────────────────────────


def _base_url(settings=None) -> str:
    settings = settings or get_settings()
    return str(getattr(settings, "TAMARA_API_URL", "") or "").rstrip("/")


def is_live(settings=None) -> bool:
    """Does the configured host move real money?"""
    return (urlparse(_base_url(settings)).hostname or "") == LIVE_HOST


def widget_config(settings=None) -> Optional[dict]:
    """What ``/pay`` needs to show Tamara's OFFICIAL widget (KSA widget
    guidelines — a go-live checklist item): the merchant's PUBLIC key, which
    Tamara issues to be embedded in the browser, and whether it is the sandbox
    one (the page then loads the sandbox script — a key only works with its own
    environment's script). The environment follows ``TAMARA_API_URL``, so going
    live stays a backend-vars swap. ``None`` when no key is set: the page keeps
    its own badge + text. Never raises."""
    try:
        settings = settings or get_settings()
        key = str(getattr(settings, "TAMARA_PUBLIC_KEY", "") or "").strip()
        if not key:
            return None
        return {"public_key": key, "sandbox": not is_live(settings)}
    except Exception:  # noqa: BLE001
        return None


def configured(settings=None) -> bool:
    settings = settings or get_settings()
    return bool((getattr(settings, "TAMARA_API_TOKEN", None) or "").strip()) and bool(_base_url(settings))


def sale_enabled(user_id: Optional[str]) -> bool:
    """Is Tamara OFFERED to this user (``TAMARA_ENABLED`` + ``TAMARA_USERS``)?

    Off by default; on with an allowlist = those ``users.user_id`` only; on with
    none = everyone. Gates the sale only — an order already made is always
    settled, verified and refundable. Never raises; off on error.
    """
    try:
        settings = get_settings()
        if not getattr(settings, "TAMARA_ENABLED", False) or not configured(settings):
            return False
        allowed = {
            u.strip() for u in str(getattr(settings, "TAMARA_USERS", None) or "").split(",")
            if u.strip()
        }
        return not allowed or str(user_id or "") in allowed
    except Exception:  # noqa: BLE001
        return False


def _is_uuid(value: Any) -> bool:
    try:
        uuid_module.UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def money(amount: Any, currency: str = "SAR") -> dict:
    """Tamara's money object. ``amount`` is a JSON NUMBER with 2 decimals for
    SAR — built from a Decimal, never from float arithmetic."""
    value = Decimal(str(amount)).quantize(Decimal("0.01"))
    return {"amount": float(value), "currency": currency}


def amount_of(obj: Any) -> Optional[Decimal]:
    """The Decimal inside a Tamara money object, or None."""
    if not isinstance(obj, dict) or obj.get("amount") is None:
        return None
    try:
        return Decimal(str(obj.get("amount"))).quantize(Decimal("0.01"))
    except Exception:  # noqa: BLE001
        return None


# ── transport ─────────────────────────────────────────────────────────────────


async def _request(
    method: str,
    path: str,
    *,
    json_body: Optional[dict] = None,
    retries: int = 0,
    timeout: float = HTTP_TIMEOUT_S,
) -> dict:
    settings = get_settings()
    token = (getattr(settings, "TAMARA_API_TOKEN", None) or "").strip()
    base = _base_url(settings)
    if not token or not base:
        raise TamaraUnconfigured("TAMARA_API_TOKEN / TAMARA_API_URL is not set")

    url = f"{base}{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    for attempt in range(retries + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.request(method, url, json=json_body, headers=headers)
        except httpx.HTTPError as exc:
            if attempt < retries:
                await asyncio.sleep(0.4 * (attempt + 1))
                continue
            raise TamaraUnavailable(f"{method} {path} transport error: {exc}") from exc

        if response.status_code >= 500:
            if attempt < retries:
                await asyncio.sleep(0.4 * (attempt + 1))
                continue
            raise TamaraUnavailable(
                f"{method} {path} -> {response.status_code}",
                status=response.status_code, payload=_body(response),
            )

        if response.status_code == 404:
            raise TamaraNotFound(f"{method} {path} -> 404", status=404, payload=_body(response))
        if response.status_code == 409:
            raise TamaraConflict(f"{method} {path} -> 409", status=409, payload=_body(response))
        if response.status_code >= 400:
            if response.status_code in (401, 403):
                logger.error("Tamara rejected our credentials on %s %s", method, path)
            raise TamaraError(
                f"{method} {path} -> {response.status_code}",
                status=response.status_code, payload=_body(response),
            )

        body = _body(response)
        if not isinstance(body, dict):
            raise TamaraError(f"{method} {path} returned non-JSON", status=response.status_code)
        return body

    raise TamaraUnavailable(f"{method} {path} exhausted retries")  # pragma: no cover


def _body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text[:500]


# ── the calls ─────────────────────────────────────────────────────────────────


async def create_checkout(payload: dict) -> dict:
    """``POST /checkout`` → ``{order_id, checkout_id, checkout_url, status}``.
    Never retried: a second session would be a second order."""
    return await _request("POST", "/checkout", json_body=payload, retries=0)


async def get_order(order_id: str) -> dict:
    """``GET /orders/{order_id}`` — the ONLY evidence either path trusts."""
    if not _is_uuid(order_id):
        raise TamaraNotFound("malformed tamara order id")
    return await _request(
        "GET", f"/orders/{quote(str(order_id), safe='')}", retries=GET_RETRIES
    )


async def authorise_order(order_id: str) -> dict:
    """``POST /orders/{order_id}/authorise`` (approved → authorised)."""
    if not _is_uuid(order_id):
        raise TamaraNotFound("malformed tamara order id")
    return await _request("POST", f"/orders/{quote(str(order_id), safe='')}/authorise")


async def capture_order(order_id: str, total: Decimal, items: list[dict],
                        *, shipped_at: str, currency: str = "SAR") -> dict:
    """``POST /payments/capture`` for the WHOLE order — a subscription is
    delivered the moment it is granted, so there is never a partial capture."""
    if not _is_uuid(order_id):
        raise TamaraNotFound("malformed tamara order id")
    return await _request("POST", "/payments/capture", json_body={
        "order_id": str(order_id),
        "total_amount": money(total, currency),
        "shipping_amount": money(0, currency),
        "items": items,
        "shipping_info": {
            "shipped_at": shipped_at,
            # A digital subscription: nothing is shipped. Tamara requires the
            # object; these are the values its docs give for digital goods.
            "shipping_company": "Digital",
        },
    })


async def refund_order(order_id: str, amount: Decimal, comment: str,
                       *, currency: str = "SAR") -> dict:
    """``POST /payments/simplified-refund/{order_id}`` with an EXPLICIT amount
    (partial when a fee is kept). Never retried — a duplicated refund POST is
    worse than a failed one."""
    if not _is_uuid(order_id):
        raise TamaraNotFound("malformed tamara order id")
    return await _request(
        "POST",
        f"/payments/simplified-refund/{quote(str(order_id), safe='')}",
        json_body={"total_amount": money(amount, currency), "comment": comment[:255]},
    )


async def check_eligibility(amount: Decimal, phone: str, email: Optional[str],
                            *, currency: str = "SAR") -> Optional[bool]:
    """``POST /pre-checkout/v1/eligibility`` — advisory only. None when Tamara
    did not answer in time or at all: the caller must then let the customer
    try (Tamara's own advice), never refuse on a missing answer."""
    customer: dict[str, Any] = {"phone_number": phone}
    if email:
        customer["email"] = email
    try:
        body = await _request(
            "POST", "/pre-checkout/v1/eligibility",
            json_body={"order": money(amount, currency), "customer": customer},
            timeout=ELIGIBILITY_TIMEOUT_S,
        )
    except TamaraError as exc:
        logger.info("tamara eligibility unanswered: %s", exc)
        return None
    value = body.get("is_eligible")
    return value if isinstance(value, bool) else None


# ── the webhook token ─────────────────────────────────────────────────────────


def verify_notification_token(token: Optional[str]) -> Optional[dict]:
    """Decode ``tamaraToken`` (HS256, keyed by ``TAMARA_NOTIFICATION_TOKEN``).

    Returns the claims, or None when the token is absent, forged, expired or
    from another issuer. Fail-closed: an unset notification token rejects every
    call. The token proves only that Tamara sent the call recently — it does
    not sign the body — which is fine because the body is a trigger and never
    evidence: the order is re-fetched before anything is written.
    """
    secret = (getattr(get_settings(), "TAMARA_NOTIFICATION_TOKEN", None) or "").strip()
    if not secret:
        logger.error("Tamara webhook called but TAMARA_NOTIFICATION_TOKEN is unset — refused")
        return None
    if not isinstance(token, str) or not token.strip():
        return None
    try:
        claims = jwt.decode(
            token.strip(),
            secret,
            algorithms=["HS256"],
            issuer=TOKEN_ISSUER,
            options={"require": ["exp", "iat", "iss"]},
            leeway=60,
        )
    except jwt.PyJWTError as exc:
        logger.warning("Tamara webhook token rejected: %s", type(exc).__name__)
        return None
    return claims if isinstance(claims, dict) else None

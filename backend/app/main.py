"""
FastAPI application factory.
Entry point: uvicorn backend.app.main:app

Build marker: Wave 8A snapshot 2026-05-01.
"""
from __future__ import annotations

# Load .env into the process environment BEFORE anything reads os.getenv.
# configure_logfire() below checks LOGFIRE_TOKEN via os.getenv directly (not
# via pydantic Settings), so without this a local `uvicorn` run has no token
# and Logfire silently no-ops — zero traceability. Harmless on Railway, where
# there is no .env file (load_dotenv no-ops) and real env vars are injected;
# load_dotenv does not override already-set process env vars.
from dotenv import load_dotenv

load_dotenv()

import asyncio
import contextlib
import logging
import os
import random
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from shared import pricing
from shared.auth.jwt import prewarm_jwks
from shared.config import get_settings
from shared.db.client import get_supabase_client, get_supabase_anon_client
from backend.app.middleware.request_context import capture_request_context
from shared.cache.redis import get_async_redis_client
from shared.observability import (
    configure_logfire,
    instrument_fastapi_app,
    observability_status,
    public_observability_status,
    run_logfire_token_probe_once,
)
from backend.app.services.account_purge_service import purge_expired_accounts
from backend.app.services.analytics_service import purge_old_analytics_events
from backend.app.services.attachment_cleanup import cleanup_old_pdf_attachments
from backend.app.services.quota_reset_notice_service import run_due_notices
from backend.app.services.receipt_service import run_smtp_probe_once
from backend.app.services.summary_sweeper import sweep_missing_summaries
from backend.app.services.upload_reconciler import reconcile_stuck_uploads

logger = logging.getLogger(__name__)

# Configure Pydantic Logfire as early as possible so HTTPX / Pydantic AI
# instrumentations attach before any client is constructed at import time.
# No-ops gracefully when LOGFIRE_TOKEN is unset.
configure_logfire(service_version="0.1.0")


# ============================================
# LIFESPAN — startup / shutdown
# ============================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle: init clients on startup, cleanup on shutdown."""
    # Resize the default executor FIRST — every route now offloads its sync
    # Supabase service call via asyncio.to_thread (run_db), which uses ONLY the
    # default executor. The stdlib default is min(32, cpu_count + 4) → 6 threads
    # on a 2-vCPU Railway box, which would become the concurrency ceiling. 40
    # workers < httpx max_connections=50, so threads never block on the pool;
    # this pool is also shared by the deep_search to_thread fan-out.
    from concurrent.futures import ThreadPoolExecutor

    loop = asyncio.get_running_loop()
    loop.set_default_executor(
        ThreadPoolExecutor(max_workers=40, thread_name_prefix="luna-db")
    )

    settings = get_settings()

    # Dedup invariant — message_service._active_runs is in-PROCESS memory.
    # uvicorn honors WEB_CONCURRENCY when --workers is absent (our Dockerfile
    # passes none). >1 worker = duplicate sends pass the dedup guard on the
    # other worker = double-billed pipelines. Hard-fail rather than run wrong.
    _workers = int(os.getenv("WEB_CONCURRENCY", "1") or "1")
    if _workers > 1:
        logger.critical(
            "WEB_CONCURRENCY=%d: in-flight send dedup is per-process; refusing "
            "to start multi-worker until Redis SET NX dedup ships (see "
            "message_service._active_runs).", _workers)
        raise RuntimeError("multi-worker boot blocked: in-process send dedup")

    # --- STARTUP ---
    # 1. Supabase clients (sync, singleton via lru_cache)
    #    - service_role client: for data operations (bypasses RLS)
    #    - anon client: for GoTrue auth operations (sign_in, sign_up, etc.)
    #    Separate clients prevent sign_in from polluting the service_role session.
    app.state.supabase = get_supabase_client()
    app.state.supabase_auth = get_supabase_anon_client()
    logger.info("Supabase clients ready")

    # 1b. LLM pricing — load model_pricing rows into an in-memory cache so
    #     cost_usd(model_name, ...) is a sub-µs dict lookup on the hot path.
    #     Failures leave the cache empty; cost_usd then returns 0.0 silently
    #     (cost accounting is best-effort and must not block user runs).
    try:
        loaded = pricing.load_pricing(app.state.supabase)
        logger.info("Pricing cache ready (%d models)", loaded)
    except Exception as e:  # noqa: BLE001
        logger.warning("Pricing cache load failed (cost_usd → 0): %s", e)

    # 1c. JWKS pre-warm — non-blocking, best-effort. A slow/down JWKS endpoint
    #     must add zero cold-start latency, so fire-and-forget in a thread. Keep
    #     the task reference to prevent GC; it self-completes in ≤5s.
    app.state.jwks_prewarm_task = asyncio.create_task(asyncio.to_thread(prewarm_jwks))

    # 1d. Receipt SMTP transport probe — one-shot, fire-and-forget, ≤10s, and
    #     it sends no mail. Receipt sends swallow every exception by design, so
    #     a dead transport is otherwise invisible; this authenticates once per
    #     boot and caches WHICH stage failed (connect = port blocked, login =
    #     wrong credentials) for /api/v1/_meta/observability. Same fire-and-
    #     forget shape as the JWKS pre-warm above: Railway's healthcheck hits
    #     /api/v1/health, so nothing here may delay readiness. The coroutine
    #     swallows everything internally and no-ops when unconfigured; the task
    #     reference is kept only to prevent GC.
    app.state.smtp_probe_task = asyncio.create_task(run_smtp_probe_once())

    # 1e. LOGFIRE_TOKEN validity probe — one-shot, fire-and-forget, ≤5s. Span
    #     export is async and non-fatal, so a revoked token looks IDENTICAL to
    #     a healthy deploy from the outside: configure() succeeds, the boot
    #     span "emits", and the 401 only ever appears on the exporter's
    #     background thread. That is how telemetry stayed dark for six days.
    #     This authenticates once per boot so /api/v1/_meta/observability can
    #     report `telemetry_ok` honestly. Same fire-and-forget contract as the
    #     probes above: never blocks readiness, never raises.
    app.state.logfire_probe_task = asyncio.create_task(run_logfire_token_probe_once())

    # 2. Redis — supervised. app.state.redis is the singleton client when
    #    healthy, None when down. A background task owns the transitions, so
    #    startup is NOT gated on Redis at all (a dead Redis no longer blocks
    #    boot). Per-request fail-open covers the ≤~45s detection window.
    app.state.redis = None
    redis_client = get_async_redis_client()   # singleton; auto-reconnects per command

    async def _redis_supervisor() -> None:
        backoff, was_down_logged, failures = 1.0, False, 0
        while True:
            try:
                await redis_client.ping()
                if app.state.redis is None:
                    app.state.redis = redis_client
                    logger.info("Redis %s — rate limiting enabled",
                                "recovered" if was_down_logged else "client ready")
                    was_down_logged = False
                failures, backoff = 0, 1.0
                await asyncio.sleep(15)            # healthy: poll every 15s
            except asyncio.CancelledError:
                raise
            except Exception as e:                 # noqa: BLE001
                failures += 1
                if app.state.redis is not None and failures >= 3:
                    app.state.redis = None         # stop per-request hammering
                if not was_down_logged:
                    logger.warning("Redis unavailable (failure %d): %s — "
                                   "rate limiting disabled, reconnecting with backoff",
                                   failures, e)
                    was_down_logged = True
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

    app.state.redis_supervisor = asyncio.create_task(_redis_supervisor())

    # 3. APScheduler — daily PDF-attachment retention sweep. Purges the storage
    #    FILE of workspace PDF attachments past their window; the DB row and its
    #    OCR text (content_md) survive, because that text is what the agents
    #    read and message_attachments cascades off the row. Runs in-process; the
    #    backend is single-worker so the job fires exactly once per day.
    scheduler = AsyncIOScheduler()

    async def _run_pdf_cleanup() -> None:
        # cleanup_old_pdf_attachments uses the sync Supabase client and does
        # network I/O — run it off the event loop so the scheduler tick never
        # blocks request handling.
        try:
            await asyncio.to_thread(
                cleanup_old_pdf_attachments, app.state.supabase
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("PDF cleanup job failed: %s", e)

    scheduler.add_job(
        _run_pdf_cleanup,
        trigger=CronTrigger(hour=3, minute=0),  # daily at 03:00 UTC
        id="pdf_attachment_cleanup",
        replace_existing=True,
    )

    # 4. APScheduler — daily upload reconciler. Sweeps case_documents +
    #    workspace_items rows stuck in 'uploading' status for > 24h. For each
    #    stuck row: HEADs storage, promotes to 'ready' if the bytes match
    #    (auto-recovery for crashed-browser case), otherwise soft-deletes.
    #    Offset 15 minutes after the PDF cleanup so the two jobs don't fight
    #    for the same postgrest connection pool.
    async def _run_upload_reconciler() -> None:
        try:
            await asyncio.to_thread(
                reconcile_stuck_uploads, app.state.supabase
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("Upload reconciler job failed: %s", e)

    scheduler.add_job(
        _run_upload_reconciler,
        trigger=CronTrigger(hour=3, minute=15),  # daily at 03:15 UTC
        id="upload_reconciler",
        replace_existing=True,
    )

    # 5. APScheduler — daily summary-NULL sweep. Re-runs the summarizer on
    #    workspace items left with summary IS NULL (dropped pg_net webhook or a
    #    persist that failed after the LLM call). Bounded at SWEEP_CAP/day.
    #    Offset 30 min after the PDF/upload jobs so the three never contend for
    #    the same postgrest connection pool.
    async def _run_summary_sweep() -> None:
        try:
            stats = await sweep_missing_summaries(app.state.supabase)
            logger.info("Summary NULL sweep complete: %s", stats)
        except Exception as e:  # noqa: BLE001
            logger.warning("Summary NULL sweep failed: %s", e)

    scheduler.add_job(
        _run_summary_sweep,
        trigger=CronTrigger(hour=3, minute=30),  # daily at 03:30 UTC
        id="summary_null_sweep",
        replace_existing=True,
    )

    # 6. APScheduler — daily account-purge sweep. Hard-deletes accounts whose
    #    30-day deletion grace period has expired (storage → purge RPC →
    #    auth.admin.delete_user). Offset 45 min past the other jobs so the four
    #    never contend for the same postgrest connection pool.
    async def _run_account_purge() -> None:
        try:
            stats = await asyncio.to_thread(
                purge_expired_accounts, app.state.supabase
            )
            logger.info("Account purge sweep complete: %s", stats)
        except Exception as e:  # noqa: BLE001
            logger.warning("Account purge sweep failed: %s", e)

    scheduler.add_job(
        _run_account_purge,
        trigger=CronTrigger(hour=3, minute=45),  # daily at 03:45 UTC
        id="account_purge",
        replace_existing=True,
    )

    # 6b. APScheduler — subscription auto-renewal (pro/max), every 15 minutes.
    #     `.claude/plans/subscription_auto_renewal.md` §7 +
    #     `renewal_retry_grace.md` §4. THIS JOB MOVES REAL MONEY, so it is
    #     registered ONLY when the master kill-switch is on: with
    #     SUBSCRIPTION_AUTO_RENEWAL_ENABLED false the scheduler never learns
    #     about it, there is no tick, no query and no reachable path to a card.
    #     Do not flip the flag until Moyasar has confirmed tokenization + MIT in
    #     writing (plan §4) and migrations 132 + 196 are applied to prod.
    #
    #     Every 15 minutes because the job charges AT expiry and retries at
    #     +12h / +24h from that attempt — a daily tick put the first attempt up
    #     to a day early and slipped every retry by a day (prod 2026-10-28/29).
    #     A tick with nothing due is two indexed selects, so the cost is nil; the
    #     15-minute offset of the 03:xx jobs above is moot for a job this light.
    #
    #     Awaited directly rather than wrapped in asyncio.to_thread (unlike the
    #     PDF/purge jobs): the sweep is a coroutine — it makes async HTTP calls
    #     to Moyasar — and every DB touch inside it is already offloaded through
    #     run_db(). Same shape as the summary sweep above.
    if settings.SUBSCRIPTION_AUTO_RENEWAL_ENABLED:
        async def _run_subscription_renewals() -> None:
            try:
                from backend.app.services.renewal_service import run_due_renewals

                stats = await run_due_renewals(app.state.supabase)
                # 96 ticks a day: an empty one is DEBUG, a busy one INFO.
                logger.log(
                    logging.INFO if stats.get("scanned") or stats.get("error")
                    else logging.DEBUG,
                    "Subscription renewal sweep complete: %s", stats,
                )
            except Exception as e:  # noqa: BLE001
                logger.exception("Subscription renewal sweep failed: %s", e)

        scheduler.add_job(
            _run_subscription_renewals,
            trigger=CronTrigger(minute="*/15"),  # :00 :15 :30 :45, every hour, UTC
            id="subscription_renewals",
            replace_existing=True,
            # A tick that overruns must never overlap the next one: two
            # concurrent sweeps would race on the same due rows. The DB unique
            # index makes a double charge impossible anyway, but not overlapping
            # is cheaper than relying on the backstop.
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        logger.warning(
            "AUTO-RENEWAL IS ON — stored cards are charged at term expiry "
            "(sweep every 15 min)"
        )
    else:
        logger.info(
            "Auto-renewal disabled (SUBSCRIPTION_AUTO_RENEWAL_ENABLED=false) — "
            "no renewal job registered, no card is stored or charged"
        )

    # 6b'. APScheduler — start web plans that waited for an App Store /
    #      Google Play plan to end (migration 255, owner 2026-12-19). Every 5
    #      minutes, whatever the auto-renewal flag says: these plans are already
    #      PAID, and the job only grants them (grant_plan) — it never charges.
    #      The store reconcile starts one the moment the app plan's expiry
    #      lands; this is the clock for everything else. A tick with nothing
    #      waiting is one indexed select (paid + unfulfilled).
    async def _run_deferred_activation() -> None:
        try:
            from backend.app.services.payment_service import activate_due_deferred_payments

            await activate_due_deferred_payments(app.state.supabase)
        except Exception as e:  # noqa: BLE001
            logger.exception("Deferred web-plan activation failed: %s", e)

    scheduler.add_job(
        _run_deferred_activation,
        trigger=CronTrigger(minute="*/5"),
        id="deferred_plan_activation",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=600,
    )

    # 6c. APScheduler — daily analytics retention purge. Deletes
    #     `analytics_events` rows older than 180 days
    #     (analytics_service.RETENTION_DAYS). Retention is not decoration here:
    #     the table holds behavioural data captured without a persistent
    #     identifier precisely so it stays aggregate measurement rather than
    #     profiling (product_analytics.md §2), and an unbounded raw-event table
    #     quietly turns that into a growing PDPL exposure.
    #
    #     04:00 UTC — 15 min after the account purge, so the five daily jobs
    #     never contend for the same postgrest connection pool. Runs through
    #     to_thread (sync Supabase client) and swallows its own failures, like
    #     the PDF/purge jobs.
    async def _run_analytics_purge() -> None:
        try:
            stats = await asyncio.to_thread(
                purge_old_analytics_events, app.state.supabase
            )
            logger.info("Analytics retention purge complete: %s", stats)
        except Exception as e:  # noqa: BLE001
            logger.warning("Analytics retention purge failed: %s", e)

    scheduler.add_job(
        _run_analytics_purge,
        trigger=CronTrigger(hour=4, minute=0),  # daily at 04:00 UTC
        id="analytics_events_purge",
        replace_existing=True,
    )

    # 6d. APScheduler — daily X Conversions API retry (migration 172, X7).
    #     Re-sends SignUp / first-Purchase rows whose *_sent_at is still NULL
    #     with the original event time; X dedupes on conversion_id. A no-op
    #     while X_CONVERSIONS_ENABLED is false.
    async def _run_x_conversions_retry() -> None:
        try:
            from backend.app.services.x_conversions_service import retry_pending

            stats = await retry_pending(app.state.supabase)
            logger.info("X conversions retry complete: %s", stats)
        except Exception as e:  # noqa: BLE001
            logger.warning("X conversions retry failed: %s", e)

    scheduler.add_job(
        _run_x_conversions_retry,
        trigger=CronTrigger(hour=4, minute=15),  # daily at 04:15 UTC
        id="x_conversions_retry",
        replace_existing=True,
    )

    # 7. APScheduler — one-shot startup catch-up for the upload reconciler. The
    #    03:15 cron silently skips a day whenever the process restarts across
    #    it; the reconciler is idempotent and cheap, so run it once shortly
    #    after every boot. The 60s base delay lets the app warm; the 0–30s
    #    jitter avoids a thundering herd if replicas ever exist. Reuses the same
    #    _run_upload_reconciler wrapper (to_thread + swallow).
    scheduler.add_job(
        _run_upload_reconciler,
        trigger=DateTrigger(
            run_date=datetime.now(timezone.utc)
            + timedelta(seconds=60 + random.uniform(0, 30))
        ),
        id="upload_reconciler_startup",
        replace_existing=True,
    )

    # 8. APScheduler — one-shot startup catch-up for stuck blog-post jobs. The
    #    in-process worker tasks die with the process on a restart, stranding any
    #    job left in 'queued'/'processing'. This sweep re-spawns them (or fails a
    #    crash-looping one after _MAX_JOB_ATTEMPTS). Safe no-op when
    #    EDITORIAL_BOT_USER_ID is unset (dev) — nothing can generate, so the
    #    sweep skips gracefully. Mirrors the upload-reconciler boot catch-up.
    async def _run_blog_job_catchup() -> None:
        try:
            from backend.app.api.deepsearch_api.service import catchup_stuck_jobs

            stats = await catchup_stuck_jobs(app.state.supabase)
            logger.info("Blog-post job catch-up complete: %s", stats)
        except Exception as e:  # noqa: BLE001
            logger.warning("Blog-post job catch-up failed: %s", e)

    scheduler.add_job(
        _run_blog_job_catchup,
        trigger=DateTrigger(
            run_date=datetime.now(timezone.utc)
            + timedelta(seconds=75 + random.uniform(0, 30))
        ),
        id="blog_job_catchup_startup",
        replace_existing=True,
    )

    # 9. APScheduler — one-shot startup catch-up for the account purge. Same
    #    rationale as the upload reconciler's: the 03:45 cron silently skips a
    #    day whenever the process restarts across it, and a purge that runs a
    #    day late is a PDPL erasure-deadline miss. The sweep is idempotent
    #    (users row survives until the terminal auth delete), so re-running on
    #    every boot is safe. Staggered last, after the other boot catch-ups.
    scheduler.add_job(
        _run_account_purge,
        trigger=DateTrigger(
            run_date=datetime.now(timezone.utc)
            + timedelta(seconds=90 + random.uniform(0, 30))
        ),
        id="account_purge_startup",
        replace_existing=True,
    )

    # 10. APScheduler — «تجدّد رصيدك» app push (migration 249). Every 5 min:
    #     users whose points ran out and are back get one push. The tick is a
    #     no-op (no DB read) unless QUOTA_RESET_PUSH_ENABLED and
    #     EXPO_PUSH_ENABLED are both on.
    async def _run_quota_reset_notices() -> None:
        try:
            stats = await run_due_notices(app.state.supabase)
            if stats:
                logger.info("Quota reset notices: %s", stats)
        except Exception as e:  # noqa: BLE001
            logger.warning("Quota reset notices failed: %s", e)

    scheduler.add_job(
        _run_quota_reset_notices,
        trigger=CronTrigger(minute="*/5"),
        id="quota_reset_notices",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=600,
    )

    scheduler.start()
    app.state.scheduler = scheduler
    logger.info(
        "Scheduler started — PDF cleanup 03:00, upload reconciler 03:15, "
        "summary sweep 03:30, account purge 03:45, analytics purge 04:00, X conversions retry 04:15 UTC, "
        "quota-reset notices every 5 min%s, + one-shot "
        "upload-reconciler, blog-job & account-purge catch-up on boot",
        ", subscription renewals every 15 min" if settings.SUBSCRIPTION_AUTO_RENEWAL_ENABLED else "",
    )

    logger.info(
        "Backend started — env=%s port=%s",
        settings.ENVIRONMENT,
        settings.PORT,
    )

    yield  # ---- app is running ----

    # --- SHUTDOWN ---
    if getattr(app.state, "scheduler", None) is not None:
        app.state.scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")

    # Stop the Redis supervisor, then close the SINGLETON client — NOT
    # app.state.redis, which is None mid-outage even though the client object
    # still exists and holds open connections.
    supervisor = getattr(app.state, "redis_supervisor", None)
    if supervisor is not None:
        supervisor.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await supervisor
    try:
        await redis_client.close()
        logger.info("Redis connection closed")
    except Exception as e:  # noqa: BLE001
        logger.warning("Redis close failed during shutdown: %s", e)

    # The JWKS pre-warm task self-completes in ≤5s; nothing to await. Don't
    # crash if it is somehow still pending — it holds no resources worth
    # blocking shutdown on.

    logger.info("Backend shutdown complete")


# ============================================
# APP FACTORY
# ============================================

def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    settings = get_settings()

    # Payment-provider mode guard — BEFORE anything else is built, because the
    # failure mode it prevents is "charged real cards from a dev box".
    # api.moyasar.com serves test and live from the SAME host; only the key
    # prefix decides. This refuses to boot on (a) a secret/publishable key pair
    # from different modes, or (b) any _live_ key outside production. With no
    # Moyasar keys set it is a silent no-op and payments are simply closed.
    from backend.app.services.payment_service import verify_moyasar_config

    verify_moyasar_config(settings)

    application = FastAPI(
        title="Luna Legal AI — Backend",
        description="FastAPI backend for Luna Legal AI RAG application",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.DEBUG else None,
        redoc_url="/redoc" if settings.DEBUG else None,
        # The schema is the whole API map (every route and parameter). Turning
        # off the two viewers above does NOT turn it off — it stayed public
        # until 2026-12-09, and scanners were downloading it.
        openapi_url="/openapi.json" if settings.DEBUG else None,
    )

    # ------------------------------------------
    # Middleware — order matters. Starlette's add_middleware() is LIFO: the
    # LAST middleware added is the OUTERMOST (first to see each request). The
    # `@app.middleware("http")` decorators below are added first, so they end
    # up innermost. Effective request order (outer → inner) is:
    #   CORS → origin lock → Logfire/OTEL spans → rate limit → security headers
    #   → request-id → app-version gate
    # CORS is added LAST on purpose — see the note at its add_middleware call.
    # ------------------------------------------

    # 0. Native-app minimum-version gate (mobile/04 §U2) — added FIRST so it is
    #    the INNERMOST layer: its 426 still carries X-Request-ID + the security
    #    headers, and the rate limiter has already metered the call. Requests
    #    without X-App-Platform (the whole web) pass through untouched.
    from backend.app.middleware.app_version import AppVersionGateMiddleware
    application.add_middleware(AppVersionGateMiddleware)

    # 1. Request-ID middleware (custom, added as raw ASGI middleware)
    @application.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        request.state.request_id = request_id
        # Publish caller IP + User-Agent on ContextVars so write_audit_log() can
        # fill audit_logs.ip_address / user_agent without every service call site
        # having to thread a Request through. Innermost middleware, so this runs
        # after the rate limiter and origin lock have already vetted the request.
        capture_request_context(request)
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    # 2. Security headers middleware
    @application.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    # 3. Rate limiting middleware
    from backend.app.middleware.rate_limit import RateLimitMiddleware
    application.add_middleware(RateLimitMiddleware)

    # 4. Logfire FastAPI instrumentation — adds request spans + tags
    instrument_fastapi_app(application)

    # 5. Origin lock — added second-to-last, so it sits just INSIDE CORS and
    #     OUTSIDE everything else. Rationale for that exact slot:
    #       * It must NOT be outside CORS. CORS stays outermost so it answers
    #         OPTIONS preflights itself (see the note below — an OTEL preflight
    #         crash once 500'd every preflight and took production logins down).
    #         Preflights carry no custom headers, so a lock above CORS would
    #         403 every one of them and break the browser app entirely.
    #       * It should be as far OUT as that allows: a request that skipped the
    #         edge is refused before it can cost a Logfire span, a Redis
    #         round-trip in the rate limiter, or any routing/DB work.
    #     Disabled by default (EDGE_SECRET unset ⇒ pure pass-through) — see
    #     middleware/origin_lock.py. Setting EDGE_SECRET with ORIGIN_LOCK_MODE
    #     unset enforces at once, so set ORIGIN_LOCK_MODE=observe first.
    from backend.app.middleware.origin_lock import OriginLockMiddleware
    application.add_middleware(OriginLockMiddleware)

    # 6. CORS middleware — added LAST so it is the OUTERMOST middleware.
    #     CORS MUST wrap the Logfire/OpenTelemetry instrumentation so it can
    #     answer OPTIONS preflights itself and short-circuit BEFORE the request
    #     reaches the OTEL ASGI layer. That layer computes a span name via
    #     _get_route_details(scope) at the very start of every request, and on a
    #     preflight to any *included-router* path (auth, conversations, …) it
    #     hits an `_IncludedRouter` object that has no `.path` attribute and
    #     raises AttributeError → bare 500. A 500 preflight makes the browser
    #     block the real request, so every cross-origin login/API call fails
    #     (only /health — a route defined directly on the app, with a real
    #     `.path` — survived). Outermost CORS means preflights never reach the
    #     instrumentation, so this is robust to the OTEL/FastAPI version skew
    #     that introduced the crash.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "X-Request-ID"],
        expose_headers=["X-Request-ID", "X-RateLimit-Remaining", "X-RateLimit-Reset"],
    )

    # ------------------------------------------
    # Exception handlers
    # ------------------------------------------

    from backend.app.errors import (
        LunaHTTPException,
        luna_exception_handler,
        MSG_SERVICE_UNAVAILABLE,
    )
    application.add_exception_handler(LunaHTTPException, luna_exception_handler)

    # DbDeadlineExceeded → 503 SERVICE_UNAVAILABLE. A dependency failure (DB
    # outage / pool exhaustion) is NOT a user error — surface it as a transient
    # 503 with the canonical Arabic outage string. shared/db/run.py raises this
    # but cannot import backend.app.errors, so the mapping lives here.
    from shared.db.run import DbDeadlineExceeded

    @application.exception_handler(DbDeadlineExceeded)
    async def db_deadline_handler(request: Request, exc: DbDeadlineExceeded):
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "SERVICE_UNAVAILABLE",
                    "message": MSG_SERVICE_UNAVAILABLE,
                    "status": 503,
                },
                "detail": MSG_SERVICE_UNAVAILABLE,
            },
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled exception: %s", exc)
        detail_msg = "حدث خطأ داخلي في الخادم"
        return JSONResponse(
            status_code=500,
            content={
                "error": {"code": "INTERNAL_ERROR", "message": detail_msg, "status": 500},
                "detail": detail_msg,
            },
        )

    # ------------------------------------------
    # Routes
    # ------------------------------------------

    # Health check (no auth required). Returns the resolved environment label
    # so a `curl /api/v1/health` from any environment instantly proves which
    # backend you're actually talking to — the localhost/Railway routing
    # ambiguity that triggered Wave-9 tracking-reliability work.
    @application.get("/api/v1/health", tags=["health"])
    async def health_check():
        status = observability_status()
        return {
            "status": "ok",
            "service": status["service_name"],
            "version": status["service_version"],
            "environment": status["environment"],
        }

    # Observability self-check — exposes the live Logfire wiring so a
    # silently-broken deploy (no token, failed SDK instrument) shows up as
    # `configured: false` instead of as a quiet zero-span deploy.
    #
    # Two views. Anonymous callers get the labels /health already returns plus
    # the deployed commit. The full snapshot holds no secret values, but it
    # tells a reader that telemetry is dark, which payment-key mode is live and
    # that the SMTP login is failing — so it goes only to a caller that sends
    # INTERNAL_WEBHOOK_SECRET as `X-Webhook-Secret` (unset secret = never), or
    # to anyone in DEBUG, the same switch that opens /docs.
    # `no-store`: the body depends on a header, so the edge must never cache it.
    from backend.app.api.internal_webhooks import webhook_secret_matches

    @application.get("/api/v1/_meta/observability", tags=["health"])
    async def observability_check(request: Request):
        full = settings.DEBUG or webhook_secret_matches(
            request.headers.get("x-webhook-secret")
        )
        body = observability_status() if full else public_observability_status()
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    # Auth router
    from backend.app.api.auth import router as auth_router

    application.include_router(
        auth_router,
        prefix="/api/v1/auth",
        tags=["auth"],
    )

    # Native app config (mobile/04 §U1) — PUBLIC, no auth, cacheable 5 min.
    # Exempt from the 426 gate so an outdated app can still read the store link.
    from backend.app.api.app_config import router as app_config_router

    application.include_router(
        app_config_router,
        prefix="/api/v1",
        tags=["app"],
    )

    # Cases router
    from backend.app.api.cases import router as cases_router

    application.include_router(
        cases_router,
        prefix="/api/v1/cases",
        tags=["cases"],
    )

    # Conversations router
    from backend.app.api.conversations import router as conversations_router

    application.include_router(
        conversations_router,
        prefix="/api/v1/conversations",
        tags=["conversations"],
    )

    # Messages router
    from backend.app.api.messages import router as messages_router

    application.include_router(
        messages_router,
        prefix="/api/v1",
        tags=["messages"],
    )

    # Documents router
    from backend.app.api.documents import router as documents_router

    application.include_router(
        documents_router,
        prefix="/api/v1",
        tags=["documents"],
    )

    # Memories router
    from backend.app.api.memories import router as memories_router

    application.include_router(
        memories_router,
        prefix="/api/v1",
        tags=["memories"],
    )

    # Workspace router (post-026 schema -- /workspace paths)
    from backend.app.api.workspace import router as workspace_router

    application.include_router(
        workspace_router,
        prefix="/api/v1",
        tags=["workspace"],
    )

    # «ملفاتي» — the user's files (.claude/plans/my_files.md). Reads today's
    # workspace_items attachment rows; every route 404s while MY_FILES_ENABLED
    # is off for the caller.
    from backend.app.api.files import router as files_router

    application.include_router(
        files_router,
        prefix="/api/v1",
        tags=["files"],
    )

    # Public blog wing (مدونة ريحان — .claude/plans/blog_subjects.md). The
    # versioned `public_blogs` table + its subject taxonomy. Every route here is
    # ANONYMOUS by design (no auth dependency), same posture as
    # /public/blog/{token} below.
    #
    # This wing OWNS `GET /public/blogs` now: api/blog.py's `blog_posts` gallery
    # of the same path was deleted rather than shadowed, so there is exactly one
    # handler and the OpenAPI document (which is keyed by PATH, not by
    # registration order) describes the one that actually runs.
    from backend.app.api.public_blogs import router as public_blogs_router

    application.include_router(
        public_blogs_router,
        prefix="/api/v1",
        tags=["public-blogs"],
    )

    # Blog router (مدونة — public share-by-link). The public GET
    # /public/blog/{token} has no auth dependency by design.
    from backend.app.api.blog import router as blog_router

    application.include_router(
        blog_router,
        prefix="/api/v1",
        tags=["blog"],
    )

    # Case-B library carrier (simple_search_family.md §8 / §12a C3) — carries a
    # public library page into a conversation as a kind='references' item.
    # AUTHED; the router declares no prefix of its own, so it is mounted under
    # /api/v1 the same way blog/workspace are.
    from backend.app.api.library_items import router as library_items_router

    application.include_router(
        library_items_router,
        prefix="/api/v1",
        tags=["library-items"],
    )

    # Public SEO library router (sitemap feed — Phase 0). The public GET
    # /public/library/sitemap/{section} has no auth dependency by design. The
    # router already declares prefix="/api/v1" itself, so it is mounted WITHOUT
    # an extra prefix here (re-adding one would double the path).
    from backend.app.api.public_library import router as public_library_router

    application.include_router(
        public_library_router,
        tags=["library"],
    )

    # «مكتبتي» — the user's library shelf (access-tiers Phase B2). AUTHED only,
    # every response `private, no-store` (per-user rows must never reach a
    # shared/ISR cache). The router declares prefix="/api/v1" itself, so it is
    # mounted WITHOUT an extra prefix (same as public_library above).
    from backend.app.api.library_mine import router as library_mine_router

    application.include_router(
        library_mine_router,
        tags=["library-mine"],
    )

    # Shared BM25 navigation search (bm25_navigation_search.md Wave B). BOTH
    # endpoints are AUTHED — search is registered-only (D9) — and both are
    # `private, no-store`. The router declares prefix="/api/v1" itself, so it is
    # mounted WITHOUT an extra prefix (same as public_library above).
    # ⚠ Requires migration 111 to be applied: the routes call the bm25_search()
    # RPC, and a backend deployed ahead of the migration 500s on every search.
    from backend.app.api.search import router as search_router

    application.include_router(
        search_router,
        tags=["search"],
    )

    # اسأل ريحان — anonymous ask popup + post-signup claim (SEO Library Phase 4).
    # POST /public/ask + GET /public/ask/{id} are anon (no auth dep by design);
    # POST /ask/claim is authed. The router declares prefix="/api/v1" itself, so
    # it is mounted WITHOUT an extra prefix (same as public_library above).
    from backend.app.api.public_ask import router as public_ask_router

    application.include_router(
        public_ask_router,
        tags=["public-ask"],
    )

    # Product analytics beacon (product_analytics.md Phase 0). POST
    # /public/events is anonymous by design — no auth dep — and ALWAYS answers
    # 204, so a tracker failure can never degrade a page (§7 T9). The router
    # declares prefix="/api/v1" itself, so it is mounted WITHOUT an extra prefix
    # (same as public_ask above).
    # ⚠ Requires migration 138 to be applied FIRST (§7 T10): a backend deployed
    # ahead of the table would fail every insert — silently, since the endpoint
    # swallows write errors, so the symptom is an empty table, not an alarm.
    from backend.app.api.analytics import router as analytics_router

    application.include_router(
        analytics_router,
        tags=["analytics"],
    )

    # Marketing-email unsubscribe link (email program T6). Unsubscribe only —
    # opting back in is the signed-in Settings switch, never a link.
    # Anonymous by design — the HMAC token in the link is the credential; GET
    # only renders, POST writes. Declares prefix="/api/v1" itself, so no extra
    # prefix. ⚠ Requires migration 167 FIRST (the consent_* columns).
    from backend.app.api.email_prefs import router as email_prefs_router

    application.include_router(
        email_prefs_router,
        tags=["email-prefs"],
    )

    # Signup attribution + X Conversions API (migration 172). The public route
    # is JWT-authed and always answers 200; the internal one runs the retry by
    # hand (X-Webhook-Secret). Both routers declare their own prefixes.
    from backend.app.api.attribution import (
        internal_router as attribution_internal_router,
        router as attribution_router,
    )

    application.include_router(attribution_router)
    application.include_router(attribution_internal_router)

    # Preferences + Templates router
    from backend.app.api.preferences import router as preferences_router

    application.include_router(
        preferences_router,
        prefix="/api/v1",
        tags=["preferences"],
    )

    # Usage limits — read-only snapshot for the Settings → حدود الاستخدام dialog.
    from backend.app.api.usage import router as usage_router

    application.include_router(
        usage_router,
        prefix="/api/v1",
        tags=["usage"],
    )

    # Plans — activation-code redemption (Settings → تفعيل برمز).
    from backend.app.api.plans import router as plans_router

    application.include_router(
        plans_router,
        prefix="/api/v1",
        tags=["plans"],
    )

    # Payments — Moyasar one-time checkout (moyasar_payments.md Phase C).
    # Mounted right after plans: they are two doors into the same
    # user_subscriptions row (a code redemption and a purchase both end in
    # grant_plan). POST /webhook/moyasar carries NO JWT dependency by design —
    # it authenticates on a shared secret inside the body — so it must stay
    # carved out of any edge challenge rule, like /internal/*.
    from backend.app.api.payments import router as payments_router
    # In-app purchases (mobile/08_phase4b_build_spec.md §2): RevenueCat webhook
    # (NO JWT — carve it out of edge challenges like /webhook/moyasar),
    # app-offers, app-sync. Same prefix, included FIRST so its literal paths
    # can never be shadowed by payments' /{payment_id}/… templates.
    from backend.app.api.store_payments import router as store_payments_router

    application.include_router(store_payments_router, prefix="/api/v1/payments", tags=["payments"])
    application.include_router(
        payments_router,
        prefix="/api/v1/payments",
        tags=["payments"],
    )

    # Web push «إجابتك جاهزة» (pwa_step1.md §1D) — AUTHED subscription CRUD +
    # the VAPID public key. ⚠ Requires migration 165 (push_subscriptions).
    from backend.app.api.push import router as push_router

    application.include_router(
        push_router,
        prefix="/api/v1",
        tags=["push"],
    )

    # «رسائل ريحان» — product announcements (announcements.md). AUTHED.
    # ⚠ Requires migration 189 (announcements + get_user_announcements RPC).
    from backend.app.api.announcements import router as announcements_router

    application.include_router(
        announcements_router,
        prefix="/api/v1",
        tags=["announcements"],
    )

    # Templates router (قوالبي — per-user markdown templates)
    from backend.app.api.templates import router as templates_router

    application.include_router(
        templates_router,
        prefix="/api/v1",
        tags=["templates"],
    )

    # Document export (PDF / Word) — document_export_pdf_word.md. The renderers
    # (WeasyPrint, pandoc) are imported lazily inside the service, so a missing
    # native lib breaks export only (503), never this import.
    from backend.app.api.export import router as export_router

    application.include_router(
        export_router,
        prefix="/api/v1",
        tags=["export"],
    )

    # Internal webhooks — invoked by Supabase database triggers, NOT end users.
    # Auth via X-Webhook-Secret header. Lives under /internal/ to keep it
    # visually separate from /api/v1/.
    from backend.app.api.internal_webhooks import router as internal_webhooks_router

    application.include_router(
        internal_webhooks_router,
        prefix="/internal",
        tags=["internal"],
    )

    # Blog-Post Generation API — service-authed (EDITORIAL_SERVICE_KEY), NOT for
    # end users. Turns a legal question into a private/unlisted blog_posts
    # snapshot by driving the same generation pipeline an in-app message uses.
    # Mounted under /internal (next to the webhooks) to keep service-key routes
    # visually separate from the JWT /api/v1 surface.
    from backend.app.api.deepsearch_api.router import router as deepsearch_api_router

    application.include_router(
        deepsearch_api_router,
        prefix="/internal",
        tags=["deepsearch-api"],
    )

    return application


# Create the app instance (used by uvicorn)
app = create_app()


# ============================================
# CLI entry point (python -m backend.app.main)
# ============================================

if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    port = int(os.environ.get("PORT", settings.PORT))
    uvicorn.run(
        "backend.app.main:app",
        host="0.0.0.0",
        port=port,
        reload=settings.DEBUG,
        log_level=settings.LOG_LEVEL.lower(),
    )

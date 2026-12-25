"""
Centralized configuration for the Legal AI RAG application.
All environment variables are defined, validated, and documented here.
Uses Pydantic Settings for type-safe configuration.
"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables.
    All config for backend, agents, and shared utilities.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",  # Ignore unknown env vars
        # A validation error otherwise prints the whole environment dict, secrets
        # included, into logs and terminals.
        hide_input_in_errors=True,
    )

    # ========================================
    # APP SETTINGS
    # ========================================
    APP_NAME: str = "Legal AI RAG"
    APP_ENV: str = "development"     # development | staging | production
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"          # DEBUG | INFO | WARNING | ERROR
    PORT: int = 8000

    # CORS
    CORS_ORIGINS: str = "http://localhost:3000"  # Comma-separated origins

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse CORS_ORIGINS into a list."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]

    # Public-facing web (frontend) origin. Used to build absolute share URLs
    # (e.g. the مدونة / public share-by-link page at /blog/{token}). Defaults
    # to the prod frontend; override to http://localhost:3000 for local dev.
    # No trailing slash (the validator strips it).
    PUBLIC_WEB_URL: str = "https://rayhanai.com"

    @field_validator("PUBLIC_WEB_URL")
    @classmethod
    def validate_public_web_url(cls, v: str) -> str:
        return (v or "").rstrip("/")

    # ========================================
    # SUPABASE
    # ========================================
    SUPABASE_URL: str                        # https://xxx.supabase.co
    SUPABASE_ANON_KEY: str                   # Public anon key
    SUPABASE_SERVICE_KEY: str                # Service role key (secret!)
    SUPABASE_JWT_SECRET: str                 # JWT secret for token verification
    SUPABASE_DB_URL: Optional[str] = None    # Direct Postgres URL (for migrations)

    @field_validator("SUPABASE_URL")
    @classmethod
    def validate_supabase_url(cls, v: str) -> str:
        if not v.startswith("https://") and not v.startswith("http://localhost"):
            raise ValueError("SUPABASE_URL must start with https:// or http://localhost")
        return v.rstrip("/")

    # ========================================
    # REDIS / UPSTASH
    # ========================================
    REDIS_URL: str = "redis://localhost:6379"
    REDIS_PASSWORD: Optional[str] = None

    # ========================================
    # AI / LLM PROVIDERS
    # ========================================

    # OpenRouter (primary LLM gateway)
    OPENROUTER_API_KEY: Optional[str] = None
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    OPENROUTER_DEFAULT_MODEL: str = "anthropic/claude-sonnet-4"

    # Mistral (document extraction)
    MISTRAL_API_KEY: Optional[str] = None
    MISTRAL_MODEL: str = "pixtral-large-latest"
    MISTRAL_OCR_MODEL: str = "mistral-ocr-latest"
    # Pages of a PDF that the user's OCR pages do not cover are read from the
    # PDF's own text layer (free) instead of being skipped, and the message gate
    # no longer refuses a send that carries a PDF (owner, 2026-11-23). False =
    # the page budget as before: those pages skipped, a send refused at 0 left.
    OCR_TEXT_LAYER_OVERFLOW_ENABLED: bool = True

    # OpenAI (embeddings + agents)
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    OPENAI_EMBEDDING_DIMENSIONS: int = 1536

    # Anthropic
    ANTHROPIC_API_KEY: Optional[str] = None

    # Google (Gemini)
    GOOGLE_API_KEY: Optional[str] = None

    # Jina Reranker
    JINA_RERANKER_API_KEY: Optional[str] = None

    # DeepSeek
    DEEPSEEK_API_KEY: Optional[str] = None

    # MiniMax
    MINIMAX_API_KEY: Optional[str] = None

    # Alibaba DashScope — EMBEDDINGS ONLY (text-embedding-v4). The chat/LLM
    # agents moved to the ALIBABA_*_GLOBAL pair below; this key/base now serve
    # only agents/utils/embeddings.py.
    ALIBABA_API_KEY: Optional[str] = None
    ALIBABA_BASE_URL: str = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    ALIBABA_EMBEDDING_MODEL: str = "text-embedding-v4"
    ALIBABA_EMBEDDING_DIMENSIONS: int = 1024

    # Alibaba "global" workspace key + dedicated MaaS endpoint (eu-central-1).
    # ALL chat/LLM agents (Qwen AND DeepSeek-on-Alibaba, via model_registry
    # create_model) use this pair. Embeddings stay on ALIBABA_API_KEY above.
    # When the global key is unset the chat path transparently falls back to the
    # embeddings pair. See agents/model_registry.py create_model() alibaba branch.
    ALIBABA_API_KEY_GLOBAL: Optional[str] = None
    ALIBABA_BASE_URL_GLOBAL: str = "https://ws-pz0iv9oq6gq1mhjy.eu-central-1.maas.aliyuncs.com/compatible-mode/v1"

    # Baseten Model APIs (OpenAI-compatible) — serves DeepSeek V4.1 Flash 1017
    # for the slots pinned to it in agents/utils/agent_models.py. Unset => those
    # cells are skipped and the chain starts at the slot's Alibaba cell.
    BASETEN_API_KEY: Optional[str] = None
    BASETEN_BASE_URL: str = "https://inference.baseten.co/v1"

    # Wafer Serverless (OpenAI-compatible) — serves the same DeepSeek V4.1 Flash
    # 1017 as Baseten. Head of every V4.1 slot (router, expanders,
    # artifact_analyzer, aggregator, writer), with Baseten as backup (see
    # agents/utils/agent_models.py). Zero data retention on every request.
    # Unset => the Wafer cells are skipped and those chains start at Baseten.
    WAFER_API_KEY: Optional[str] = None
    WAFER_BASE_URL: str = "https://pass.wafer.ai/v1"

    # ========================================
    # AGENT FRAMEWORK
    # ========================================
    AGENT_AUTO_ROUTE_MODEL: str = "anthropic/claude-haiku-4-5-20251001"
    AGENT_DEFAULT_MODEL: str = "anthropic/claude-sonnet-4"

    # ========================================
    # FEATURE FLAGS
    # ========================================
    FEATURE_MEMORY_EXTRACTION: bool = True
    FEATURE_DOCUMENT_OCR: bool = True
    FEATURE_COST_TRACKING: bool = True
    FEATURE_AUDIT_LOGGING: bool = True
    FEATURE_RATE_LIMITING: bool = True

    # Global server-side kill-switch for identifier masking (وضع السرية). When
    # False, the codec encode path is a byte-identical passthrough regardless of
    # the per-user preference. Default True (privacy-by-default; the emergency
    # brake if decode misbehaves in prod). Env var name == field name (no
    # validation_alias), so set PRIVACY_MASKING_ENABLED=false to disable.
    PRIVACY_MASKING_ENABLED: bool = True

    # Overall pipeline timeout (seconds) for a single message turn. Bounds the
    # whole handle_message run inside pipeline_producer — even when the client
    # disconnects and the pipeline is detached to the background.
    #
    # This is a BACKSTOP against a hung pipeline, NOT a latency budget. It must
    # sit well above the slowest legitimate turn, because when it fires the turn
    # is DEAD — the user gets an Arabic apology and every LLM call already made
    # is billed with nothing to show for it. There is no recovery path.
    #
    # Raised 420 → 900 on 2026-08-03. The original 420 assumed a ~4-min worst
    # case; measured reality on 2026-08-03 was a SUCCESSFUL deep_search turn at
    # 351s — 84% of the old budget — and two turns killed at exactly 420s
    # (convo 29a8ac77 mid-deep_search, convo c6e4a5fe with writer.execute still
    # outstanding). The budget, not the pipeline, was the binding constraint.
    #
    # Protecting against ONE slow call is not this setting's job — it cannot
    # distinguish "one provider stalled" from "the turn is legitimately long".
    # That belongs in a per-request timeout on the provider HTTP clients
    # (agents/model_registry.py:create_model), which would raise ModelAPIError
    # and let FallbackModel advance to the next cell instead of killing the
    # turn. That is NOT built yet — it needs measured per-slot p99 latency, and
    # llm_calls.duration_ms only started being populated on 2026-08-03
    # (agents/utils/tracking.py, AgentSpan.record_run). Revisit BOTH numbers
    # once a few days of duration_ms data exist.
    #
    # Env-overridable (env var name == field name, no validation_alias): an
    # explicit LUNA_PIPELINE_TIMEOUT_S in Railway overrides this default.
    LUNA_PIPELINE_TIMEOUT_S: float = 900.0

    # The same backstop for a «بحث شامل» plan run (the turn that runs the plan's
    # searches → merge → reply), counted from the turn's start. The plan run lifts
    # its own turn to this when it starts (agents/utils/turn_deadline.py), so the
    # button and the typed label both get it; every other turn keeps the 900 above.
    # Owner 2026-12-10 (30 min): in conv f681c851 the slowest of 3 searches took
    # 449 s, the merge was left 299 s and was dropped (reports only). Note Railway
    # closes the SSE request itself at 15 min; the run then finishes detached and
    # the clients poll for it (PLACEHOLDER_LIVE_CAP_MS, 35 min). Env-overridable.
    LUNA_EXTENDED_TIMEOUT_S: float = 1800.0

    # ========================================
    # RATE LIMITING
    # ========================================
    RATE_LIMIT_MESSAGES_PER_MINUTE: int = 20
    RATE_LIMIT_UPLOADS_PER_HOUR: int = 50

    # ========================================
    # STORAGE
    # ========================================
    MAX_UPLOAD_SIZE_MB: int = 50
    STORAGE_BUCKET_DOCUMENTS: str = "documents"

    # ========================================
    # INTERNAL WEBHOOKS (Supabase trigger → backend)
    # ========================================
    # Shared secret that Postgres triggers attach as ``X-Webhook-Secret`` when
    # POSTing to internal endpoints (e.g. /internal/summarize-workspace-item).
    # MUST be configured both here and via ``ALTER DATABASE ... SET app.webhook_secret = ...``
    # on the Supabase side for the trigger to fire.
    INTERNAL_WEBHOOK_SECRET: Optional[str] = None

    # ========================================
    # EMAIL OTP LOGIN — «الدخول برمز عبر البريد» (Phase A, dev-gated)
    # ========================================
    # Comma-separated, case-insensitive allowlist of emails that may receive a
    # login code via POST /api/v1/auth/otp/request (.claude/plans/email_otp_login.md).
    # This is THE server-side gate — the frontend's device flag is visibility
    # only. Fail-closed: unset/empty => the feature is off and no email is ever
    # sent. Settings is lru_cache'd, so editing the list needs a redeploy.
    EMAIL_OTP_ALLOWED_EMAILS: Optional[str] = None

    @property
    def email_otp_allowlist(self) -> frozenset[str]:
        """Parse EMAIL_OTP_ALLOWED_EMAILS into a lowercased frozenset (empty = off)."""
        if not self.EMAIL_OTP_ALLOWED_EMAILS:
            return frozenset()
        return frozenset(
            e.strip().lower()
            for e in self.EMAIL_OTP_ALLOWED_EMAILS.split(",")
            if e.strip()
        )

    # Phase B 3-state gate (email_otp_login.md §B1). Env var name == field name
    # (no validation_alias). Unset / garbage => "allowlist" == Phase A exactly,
    # so deploying this changes nothing until the env is flipped.
    #   off       — kill switch: /otp/request answers {"sent":true,"fallback":"password"}
    #               to everyone (no email); /otp/verify answers 503.
    #   allowlist — only EMAIL_OTP_ALLOWED_EMAILS get codes (others: silent 200).
    #   open      — any existing account (GoTrue decides; should_create_user=False).
    EMAIL_OTP_MODE: Optional[str] = None

    @property
    def email_otp_mode(self) -> str:
        raw = (self.EMAIL_OTP_MODE or "").strip().lower()
        return raw if raw in ("off", "allowlist", "open") else "allowlist"

    # Caps (§B3.2). All checked before GoTrue is called; all env-overridable.
    OTP_EMAIL_DAILY_MAX: int = 10      # per email / 24h — over: silent {"sent":true}
    OTP_IP_HOURLY_MAX: int = 30        # per client IP / h on /otp/request — over: 429
    OTP_IP_VERIFY_FAIL_MAX: int = 30   # wrong codes per client IP / h, any email — over: 429
    # Global login-code sends per UTC day. Owner 2026-10-12: 60 — below the
    # Resend free tier (100/day) that signup + password-reset emails share.
    # Over: {"sent":true,"fallback":"password"} to everyone. Without Redis the
    # per-process cap is OTP_DAILY_SEND_MAX // 4.
    OTP_DAILY_SEND_MAX: int = 60

    # ========================================
    # MARKETING EMAIL — unsubscribe links
    # ========================================
    # HMAC key for the tokens in /api/v1/public/email/* links. The marketing
    # repo mints the same tokens (marketing/scripts/email_unsub.py), so the two
    # values must match. Fail-closed: unset => every token is invalid and no
    # link can change anything. Rotating it kills every link already sent —
    # links never expire by design, so do not rotate casually.
    EMAIL_LINK_SECRET: Optional[str] = None

    # ========================================
    # EDITORIAL / BLOG-POST GENERATION API
    # ========================================
    # Internal blog-post-jobs API (marketing content generation). Fail-closed on
    # auth like the webhook secret above: if EDITORIAL_SERVICE_KEY is unset,
    # every call is rejected 401. All five are set as Railway env vars on the
    # backend service; the endpoint boots cleanly with them unset.
    EDITORIAL_SERVICE_KEY: Optional[str] = None   # Bearer key for the blog-post-jobs API (fail-closed: unset => all calls 401)
    EDITORIAL_BOT_USER_ID: Optional[str] = None   # public.users.user_id of the editorial bot that owns generated posts
    EDITORIAL_MAX_CONCURRENT_JOBS: int = 2        # in-flight generation cap (protects the single-worker backend)
    EDITORIAL_RATE_LIMIT_PER_HOUR: int = 100      # blog-post submissions per rolling hour
    EDITORIAL_RATE_LIMIT_PER_DAY: int = 300       # blog-post submissions per rolling day

    # ========================================
    # PAYMENTS — MOYASAR (one-time checkout, Wave 1)
    # ========================================
    # HTTP Basic against https://api.moyasar.com/v1 (secret key = username,
    # blank password). THERE IS NO SEPARATE SANDBOX HOST — the key PREFIX is the
    # mode switch: sk_test_/pk_test_ is the sandbox, sk_live_/pk_live_ charges
    # real cards on the same URL. That makes a stray live key in a dev env a
    # money-losing accident, so backend.app.main asserts at boot (via
    # backend.app.services.payment_service.verify_moyasar_config) that both keys
    # share a mode and that no _live_ key boots outside production.
    #
    # Fail-closed when unset: POST /api/v1/payments/checkout returns 503 and
    # POST /api/v1/payments/webhook/moyasar returns 401 — same posture as
    # INTERNAL_WEBHOOK_SECRET above. Nothing else in the app degrades.
    MOYASAR_SECRET_KEY: Optional[str] = None       # sk_test_… / sk_live_… — backend only, never leaves the server
    MOYASAR_PUBLISHABLE_KEY: Optional[str] = None  # pk_test_… / pk_live_… — served to the browser BY /payments/checkout (not NEXT_PUBLIC_*, so test↔live needs no frontend rebuild)
    MOYASAR_WEBHOOK_SECRET: Optional[str] = None   # the dashboard webhook's secret_token — arrives in the JSON BODY (Moyasar sends no HMAC header)
    # Domain registered under Moyasar → Settings → Apple Pay Domains. Sent as
    # `domain_name` to GET /v1/applepay/initiate; Apple rejects a session whose
    # domain isn't the registered one, so this must match the production host.
    MOYASAR_APPLEPAY_DOMAIN: str = "rayhanai.com"
    # Kill-switch while the Apple Pay domain registration awaits approval
    # (2026-08-08). Served to the browser inside the /payments/checkout session
    # — like MOYASAR_PUBLISHABLE_KEY, flipping it is a Railway env change on
    # luna-backend, no frontend rebuild. False = the form never offers Apple
    # Pay and /payments/applepay/session refuses, even on capable Safari.
    MOYASAR_APPLEPAY_ENABLED: bool = False

    # ========================================
    # PAYMENTS — TAMARA (buy now, pay later — YEARLY plans only)
    # ========================================
    # .claude/plans/tamara_bnpl.md. Bearer token against TAMARA_API_URL; the
    # HOST is the mode switch (api.tamara.co = live money,
    # api-sandbox.tamara.co = sandbox). TAMARA_NOTIFICATION_TOKEN is the HS256
    # key Tamara signs every webhook's `tamaraToken` JWT with. TAMARA_PUBLIC_KEY
    # is the PUBLIC key Tamara's official widget runs on (/pay's Tamara box,
    # sent to the browser by design); it must belong to the same environment
    # as TAMARA_API_URL — the page picks the sandbox or live widget script
    # from that host. Unset = the box keeps its own badge + text.
    #
    # TAMARA_ENABLED gates the SALE (the yearly page's button + POST
    # /payments/tamara/checkout): off = nobody is offered Tamara. On +
    # TAMARA_USERS (comma-separated users.user_id) = only those users; on +
    # empty = everyone. Settling, verifying and refunding an order ALREADY
    # made is never gated by it. Fail-closed when the token is unset.
    TAMARA_API_URL: str = "https://api-sandbox.tamara.co"
    TAMARA_API_TOKEN: Optional[str] = None
    TAMARA_NOTIFICATION_TOKEN: Optional[str] = None
    TAMARA_PUBLIC_KEY: Optional[str] = None
    TAMARA_ENABLED: bool = False
    TAMARA_USERS: Optional[str] = None

    # ── X (Twitter) Conversions API — SignUp + first Purchase, twclid ONLY ──
    # marketing/marketing_content/X/ads/request_to_luna_x_conversions.md. The
    # only thing about a user ever sent to X is its own click id (twclid): no
    # email/phone/IP/UA, no price. OFF by default; while off, attribution is
    # still RECORDED (migration 172) and the daily retry delivers it once on.
    # Env var name == field name (no validation_alias).
    X_CONVERSIONS_ENABLED: bool = False
    X_ADS_API_VERSION: str = "12"
    X_ADS_CONSUMER_KEY: Optional[str] = None
    X_ADS_CONSUMER_SECRET: Optional[str] = None
    X_ADS_ACCESS_TOKEN: Optional[str] = None
    X_ADS_ACCESS_SECRET: Optional[str] = None
    X_PIXEL_ID: Optional[str] = None
    X_EVENT_ID_SIGNUP: Optional[str] = None
    X_EVENT_ID_PURCHASE: Optional[str] = None
    # X8 engaged visit (landing visible ≥3 s). Unset → visits are never sent;
    # signup/purchase are unaffected.
    X_EVENT_ID_VISIT: Optional[str] = None

    # ── Auto-renewal (التجديد التلقائي) — pro/max, MASTER KILL-SWITCH ───────
    # `.claude/plans/subscription_auto_renewal.md`. OFF by default and it must
    # STAY off until Moyasar confirms, in writing, all four items in that plan's
    # §4 (tokenization enabled, MIT permitted, mada MIT behaviour, 3DS-on-
    # renewal handling) AND migration 132 is applied to prod.
    #
    # False means, in exactly these words:
    #   * the renewal CronTrigger job is never registered (backend/app/main.py);
    #   * `save_card` is never requested and no token is ever persisted
    #     (payment_method_service.capture_payment_method returns immediately);
    #   * the checkout session answers requires_recurring_consent=false /
    #     recurring_disclosure_ar=null, so the form shows no recurring copy;
    #   * POST /payments/{id}/consent answers a clean {"enabled": false}.
    # No card is stored, no card is charged, and no user-visible string changes.
    #
    # Env var name == field name (no validation_alias), so flipping it is a
    # single Railway env change on luna-backend — no rebuild, no redeploy of the
    # frontend. Flip it ONLY after the live-card renewal smoke in the plan's §11
    # trap 7 has passed.
    SUBSCRIPTION_AUTO_RENEWAL_ENABLED: bool = False

    # ── Receipt emails (Gmail SMTP — Google Workspace) ──────────────────────
    # Plain «إيصال دفع» emails on paid/refunded transitions. Transport is the
    # EXISTING Google Workspace for rayhanai.com (MX smtp.google.com, Google
    # DKIM/SPF already in DNS — verified 2026-08-04), sending AS
    # support@rayhanai.com so customer replies land in a real monitored inbox.
    # RECEIPTS_SMTP_PASSWORD is a Google App Password (needs 2FA on the
    # Workspace account), NOT the account password.
    # Fail-open-silently when unset: payments proceed, no email goes out, one
    # warning is logged. An email failure must never fail a payment.
    RECEIPTS_SMTP_HOST: str = "smtp.gmail.com"
    RECEIPTS_SMTP_PORT: int = 587
    RECEIPTS_SMTP_USER: str = "noreply@rayhanai.com"   # the Workspace mailbox the app password belongs to (owner, 2026-08-04)
    RECEIPTS_SMTP_PASSWORD: Optional[str] = None        # Google App Password — the on/off switch
    RECEIPTS_FROM_EMAIL: str = "noreply@rayhanai.com"   # From: header — must be the authenticated user or its Send-as alias

    # ── Web push «إجابتك جاهزة» (VAPID) — .claude/plans/pwa_step1.md §1D ────
    # Env var name == field name (no validation_alias). Fail-closed-silently:
    # while the keys are unset, GET /api/v1/push/vapid-public-key answers 503
    # and push_service.notify_turn_ready is a no-op — a turn never degrades.
    # Generate a pair with `npx web-push generate-vapid-keys` (URL-safe base64:
    # the public key is the 65-byte uncompressed point, the private key the raw
    # 32-byte scalar — both forms pywebpush/py-vapid accept).
    VAPID_PUBLIC_KEY: Optional[str] = None    # served to the browser by /push/vapid-public-key (not a secret)
    VAPID_PRIVATE_KEY: Optional[str] = None   # backend only, never leaves the server
    VAPID_SUBJECT: Optional[str] = None       # "mailto:support@rayhanai.com" — push services contact this on abuse; defaulted in push_service if unset

    # ── App push «إجابتك جاهزة» (Expo Push Service) — mobile/06_phase3_push.md §3 B ──
    # Env var name == field name (no validation_alias). EXPO_PUSH_ENABLED gates
    # SENDING only: POST /api/v1/push/app-token stores device tokens whatever
    # its value, so the backend deploys dark and is flipped after the device
    # test. EXPO_ACCESS_TOKEN is the expo.dev access token that "Enhanced push
    # security" requires (sent as `Authorization: Bearer`); secret, backend only.
    EXPO_PUSH_ENABLED: bool = False
    EXPO_ACCESS_TOKEN: Optional[str] = None

    # ── «تجدّد رصيدك» app push — owner request 2026-12-13 ─────────────────
    # On: a send refused because the user's points ran out (5-hour session,
    # weekly, or the free plan's 30-day window) is remembered in
    # quota_reset_notices (migration 249); a 5-minute job pushes «تجدّد رصيدك»
    # to the user's app installs once every window has points again — unless
    # they already came back and sent something. App only (owner), and only
    # while EXPO_PUSH_ENABLED is on too. Off: nothing recorded, nothing sent.
    # *_USERS: comma-separated users.user_id; empty = everyone. Env var name ==
    # field name (no validation_alias).
    QUOTA_RESET_PUSH_ENABLED: bool = False
    QUOTA_RESET_PUSH_USERS: Optional[str] = None

    # ── Native app (Expo iOS/Android) version gate — mobile/04 §U1/U2 ───────
    # Served by GET /api/v1/app/config and enforced by
    # backend/app/middleware/app_version.py (426 APP_UPDATE_REQUIRED, ONLY for
    # requests carrying X-App-Platform: ios|android — the web never sends it).
    # Semver strings compared numerically against the NATIVE version
    # (nativeApplicationVersion), not the OTA update id. Env var name == field
    # name (case_sensitive, no validation_alias): set exactly these names on
    # Railway. Settings is lru_cache'd, so a change needs the redeploy Railway
    # does on every variable edit anyway.
    APP_MIN_VERSION_IOS: str = "1.0.0"
    APP_MIN_VERSION_ANDROID: str = "1.0.0"
    APP_LATEST_VERSION_IOS: str = "1.0.0"
    APP_LATEST_VERSION_ANDROID: str = "1.0.0"
    APP_STORE_URL_IOS: str = ""
    APP_STORE_URL_ANDROID: str = ""

    # ── In-app purchases (RevenueCat → Apple / Google) — mobile/08_phase4b_build_spec.md §2.1 ──
    # All optional: with them unset the feature stays dark. Env var name ==
    # field name (no validation_alias). Settings is lru_cache'd, so a change
    # needs the redeploy Railway does on every variable edit anyway.
    #   APP_IAP_ENABLED — kill switch: false → /payments/app-offers answers
    #     enabled:false, /payments/app-sync answers 403 APP_PURCHASES_DISABLED,
    #     /app/config says iap_enabled:false. The webhook still records events.
    #   REVENUECAT_WEBHOOK_AUTH — the exact Authorization header value set in
    #     the RevenueCat dashboard. Unset → the webhook answers 503 (RevenueCat
    #     retries) instead of processing an unauthenticated body.
    #   REVENUECAT_WEBHOOK_HMAC_SECRET — optional per-integration signing secret;
    #     when set, X-RevenueCat-Webhook-Signature is verified too.
    #   REVENUECAT_SECRET_API_KEY — sk_… for REST v1 GET /v1/subscribers/{id}
    #     (the truth re-read). Backend only, never logged.
    #   REVENUECAT_PROJECT_ID — only for the REST v2 API (ops scripts).
    #   IAP_TEST_USER_IDS — the NON-LIVE allowlist: csv of users.user_id whose
    #     sales that moved no real money — Apple / Google SANDBOX (TestFlight,
    #     App Review, license testers) and the RevenueCat Test Store — grant a
    #     plan. Everyone else's non-live sale is ignored (`sandbox_ignored`),
    #     and even an allowlisted one never replaces a running web plan.
    #   STORE_CROSSOVER_AUTO_REFUND — web → app (B5): refund the unused web value
    #     through Moyasar automatically. Off → recorded as pending for an operator.
    #   APPLE_IAP_* — the In-App Purchase key (ES256) for a future intro-offer
    #     eligibility JWS; unused in v1 (spec §2.4). The PEM is `\n`-escaped.
    APP_IAP_ENABLED: bool = False
    REVENUECAT_WEBHOOK_AUTH: Optional[str] = None
    REVENUECAT_WEBHOOK_HMAC_SECRET: Optional[str] = None
    REVENUECAT_SECRET_API_KEY: Optional[str] = None
    REVENUECAT_PROJECT_ID: Optional[str] = None
    IAP_TEST_USER_IDS: Optional[str] = None
    STORE_CROSSOVER_AUTO_REFUND: bool = False
    APPLE_IAP_KEY_ID: Optional[str] = None
    APPLE_IAP_ISSUER_ID: Optional[str] = None
    APPLE_IAP_PRIVATE_KEY: Optional[str] = None
    APPLE_BUNDLE_ID: str = "com.rayhanai.app"

    @property
    def iap_test_user_ids(self) -> frozenset[str]:
        """Parse IAP_TEST_USER_IDS (the non-live allowlist) into a lowercased
        frozenset (empty = nobody)."""
        return frozenset(
            u.strip().lower()
            for u in (self.IAP_TEST_USER_IDS or "").split(",")
            if u.strip()
        )

    # ── style_profiler (Layer-4 memory) — .claude/plans/unified_responder.md §7
    # Refresh a user's identifier-free writing-style profile (user_style_profiles,
    # migration 176) once they have sent this many NEW user messages since the
    # last profile (or when none exists). 0 or negative disables refreshes
    # entirely (existing profiles are still read). Env var name == field name.
    STYLE_PROFILE_EVERY_N: int = 8
    # Post-turn trigger for the refresh above (message_service, after the
    # assistant message is saved). Its llm_calls row counts against the user's
    # usage windows like every background agent (owner decision 2026-10-16).
    # Kill switch only — refreshes fail quietly until migration 176 is applied.
    # Reading existing profiles (responder input) is NOT gated by this.
    # Env var name == field name.
    STYLE_PROFILE_REFRESH_ENABLED: bool = True

    # ── Unified responder rollout — .claude/plans/unified_responder.md D11 ──
    # Comma list of families whose chat bubble is written by the unified
    # responder (agents/responder/): deep_search, simple_search, writer.
    # Unset / empty => the old per-family responders everywhere (instant
    # per-family rollback). Env var name == field name (no validation_alias).
    # Settings is lru_cache'd, so a change needs the redeploy Railway does on
    # every variable edit anyway. Read via agents.responder.wiring.responder_unified.
    RESPONDER_UNIFIED_FAMILIES: Optional[str] = None

    @property
    def responder_unified_families(self) -> frozenset[str]:
        """Parse RESPONDER_UNIFIED_FAMILIES (empty = old path everywhere).

        Raw lowercased tokens; ``agents.responder.wiring`` maps aliases
        (``writing`` → ``writer``) and drops unknown ones.
        """
        return frozenset(
            t.strip().lower()
            for t in (self.RESPONDER_UNIFIED_FAMILIES or "").split(",")
            if t.strip()
        )

    # ── WI preview lock — .claude/plans/wi_preview_lock.md ──────────────────
    # Free users see ~40% of each NEW agent workspace item (deep-search report,
    # writer draft) behind an Arabic upgrade wall; the router's
    # unfold_workspace_item gets the same preview. Decided at READ time
    # (shared/workspace/preview_lock.py). OFF by default: with False every
    # surface returns exactly what it returned before the feature existed.
    #
    # WI_PREVIEW_LOCK_FROM — only items created at/after this instant can lock;
    # set it to the moment the flag is turned on (ISO 8601, e.g.
    # 2026-11-05T09:00:00Z; a naive value is read as UTC). Unset while the flag
    # is on = nothing locks (fail OPEN on misconfiguration: an unset date must
    # never lock every item a free user already has). Migration 198
    # (created_while_paid) must be applied before the flag goes on.
    #
    # Env var name == field name (no validation_alias). Settings is
    # lru_cache'd, so a change needs the redeploy Railway does on every
    # variable edit anyway — luna-backend only (agents run in that process).
    WI_PREVIEW_LOCK_ENABLED: bool = False
    WI_PREVIEW_LOCK_FROM: Optional[datetime] = None

    @field_validator("WI_PREVIEW_LOCK_FROM", mode="before")
    @classmethod
    def validate_wi_preview_lock_from(cls, v):
        """'' → None (an emptied Railway variable); a naive datetime → UTC."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return v

    @field_validator("WI_PREVIEW_LOCK_FROM")
    @classmethod
    def validate_wi_preview_lock_from_tz(cls, v):
        if v is not None and v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v

    # ── Conversation memory — .claude/plans/conversation_memory.md ──────────
    # Kill switch for the hidden per-conversation memory the memory agent writes
    # and the agents read. OFF: load returns nothing, the memory agent does not
    # run and the router's rules are absent, so prompts stay as they are. Migration
    # 200 must be applied before this goes on. Env var name == field name (no
    # validation_alias). Settings is lru_cache'd, so a change needs the redeploy
    # Railway does on every variable edit anyway.
    CONVERSATION_MEMORY_ENABLED: bool = False
    # Comma-separated users.user_id values. Set, it limits the feature to those
    # users while the flag is on, so a live retest reaches nobody else. Unset,
    # the flag alone decides. Plan conversation_memory_helper.md §4.
    CONVERSATION_MEMORY_USER_IDS: Optional[str] = None

    # artifact_analyzer (plan artifact_analyzer.md §4.11). Off: the router's
    # CheckPriorReports becomes the deep_search dispatch it would have been.
    # ARTIFACT_ANALYZER_USERS: comma-separated users.user_id; empty = everyone.
    ARTIFACT_ANALYZER_ENABLED: bool = False
    ARTIFACT_ANALYZER_USERS: Optional[str] = None
    # read_full_text (plan artifact_analyzer_scope_full_text.md §4): the analyzer
    # reads rulings and guided services in full, and saves reading corrections.
    # Off: no tool, the prompt without its section, nothing saved. USERS as above.
    ARTIFACT_ANALYZER_FULL_TEXT_ENABLED: bool = False
    ARTIFACT_ANALYZER_FULL_TEXT_USERS: Optional[str] = None
    # The user's files on the analyzer path (plan analyzer_attachments.md). On:
    # a file attached to this message with more than NEW_FILE_MAX_CHARS of text
    # sends the turn to a new deep search; a smaller one, and the earlier files
    # the router names, are read by the analyzer; a new fact that changes the
    # picture makes the analyzer start the search itself. Off: as before. USERS as above.
    ARTIFACT_ANALYZER_FILES_ENABLED: bool = False
    ARTIFACT_ANALYZER_FILES_USERS: Optional[str] = None

    # ── Official judicial principles — .claude/plans/official_principles_refs.md
    # Gates RETRIEVAL only: the reg and case executors' principle side-calls and
    # the Article 40 pin after URA enrichment. Rendering, persistence and the
    # follow-up readers are always on, so turning this off never breaks a saved
    # panel. Migration 212 must be applied before it goes on. Env var name ==
    # field name (no validation_alias). Settings is lru_cache'd, so a change
    # needs the redeploy Railway does on every variable edit anyway.
    OFFICIAL_PRINCIPLES_ENABLED: bool = False

    # ── Court points in case search — agents/deep_search_v4/case_search/court_points.py
    # When the case expander names the matter's court families, rulings of those
    # families get points added to their similarity score before the cut to the
    # reranker's window. On by default; set the variable to false to turn it off
    # (the expander still names the courts, the search ignores them). Env var
    # name == field name (no validation_alias).
    CASE_COURT_POINTS_ENABLED: bool = True

    # ── Helper frame — .claude/plans/helper_frame.md ────────────────────────
    # Off: OCR, the attachment summary, the pre-router memory hook and the
    # memory agent run exactly as before (inline awaits + memory_task). On: they
    # run as helpers in agents/helpers/ and each agent waits only for the
    # helpers that are critical for it. Env var name == field name.
    HELPER_FRAME_ENABLED: bool = False

    # ── Retry chain v2 — .claude/plans/llm_retry_same_model_next_provider.md ─
    # On: a retry keeps the SAME model and moves to the next provider
    # (Wafer → Baseten → OpenRouter → Alibaba); a reply cut off at the token
    # limit or empty moves on too, not just an HTTP error; the SDK no longer
    # re-sends to the provider that just failed; rejected replies land in
    # llm_calls as outcome 'rejected' at $0. Off: today's chains. Read when a
    # chain is built (agents are built at import), so flipping it needs a
    # restart. The rerankers keep their own chain either way (owner, D2).
    # Env var name == field name.
    LLM_CHAIN_V2: bool = False

    # ── البحث أولاً — agents/utils/search_first.py ──────────────────────────
    # Until a user owns their first search report or draft, a request to draft,
    # review or edit a legal document goes to deep_search instead of the writer
    # (owner 2026-12-13). Kill switch only: False = today's routing for everyone.
    # Env var name == field name.
    SEARCH_FIRST_ENABLED: bool = True

    # ── Attachment segmentation — .claude/plans/attachment_segmentation.md ──
    # SEGMENTER: the segmenter helper runs on attachments over 5,000 chars and
    # stores pages + sections (migration 215 must be applied first). Nobody
    # reads the sections while DELIVERY is off (shadow mode).
    # DELIVERY: the expanders / aggregator get core sections and the writer
    # metadata + core + supporting, under the 100k / 300k caps. Off: today's
    # 12k / 30k first-chars path, byte-identical.
    # *_USERS: comma-separated users.user_id; empty = everyone.
    ATTACHMENT_SEGMENTER_ENABLED: bool = False
    ATTACHMENT_SEGMENTER_USERS: Optional[str] = None
    ATTACHMENT_SEGMENT_DELIVERY_ENABLED: bool = False
    ATTACHMENT_SEGMENT_DELIVERY_USERS: Optional[str] = None

    # ── Angle map (خريطة الأوجه) — .claude/plans/relationship_map.md §4.7 ────
    # The angle-map helper runs after the segmenter on each segmented attachment
    # and stores its angles (migration 228 must be applied first). It also needs
    # the segmenter on for that user. Nobody reads the maps yet (critical for no
    # consumer). *_USERS: comma-separated users.user_id; empty = everyone.
    # Env var name == field name (no validation_alias).
    ANGLE_MAP_ENABLED: bool = False
    ANGLE_MAP_USERS: Optional[str] = None
    # «الأوجه» tab in an opened file (.claude/plans/angle_map_ui.md): who SEES the
    # maps (GET /files/{id}/angle-maps + `angle_maps` in /files/status). Separate
    # from the switch that BUILDS them, so maps can be built for users who do not
    # see them yet. Also needs MY_FILES on. Env var name == field name.
    ANGLE_MAP_UI_ENABLED: bool = False
    ANGLE_MAP_UI_USERS: Optional[str] = None
    # «الملفات» copies and angle maps (owner 2026-11-27,
    # agents/memory/angle_mapper/library.py): a file attached from «الملفات»
    # carries its file's map whole (the pane's «الخيوط» list and «بحث شامل»),
    # and one with no map anywhere is mapped on Pro / Pro Plus / Max. Off: a copy
    # has no map, as before. *_USERS: comma-separated users.user_id; empty =
    # everyone. Env var name == field name (no validation_alias).
    LIBRARY_FILE_MAPS_ENABLED: bool = False
    LIBRARY_FILE_MAPS_USERS: Optional[str] = None

    # ── Search assessor + conversation threads — .claude/plans/search_assessor_threads.md
    # After every deep-search report (ordinary or inside a «بحث شامل») a Layer-4
    # agent scores the user's request and the file's threads (1–5) and drafts up to
    # 5 follow-up questions; after a «بحث شامل» merger, a merge-mode run unifies
    # them. Writes search_assessments + conversation_threads (migration 238 must
    # be applied first). Nobody reads them yet (shadow, D19). Billed to the user.
    # *_USERS: comma-separated users.user_id; empty = everyone. Env var name ==
    # field name (no validation_alias).
    SEARCH_ASSESSOR_ENABLED: bool = False
    SEARCH_ASSESSOR_USERS: Optional[str] = None

    # ── Follow-up questions sheet — search_assessor_threads.md §15 ───────────
    # On (and SEARCH_ASSESSOR on for the user): the assessor runs beside the
    # deep-search responder, its questions go out under the reply as the
    # «أسئلة المتابعة» sheet, and — for a client that declares
    # ``client_features: ["follow_up_sheet"]`` — the responder stops asking.
    # Off: today's behaviour. *_USERS: comma-separated users.user_id; empty =
    # everyone. Env var name == field name (no validation_alias).
    FOLLOW_UP_QUESTIONS_ENABLED: bool = False
    FOLLOW_UP_QUESTIONS_USERS: Optional[str] = None

    # ── Writer planner owns all writing; drafts are threads — writer_lead_drafts.md
    # On: the writer planner takes every request about a written document (small
    # edit, summary, rewrite, new section), holds the conversation between
    # messages, asks up to 3 questions first, and never overwrites or deletes a
    # draft. Migration 257 must be applied first. Off: today's behaviour,
    # including the revision that replaces the old document. *_USERS:
    # comma-separated users.user_id; empty = everyone. Env var name == field name
    # (no validation_alias).
    WRITER_LEAD_ENABLED: bool = False
    WRITER_LEAD_USERS: Optional[str] = None

    # ── What every agent knows — .claude/plans/shared_context.md ──────────────
    # On: artifact_analyzer, completion_search, attachment_agent, convo_compactor,
    # artifact_summarizer and angle_mapper read the conversation memory too, and the
    # router and the writer planner read <open_points> (thread scores + what each report left
    # open). Off: every prompt as before. No migration. *_USERS: comma-separated
    # users.user_id; empty = everyone.
    SHARED_CONTEXT_ENABLED: bool = False
    SHARED_CONTEXT_USERS: Optional[str] = None

    # ── «البحث التكميلي» — .claude/plans/supplementary_search.md ──────────────
    # On: when the planner names earlier reports the new message builds on, the
    # deep search runs in completion mode (graded earlier sub-queries, carried
    # sources, the earlier report read by the aggregator) and the planner sees the
    # last 5 searches + <open_points>. Off: today's deep search, byte-identical.
    # *_USERS: comma-separated users.user_id; empty = everyone. Env var name ==
    # field name (no validation_alias).
    SUPPLEMENTARY_SEARCH_ENABLED: bool = False
    SUPPLEMENTARY_SEARCH_USERS: Optional[str] = None

    # ── «بحث شامل» (extended search) — .claude/plans/extended_search.md §4.8 ─
    # On: an eligible deep-search turn (Pro / Pro Plus / Max, a fresh angle map
    # of the turn's attachments, ≥ 10 points left) is planned by the angle-aware
    # planner; a multi-search plan pauses on a plan card. Off: today's deep
    # search, byte-identical. *_USERS: comma-separated users.user_id; empty =
    # everyone. Env var name == field name (no validation_alias).
    EXTENDED_SEARCH_ENABLED: bool = False
    EXTENDED_SEARCH_USERS: Optional[str] = None

    # ── «البحث الشامل» demo conversation — .claude/plans/shamil_demo_tour.md ─
    # Who besides its owner (the test account) may read the shared «البحث الشامل»
    # demo (backend/app/services/demo_service.py). Off: shared with nobody — the
    # owner still has it, with its tour; everyone else sees what they saw before.
    # *_USERS: comma-separated users.user_id; empty = everyone. Env var name ==
    # field name (no validation_alias).
    SHAMIL_DEMO_ENABLED: bool = False
    SHAMIL_DEMO_USERS: Optional[str] = None

    # ── One deep-search planner on V4.1 — .claude/plans/one_planner.md ──────
    # On: the deep-search planner runs on V4.1 (slot ``deep_planner``) and is the
    # ONLY planner — it asks, plans one search, or plans «بحث شامل» (when the
    # turn qualifies; the router's ``extended`` is a hint). Off: today's two
    # planners (Flash decider + the separate extended planner), byte-identical.
    # *_USERS: comma-separated users.user_id; empty = everyone. Env var name ==
    # field name (no validation_alias).
    ONE_PLANNER_ENABLED: bool = False
    ONE_PLANNER_USERS: Optional[str] = None

    # ── The router waits for the file helpers — extended_search.md D34/D35 ───
    # On: before routing, the turn waits for the segmenter + citation pins, then
    # the angle map, on the message's files (each ≤ 300 s), and the waiting line
    # names each step (ocr_progress.stage). Off: today's pre-router step,
    # byte-identical (the readers after the router wait as before). *_USERS:
    # comma-separated users.user_id; empty = everyone. Env var name == field name.
    ROUTER_HELPER_WAITS_ENABLED: bool = False
    ROUTER_HELPER_WAITS_USERS: Optional[str] = None

    # ── Attachment agent — .claude/plans/attachment_agent.md ────────────────
    # On: the router reaches the user's uploaded files only through the
    # attachment agent (a router tool: reads by outline / find / sections /
    # pages, returns code-checked quotes, applies the edits the user asked
    # for). Off: the router opens attachments with unfold_workspace_item as
    # before. *_USERS: comma-separated users.user_id; empty = everyone.
    ATTACHMENT_AGENT_ENABLED: bool = False
    ATTACHMENT_AGENT_USERS: Optional[str] = None

    # ── Yearly subscriptions — .claude/plans/yearly_and_extra_usage.md ──────
    # The SALE of a new yearly term (checkout + GET /payments/yearly). Off by
    # default: off = nobody is sold yearly, whatever plans.yearly_price_sar
    # says. On + YEARLY_USERS set = only those users.user_id (the test
    # accounts); on + empty = everyone (the public launch). Renewals of a
    # yearly term already sold are NEVER gated by this.
    YEARLY_ENABLED: bool = False
    YEARLY_USERS: Optional[str] = None

    # ── Completion Search — .claude/plans/completion_search.md §4.10 ────────
    # COMPLETION_SEARCH: the two planners get `complete_search` / `keep_results`
    # (the search planner in place of `fetch_article`). Off: the search planner
    # keeps `fetch_article` and the writer planner has no lookup tool.
    # CITATION_PINS: the citation scan runs on every non-contract attachment and
    # stores what it cites (migration 231 must be applied first). Nobody reads
    # the rows while PIN_DELIVERY is off (shadow mode).
    # CITATION_AGENT (on by default, no user list): what code cannot prove goes
    # to the Completion Search agent, which fetches the article. Off = code only:
    # the agent is not called and what it pinned before is not delivered.
    # PIN_DELIVERY: the official article is printed under the attachment segment
    # that cites it. Off: sections are delivered exactly as today.
    # *_USERS: comma-separated users.user_id; empty = everyone.
    COMPLETION_SEARCH_ENABLED: bool = False
    COMPLETION_SEARCH_USERS: Optional[str] = None
    ATTACHMENT_CITATION_PINS_ENABLED: bool = False
    ATTACHMENT_CITATION_PINS_USERS: Optional[str] = None
    ATTACHMENT_CITATION_AGENT_ENABLED: bool = True
    ATTACHMENT_PIN_DELIVERY_ENABLED: bool = False
    ATTACHMENT_PIN_DELIVERY_USERS: Optional[str] = None

    # ── Aggregator file refs — .claude/plans/aggregator_file_refs.md §4.9 ───
    # On: the ordinary deep search's aggregator sees its documents' sections
    # labelled with ready tags (`〔F3·S7 · …〕` under `### WI-3 · …`), may cite a section of the
    # user's file as `[F3·S7]` (a whole short file as `[F3]`), and the
    # publisher writes the resolved refs to workspace_item_file_refs
    # (migration 235 must be applied first). Off: input, prompt and output
    # byte-identical to before. «بحث موسّع» is not covered (v1).
    # *_USERS: comma-separated users.user_id; empty = everyone.
    # Env var name == field name.
    AGGREGATOR_FILE_REFS_ENABLED: bool = False
    AGGREGATOR_FILE_REFS_USERS: Optional[str] = None

    # ── «ملفاتي» — .claude/plans/my_files.md §7 ─────────────────────────────
    # Off: every /api/v1/files route answers 404. *_USERS: comma-separated
    # users.user_id; empty = everyone. Env var name == field name.
    MY_FILES_ENABLED: bool = False
    MY_FILES_USERS: Optional[str] = None
    # «النصوص المثبّتة» on the file (owner 2026-11-27): an opened file shows, under
    # each section, the official articles that section cites (GET /files/{id}
    # `pinned_texts`), and the pane lists the conversation's «النصوص المثبّتة»
    # card under «الملفات» instead of «العناصر» (`pinned_texts` in /files/status).
    # Display only: the card is still written and read by the agents as before.
    # Also needs MY_FILES on. *_USERS: comma-separated users.user_id; empty =
    # everyone. Env var name == field name.
    FILE_PINNED_TEXTS_UI_ENABLED: bool = False
    FILE_PINNED_TEXTS_UI_USERS: Optional[str] = None

    # ── Files in their own table — .claude/plans/my_files.md §4 (Phase 2) ────
    # Spec: .claude/plans/my_files_phase2.md §C. Migrations 221 + 222 first.
    # Until PostgREST serves user_files and workspace_items.file_id both
    # switches read as OFF (shared/files/flags.py).
    # READ : attachment text, summary, title and type are loaded from user_files.
    # WRITE: OCR, the summarizer, upload finalize / cancel, the retention sweep and
    #        the upload reconciler write user_files; the conversation items follow
    #        by trigger. *_USERS: comma-separated users.user_id; empty = everyone.
    # Env var name == field name (no validation_alias).
    USER_FILES_READ_ENABLED: bool = False
    USER_FILES_READ_USERS: Optional[str] = None
    USER_FILES_WRITE_ENABLED: bool = False
    USER_FILES_WRITE_USERS: Optional[str] = None

    # ── Reranker decider engine — .claude/plans/reranker_decider_engine.md ──
    # "llm" | "decider". "llm" = today's qwen path (default). "decider" =
    # OpenRouter Decisions API per sub-query, falling back down the
    # *_DECIDERS chain and finally to qwen. Env var name == field name.
    REG_RERANKER_ENGINE: str = "llm"
    CASE_RERANKER_ENGINE: str = "llm"   # phase B; flip only after phase A is stable
    # Comma list, order = fallback order (D1/D11).
    REG_RERANKER_DECIDERS: str = "liquid/d1-ultra,typesafe/jev-1.14"
    CASE_RERANKER_DECIDERS: str = "liquid/d1-ultra,typesafe/jev-1.14"
    # Dedicated key (D6). Unset => the decider engine is skipped and qwen runs.
    OPENROUTER_RERANKER_API_KEY: Optional[str] = None

    # ========================================
    # ENVIRONMENT
    # ========================================
    ENVIRONMENT: str = "development"  # Alias for APP_ENV used by Railway

    # ========================================
    # DERIVED PROPERTIES
    # ========================================

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production" or self.ENVIRONMENT == "production"

    @property
    def is_development(self) -> bool:
        return self.APP_ENV == "development"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Get cached settings instance.
    Call this instead of Settings() directly to avoid re-reading .env.
    """
    return Settings()

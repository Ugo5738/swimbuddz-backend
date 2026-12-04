import os
from functools import lru_cache
from datetime import date
from typing import Literal, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# One env file per environment, selected by the ENV_FILE shell var. Matches
# the convention already in scripts/seed/all.sh, scripts/auth/*.py, and
# scripts/wallet/*.py. Defaults to .env.dev — production processes set
# ENV_FILE=.env.prod (or whatever the deploy decrypts to) before launch.
_ENV_FILE = os.environ.get("ENV_FILE", ".env.dev")


class Settings(BaseSettings):
    """Global application settings."""

    # Application
    ENVIRONMENT: Literal["local", "development", "production"] = "local"
    LOG_LEVEL: str = "INFO"
    SLOW_REQUEST_THRESHOLD_MS: float = Field(default=500, ge=0, allow_inf_nan=False)
    ADMIN_EMAIL: str = "admin@admin.com"
    PAYMENT_NOTIFICATION_EMAILS: list[str] = ["contactugodaniels@gmail.com"]
    CLUB_REVIEW_NOTIFICATION_EMAILS: list[str] = ["contactugodaniels@gmail.com"]
    BIRTHDAY_NOTIFICATION_EMAILS: list[str] = ["contactugodaniels@gmail.com"]
    TIMEZONE: str = "Africa/Lagos"

    # Database
    DATABASE_URL: str
    DB_POOL_SIZE: int = 2  # Reduced to prevent MaxClientsInSessionMode error
    DB_MAX_OVERFLOW: int = 5  # Reduced to prevent MaxClientsInSessionMode error
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800
    # Opt-in for persistent backends only; do not enable across every service
    # without checking aggregate connection limits on the Supabase Free tier.
    DB_USE_LOCAL_POOL: bool = False
    DB_APPLICATION_NAME: str = Field(default="", max_length=63)

    # Supabase
    # Default placeholder values keep local/test runs from failing when Supabase
    # credentials are not required. Real deployments should override via env.
    SUPABASE_URL: str = "http://localhost"
    SUPABASE_ANON_KEY: str = "test-anon-key"
    SUPABASE_SERVICE_ROLE_KEY: str = "test-service-role-key"
    SUPABASE_JWT_SECRET: str = "test-jwt-secret"
    SUPABASE_PROJECT_ID: str = "test-project-id"
    FRONTEND_URL: str = "http://localhost:3000"

    # Gateway
    GATEWAY_URL: str = "http://localhost:8000"
    # Browser-facing gateway URL used in email links. Internal services should
    # continue to use GATEWAY_URL/service URLs for Docker-network traffic.
    PUBLIC_API_URL: str = ""

    # Microservices URLs
    MEMBERS_SERVICE_URL: str = "http://members-service:8001"
    SESSIONS_SERVICE_URL: str = "http://sessions-service:8002"
    ATTENDANCE_SERVICE_URL: str = "http://attendance-service:8003"
    COMMUNICATIONS_SERVICE_URL: str = "http://communications-service:8004"
    PAYMENTS_SERVICE_URL: str = "http://payments-service:8005"
    ACADEMY_SERVICE_URL: str = "http://academy-service:8006"
    MEDIA_SERVICE_URL: str = "http://media-service:8008"
    EVENTS_SERVICE_URL: str = "http://events-service:8007"
    TRANSPORT_SERVICE_URL: str = "http://transport-service:8009"
    STORE_SERVICE_URL: str = "http://store-service:8010"
    AI_SERVICE_URL: str = "http://ai-service:8011"
    VOLUNTEER_SERVICE_URL: str = "http://volunteer-service:8012"
    WALLET_SERVICE_URL: str = "http://wallet-service:8013"
    POOLS_SERVICE_URL: str = "http://pools-service:8014"
    REPORTING_SERVICE_URL: str = "http://reporting-service:8015"
    CHAT_SERVICE_URL: str = "http://chat-service:8016"
    CORPORATE_SERVICE_URL: str = "http://corporate-service:8017"
    LEDGER_SERVICE_URL: str = "http://ledger-service:8018"
    SALES_AGENT_SERVICE_URL: str = "http://sales-agent-service:8019"

    # Ledger Service
    # SwimBuddz's own organization UUID in the multi-tenant ledger. Set per
    # environment (the org row is created by scripts/seed/ledger_org.py in PR-1).
    # Empty until seeded; emitters resolve org_id from this value.
    LEDGER_DEFAULT_ORG_ID: str = ""
    # Optional dedicated DB URL for ledger_service (e.g. a NOBYPASSRLS role such
    # as `ledger_app`, or a completely standalone Postgres DB for B2B extraction).
    # When unset, ledger_service reuses DATABASE_URL.
    LEDGER_DATABASE_URL: str = ""

    # Sales Agent Harness Service (ADR-027 — detachable multi-tenant core)
    SALES_AGENT_DEFAULT_TENANT_ID: str = ""
    SALES_AGENT_DATABASE_URL: str = ""
    SALES_AGENT_SWIMBUDDZ_TOOL_BASE_URL: str = ""
    SALES_AGENT_MODEL: str = "gpt-4o-mini"
    SALES_AGENT_DEBOUNCE_SECONDS: int = 5
    SALES_AGENT_ALERT_EMAILS: list[str] = ["contactugodaniels@gmail.com"]
    # Wired & dormant Telegram Bot alerts (flip true once TELEGRAM_BOT_TOKEN + CHAT_ID are set)
    SALES_AGENT_TELEGRAM_ENABLED: bool = False
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    # Self-hosted n8n Community Edition outbound domain event webhook
    SALES_AGENT_N8N_WEBHOOK_URL: str = ""
    SALES_AGENT_N8N_WEBHOOK_SECRET: str = ""
    # Meta Instagram / WhatsApp Developer App credentials
    META_APP_SECRET: str = ""
    META_WEBHOOK_VERIFY_TOKEN: str = ""
    META_GRAPH_API_VERSION: str = "v21.0"
    SWIMBUDDZ_IG_ACCOUNT_ID: str = ""
    SWIMBUDDZ_IG_ACCESS_TOKEN: str = ""

    # Weather Service
    # Provider for forecast data. "open-meteo" (default) needs no API key, but
    # its free tier is NON-COMMERCIAL — point this at a commercial provider and
    # set WEATHER_API_KEY for production. See docs/design/WEATHER_SERVICE_DESIGN.md.
    WEATHER_PROVIDER: str = "open-meteo"
    WEATHER_API_KEY: str = ""
    WEATHER_FORECAST_DAYS: int = 14  # forecast horizon to cache (Open-Meteo max 16)
    WEATHER_CACHE_TTL_MINUTES: int = 180  # snapshot freshness window before refetch

    # AI Service
    AI_DEFAULT_MODEL: str = "gpt-4o-mini"
    AI_IMAGE_MODEL: str = "dall-e-3"
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    GEMINI_API_KEY: str = ""  # Google AI Studio key — for the video coach (Gemini)
    # Optional app-owned quota ceilings for Gemini visibility emails/admin views.
    # Google does not return a reliable "remaining quota" counter per response, so
    # these let us estimate remaining capacity from our own ai_requests ledger.
    GEMINI_RPM_LIMIT: int = 0  # requests per minute; 0 = unknown/not configured
    GEMINI_TPM_LIMIT: int = 0  # tokens per minute; 0 = unknown/not configured
    GEMINI_RPD_LIMIT: int = 0  # requests per day; 0 = unknown/not configured

    # Stroke Lab VLM coach (the new pipeline; provider-agnostic via LiteLLM).
    # Defaults are the eval-locked picks — override per-env without redeploying.
    STROKELAB_ENABLE_COACH: bool = True
    # Cost circuit breakers for paid + free public analyses. Each model call
    # is still metered by LiteLLM; never assume refunds recover provider spend.
    STROKELAB_MAX_MODEL_CALLS_PER_ATTEMPT: int = 24
    STROKELAB_MAX_MODEL_COST_PER_ATTEMPT_USD: float = 0.50
    STROKELAB_DAILY_MODEL_COST_BUDGET_USD: float = 25.0
    STROKELAB_COACH_GATE_MODEL: str = "o4-mini"  # view/usability gate (reasoning)
    # Holistic + per-instance coach model. The ONE swap point between providers:
    #   OpenAI (stills):  STROKELAB_COACH_MODEL=gpt-4o                  + STROKELAB_COACH_VIDEO=false
    #   Gemini (video):   STROKELAB_COACH_MODEL=gemini/gemini-3.8-flash + STROKELAB_COACH_VIDEO=true
    #   Lean Gemini:      STROKELAB_COACH_MODEL=gemini/gemini-3.5-flash-lite + STROKELAB_COACH_VIDEO=true
    #   (Note: gemini-2.5-flash is deprecated; use Gemini 3.x models so LiteLLM
    #   forwards video_metadata.fps and media_resolution.)
    # LiteLLM routes by the model string; GEMINI_API_KEY/OPENAI_API_KEY pick the creds.
    STROKELAB_COACH_MODEL: str = "gpt-4o"  # holistic + per-instance coaching
    # Send the actual CLIP to the coach (motion!) instead of sparse stills. Only
    # honoured by video-capable models (Gemini); on a stills model it's ignored.
    STROKELAB_COACH_VIDEO: bool = False
    # Custom frame extraction rate (FPS) sent via Gemini 3+ video_metadata.fps on
    # short stroke chunks. Static Gemini defaults to 1 FPS, which misses ~0.8-1.0s
    # arm recoveries; 4.0 FPS gives ~16 frames across a 4s stroke chunk.
    STROKELAB_COACH_VIDEO_FPS: float = 4.0
    # Per-part media resolution for Gemini 3+ video chunks ("low" | "medium" | "high").
    STROKELAB_COACH_VIDEO_DETAIL: str = "medium"
    # Hybrid chunk input: attach up to 2 crisp high-resolution key frames alongside
    # the downscaled chunk video clip so the VLM sees both smooth motion and anatomy.
    STROKELAB_COACH_CHUNK_HYBRID_STILLS: bool = True
    # Reasoning effort for thinking models (e.g. Gemini 3.x Flash). Keeping this
    # "low" for structured JSON coaching calls prevents thinking tokens from
    # starving maxOutputTokens and truncating JSON mid-response.
    STROKELAB_COACH_REASONING_EFFORT: str = "low"
    # Optional selective second-model adjudicator (e.g. "gpt-5.4-mini" or "gpt-4o").
    # Empty = disabled. When set, invoked ONLY when a top fix on a clean clip is
    # uncertain (single-stroke only or borderline confidence), sending high-res
    # evidence stills to confirm or downgrade to INFO.
    STROKELAB_COACH_ADJUDICATOR_MODEL: str = ""
    # Inline-video ceiling AFTER downscale (the holistic coach transcodes every clip
    # to 480p first). 14 keeps the base64 request under Gemini's ~20 MB inline limit;
    # a downscaled clip rarely approaches it, so this is a safety net → stills.
    STROKELAB_COACH_VIDEO_MAX_MB: int = 14
    STROKELAB_COACH_SEGMENT_MODEL: str = "gpt-4o"  # per-frame phase classifier
    # Per-component on/off (the flow lives in pipeline/defaults.py; flip here).
    STROKELAB_COACH_SEGMENT: bool = True  # Stage-1 classify-every-frame + segment
    STROKELAB_COACH_RECOVERY: bool = True  # per-instance recovery coach
    STROKELAB_COACH_BODY_LINE: bool = False  # Stage-2 body-line aspect (off until eval)
    STROKELAB_COACH_ENTRY: bool = False  # Stage-2 entry/reach aspect (off until eval)
    STROKELAB_COACH_HEAD: bool = False  # Stage-2 head/breathing aspect (off until eval)
    STROKELAB_COACH_HOLISTIC: bool = True  # whole-clip coach
    # Chunk-centric coach (the holistic replacement): coach EACH free recovery chunk
    # on every visible aspect in one video call, then aggregate into a summary. OFF
    # until the frontend renders the new shape — flip CHUNK + AGGREGATE on and
    # HOLISTIC off together (a coordinated backend+frontend deploy).
    STROKELAB_COACH_CHUNK: bool = False  # per-chunk multi-aspect video coach
    STROKELAB_COACH_AGGREGATE: bool = False  # collated summary over the chunk findings
    # Seconds between successive VLM calls in one analysis — spaces the per-chunk +
    # multi-rep calls so they don't burst Gemini's free-tier per-minute cap (async
    # job, the user waits). 0 = no spacing (the patient retry is the backstop).
    STROKELAB_COACH_INTER_VLM_DELAY_S: float = 0.0
    STROKELAB_COACH_POSE_RECOVERY: bool = False  # Stage-1 deterministic pose recovery
    # count (yolov8-pose). OFF by default: runs the pose model on dense frames per job
    # (worker CPU) — enable per-env once the box is sized. Gates the count/drilldown
    # on detection confidence when on.
    STROKELAB_POSE_MAX_FRAMES: int = 200  # cap on frames the pose segmenter decodes +
    # runs yolov8-pose over per job. Bounds worker memory + CPU time on small boxes;
    # lower it if the worker strains (stride adapts so coverage spans the whole clip).
    # Pose runs in an ISOLATED subprocess (an OOM/timeout kills only the child, never
    # the worker) — these bound it. Tune up on a bigger box for full-accuracy pose.
    STROKELAB_POSE_MEM_LIMIT_MB: int = 1400  # watchdog: SIGKILL the pose subprocess if
    # its RSS exceeds this (keep it under the worker's cgroup cap so the worker survives
    # — on the 2GB worker, 1400 + ~250MB parent stays under 2GB). 0 = no memory watch.
    STROKELAB_POSE_TIMEOUT_S: int = (
        150  # SIGKILL the pose subprocess after this. 0 = none.
    )
    # Where pose runs: "local" (isolated subprocess on the worker) or "modal"
    # (serverless GPU — keeps the heavy CV off the app box; see services/ai_service/
    # modal/pose_modal.py). Modal needs the URL + proxy-auth key/secret from deploy.
    STROKELAB_POSE_BACKEND: str = "local"
    # Which pose keypoint engine to run: "auto" (prefers Apache-2.0 rtmlib/RTMPose
    # when installed, falls back to yolov8), "rtmpose" (Apache-2.0 onnxruntime), or
    # "yolov8" (Ultralytics — requires commercial license or AGPL compliance).
    STROKELAB_POSE_ENGINE: str = "auto"
    STROKELAB_POSE_MODAL_URL: str = ""
    STROKELAB_POSE_MODAL_KEY: str = ""
    STROKELAB_POSE_MODAL_SECRET: str = ""
    STROKELAB_COACH_COLLATE: bool = True  # Stage-3 counts/metrics from instances
    STROKELAB_COACH_UNDERWATER: bool = (
        False  # dormant catch/pull/kick (underwater-only)
    )
    STROKELAB_COACH_SHARE_CARDS: bool = True  # render shareable per-finding cards
    STROKELAB_COACH_MAX_RECOVERIES: int = 3  # how many recoveries to coach up-front
    # Per-instance drilldown unlock (§12.5) is a CONFIG-DRIVEN accuracy gate, not a
    # hard flag: it unlocks when the last-measured segmentation accuracy meets the
    # bar. Raise the bar to ~80 when you trust it; lower it (e.g. 50) to preview the
    # per-stroke UI now. MEASURED is updated whenever validation/recovery_eval.py runs.
    STROKELAB_DRILLDOWN_MIN_ACCURACY_PCT: int = 80  # the bar to clear
    STROKELAB_DRILLDOWN_MEASURED_ACCURACY_PCT: int = 53  # last eval (within ±1)
    # Per-stroke inspect billing. OFF = comped (no credit charged) — honest while the
    # count isn't accuracy-validated. Flip ON for pay-per-inspect once accuracy clears.
    STROKELAB_INSPECT_BILLING: bool = False
    # The video-led timeline view (v2). OFF = the result page shows a LOCKED "Timeline"
    # tab. Flip ON once it's built + per-moment placement is accurate enough.
    STROKELAB_TIMELINE_VIEW: bool = False

    # Langfuse observability (supports both LANGFUSE_BASE_URL and legacy LANGFUSE_HOST)
    LANGFUSE_BASE_URL: str = ""
    LANGFUSE_HOST: str = ""
    LANGFUSE_PUBLIC_KEY: str = ""
    LANGFUSE_SECRET_KEY: str = ""

    # Payments / Pricing
    COMMUNITY_ANNUAL_FEE_NGN: int = 20000
    CLUB_QUARTERLY_FEE_NGN: int = 42500
    CLUB_BIANNUAL_FEE_NGN: int = 80000
    CLUB_ANNUAL_FEE_NGN: int = 150000
    # Temporary, individually approved 2026 Club arrangement. The expiry is
    # snapshotted at approval; each session's pool_fee remains price authority.
    CLUB_TRANSITION_END_DATE: date = date(2026, 12, 31)
    WELCOME_BONUS_INCLUDE_COACHES: bool = False
    # Paystack (optional; used by payments_service)
    PAYSTACK_SECRET_KEY: str = ""
    PAYSTACK_PUBLIC_KEY: str = ""
    PAYSTACK_API_BASE_URL: str = "https://api.paystack.co"
    # Where Paystack redirects the user after payment (webhook still does the real activation)
    PAYSTACK_CALLBACK_URL: Optional[str] = None

    # Flutterwave (optional; alternative payment provider)
    FLUTTERWAVE_SECRET_KEY: str = ""

    # Media Service / Storage
    STORAGE_BACKEND: str = "supabase"  # supabase or s3
    SUPABASE_STORAGE_BUCKET: str = "swimbuddz-media"
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    AWS_REGION: str = "us-east-1"
    # S3 bucket names (standardized naming)
    AWS_S3_BUCKET_PUBLIC: str = (
        ""  # For publicly accessible files (profiles, galleries)
    )
    AWS_S3_BUCKET_PRIVATE: str = ""  # For private files (documents, payment proofs)
    CLOUDFRONT_URL: str = ""  # CDN URL for public bucket
    # Optional private CloudFront distribution. Keep empty until the distribution
    # has an origin access control and trusted key group; S3 presigned URLs remain
    # the safe fallback.
    MEDIA_PRIVATE_CLOUDFRONT_URL: str = ""
    MEDIA_PRIVATE_CLOUDFRONT_KEY_PAIR_ID: str = ""
    MEDIA_PRIVATE_CLOUDFRONT_PRIVATE_KEY: str = ""
    MEDIA_VAULT_SIGNED_URL_TTL_SECONDS: int = 3600
    MEDIA_VAULT_MULTIPART_URL_TTL_SECONDS: int = 3600
    MEDIA_VAULT_EXPORT_TTL_HOURS: int = 24
    MEDIA_VAULT_AUTO_CREATE_ENABLED: bool = True
    MEDIA_VAULT_AUTO_CREATE_LOOKBACK_DAYS: int = 7
    MEDIA_VAULT_AUTO_CREATE_HORIZON_DAYS: int = 14
    MEDIA_VAULT_AUTO_CREATE_SESSION_TYPES: str = "club,community,cohort_class,event"
    # S3 server access logs for billing-grade vault download reconciliation.
    # Keep the log bucket private and separate from the source media bucket.
    # Emergency kill switch: pauses only bandwidth reconciliation, not uploads.
    MEDIA_VAULT_BANDWIDTH_RECONCILIATION_ENABLED: bool = True
    MEDIA_VAULT_ACCESS_LOG_BUCKET: str = ""
    MEDIA_VAULT_S3_ACCESS_LOG_PREFIX: str = "media-vault/s3/"
    MEDIA_VAULT_ACCESS_LOG_LOOKBACK_DAYS: int = 7
    MEDIA_VAULT_ACCESS_LOG_MAX_OBJECTS_PER_RUN: int = 500
    MEDIA_VAULT_MATCH_BATCH_SIZE: int = 200
    MEDIA_VAULT_MATCH_MAX_ATTEMPTS: int = 7
    MEDIA_VAULT_MATCH_INITIAL_BACKOFF_MINUTES: int = 60
    # Stroke Lab media is owned by media_service and stored in AWS_S3_BUCKET_PRIVATE
    # under Stroke Lab object prefixes.

    # Admin configuration
    ADMIN_EMAILS: list[str] = ["admin@admin.com", "contactugodaniels@gmail.com"]

    # Academy V2 Competency Passport Graduation Switch (ADR-010 Phase 5B).
    # Strictly default-OFF ("legacy") until production dual-read parity holds and
    # the owner authorizes cutover:
    #   - "legacy":      Legacy milestone completion governs certificates & PDFs.
    #   - "shadow_log":  Legacy governs certificates; daily job also logs non-PII V2 parity.
    #   - "v2_enforced": Cohorts with a frozen V2 snapshot require live V2 verified
    #                    credentials for all required milestones/safety gates + required
    #                    cohort quizzes; unfrozen historical cohorts retain legacy rules.
    ACADEMY_V2_GRADUATION_MODE: str = "legacy"
    EMAIL_FROM_SUPPORT: str = ""
    EMAIL_FROM_BILLING: str = ""
    EMAIL_FROM_WELCOME: str = ""
    EMAIL_FROM_SALES: str = ""

    # Redis (for cross-service validation cache)
    REDIS_URL: str = "redis://localhost:6379"

    # SMTP / Email (Brevo)
    SMTP_HOST: str = "smtp-relay.brevo.com"
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""  # Can also use BREVO_KEY
    BREVO_KEY: str = ""  # SMTP key (xsmtpsib-), used as the SMTP password
    # Brevo v3 HTTP API key (xkeysib-). Preferred transport: DigitalOcean (and
    # most cloud hosts) block outbound SMTP ports, so smtplib delivery times out.
    # When set, email is sent over HTTPS (api.brevo.com:443) instead of SMTP.
    BREVO_API_KEY: str = ""
    DEFAULT_FROM_EMAIL: str = "no-reply@swimbuddz.com"
    DEFAULT_FROM_NAME: str = "SwimBuddz"

    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("DATABASE_URL", "LEDGER_DATABASE_URL")
    @classmethod
    def assemble_db_connection(cls, v: Optional[str]) -> str:
        if isinstance(v, str) and v.startswith("postgresql://"):
            return v.replace("postgresql://", "postgresql+psycopg://", 1)
        return v or ""


@lru_cache
def get_settings() -> Settings:
    """
    Return the global settings instance, cached.
    """
    return Settings()

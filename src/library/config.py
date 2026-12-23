"""Application settings, loaded from the environment with the LIBRARY_ prefix."""

import os
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from library.extraction.pricing import MODEL_PRICING_USD_PER_MTOK

# Which transport a given LLM surface uses. "api" is the metered Anthropic
# Messages API (x-api-key, per-token billing). "subscription" reaches Claude
# through the bundled Claude Code CLI using OAuth credentials from a Claude
# subscription — see docs/llm-backends.md. It has no structured outputs, which
# the batch pipeline needs, so only Ask may use it.
LLMBackend = Literal["api", "subscription"]

# The ``*_model`` knobs whose value must have a row in
# ``MODEL_PRICING_USD_PER_MTOK`` — an unpriced model would silently record a
# cost of 0 and defeat the daily-spend budget gate, so we fail fast at startup.
_PRICED_MODEL_FIELDS: tuple[str, ...] = (
    "extraction_model",
    "extraction_escalation_model",
    "extraction_judge_model",
    "markdown_model",
    "ask_model",
    "ask_title_model",
    "email_label_model",
    "matter_classifier_model",
)


#: Settings renamed on 2026-12-23, when the consume folder became the inbox:
#: old variable → field. The old name is read only when the new one is unset,
#: so a server configured before the rename keeps watching its folder.
RENAMED_SETTINGS: dict[str, str] = {
    "LIBRARY_CONSUME_DIR": "inbox_dir",
    "LIBRARY_CONSUME_FORCE_POLLING": "inbox_force_polling",
    "LIBRARY_CONSUME_POLL_INTERVAL_S": "inbox_poll_interval_s",
    "LIBRARY_CONSUME_STABILITY_S": "inbox_stability_s",
    "LIBRARY_CONSUME_ON_SUCCESS": "inbox_on_success",
    "LIBRARY_CONSUME_HOUSEHOLD_ID": "inbox_household_id",
    "LIBRARY_CONSUMED_DIR": "processed_dir",
}


def renamed_settings_in_use() -> list[tuple[str, str]]:
    """The old variable names the environment still sets, each with its new name."""
    return [
        (old, f"LIBRARY_{field.upper()}")
        for old, field in RENAMED_SETTINGS.items()
        if old in os.environ
    ]


class _RenamedSettingsSource(PydanticBaseSettingsSource):
    """Reads the old names in :data:`RENAMED_SETTINGS`, below every other source."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        """Unused: ``__call__`` answers for every field at once."""
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        return {
            field: os.environ[old] for old, field in RENAMED_SETTINGS.items() if old in os.environ
        }


class Settings(BaseSettings):
    """Runtime configuration for the Library backend."""

    # hide_input_in_errors: a bad value never reaches the start-up error and so
    # the container log; some of these values are secrets (LIBRARY_SECRET_KEY).
    model_config = SettingsConfigDict(env_prefix="LIBRARY_", hide_input_in_errors=True)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """The usual sources, then the names used before a setting was renamed."""
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
            _RenamedSettingsSource(settings_cls),
        )

    # The role the api, worker and CLI connect as. In a compose deployment it
    # is library_app, which is not a superuser and has no BYPASSRLS, so
    # row-level security binds it (docs/deployment.md §1.1.1).
    database_url: str = "postgresql+asyncpg://library:library@db:5432/library"
    # A BYPASSRLS role (library_system), for work that must see every
    # household. Empty: database_url, so a deployment that sets only that
    # keeps running as one role.
    system_database_url: str = ""
    # The owner, which `alembic upgrade head` runs as (migrations/env.py).
    # Empty: database_url.
    migrate_database_url: str = ""
    # DEVELOPMENT ONLY, UNSAFE. The api and worker refuse to start when
    # database_url is a superuser or BYPASSRLS role, or system_database_url
    # lacks BYPASSRLS (library.db.check_database_roles). True turns that into
    # a warning, for a local run against one role. Never set it in a
    # deployment: a superuser app sees every household's data
    # (docs/deployment.md §1.1.3).
    unsafe_skip_db_role_check: bool = False
    data_dir: Path = Path("/data")
    environment: str = "production"
    max_upload_bytes: int = 100 * 1024 * 1024
    # Per-account limits (library.auth.usage_limits, docs/api.md §1.2.1).
    # Each is a count in a sliding window; 0 turns that bucket off. Uploads and
    # notes share one bucket (web and MCP), as do Ask and the chart draft.
    ingest_per_user_per_hour: int = 300
    ingest_per_household_per_hour: int = 600
    ai_requests_per_user_per_hour: int = 60
    ai_requests_per_household_per_hour: int = 150
    households_created_per_user_per_day: int = 5
    invite_redemptions_per_user_per_hour: int = 30
    # Public base URL of the web app (e.g. https://library.example.com), used
    # to deep-link push notifications back to a document. Unset = no link.
    public_base_url: str | None = None
    # Redirect URIs an MCP OAuth client may register (library.auth.
    # oauth_provider): exact URLs, prefixes ending "/*", and loopback URLs
    # without a port, which match any port (RFC 8252 §7.3, for Claude Code).
    # Comma-separated in the env (LIBRARY_OAUTH_REDIRECT_ALLOWLIST); setting it
    # replaces the whole default list.
    oauth_redirect_allowlist: Annotated[list[str], NoDecode] = [
        "https://claude.ai/api/mcp/auth_callback",
        "https://claude.com/api/mcp/auth_callback",
        "https://chatgpt.com/connector_platform_oauth_redirect",
        "https://chatgpt.com/connector/oauth/*",
        "http://localhost/callback",
        "http://127.0.0.1/callback",
    ]
    # Built Vue SPA (docs/deployment.md §1.3). Relative to the working
    # directory: resolves to the baked-in build in the Docker image (/app/
    # frontend/dist) and to the local build in a checkout. If the directory
    # has no index.html the API simply does not serve a frontend (dev mode:
    # the Vite dev server proxies /api instead).
    frontend_dist: Path = Path("frontend/dist")
    # Auth (see docs/api.md §1.9).
    session_ttl_days: int = 30
    # A session ends this many days after it was created, however active it
    # is (the sliding TTL above only ends idle ones).
    session_absolute_days: int = 90
    cookie_secure: bool = True
    # Request header naming the real client IP, set by the reverse proxy
    # (e.g. "CF-Connecting-IP" behind cloudflared). Rate limiting keys on it
    # only when the socket peer is inside ``trusted_proxy_cidrs``; with no
    # networks configured the header is ignored (docs/deployment.md §1.5.1).
    trusted_client_ip_header: str | None = None
    # Networks the reverse proxy connects from. Comma-separated in the env
    # (LIBRARY_TRUSTED_PROXY_CIDRS=10.0.0.0/8,fd00::/8).
    trusted_proxy_cidrs: Annotated[list[IPv4Network | IPv6Network], NoDecode] = []
    # Check new passwords against the Have I Been Pwned range API
    # (library.auth.password_policy). Off in tests and the e2e stack.
    password_breach_check: bool = True
    # Admin views (see docs/admin.md). Build metadata is injected at image
    # build time; coverage_summary_path points at a JSON file the CI build
    # bakes into the image (absent in dev → the admin coverage view reports
    # "unavailable").
    git_sha: str | None = None
    coverage_summary_path: Path = Path("coverage-summary.json")
    # Markdown docs surfaced read-only in the admin Architecture view. Baked
    # into the image (Dockerfile COPYs docs/); absent in some contexts → the
    # view lists whatever is present and degrades gracefully.
    docs_dir: Path = Path("docs")
    # OCR (see docs/ingestion.md, "OCR" section).
    ocr_languages: str = "nld+eng"
    ocr_confidence_threshold: float = 65.0
    text_layer_min_chars_per_page: int = 50
    # Deprecated: the instance-wide list from before households kept their own
    # PDF passwords (library.households.pdf_passwords). Tried at ingest for
    # household 1 only, after that household's stored passwords, until it has
    # imported this list; every other household tries its own alone. The empty
    # password is always tried too (library.pdf_unlock). A success stores the
    # decrypted PDF as the source of truth. Comma-separated in the env
    # (LIBRARY_PDF_UNLOCK_PASSWORDS); case-sensitive.
    #
    # Empty by default: this previously shipped a real four-digit personal
    # document password as the committed default, in a public repository. Set it
    # in `.env`, which is gitignored. With no passwords configured only the empty
    # password is tried, so an encrypted PDF is rejected at ingest with a clear
    # PdfLockedError rather than silently failing.
    pdf_unlock_passwords: Annotated[list[str], NoDecode] = []
    # Claude metadata extraction (see docs/ingestion.md, "Extraction" section).
    anthropic_api_key: SecretStr | None = None
    # Where the API-key client sends its calls (LIBRARY_ANTHROPIC_BASE_URL).
    # Unset: Anthropic's own API. Set it to an Anthropic-compatible gateway
    # (the home server's LLM gateway) and put that gateway's token in
    # anthropic_api_key. Library's own setting rather than the SDK's
    # ANTHROPIC_BASE_URL because the Claude CLI behind the subscription backend
    # reads that one too; the subscription never sees this (docs/llm-backends.md).
    anthropic_base_url: str | None = None
    # The Fernet key that encrypts the secrets kept for a household, such as
    # its PDF passwords (library.secret_box). Made with `library secret-key`.
    secret_key: SecretStr | None = None
    # Where the Claude CLI's OAuth credentials are mounted, for any surface whose
    # backend is "subscription". Must be writable: refreshed tokens are written
    # back, and a read-only mount silently degrades to re-refreshing every call
    # until the refresh token rotates out from under us.
    claude_config_dir: Path = Path("/app/.claude")
    # The same directory as the HOST sees it (the source of the bind mount above).
    # Used only to write login instructions an operator can paste on the host;
    # the container cannot discover it. Unset or empty, messages name the mount
    # instead of guessing (#195).
    claude_host_config_dir: str | None = None
    # How often the webserver spends the OAuth refresh token when it is due,
    # whether or not anyone is asking questions (llm.oauth.keep_fresh). 0 turns
    # the timer off and leaves refresh to Ask calls alone.
    claude_credentials_check_interval_s: int = 900
    extraction_enabled: bool = True
    extraction_model: str = "claude-haiku-4-5"
    extraction_escalation_model: str = "claude-sonnet-4-6"
    # Thin-scan density trigger (docs/ingestion.md, "Input selection"): when
    # OCR actually ran (ocr_confidence set — born-digital docs have it NULL and
    # are exempt) and the stripped OCR text averages fewer than this many chars
    # per page, the PRIMARY extraction call sends the original file (vision)
    # instead of the thin text — a garbled scan can otherwise come back
    # confidently wrong and never reach the low-confidence escalation. 0
    # disables the trigger. Calibration: failing scans ran 321-460 chars/page;
    # scanned letters ~2700 and contracts ~10000 must stay on text.
    extraction_vision_min_chars_per_page: int = 800
    extraction_daily_budget_usd: float = 5.0
    # Each household's AI spend cap per calendar month (in Amsterdam time), for a household
    # whose ``households.monthly_ai_cap_usd`` is NULL. Every model call counts
    # against it, on either backend (docs/llm-backends.md §9.3). This is the
    # one place the default is set.
    household_monthly_ai_cap_usd: float = 5.0
    # Each household's storage quota, for a household whose
    # ``households.storage_quota_bytes`` / ``document_quota`` is NULL: bytes of
    # originals and documents, the trash included; 0 is no limit
    # (library.households.quota, docs/admin.md §1.1.7).
    household_storage_quota_bytes: int = Field(default=5_000_000_000, ge=0)
    household_document_quota: int = Field(default=10_000, ge=0)
    extraction_validation_ocr_floor: float = 50.0
    extraction_judge_model: str = "claude-sonnet-4-6"
    extraction_judge_inline: bool = False  # reserved; judge is batch-only this phase
    # Markdown layer (see docs/ingestion.md, "Markdown layer" section).
    markdown_enabled: bool = True
    markdown_model: str = "claude-haiku-4-5"
    markdown_daily_budget_usd: float = 5.0
    markdown_max_pages: int = 20
    markdown_page_batch: int = 10
    markdown_image_long_side_px: int = 1600
    # Semantic search / embeddings (see docs/ask.md). The embedder is a local
    # text-embeddings-inference sidecar serving bge-m3 (1024-dim); document
    # text never leaves the host for indexing.
    embedding_enabled: bool = True
    embedding_service_url: str = "http://embedder:80"
    embedding_model_name: str = "bge-m3"
    embedding_batch_size: int = 32
    embedding_timeout_s: float = 60.0
    embedding_chunk_chars: int = 1800
    embedding_chunk_overlap: int = 200
    retrieve_top_k: int = 10
    retrieve_chunks_per_doc: int = 3  # passages per doc fed to Ask; 1 = legacy single-chunk
    # Natural-language /ask answering (see docs/ask.md). Cost is recorded per
    # turn in ask_turns but not gated in this release.
    ask_model: str = "claude-opus-4-8"
    # Cheap model that names a new conversation from its first Q&A exchange (a
    # short title for the sidebar history). One bounded call per new thread;
    # failure is non-fatal and falls back to the truncated question.
    ask_title_model: str = "claude-haiku-4-5"
    # How many times round the tool loop before giving up. Measured on the
    # deployed archive: 4 of 51 turns used all four calls, and none fell back to
    # the no-answer message — so 4 was not yet failing, but had no headroom for
    # a question needing search → read → compare → verify. Unused turns cost
    # nothing; the loop exits as soon as the model stops asking for tools.
    ask_max_tool_turns: int = 8
    # Per-call output cap. **Thinking tokens count against this**, so it cannot
    # stay at the old 1024 now that adaptive thinking is on: reasoning would eat
    # the budget and truncate — or entirely displace — the answer. 5 of 51 turns
    # already produced ≥1000 output tokens with thinking OFF, and the answers
    # that crowd the cap are the table-heavy ones document view exists for.
    ask_max_answer_tokens: int = 8192
    ask_history_turns: int = 3  # prior turns re-fed into the loop; 0 disables.
    # Ceiling on the `top_k` Ask's semantic_search tool may request. The model
    # can raise depth for "find every document mentioning X", but not without
    # bound: top_k also drives semantic_search's candidate pool
    # (`max(top_k * 5, 50)`), and every returned document costs
    # retrieve_chunks_per_doc passages of context.
    ask_search_max_top_k: int = 50

    # --- OpenTelemetry (metrics only) --------------------------------------
    #
    # Both exporters are off by default and independent: Prometheus PULLS from
    # GET /metrics, OTLP PUSHES to a collector. Enabling neither still leaves
    # every instrument in place recording into a no-op provider, so the code
    # path in production is the code path under test. See docs/observability.md.
    otel_metrics_enabled: bool = False  # serve GET /metrics for Prometheus
    otel_exporter_otlp_endpoint: str | None = None  # e.g. http://collector:4318/v1/metrics
    otel_exporter_otlp_headers: str | None = None  # "k=v,k2=v2" per the OTel spec
    otel_metric_export_interval_ms: int = 60_000  # OTLP push cadence
    # Set: GET /metrics answers only `Authorization: Bearer <token>`, 401
    # otherwise (library.security_headers). Unset: open, as before.
    metrics_token: SecretStr | None = None
    # The Content-Security-Policy is sent Report-Only until this is true, then
    # enforced (library.security_headers, docs/observability.md §8).
    csp_enforce: bool = False

    # Claude Code's OWN telemetry, for the subscription backend only. The CLI
    # emits `claude_code.token.usage` broken down by input/output/cacheRead/
    # cacheCreation, which is richer than anything this app can see from the
    # outside — but it covers only the subscription path, so it complements the
    # in-process metrics rather than replacing them.
    #
    # Content logging (OTEL_LOG_USER_PROMPTS, OTEL_LOG_RAW_API_BODIES,
    # OTEL_LOG_TOOL_DETAILS, OTEL_LOG_TOOL_CONTENT) is NEVER enabled here and is
    # actively refused at startup — Ask prompts and tool results carry the
    # user's document text, and this app's contract is that document text does
    # not leave the host. See `library.llm.subscription`.
    claude_code_telemetry_enabled: bool = False
    # Transport for the ask tool loop and its title call, and the *default* only:
    # an admin can override it at runtime from Settings (instance_settings, see
    # library.llm.backends), so nothing may read this field to decide a live
    # request — call ``resolve_backend`` instead.
    #
    # Ask is the surface where the subscription backend pays: opus-4-8 is the
    # priciest configured model, calls are human-paced, and the locked-down CLI
    # adds only a few hundred tokens a call (docs/llm-backends.md §3). Deployments
    # without Claude CLI credentials must set this back to "api" — the test
    # suite does exactly that (see tests/conftest.py).
    ask_llm_backend: LLMBackend = "subscription"
    ask_get_document_max_chars: int = 8000  # cap on get_document's returned text
    # Foreign-exchange rate seeding (see docs/admin.md, "FX rates"). The admin
    # "Fetch rate" affordance calls this keyless provider for the live USD-per-unit
    # rate; open.er-api.com returns USD->X rates, inverted to rate_to_base(X).
    fx_api_url: str = "https://open.er-api.com/v6/latest"
    fx_api_timeout_s: float = 10.0
    # Facet vocabulary labelling (see library.facets.labeller). Below this, a
    # label is stored as `unknown` and queued for review rather than applied. A
    # confidently wrong label silently moves money between charts, so the
    # default is deliberately cautious.
    facet_label_min_confidence: float = 0.6
    # Inbox watcher (see docs/ingestion.md, "Inbox folder" section).
    inbox_dir: Path | None = None  # unset = watcher off
    inbox_force_polling: bool = False  # required for NFS/SMB mounts (no inotify)
    inbox_poll_interval_s: float = 2.0
    inbox_stability_s: float = 3.0
    inbox_on_success: Literal["archive", "delete"] = "archive"
    # Where filed files are archived (processed-documents/YYYY/MM/) and
    # refused files are parked. Unset, both default to siblings of the
    # inbox dir (filled by ``_default_inbox_archive_dirs`` below) so the
    # watched folder holds only pending items. Set them explicitly when the
    # inbox dir is the root of its own mount — the sibling default would
    # otherwise land outside the persistent volume.
    processed_dir: Path | None = None
    failed_dir: Path | None = None
    # The household every inbox file is filed in. One folder, one
    # household; the watcher refuses to start when no household has this id.
    inbox_household_id: int = Field(default=1, ge=1)
    # Username that owns documents ingested via the inbox folder and the
    # paperless importer — neither channel has an inherent uploader, so these
    # documents cannot fall back to an owner-as-recipient without this. Unset =
    # such documents stay unowned (recipient then relies on the name stated in
    # the document itself). Mirrors ``email_default_owner`` for the ingest paths.
    import_default_owner: str | None = None
    # Email-in ingestion (see docs/ingestion.md, "Email-in" section).
    email_host: str | None = None  # unset = poller off
    email_port: int = 993
    # IMAP socket timeout in seconds — bounds connect and every subsequent
    # socket op (fetch, move, …) so a wedged server can never hang a poll.
    email_imap_timeout_seconds: float = 60.0
    email_username: SecretStr | None = None
    email_password: SecretStr | None = None
    email_folder: str = "INBOX"
    email_processed_folder: str = "Library/Processed"
    email_poll_minutes: int = 10
    # Comma-separated in the env. With email_address set, it counts only for
    # email_household_id, beside that household's own allowed senders:
    # deprecated, removed in the release after multi-household mail ships
    # (``library household import-email-senders`` moves it). Unset
    # email_address: the instance's list, and empty accepts any sender.
    email_allowed_senders: Annotated[list[str], NoDecode] = []
    # Username that owns email-ingested documents whose sender matches no user's
    # forwarding addresses, in email_household_id only. Unset = such documents
    # stay unowned (and notify no one).
    email_default_owner: str | None = None
    # The operator's household. While email_address is unset, every polled
    # message is filed in it, and the poll is skipped, leaving the mailbox
    # untouched, when no household has this id or it is being erased. With
    # email_address set, mail is routed by address, and this names the
    # household email_allowed_senders and email_default_owner apply to. A
    # separate setting from the inbox folder's: the two channels may belong
    # to different households.
    email_household_id: int = Field(default=1, ge=1)
    # The dropbox's plain address, local@domain. Set, each household gets its
    # own address on it, local+<token>@domain, and a message is filed in the
    # household whose token it was delivered to, or moved to
    # email_rejected_folder (library.email_routing). Unset, every message is
    # filed in email_household_id as before: deprecated, removed in the release
    # after multi-household mail ships.
    email_address: str | None = None
    email_rejected_folder: str = "Library/Rejected"
    # Deterministic noise gate for forwarded-email attachments (see
    # docs/ingestion.md, "Email item selection"). Filters inline signature
    # logos, tracking pixels / icons, and non-document parts (calendar, vCard,
    # PKCS7 signatures, TNEF) before they become documents — recorded in the
    # decision trace, not surfaced. The thresholds are deliberately conservative
    # (bias to ingest); a decode failure never drops. Set enabled=False to ingest
    # every attachment exactly as before.
    email_filter_noise_enabled: bool = True
    email_filter_tiny_image_max_bytes: int = 4096  # images smaller than this are icons/pixels
    email_filter_tiny_image_max_edge_px: int = 64  # or whose longest edge is <= this
    # Decoration-image gate (same noise pass, same enabled flag): a non-inline
    # image that clears the tiny-image rule is still skipped (reason
    # ``decoration_image``) when at least TWO independent signals agree it is
    # decoration — a decoration-style filename (logo/signature/banner/footer/
    # icon, or Outlook's imageNNN auto-embed names), a payload at/under the byte
    # ceiling, or decoration-shaped dimensions (longest edge at/under the pixel
    # ceiling, or a >=4:1 banner with a short edge <=128px). One signal alone
    # never skips (bias to ingest). See ``_decoration_signals``.
    email_filter_decoration_max_bytes: int = 65536  # size signal: payload at/under this
    email_filter_decoration_max_edge_px: int = 384  # shape signal: longest edge at/under this
    # Optional per-email LLM label pass (see docs/ingestion.md, "Email item
    # selection"). One Anthropic call per email classifies each surviving
    # attachment keep|probably_noise; a probably_noise verdict flags the document
    # needs_review — except on an image where at least one decoration signal
    # corroborates it, which becomes a quiet ``llm_noise_corroborated`` skip.
    # Default OFF — it spends money; enabling it also requires
    # anthropic_api_key. Spend is budget-gated like extraction.
    email_label_enabled: bool = False
    email_label_model: str = "claude-haiku-4-5"
    email_label_daily_budget_usd: float = 2.0
    email_label_body_snippet_chars: int = 1000  # body context sent to the labeller
    # Business-matter LLM classifier (see docs/ingestion.md, "Matter
    # classification"). One Anthropic call per document auto-files it into 0..n
    # existing, user-curated matters (never inventing new ones); fail-open, so a
    # bad call can never fail a document. Ingest merges (add-only); the
    # ``sweep-matters --reclassify`` sweep replaces auto-assigned matters. Sonnet
    # (not haiku) because the judgement — "car-related but not car *insurance*" —
    # rewards nuance and the call is infrequent. Spend is budget-gated like
    # extraction on its own daily total.
    matter_classifier_model: str = "claude-sonnet-4-6"
    # Headroom for iterative ``--reclassify`` tuning sessions on sonnet: a full
    # corpus reclassify is well under a dollar, so this allows several a day
    # before the safety cap trips.
    matter_classification_daily_budget_usd: float = 3.0
    # Hold-for-review (see docs/ingestion.md, "Email item selection"). An email
    # the pipeline judges not library-worthy is HELD — a durable ``held_emails``
    # row plus a move to ``email_held_folder`` — instead of silently processed,
    # so a human can ingest-anyway or dismiss it later. ``email_hold_enabled``
    # is the master switch and the rollback lever: False restores the
    # pre-feature behavior exactly (below-substance bodies and unmatched
    # senders are quietly dropped/left in place again). The two trigger flags
    # gate the deterministic holds individually; the LLM ``hold`` verdict needs
    # only the master switch (plus ``email_label_enabled``).
    email_hold_enabled: bool = True
    email_held_folder: str = "Library/Held"
    email_hold_below_substance: bool = True
    email_hold_unknown_senders: bool = True
    # Background worker (see docs/ingestion.md, "Job queue").
    # Concurrency: how many jobs the Procrastinate worker runs at once. Default 1
    # (serial) — raising it multiplies peak worker RAM (parallel OCR subprocesses
    # + embedder batches), so tune only with host headroom to spare.
    worker_concurrency: int = 1
    # Crash recovery: a hard-killed worker strands its in-flight process_document
    # job in `doing`. sweep_stalled_jobs re-enqueues such jobs every
    # ``stalled_job_sweep_minutes`` (0 disables) once their worker's heartbeat is
    # older than ``stalled_job_heartbeat_seconds`` (kept well above Procrastinate's
    # ~10 s heartbeat so a live worker mid-stage is never swept).
    stalled_job_sweep_minutes: int = 5
    stalled_job_heartbeat_seconds: float = 60.0
    # How long a dead worker's row survives before Procrastinate prunes it at the
    # next worker startup (``stalled_worker_timeout``). CRITICAL for recovery:
    # get_stalled_jobs finds a stranded job only while its (stale-heartbeat)
    # worker row still exists — once pruned, the orphaned ``doing`` job becomes
    # invisible and never resumes. So this must stay well above the worker's
    # crash→restart gap AND the sweep interval; the default 24 h covers any
    # realistic redeploy/reboot. The only cost of a high value is a few stale
    # rows lingering in procrastinate_workers (cosmetic).
    stalled_worker_prune_seconds: float = 86400.0
    # Daily auto-backfill of budget-skipped documents (see docs/ingestion.md,
    # "Extraction"/"Markdown layer"). When enabled, a daily task re-enqueues
    # extraction/markdown for documents that were skipped because the per-day
    # LLM budget was exhausted — the budget resets daily, so the next tick fills
    # them. Default off: it spends money, so opt in deliberately.
    budget_backfill_enabled: bool = False
    # Recently-Deleted retention (see docs/api.md, "Soft delete" section).
    # DELETE /api/documents/{id} soft-deletes (sets deleted_at); a daily worker
    # task then hard-deletes documents whose deleted_at is older than
    # ``deleted_retention_days`` (rows + cascaded children + on-disk files).
    # ``deleted_purge_enabled`` is the kill switch: off = documents stay in the
    # Recently-Deleted holding area indefinitely (restorable, never purged).
    # Guard against a negative value: it would make the purge cutoff future-dated
    # and delete *every* soft-deleted document on the next run (0 = no holding
    # period, purge on the next daily run).
    deleted_retention_days: int = Field(default=30, ge=0)
    deleted_purge_enabled: bool = True
    # paperless-ngx importer (see docs/migration.md).
    paperless_url: str | None = None
    paperless_token: SecretStr | None = None
    # Account mail: verification, password reset and invites (docs/accounts.md §1.3).
    # "disabled" sends nothing; "memory" keeps each message in the process
    # (tests and the e2e stack); "smtp" sends through the server below.
    mail_transport: Literal["smtp", "memory", "disabled"] = "disabled"
    mail_from: str | None = None  # "Library <library@example.com>"; required by smtp
    mail_smtp_host: str | None = None
    mail_smtp_port: int = Field(default=587, ge=1, le=65535)
    mail_smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    mail_smtp_username: SecretStr | None = None
    mail_smtp_password: SecretStr | None = None
    mail_smtp_timeout_seconds: float = Field(default=20.0, gt=0)
    # Public signup (docs/accounts.md §1.7). Off: every signup route answers
    # 404. Read per request; the api refuses to start with it on while a
    # precondition is missing (library.accounts.signup.signup_refusals).
    signup_enabled: bool = False
    # The version of the terms and privacy notice a signup accepts (both at
    # once); empty: signup cannot be turned on, and the legal pages are 404.
    signup_terms_version: str | None = None
    # The operator's terms of use and privacy notice, as Markdown files,
    # served at /api/legal/{terms,privacy} (library.legal). Unset: 404.
    terms_path: Path | None = None
    privacy_path: Path | None = None
    # Signups counted per day: from one client, to one email domain, in all.
    signup_daily_per_client: int = Field(default=5, ge=1)
    signup_daily_per_domain: int = Field(default=20, ge=1)
    signup_daily_global: int = Field(default=200, ge=1)
    # Lets signup start with cookie_secure off, for a local test stack only:
    # it counts only while public_base_url's host is loopback or localhost
    # (library.accounts.signup.static_refusals, docs/deployment.md §1.5.4).
    signup_allow_insecure_cookies: bool = False
    # The ALTCHA proof of work: the key that signs each challenge, how hard
    # one is (the browser tries half this many hashes on average), and how
    # long one stays valid.
    altcha_hmac_secret: SecretStr | None = None
    altcha_max_number: int = Field(default=250_000, ge=1000)
    altcha_challenge_ttl_seconds: int = Field(default=600, ge=60)
    # The public demo (docs/admin.md, docs/api.md §1.9.10). Off: both
    # /api/auth/demo routes answer 404. On, they also need the demo household
    # that `library demo setup` makes. Read per request.
    demo_enabled: bool = False
    # Demo accounts one client may start in an hour (by client_key, so behind
    # a proxy it needs the trusted client-IP header and proxy networks).
    demo_logins_per_client_per_hour: int = Field(default=10, ge=1)
    # Live demo accounts at most; at the ceiling a new visitor gets 503 until
    # the nightly reset deletes them.
    demo_max_accounts: int = Field(default=300, ge=1)

    @model_validator(mode="after")
    def _require_smtp_settings(self) -> "Settings":
        """Refuse ``mail_transport=smtp`` without a server, a sender and a link base."""
        if self.mail_transport == "smtp":
            missing = [
                f"LIBRARY_{name.upper()}"
                for name in ("mail_smtp_host", "mail_from", "public_base_url")
                if not getattr(self, name)
            ]
            if missing:
                raise ValueError(f"LIBRARY_MAIL_TRANSPORT=smtp needs {', '.join(missing)}")
        return self

    @field_validator("email_allowed_senders", mode="before")
    @classmethod
    def _split_allowed_senders(cls, value: object) -> object:
        """Parse the comma-separated env value; normalise addresses to lowercase."""
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            return [str(item).strip().lower() for item in value if str(item).strip()]
        return value

    @field_validator("oauth_redirect_allowlist", mode="before")
    @classmethod
    def _split_redirect_allowlist(cls, value: object) -> object:
        """Parse the comma-separated env value."""
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return value

    @field_validator("oauth_redirect_allowlist")
    @classmethod
    def _check_redirect_allowlist(cls, value: list[str]) -> list[str]:
        """Reject entries that would widen the allow-list by accident.

        A wildcard must follow a path slash: ``https://host*`` would also match
        ``https://host.attacker.example``. Every entry must be an absolute
        http(s) URL with a host.
        """
        for entry in value:
            if "*" in entry and (not entry.endswith("/*") or entry.count("*") > 1):
                raise ValueError(f"oauth_redirect_allowlist: '*' only as a final '/*': {entry!r}")
            parts = urlsplit(entry[:-1] if entry.endswith("/*") else entry)
            if parts.scheme not in {"http", "https"} or not parts.hostname or not parts.path:
                raise ValueError(
                    f"oauth_redirect_allowlist: not an absolute URL with a path: {entry!r}"
                )
        return value

    @field_validator("trusted_proxy_cidrs", mode="before")
    @classmethod
    def _parse_proxy_networks(cls, value: object) -> object:
        """Parse the comma-separated env value into networks, naming a bad entry.

        Strict: ``10.0.0.5/8`` is refused rather than widened to ``10.0.0.0/8``,
        because a silently wider network would trust more peers than intended.
        """
        if isinstance(value, str):
            value = value.split(",")
        if not isinstance(value, list):
            return value
        networks: list[IPv4Network | IPv6Network] = []
        for item in value:
            if isinstance(item, IPv4Network | IPv6Network):
                networks.append(item)
                continue
            text = str(item).strip()
            if not text:
                continue
            try:
                networks.append(ip_network(text))
            except ValueError as error:
                raise ValueError(
                    f"trusted_proxy_cidrs: {text!r} is not a network. Use an address with "
                    "a prefix length and no host bits set, such as 10.0.0.0/8, "
                    f"172.18.0.5/32 or fd00::/8 ({error})"
                ) from None
        return networks

    @field_validator("pdf_unlock_passwords", mode="before")
    @classmethod
    def _split_pdf_passwords(cls, value: object) -> object:
        """Parse the comma-separated env value; passwords are case-sensitive."""
        if isinstance(value, str):
            value = value.split(",")
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return value

    @field_validator("secret_key", mode="before")
    @classmethod
    def _secret_key_is_a_fernet_key(cls, value: object) -> object:
        """An empty key is no key; any other must be a Fernet key, or start-up stops."""
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, str):
            from cryptography.fernet import Fernet

            try:
                Fernet(value.strip().encode())
            except ValueError:
                raise ValueError(
                    "secret_key: LIBRARY_SECRET_KEY is not a Fernet key (32 bytes, URL-safe "
                    "base64). Make one with `library secret-key`."
                ) from None
            return value.strip()
        return value

    @field_validator("email_address", mode="before")
    @classmethod
    def _email_address_is_the_plain_dropbox(cls, value: object) -> object:
        """Blank is unset; any other value must be ``local@domain`` without a ``+tag``."""
        if isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, str):
            from library.email_routing import Dropbox

            dropbox = Dropbox.parse(value)
            return f"{dropbox.local}@{dropbox.domain}"
        return value

    @field_validator("anthropic_base_url", mode="before")
    @classmethod
    def _blank_base_url_is_no_base_url(cls, value: object) -> object:
        """An empty or blank base URL is unset: Anthropic's own API.

        Compose passes an unset ``${LIBRARY_ANTHROPIC_BASE_URL:-}`` through as
        an empty string.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("anthropic_api_key", mode="before")
    @classmethod
    def _blank_api_key_is_no_key(cls, value: object) -> object:
        """An empty or blank key is no key.

        Compose passes an unset ``${LIBRARY_ANTHROPIC_API_KEY:-}`` through as an
        empty string; read as a key, every ``is None`` check would pass and the
        call would fail at Anthropic instead of being refused here.
        """
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _default_role_urls_to_the_database_url(self) -> "Settings":
        """Fill an unset or empty system or migrate URL with ``database_url``.

        Empty counts as unset because compose passes ``${VAR:-}`` through as
        an empty string.
        """
        if not self.system_database_url:
            self.system_database_url = self.database_url
        if not self.migrate_database_url:
            self.migrate_database_url = self.database_url
        return self

    @model_validator(mode="after")
    def _default_inbox_archive_dirs(self) -> "Settings":
        """Default ``processed_dir``/``failed_dir`` to siblings of the inbox dir.

        Only fills fields left unset, and only when the watcher is on
        (``inbox_dir`` set) — with the watcher off both stay ``None``.
        """
        if self.inbox_dir is not None:
            if self.processed_dir is None:
                self.processed_dir = self.inbox_dir.parent / "processed-documents"
            if self.failed_dir is None:
                self.failed_dir = self.inbox_dir.parent / "failed"
        return self

    @model_validator(mode="after")
    def _require_pricing_for_configured_models(self) -> "Settings":
        """Fail fast when a configured ``*_model`` knob has no pricing row.

        Every model we call must appear in ``MODEL_PRICING_USD_PER_MTOK`` so
        its per-call cost is recorded and counts against the daily-spend budget
        gate. An unpriced model would silently cost 0 and never trip the gate,
        so we reject the configuration at startup instead.
        """
        for field in _PRICED_MODEL_FIELDS:
            value = getattr(self, field)
            if value not in MODEL_PRICING_USD_PER_MTOK:
                raise ValueError(
                    f"{field}={value!r} has no pricing row in MODEL_PRICING_USD_PER_MTOK; "
                    f"add it to library.extraction.pricing or set a priced model"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()

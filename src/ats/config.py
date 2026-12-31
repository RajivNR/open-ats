"""Runtime configuration, read once from the environment."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(
        # Matches docker-compose.yml, so a fresh checkout needs no configuration.
        default="postgresql://ats:ats@localhost:5432/ats",
        description="PostgreSQL connection string.",
    )

    # The application always drops to this role before touching data. It owns
    # nothing, so row-level security applies to it and a forgotten WHERE clause
    # returns nothing instead of another organization's candidates. See
    # db/migrations/0008_row_security.sql.
    db_role: str = Field(default="ats_app")
    # Packaged deployments point this at the SQL files shipped beside the app.
    # A checkout uses db/migrations automatically.
    migrations_dir: str = ""

    db_pool_min: int = Field(default=1, ge=0)
    db_pool_max: int = Field(default=10, ge=1)
    # Reserved within DB_POOL_MAX; zero shares the ordinary pool.
    db_auth_pool_max: int = Field(default=2, ge=0)
    db_pool_max_waiting: int = Field(default=100, ge=1)
    db_pool_timeout_seconds: float = Field(default=5, gt=0, le=60)
    # Candidate search and the reports dashboard, the two expensive reads, run
    # at most this many at once per process and one per person; others wait up
    # to db_read_wait_seconds for a turn. The statement timeout applies to them
    # alone (ats.api.capacity).
    db_read_concurrency: int = Field(default=7, ge=1)
    db_read_wait_seconds: float = Field(default=10, ge=0, le=60)
    db_read_max_waiting: int = Field(default=100, ge=1)
    db_statement_timeout_ms: int = Field(default=15000, ge=1, le=300000)
    # Per sort/hash operation, not per connection. Keep this bounded together
    # with DB_READ_CONCURRENCY; it applies only to admitted search/report reads.
    db_read_work_mem_mb: int = Field(default=16, ge=1, le=64)
    # How long one person's Reports dashboard answer is reused before it is
    # recomputed (ats.api.report_cache). Zero turns the cache off. Changes,
    # including a removed job assignment, can take this long to show there.
    analytics_cache_seconds: float = Field(default=60, ge=0, le=900)

    host: str = "127.0.0.1"
    port: int = 8000

    # Which resume parser runs. 'claude' sends documents to the Anthropic API;
    # 'heuristic' stays entirely local. An operator unwilling to send candidate
    # documents to a third party changes this and nothing else.
    resume_parser: str = Field(default="heuristic")
    anthropic_api_key: str | None = None
    # Which provider runs the AI features (ats.core.llm). 'anthropic' uses
    # ANTHROPIC_API_KEY. 'openai' speaks the OpenAI chat API at AI_BASE_URL,
    # which Ollama (http://localhost:11434/v1), vLLM, LM Studio, OpenRouter,
    # Gemini's compatible endpoint and OpenAI all answer; AI_MODEL names the
    # model and AI_API_KEY is only needed when the server asks for one.
    ai_provider: Literal["anthropic", "openai"] = "anthropic"
    ai_base_url: str = ""
    ai_api_key: str | None = None
    ai_model: str = ""
    ai_timeout_seconds: int = Field(default=180, ge=5, le=900)

    # Whether administrators may have a model draft interview questions. Off by
    # default: it is the one feature here that calls a third party without a
    # candidate being involved, so an operator turns it on deliberately. Every
    # draft still needs a person to approve it before it reaches the bank.
    question_drafting: bool = Field(default=False)
    # Whether AI may help with writing: job descriptions, emails to candidates,
    # interview briefs and notes summaries (ats.core.ai_assist). Off by default;
    # each also needs an approved entry in the AI register.
    ai_assist: bool = Field(default=False)
    # Drafts one person may ask for per hour, failed ones included: a cap on cost.
    ai_assist_per_hour: int = Field(default=30, ge=1, le=1000)

    # Whether a model may synthesise a panel's submitted interview feedback.
    # Off by default. A summary is never visible until a person releases it,
    # and never to an interviewer who still owes feedback at that stage.
    feedback_summaries: bool = Field(default=False)

    # Resumes cannot be trusted by size alone, but an upload cap is the cheapest
    # protection against the obvious abuse.
    max_upload_bytes: int = 15 * 1024 * 1024

    # Documents people upload are checked by ClamAV before they are stored
    # (ats.core.virus_scan). Switched on, a file that cannot be checked is
    # refused. The production compose file runs the scanner and turns this on.
    virus_scan: Literal["off", "clamav"] = "off"
    clamav_host: str = "127.0.0.1"
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_timeout_seconds: int = Field(default=30, ge=1, le=300)

    # A TrueType font for offer letter PDFs. Unset, a DejaVu or Arial font already
    # on the machine is used, or else a built-in font that covers Latin-1 only.
    offer_letter_font: str = ""

    storage_backend: str = Field(default="filesystem", description="filesystem or s3")
    storage_root: str = "var/documents"
    s3_bucket: str = "ats-documents"
    s3_endpoint_url: str = ""

    # A recording is uploaded in chunks while it runs; these cap one chunk and
    # one whole recording. How long recordings are kept is each organization's
    # own setting (migration 0090).
    max_recording_chunk_bytes: int = 16 * 1024 * 1024
    max_recording_bytes: int = 2 * 1024 * 1024 * 1024

    # Written transcripts of interview recordings (migration 0091). Each
    # organization chooses its speech-to-text service in the app, under
    # Settings, Interview recording. These are for whoever runs the server:
    # INTERVIEW_TRANSCRIPTS=false forbids transcripts here altogether, and a
    # TRANSCRIPTION_URL names one service every organization uses instead of
    # its own. Any service answering OpenAI's /audio/transcriptions works.
    interview_transcripts: bool | None = None
    transcription_url: str = ""
    transcription_api_key: str | None = None
    transcription_model: str = ""
    # Fernet keys for the API keys organizations save. Unset, openATS keeps its
    # own (see ats.core.installation_keys).
    transcription_secret_keys: str = ""
    # Fernet keys for the chat channel addresses administrators save (Slack, Teams,
    # Discord, Telegram; ats.core.chat_notices). Unset, openATS keeps its own.
    chat_secret_keys: str = ""
    # Fernet keys for the Zoom app secret administrators save
    # (ats.core.zoom_meetings). Unset, openATS keeps its own.
    meeting_secret_keys: str = ""
    # Fernet keys for the Twilio and Meta secrets administrators save
    # (ats.core.text_messages). Unset, openATS keeps its own.
    texting_secret_keys: str = ""
    # Fernet keys for the DocuSeal API key administrators save (ats.core.docuseal).
    esign_secret_keys: str = ""
    # Fernet keys for the API keys of imports from other systems, kept only while
    # an import runs (ats.core.candidate_imports). Unset, openATS keeps its own.
    import_secret_keys: str = ""
    # The largest file the service accepts in one request (25 MB at OpenAI).
    transcription_max_bytes: int = 25 * 1024 * 1024
    # Takes the sound out of video and splits long recordings. Without it, a
    # recording is sent as it is, so only those under the limit above work.
    ffmpeg_path: str = "ffmpeg"

    # Two clocks on a session: absolute lifetime, and idle timeout.
    session_days: int = 30
    session_idle_hours: int = 12

    # Password throttling. Five is low enough to stop guessing and high enough
    # that a person mistyping their own password is not locked out.
    max_failed_logins: int = 5
    lockout_minutes: int = 15

    # A public, read-only demo that rebuilds itself nightly (ats.demo). Never
    # on an installation with real data: the reset deletes everything.
    demo_mode: bool = False
    demo_reset_hour_utc: int = Field(default=3, ge=0, le=23)

    # Two-factor sign-in. Authenticator-app secrets are encrypted with the first
    # of TWO_FACTOR_SECRET_KEYS (Fernet keys, comma separated) and decrypted with
    # any of them; unset, with a key openATS keeps of its own (SECRET_KEY_FILE).
    # Losing every key locks out everyone using it until an administrator resets them.
    two_factor_secret_keys: str = ""
    # The name authenticator apps show beside the account.
    two_factor_issuer: str = "openATS"

    # The externally reachable base URL, used to build the single sign-on
    # redirect URI. Taken from configuration rather than the request, because
    # Host and X-Forwarded-Host are attacker-controlled and that value has to
    # match what is registered at the identity provider.
    public_base_url: str = ""

    # The built web app (`npm run build` in web/), served by this process at
    # every path the API does not own. The default is the checkout's build
    # output; a packaged deployment points it wherever the assets were copied.
    web_dist: str = str(Path(__file__).resolve().parents[2] / "web" / "dist")

    # A Google Cloud service account key (JSON), added as an owner of the
    # careers site's Search Console property. When set, together with
    # public_base_url, the worker tells Google's Indexing API as soon as a
    # careers posting goes up, changes or comes down.
    google_indexing_credentials_file: str = ""

    # Webhooks are refused to loopback, private, link-local and other internal
    # addresses, so an administrator's URL cannot point the server at its own
    # network. Development against a local receiver turns this on.
    webhook_allow_private_addresses: bool = False

    debug: bool = False

    # Where the source of the version running here is published. The AGPL asks for
    # it to be offered to everyone who uses the app over a network, so anyone
    # running a changed copy points this at their own.
    source_code_url: str = Field(
        default="https://github.com/RajivNR/open-ats", pattern=r"^https?://"
    )

    # Optional error reports to Sentry or anything that takes its DSN, such as
    # a GlitchTip of your own (ats.error_reporting). Unset, nothing is sent.
    # Reports carry where the code failed, never whom it failed for.
    sentry_dsn: str = ""
    sentry_environment: str = ""

    # The server's own account. An organization that sets up email in the app
    # (Integrations → Email) uses that instead; this is the fallback.
    email_backend: Literal["disabled", "smtp"] = "disabled"
    # Fernet keys, comma separated, sealing account passwords saved in the app.
    email_secret_keys: str = ""
    # Where openATS keeps a key of its own, for every kind of stored secret whose
    # keys the server does not set (see ats.core.installation_keys). Back it
    # up with the database.
    secret_key_file: str = "var/secret.key"
    # Run the worker's work (sending queued email, reminders, surveys,
    # outreach, retention) inside the API process, so one process is enough.
    # However many processes run it, one at a time does the work. Set false
    # to leave it to `python -m ats.worker` alone.
    run_worker: bool = True
    # Mail servers set up in the app are refused on loopback, private and other
    # internal addresses, as webhooks are, so an administrator cannot point the
    # server at its own network. Turn on for a relay on this machine or network.
    mail_allow_private_servers: bool = False
    # DocuSeal and transcription servers on the operator's own network (ats.core.outbound).
    integrations_allow_private_addresses: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_security: Literal["starttls", "tls", "plain"] = "starttls"
    smtp_from_address: str = ""
    smtp_timeout_seconds: int = Field(default=20, ge=1, le=60)
    # One mailbox per worker. Credentials are deployment configuration; the
    # active member and ordinary RLS determine which candidate threads it sees.
    inbound_email_backend: Literal["disabled", "imap"] = "disabled"
    imap_host: str = ""
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_username: str = ""
    imap_password: str = ""
    imap_mailbox: str = "INBOX"
    imap_reply_address: str = ""
    imap_org_id: str = ""
    imap_user_id: str = ""
    imap_max_message_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=15 * 1024 * 1024)

    # Calendar connections. Each member connects their own calendar; these are
    # the OAuth applications registered with each provider. Tokens are
    # encrypted with the first of CALENDAR_TOKEN_KEYS (Fernet keys, comma
    # separated) and decrypted with any of them, so a key can be rotated;
    # unset, with a key openATS keeps of its own (SECRET_KEY_FILE).
    calendar_token_keys: str = ""
    google_calendar_client_id: str = ""
    google_calendar_client_secret: str = ""
    microsoft_calendar_client_id: str = ""
    microsoft_calendar_client_secret: str = ""
    # "common" accepts work, school and personal accounts; a tenant ID limits
    # connections to one organization's directory.
    microsoft_calendar_tenant: str = "common"


@lru_cache
def settings() -> Settings:
    return Settings()

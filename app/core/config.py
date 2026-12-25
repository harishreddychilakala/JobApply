"""Environment-based application settings powered by Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

ALLOWED_JWT_ALGORITHMS = frozenset({"HS256", "HS384", "HS512"})


def _parse_csv_tokens(raw: str) -> list[str]:
    seen: set[str] = set()
    items: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        items.append(cleaned)
    return items


class Settings(BaseSettings):
    """Typed configuration loaded from environment variables and backend/.env."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "JobPilot AI API"
    app_version: str = "0.13.0"
    api_v1_prefix: str = "/api/v1"
    environment: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False
    log_level: str = "INFO"

    # Database pool configuration (Milestone 10 hardening)
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=50)
    trusted_hosts: str = ""

    # External service configuration (never hardcode real secrets)
    database_url: str = ""
    secret_key: str = ""

    # Gemini AI configuration
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_enabled: bool = True
    ai_request_timeout: int = Field(default=60, ge=5, le=300)

    # Multi-model online job research providers (Milestone 11)
    # xAI Grok Responses API (web_search tool) - requires XAI_API_KEY (starts with xai-)
    xai_api_key: str = ""
    xai_model: str = "grok-4.7"
    xai_api_base_url: str = "https://api.x.ai/v1"
    xai_enabled: bool = True

    # GroqCloud Compound web search API - requires GROQ_API_KEY (starts with gsk_)
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_api_base_url: str = "https://api.groq.com/openai/v1"
    groq_enabled: bool = True

    ai_search_max_results: int = Field(default=15, ge=1, le=50)
    ai_search_timeout_seconds: int = Field(default=60, ge=10, le=180)

    # Resume storage & upload limits
    max_resume_upload_mb: int = Field(default=5, ge=1, le=25)
    resume_storage_dir: str = "storage/resumes"

    # Job Discovery Engine configuration (Milestone 4)
    job_request_timeout: int = Field(default=15, ge=3, le=60)
    job_max_retries: int = Field(default=2, ge=0, le=5)
    job_max_results_per_provider: int = Field(default=50, ge=5, le=200)
    discovery_scheduler_enabled: bool = True

    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    adzuna_default_country: str = "us"

    jooble_api_key: str = ""
    jooble_api_base_url: str = "https://jooble.org"

    greenhouse_board_tokens: str = ""
    lever_site_tokens: str = ""
    ashby_board_names: str = ""
    smartrecruiters_company_ids: str = ""

    # AI Job Matching & Ranking Engine configuration (Milestone 5)
    matching_algorithm_version: str = "1.0.0"
    match_weight_skills: float = Field(default=0.35, ge=0.0, le=1.0)
    match_weight_experience: float = Field(default=0.20, ge=0.0, le=1.0)
    match_weight_projects: float = Field(default=0.15, ge=0.0, le=1.0)
    match_weight_education: float = Field(default=0.10, ge=0.0, le=1.0)
    match_weight_role_alignment: float = Field(default=0.15, ge=0.0, le=1.0)
    match_weight_preferences: float = Field(default=0.05, ge=0.0, le=1.0)
    match_max_jobs_per_run: int = Field(default=15, ge=1, le=100)

    # Telegram Bot integration (optional, single-owner local long polling)
    telegram_bot_token: str = ""
    telegram_owner_user_id: str = ""
    telegram_polling_enabled: bool = True
    telegram_poll_timeout: int = Field(default=25, ge=1, le=50)
    telegram_request_timeout: int = Field(default=35, ge=5, le=90)
    telegram_api_base_url: str = "https://api.telegram.org"

    # Authorized ATS application submission credentials (Milestone 9 - employer-issued only)
    # Public job-board read APIs do NOT authorize application submission.
    greenhouse_submission_api_key: str = ""
    lever_submission_api_key: str = ""
    lever_api_base_url: str = "https://api.lever.co"
    ashby_submission_api_key: str = ""
    smartrecruiters_submission_api_key: str = ""
    application_submission_timeout: int = Field(default=30, ge=5, le=120)

    # Notifications & Monitoring configuration (Milestone 10)
    notifications_enabled: bool = True
    notification_worker_enabled: bool = True
    notification_poll_interval_seconds: int = Field(default=15, ge=5, le=300)
    notification_max_retries: int = Field(default=3, ge=0, le=10)
    stuck_discovery_timeout_minutes: int = Field(default=30, ge=5, le=240)
    stuck_attempt_timeout_minutes: int = Field(default=30, ge=5, le=240)
    stuck_notification_timeout_minutes: int = Field(default=15, ge=5, le=120)

    # Authentication & JWT configuration
    access_token_expire_minutes: int = Field(default=60, ge=5, le=10080)
    jwt_algorithm: str = "HS256"
    owner_setup_token: str = ""
    cookie_secure: bool = False
    access_cookie_name: str = "jobpilot_access_token"
    csrf_cookie_name: str = "jobpilot_csrf_token"
    csrf_header_name: str = "X-CSRF-Token"

    # Frontend CORS origin(s)
    frontend_url: str = "http://localhost:5173"

    @field_validator(
        "database_url",
        "gemini_api_key",
        "gemini_model",
        "xai_api_key",
        "xai_model",
        "xai_api_base_url",
        "groq_api_key",
        "groq_model",
        "groq_api_base_url",
        "secret_key",
        "owner_setup_token",
        "resume_storage_dir",
        "frontend_url",
        "adzuna_app_id",
        "adzuna_app_key",
        "adzuna_default_country",
        "jooble_api_key",
        "jooble_api_base_url",
        "greenhouse_board_tokens",
        "lever_site_tokens",
        "ashby_board_names",
        "smartrecruiters_company_ids",
        "telegram_bot_token",
        "telegram_owner_user_id",
        "telegram_api_base_url",
        "greenhouse_submission_api_key",
        "lever_submission_api_key",
        "lever_api_base_url",
        "ashby_submission_api_key",
        "smartrecruiters_submission_api_key",
        "trusted_hosts",
        mode="before",
    )
    @classmethod
    def strip_whitespace(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("gemini_model", mode="before")
    @classmethod
    def default_gemini_model(cls, value: object) -> str:
        if isinstance(value, str) and value.strip():
            return value.strip()
        return "gemini-2.5-flash"

    @field_validator("adzuna_default_country", mode="before")
    @classmethod
    def normalize_country(cls, value: object) -> str:
        if isinstance(value, str) and value.strip():
            return value.strip().lower()[:2]
        return "us"

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> str:
        if isinstance(value, str) and value.strip():
            return value.strip().upper()
        return "INFO"

    @field_validator("jwt_algorithm", mode="before")
    @classmethod
    def validate_jwt_algorithm(cls, value: object) -> str:
        if isinstance(value, str):
            normalized = value.strip().upper()
            if normalized in ALLOWED_JWT_ALGORITHMS:
                return normalized
        raise ValueError(
            f"JWT_ALGORITHM must be one of: {', '.join(sorted(ALLOWED_JWT_ALGORITHMS))}"
        )

    @property
    def trusted_host_list(self) -> list[str]:
        return _parse_csv_tokens(self.trusted_hosts)

    def validate_production_readiness(self) -> None:
        """Fail fast on unsafe or missing required settings in production."""
        if self.environment != "production":
            return
        issues: list[str] = []
        if not self.database_url:
            issues.append("DATABASE_URL must be set in production.")
        if not self.secret_key or len(self.secret_key) < 32:
            issues.append("SECRET_KEY must be set and at least 32 characters long in production.")
        if self.debug:
            issues.append("DEBUG must be false in production.")
        if not self.cookie_secure:
            issues.append("COOKIE_SECURE must be true in production.")
        for origin in self.cors_origins:
            if origin == "*" or "localhost" in origin.lower() or "127.0.0.1" in origin:
                issues.append(f"FRONTEND_URL origin '{origin}' is unsafe for production CORS.")
        if issues:
            raise ValueError("Invalid production configuration: " + " ".join(issues))

    @property
    def is_database_configured(self) -> bool:
        return bool(self.database_url)

    @property
    def is_secret_key_configured(self) -> bool:
        return bool(self.secret_key)

    @property
    def is_gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def is_xai_configured(self) -> bool:
        return bool(self.xai_api_key and self.xai_enabled)

    @property
    def is_groq_configured(self) -> bool:
        return bool(self.groq_api_key and self.groq_enabled)

    @property
    def parsed_telegram_owner_user_id(self) -> int | None:
        raw = self.telegram_owner_user_id.strip()
        if not raw or not raw.isdigit():
            return None
        parsed = int(raw)
        return parsed if parsed > 0 else None

    @property
    def is_telegram_configured(self) -> bool:
        return bool(self.telegram_bot_token and self.parsed_telegram_owner_user_id is not None)

    @property
    def is_setup_token_required(self) -> bool:
        return bool(self.owner_setup_token)

    @property
    def is_adzuna_configured(self) -> bool:
        return bool(self.adzuna_app_id and self.adzuna_app_key)

    @property
    def is_jooble_configured(self) -> bool:
        return bool(self.jooble_api_key)

    @property
    def greenhouse_boards(self) -> list[str]:
        return _parse_csv_tokens(self.greenhouse_board_tokens)

    @property
    def lever_sites(self) -> list[str]:
        return _parse_csv_tokens(self.lever_site_tokens)

    @property
    def ashby_boards(self) -> list[str]:
        return _parse_csv_tokens(self.ashby_board_names)

    @property
    def smartrecruiters_companies(self) -> list[str]:
        return _parse_csv_tokens(self.smartrecruiters_company_ids)

    @property
    def max_resume_upload_bytes(self) -> int:
        return self.max_resume_upload_mb * 1024 * 1024

    @property
    def resolved_resume_storage_path(self) -> Path:
        raw_path = Path(self.resume_storage_dir)
        if raw_path.is_absolute():
            return raw_path.resolve()
        return (BACKEND_DIR / raw_path).resolve()

    @property
    def cors_origins(self) -> list[str]:
        origins = [
            origin.strip().rstrip("/")
            for origin in self.frontend_url.split(",")
            if origin.strip()
        ]
        if not origins:
            return ["http://localhost:5173"]

        expanded = list(origins)
        if self.environment in {"development", "test"}:
            for origin in origins:
                if "://localhost:" in origin:
                    alias = origin.replace("://localhost:", "://127.0.0.1:")
                    if alias not in expanded:
                        expanded.append(alias)
                elif "://127.0.0.1:" in origin:
                    alias = origin.replace("://127.0.0.1:", "://localhost:")
                    if alias not in expanded:
                        expanded.append(alias)
        return expanded


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()

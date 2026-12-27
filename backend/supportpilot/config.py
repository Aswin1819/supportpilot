"""All runtime configuration comes from environment variables (12-factor).

In production these are injected by ECS from AWS Secrets Manager (see infra/terraform/). Locally they
come from `.env` / docker-compose. Nothing here has a real secret as a default.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _db_url(user_var: str, password_var: str, default: str) -> str:
    """ECS (see infra/terraform/) injects connection *parts* (DB_HOST, DB_USER, ...) with the password
    from Secrets Manager, rather than a URL with an embedded secret. Locally a URL is easier."""
    if not os.getenv("DB_HOST"):
        return default
    from psycopg.conninfo import make_conninfo

    return make_conninfo(
        host=os.environ["DB_HOST"],
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "supportpilot"),
        user=os.getenv(user_var, "supportpilot_app"),
        password=os.getenv(password_var, ""),
        sslmode=os.getenv("DB_SSLMODE", "require"),
        # verify-full needs the CA bundle; the image ships the RDS global bundle (see Dockerfile).
        **({"sslrootcert": os.environ["DB_SSLROOTCERT"]} if os.getenv("DB_SSLROOTCERT") else {}),
    )


# Public development key; never valid outside LOCAL_ENVIRONMENTS.
DEV_PII_VAULT_KEY = "ZGV2LW9ubHktcGlpLXZhdWx0LWtleS0zMmJ5dGVzISE="
LOCAL_ENVIRONMENTS = frozenset({"local", "compose", "test", "ci"})


@dataclass(frozen=True)
class Settings:
    # Database. The app role is NOT a superuser and has no BYPASSRLS, so row-level security applies.
    database_url: str = field(
        default_factory=lambda: (
            os.getenv("DATABASE_URL")
            or _db_url(
                "DB_USER",
                "DB_PASSWORD",
                "postgresql://supportpilot_app:supportpilot_app_dev@localhost:5504/supportpilot",
            )
        )
    )
    # Owner/admin connection, used only by migrations and seeding.
    database_admin_url: str = field(
        default_factory=lambda: (
            os.getenv("DATABASE_ADMIN_URL")
            or _db_url(
                "DB_ADMIN_USER",
                "DB_ADMIN_PASSWORD",
                "postgresql://postgres:postgres@localhost:5504/supportpilot",
            )
        )
    )
    app_db_password: str = field(default_factory=lambda: os.getenv("APP_DB_PASSWORD", "supportpilot_app_dev"))

    # LLM. claude_code (default for local runs) = the user's Claude Code login via the Agent SDK;
    # anthropic = Messages API with ANTHROPIC_API_KEY; fake = offline rule-based client;
    # auto = anthropic when a key is present, else claude_code.
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "claude_code"))
    claude_code_model: str = field(default_factory=lambda: os.getenv("CLAUDE_CODE_MODEL", "opus"))
    claude_code_max_calls: int | None = field(
        default_factory=lambda: (
            int(os.environ["CLAUDE_CODE_MAX_CALLS"]) if os.getenv("CLAUDE_CODE_MAX_CALLS") else None
        )
    )
    anthropic_api_key: str | None = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY") or None)
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-6"))
    # Per model call. The SDK default is 10 minutes; a customer in a chat window won't wait that.
    llm_timeout_s: float = field(default_factory=lambda: float(os.getenv("LLM_TIMEOUT_S") or 60))

    # Where to post "refund escalated" notices. Unset = log only (no message leaves the machine).
    escalation_webhook_url: str | None = field(
        default_factory=lambda: os.getenv("ESCALATION_WEBHOOK_URL") or None
    )

    # Integrations. Without credentials we talk to local HTTP-level emulators (same adapter code path).
    shopify_shop_domain: str | None = field(default_factory=lambda: os.getenv("SHOPIFY_SHOP_DOMAIN") or None)
    shopify_access_token: str | None = field(
        default_factory=lambda: os.getenv("SHOPIFY_ACCESS_TOKEN") or None
    )
    shopify_api_version: str = field(default_factory=lambda: os.getenv("SHOPIFY_API_VERSION", "2025-01"))
    stripe_secret_key: str | None = field(default_factory=lambda: os.getenv("STRIPE_SECRET_KEY") or None)

    # Chaos: make the emulated third-party APIs flaky to exercise retries / circuit breaker.
    chaos_enabled: bool = field(default_factory=lambda: _bool("CHAOS_ENABLED", False))
    chaos_error_rate: float = field(default_factory=lambda: float(os.getenv("CHAOS_ERROR_RATE", "0.2")))
    chaos_429_rate: float = field(default_factory=lambda: float(os.getenv("CHAOS_429_RATE", "0.1")))
    chaos_latency_ms: int = field(default_factory=lambda: int(os.getenv("CHAOS_LATENCY_MS", "150")))
    chaos_seed: int | None = field(
        default_factory=lambda: int(os.environ["CHAOS_SEED"]) if os.getenv("CHAOS_SEED") else None
    )

    # Auth (OIDC). Same issuer URL shape for Keycloak and the bundled dev IdP.
    oidc_issuer: str = field(
        default_factory=lambda: (
            os.getenv("OIDC_ISSUER")
            or os.getenv("OIDC_ISSUER_URL")
            or "http://localhost:8304/realms/supportpilot"
        )
    )
    # When the API runs in a container, the issuer's public URL (in tokens) differs from the
    # URL the API can reach. OIDC_JWKS_URL lets us fetch keys from the internal address.
    oidc_jwks_url: str | None = field(default_factory=lambda: os.getenv("OIDC_JWKS_URL") or None)
    oidc_audience: str = field(default_factory=lambda: os.getenv("OIDC_AUDIENCE", "supportpilot-api"))

    # PII vault encryption key (Fernet, urlsafe base64 32 bytes). The dev default is public
    # and is refused outside local environments (see `check_production_safety`).
    pii_vault_key: str = field(default_factory=lambda: os.getenv("PII_VAULT_KEY") or DEV_PII_VAULT_KEY)

    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3104").split(",") if o.strip()
        )
    )
    environment: str = field(default_factory=lambda: os.getenv("ENVIRONMENT", "local"))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    otel_exporter_endpoint: str | None = field(
        default_factory=lambda: os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None
    )

    # Show tool calls and guardrail hits to the customer widget (a demo feature). Off by
    # default outside local environments.
    expose_agent_trace: bool = field(
        default_factory=lambda: (
            (
                os.getenv("EXPOSE_AGENT_TRACE")  # empty counts as unset
                or ("true" if os.getenv("ENVIRONMENT", "local") in LOCAL_ENVIRONMENTS else "false")
            ).lower()
            == "true"
        )
    )

    # Agent guardrails
    max_tool_calls_per_turn: int = field(
        default_factory=lambda: int(os.getenv("MAX_TOOL_CALLS_PER_TURN", "6"))
    )

    # MCP server
    mcp_tenant: str = field(default_factory=lambda: os.getenv("MCP_TENANT", "acme"))
    mcp_bearer_token: str | None = field(default_factory=lambda: os.getenv("MCP_BEARER_TOKEN") or None)

    @property
    def is_local(self) -> bool:
        return self.environment in LOCAL_ENVIRONMENTS

    def check_production_safety(self, *, mcp: bool = False) -> None:
        """Fail fast at startup when a deployed environment still has development defaults."""
        if self.is_local:
            return
        problems = []
        if self.pii_vault_key == DEV_PII_VAULT_KEY:
            problems.append("PII_VAULT_KEY is the public development key")
        if mcp and not self.mcp_bearer_token:
            problems.append("MCP_BEARER_TOKEN is not set, so the MCP server would accept anyone")
        if problems:
            raise RuntimeError(
                f"Refusing to start in environment {self.environment!r}: " + "; ".join(problems)
            )

    @property
    def use_real_shopify(self) -> bool:
        return bool(self.shopify_shop_domain and self.shopify_access_token)

    @property
    def use_real_stripe(self) -> bool:
        return bool(self.stripe_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()

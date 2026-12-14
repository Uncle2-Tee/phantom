from functools import lru_cache
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_role: str = "all"          # public | internal | all
    env: str = "dev"
    database_url: str = "sqlite+aiosqlite:///./dev.db"

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, v: str) -> str:
        """Hosts hand out postgres:// or postgresql:// URLs; SQLAlchemy's async engine needs the asyncpg driver."""
        for old in ("postgres://", "postgresql://"):
            if v.startswith(old):
                return "postgresql+asyncpg://" + v[len(old):]
        return v

    jwt_secret: str = "change-me"
    access_ttl_min: int = 15
    refresh_ttl_days: int = 14
    cookie_secure: bool = True
    cookie_path: str = "/api/auth"     # behind the dashboard's /api proxy set this to /api/auth, or the browser never sends the cookie back
    trust_proxy: bool = True      # true when a proxy/load balancer sits in front: use X-Forwarded-For for the client IP
    cors_origins: list[str] = []
    rate_limit_enabled: bool = True

    data_enc_key: str = "WRP+3zc7U4JLZydE/nrraiyGG8WeBP7vO0dZfzRNeoA="         # app-level key (TOTP secrets)
    kms_backend: str = "local"     # local | aws
    local_kms_master_key: str = "fvqln2WKTRcKVUORonjLO+4595GZrT2JHmlkB7TNQLc="
    aws_kms_key_id: str = "6yB8PBCtmvra5oVG0RhybFvMXU5Y4INBZuMqVSbjelo="

    admin_api_key: str = "Y1zfrTl2cFS3qJ177vgsxDoig524HZg6hxWxjVxh1Jg="
    metaapi_token: str = "eyJhbGciOiJSUzUxMiIsInR5cCI6IkpXVCJ9.eyJfaWQiOiJmMmQ3ZWU3MjczMDhjMTIyYmU4N2Y1YjI0YTdlN2JjMyIsImFjY2Vzc1J1bGVzIjpbeyJpZCI6InRyYWRpbmctYWNjb3VudC1tYW5hZ2VtZW50LWFwaSIsIm1ldGhvZHMiOlsidHJhZGluZy1hY2NvdW50LW1hbmFnZW1lbnQtYXBpOnJlc3Q6cHVibGljOio6KiJdLCJyb2xlcyI6WyJyZWFkZXIiLCJ3cml0ZXIiXSwicmVzb3VyY2VzIjpbIio6JFVTRVJfSUQkOioiXX0seyJpZCI6Im1ldGFhcGktcmVzdC1hcGkiLCJtZXRob2RzIjpbIm1ldGFhcGktYXBpOnJlc3Q6cHVibGljOio6KiJdLCJyb2xlcyI6WyJyZWFkZXIiLCJ3cml0ZXIiXSwicmVzb3VyY2VzIjpbIio6JFVTRVJfSUQkOioiXX0seyJpZCI6Im1ldGFhcGktcnBjLWFwaSIsIm1ldGhvZHMiOlsibWV0YWFwaS1hcGk6d3M6cHVibGljOio6KiJdLCJyb2xlcyI6WyJyZWFkZXIiLCJ3cml0ZXIiXSwicmVzb3VyY2VzIjpbIio6JFVTRVJfSUQkOioiXX0seyJpZCI6Im1ldGFhcGktcmVhbC10aW1lLXN0cmVhbWluZy1hcGkiLCJtZXRob2RzIjpbIm1ldGFhcGktYXBpOndzOnB1YmxpYzoqOioiXSwicm9sZXMiOlsicmVhZGVyIiwid3JpdGVyIl0sInJlc291cmNlcyI6WyIqOiRVU0VSX0lEJDoqIl19LHsiaWQiOiJtZXRhc3RhdHMtYXBpIiwibWV0aG9kcyI6WyJtZXRhc3RhdHMtYXBpOnJlc3Q6cHVibGljOio6KiJdLCJyb2xlcyI6WyJyZWFkZXIiLCJ3cml0ZXIiXSwicmVzb3VyY2VzIjpbIio6JFVTRVJfSUQkOioiXX0seyJpZCI6InJpc2stbWFuYWdlbWVudC1hcGkiLCJtZXRob2RzIjpbInJpc2stbWFuYWdlbWVudC1hcGk6cmVzdDpwdWJsaWM6KjoqIl0sInJvbGVzIjpbInJlYWRlciIsIndyaXRlciJdLCJyZXNvdXJjZXMiOlsiKjokVVNFUl9JRCQ6KiJdfSx7ImlkIjoiY29weWZhY3RvcnktYXBpIiwibWV0aG9kcyI6WyJjb3B5ZmFjdG9yeS1hcGk6cmVzdDpwdWJsaWM6KjoqIl0sInJvbGVzIjpbInJlYWRlciIsIndyaXRlciJdLCJyZXNvdXJjZXMiOlsiKjokVVNFUl9JRCQ6KiJdfSx7ImlkIjoibXQtbWFuYWdlci1hcGkiLCJtZXRob2RzIjpbIm10LW1hbmFnZXItYXBpOnJlc3Q6ZGVhbGluZzoqOioiLCJtdC1tYW5hZ2VyLWFwaTpyZXN0OnB1YmxpYzoqOioiXSwicm9sZXMiOlsicmVhZGVyIiwid3JpdGVyIl0sInJlc291cmNlcyI6WyIqOiRVU0VSX0lEJDoqIl19LHsiaWQiOiJiaWxsaW5nLWFwaSIsIm1ldGhvZHMiOlsiYmlsbGluZy1hcGk6cmVzdDpwdWJsaWM6KjoqIl0sInJvbGVzIjpbInJlYWRlciJdLCJyZXNvdXJjZXMiOlsiKjokVVNFUl9JRCQ6KiJdfV0sImlnbm9yZVJhdGVMaW1pdHMiOmZhbHNlLCJ0b2tlbklkIjoiMjAyMTAyMTMiLCJpbXBlcnNvbmF0ZWQiOmZhbHNlLCJyZWFsVXNlcklkIjoiZjJkN2VlNzI3MzA4YzEyMmJlODdmNWIyNGE3ZTdiYzMiLCJpYXQiOjE3OTQ5NTM1Mjl9.DNE3UdnChDH2b10HCSEgJdWZseGuJGZV_tROI3_MkeIydKsMsd9sEbqn8TcBM_nVcmB85dO-w8ZgjScHmksXTjmLAcwUIwcYBwQripY1dsq6m0v1ZHgkf_E_XM7iqq59b6znEzXf8aYGlzCK45hLwxKsSrum4jwrl2MT_539ADQpExAK9zyw__nBJqZ21ka0Y85KXGKINJCDU_cpQB8A0QtcFEn2KglxUo0yu-3y1WtRqywDZApHVxUWPbsY8eLOrPy_Ax1oQVevi6rp3vtZQEST_vS-uzHnSRdnvc-kSvvLmHBOOh1eY_Mw8zQf2yqsm5fps6I5wmb_JzKC82_744FCwqK4vz4tyOag9Nuvyx8EE8cAxFpv2AvguGLbzoowTH0CPPyNzCDlU93ktsG0W9JmnmhtsEY4NFFZ-3iHpx3I2ZBS9WZKErtDm0DPARDI9hAyJHjW7lk4OG-AsRAJqxOmaBUNagx4SdYrbnCXc010iAs7L8iFtiSx1XXR6Z2LIlI4dXMnH7EWtJN4UJL2g6d4bdWgBkWhmYGGUxH-v4E7I6EKAdoNoN57U9P0GzrV5lDTpiaaSADpDSsJCO6aiXqdqjknE9QbIdzSOsogvxkqUMLhXD25HOsDb5IjJfIQp42MTHks9KVE32-qEIqyQj3bW8UQAR3DSniSLvg5djA"

    # ---- billing (Paystack) ----
    paystack_secret_key: str = ""
    paystack_plan_monthly: str = ""      # PLN_xxx from the Paystack dashboard
    paystack_plan_yearly: str = ""
    paystack_amount_monthly: int = 0     # minor units (pesewas/kobo). 0 = skip the amount sanity check
    paystack_amount_yearly: int = 0
    paystack_currency: str = ""          # e.g. GHS. Empty = skip the currency check
    paystack_webhook_ips: list[str] = [] # optional allowlist (see Paystack docs); empty = signature only
    price_monthly_display: str = ""      # shown in the UI only, e.g. "GHS 150"
    price_yearly_display: str = ""
    frontend_url: str = "https://phantom-5fuu.vercel.app"
    billing_grace_days: int = 3

    # ---- email + alerts ----
    app_name: str = "Caleb's Caleb's PhantomBot"
    require_email_verification: bool = True
    email_verify_ttl_hours: int = 24
    password_reset_ttl_minutes: int = 30
    mail_backend: str = "console"        # console (dev) | smtp | resend | memory (tests)
    mail_from: str = ""                  # e.g. "Caleb's PhantomBot <no-reply@yourdomain.com>"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_ssl: bool = False               # True = implicit TLS (465). False = STARTTLS (587)
    resend_api_key: str = ""
    telegram_bot_token: str = ""         # internal service only
    telegram_bot_username: str = ""      # without the @
    telegram_webhook_secret: str = ""    # 1-256 chars of A-Za-z0-9_-. Public API checks it, internal sets it
    notify_interval_seconds: int = 3

    require_2fa_for_accounts: bool = True
    enforce_subscription: bool = True
    max_accounts_per_user: int = 5

    worker_stale_seconds: int = 30
    command_ttl_seconds: int = 120
    max_restarts: int = 5
    capacity_headroom: float = 0.2  # keep 20% free on every worker
    monitor_interval_seconds: int = 10


@lru_cache
def get_settings() -> Settings:
    return Settings()

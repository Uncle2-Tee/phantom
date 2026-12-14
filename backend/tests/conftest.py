"""Shared env for all test modules. Must run before `app` is imported anywhere."""
import base64, os, sys, tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "quant"))

_tmp = tempfile.mkdtemp()
for k, v in {
    "APP_ROLE": "all", "ENV": "dev",
    "DATABASE_URL": f"sqlite+aiosqlite:///{_tmp}/t.db",
    "JWT_SECRET": "x" * 40,
    "DATA_ENC_KEY": base64.b64encode(os.urandom(32)).decode(),
    "LOCAL_KMS_MASTER_KEY": base64.b64encode(os.urandom(32)).decode(),
    "ADMIN_API_KEY": "admin-key-for-tests",
    "REQUIRE_EMAIL_VERIFICATION": "false", "MAIL_BACKEND": "memory", "MAIL_FROM": "t@example.com",
    "FRONTEND_URL": "https://app.example.com", "TELEGRAM_BOT_USERNAME": "PhantomAlertBot",
    "TELEGRAM_WEBHOOK_SECRET": "tg_secret_for_tests", "TELEGRAM_BOT_TOKEN": "123:test",
    "REQUIRE_2FA_FOR_ACCOUNTS": "false", "ENFORCE_SUBSCRIPTION": "false", "RATE_LIMIT_ENABLED": "false",
}.items():
    os.environ.setdefault(k, v)

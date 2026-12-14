"""Telegram Bot API client. The bot token lives in the request URL, so errors are never formatted from the
underlying exception (httpx messages can contain the URL)."""
import httpx

from .config import get_settings


class TelegramError(Exception):
    def __init__(self, msg: str, *, code: int = 0, retry_after: int | None = None, blocked: bool = False,
                 permanent: bool = False):
        super().__init__(msg)
        self.code, self.retry_after, self.blocked, self.permanent = code, retry_after, blocked, permanent


async def _call(method: str, payload: dict) -> dict:
    token = get_settings().telegram_bot_token
    if not token:
        raise TelegramError("telegram is not configured", permanent=True)
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(f"https://api.telegram.org/bot{token}/{method}", json=payload)
        body = r.json()
    except (httpx.HTTPError, ValueError):
        raise TelegramError("could not reach telegram")
    if body.get("ok"):
        return body["result"]
    code = int(body.get("error_code") or r.status_code)
    desc = str(body.get("description", ""))[:120]
    retry = (body.get("parameters") or {}).get("retry_after")
    # 403 = user blocked the bot / chat deleted. 400 "chat not found" = same for our purposes.
    gone = code == 403 or (code == 400 and "chat not found" in desc.lower())
    raise TelegramError(f"telegram {code}: {desc}", code=code, retry_after=retry, blocked=gone,
                        permanent=gone or (400 <= code < 500 and code != 429))


async def send_message(chat_id: str, html_text: str) -> None:
    await _call("sendMessage", {"chat_id": chat_id, "text": html_text[:4000], "parse_mode": "HTML",
                                "link_preview_options": {"is_disabled": True}})


async def set_webhook(url: str) -> None:
    await _call("setWebhook", {"url": url, "secret_token": get_settings().telegram_webhook_secret,
                               "allowed_updates": ["message", "my_chat_member"]})


async def get_me() -> dict:
    return await _call("getMe", {})

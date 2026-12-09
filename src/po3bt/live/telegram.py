"""Telegram alerts through the Bot API: one plain-text message per alert."""

import logging
import os

import requests

log = logging.getLogger(__name__)

API_URL = "https://api.telegram.org/bot{token}/sendMessage"
TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
CHAT_ENV = "TELEGRAM_CHAT_ID"
REQUEST_TIMEOUT_S = 15
MAX_TEXT = 4096  # the Bot API's message limit


class Telegram:
    def __init__(self, token: str, chat_id: str, session: requests.Session | None = None):
        self._url = API_URL.format(token=token)
        self._chat_id = chat_id
        self._session = session or requests.Session()

    @classmethod
    def from_env(cls) -> "Telegram | None":
        """The bot of TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID, or None when either is unset."""
        token, chat_id = os.environ.get(TOKEN_ENV), os.environ.get(CHAT_ENV)
        return cls(token, chat_id) if token and chat_id else None

    def send(self, text: str) -> bool:
        """Send text; a failure is logged (never with the token) and returns False."""
        body = {"chat_id": self._chat_id, "text": text[:MAX_TEXT], "disable_web_page_preview": True}
        try:
            response = self._session.post(self._url, json=body, timeout=REQUEST_TIMEOUT_S)
        except requests.RequestException as exc:
            log.warning("telegram send failed: %s", type(exc).__name__)
            return False
        if response.status_code != 200:
            log.warning("telegram send failed: HTTP %s", response.status_code)
            return False
        return True

import logging

import requests

from po3bt.live.telegram import Telegram


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.posts = response, error, []

    def post(self, url, json=None, timeout=None):
        self.posts.append((url, json))
        if self.error:
            raise self.error
        return self.response


class Status:
    def __init__(self, code):
        self.status_code = code


def test_send_posts_the_text_to_the_chat():
    session = FakeSession(Status(200))

    ok = Telegram("123:abc", "42", session=session).send("hello")

    assert ok
    url, body = session.posts[0]
    assert url == "https://api.telegram.org/bot123:abc/sendMessage"
    assert body["chat_id"] == "42" and body["text"] == "hello"


def test_failures_return_false_and_never_log_the_token(caplog):
    caplog.set_level(logging.WARNING)

    refused = Telegram("123:abc", "42", session=FakeSession(Status(401))).send("x")
    down = FakeSession(error=requests.ConnectionError("123:abc"))
    offline = Telegram("123:abc", "42", session=down).send("x")

    assert not refused and not offline
    assert "123:abc" not in caplog.text
    assert "HTTP 401" in caplog.text


def test_from_env_needs_both_variables(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    assert Telegram.from_env() is None

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    assert isinstance(Telegram.from_env(), Telegram)

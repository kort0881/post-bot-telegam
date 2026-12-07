"""Тесты классификатора ошибок Telegram и ретраев pipeline: без сети, всё на моках."""
import asyncio
import json
import logging
import socket
from types import SimpleNamespace

import aiohttp
from aiogram.exceptions import (
    ClientDecodeError,
    RestartingTelegram,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.methods import GetMe, SendMessage
from aiohttp.client_reqrep import ConnectionKey

from bot import pipeline
from bot.config import config
from bot.db import PostedManager
from bot.models import Article
from bot.retry_policy import ErrorInfo
from bot.telegram_errors import classify


def _connector_error(os_err: OSError | None = None) -> aiohttp.ClientConnectorError:
    key = ConnectionKey("api.telegram.org", 443, True, True, None, None, None)
    return aiohttp.ClientConnectorError(
        key, os_err or ConnectionResetError(104, "Connection reset by peer")
    )


def _make_article() -> Article:
    return Article(
        title="Тест сетевого ретрая Telegram",
        summary="Проверка обработки ошибок отправки поста",
        link="https://example.com/retry-test",
        source="Habr AI",
    )


def test_classify_network_connect_variants():
    cce = _connector_error()
    tne = TelegramNetworkError(method=GetMe(), message=f"ClientConnectorError: {cce}")
    tne.original = cce
    assert classify(tne) == ErrorInfo(kind="network_connect")
    assert classify(cce) == ErrorInfo(kind="network_connect")

    dns_err = aiohttp.ClientConnectorDNSError(
        ConnectionKey("api.telegram.org", 443, True, True, None, None, None),
        socket.gaierror(-2, "Name or service not known"),
    )
    assert classify(dns_err) == ErrorInfo(kind="network_connect")

    refused = TelegramNetworkError(method=GetMe(), message="connect failed")
    try:
        raise ConnectionRefusedError(111, "Connection refused")
    except ConnectionRefusedError as cause:
        refused.__cause__ = cause
    assert classify(refused) == ErrorInfo(kind="network_connect")

    msg_only = TelegramNetworkError(
        method=GetMe(),
        message="ClientConnectorError: Cannot connect to host api.telegram.org:443 "
        "ssl:default [Connection reset by peer]",
    )
    assert classify(msg_only) == ErrorInfo(kind="network_connect")


def test_classify_network_ambiguous_variants():
    sde = aiohttp.ServerDisconnectedError("Server disconnected")
    tne = TelegramNetworkError(method=SendMessage(chat_id=1, text="x"), message="ServerDisconnectedError")
    tne.original = sde
    assert classify(tne) == ErrorInfo(kind="network_ambiguous")
    assert classify(sde) == ErrorInfo(kind="network_ambiguous")

    reset = ConnectionResetError(104, "Connection reset by peer")
    assert classify(reset) == ErrorInfo(kind="network_ambiguous")

    class ReadError(Exception):
        pass

    assert classify(ReadError("stream interrupted")) == ErrorInfo(kind="network_ambiguous")


def test_classify_timeout_retry_after_server_auth_bad_request_unknown():
    assert classify(asyncio.TimeoutError()) == ErrorInfo(kind="timeout")
    assert classify(TelegramNetworkError(method=GetMe(), message="Request timeout error")) == ErrorInfo(
        kind="timeout"
    )

    method = SendMessage(chat_id=1, text="x")
    ra = TelegramRetryAfter(method=method, message="Too Many Requests", retry_after=5)
    assert classify(ra) == ErrorInfo(kind="retry_after", retry_after=5.0, status=429)

    srv = TelegramServerError(method=method, message="Internal Server Error")
    assert classify(srv) == ErrorInfo(kind="server", status=500)
    assert classify(RestartingTelegram(method=method, message="Restarting")) == ErrorInfo(
        kind="server", status=500
    )

    assert classify(TelegramUnauthorizedError(method=method, message="Unauthorized")) == ErrorInfo(
        kind="auth", status=401
    )
    assert classify(TelegramForbiddenError(method=method, message="Forbidden")) == ErrorInfo(
        kind="auth", status=403
    )
    assert classify(TelegramBadRequest(method=method, message="Bad Request")) == ErrorInfo(
        kind="bad_request", status=400
    )

    broken = ClientDecodeError("Failed to decode object", ValueError("bad json"), "{not-json")
    assert classify(broken) == ErrorInfo(kind="unknown")
    assert classify(json.JSONDecodeError("Expecting value", "{", 0)) == ErrorInfo(kind="unknown")


async def test_check_telegram_connection_retries_client_connector_error(monkeypatch, caplog):
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    cce = _connector_error()
    tne = TelegramNetworkError(method=GetMe(), message=f"ClientConnectorError: {cce}")
    tne.original = cce

    calls = 0

    class FlakyBot:
        async def get_me(self):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise tne
            return SimpleNamespace(username="test_bot")

    with caplog.at_level(logging.INFO):
        ok = await pipeline.check_telegram_connection(FlakyBot())

    assert ok is True
    assert calls == 2
    assert sleeps == [2.0]
    assert "❌ Telegram: попытка 1/5: ClientConnectorError" in caplog.text
    assert "✅ Telegram OK: @test_bot" in caplog.text


async def test_check_telegram_connection_retries_500_and_429(monkeypatch):
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    calls = 0

    class ServerAndRateLimitBot:
        async def get_me(self):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TelegramServerError(method=GetMe(), message="Internal Server Error")
            if calls == 2:
                raise TelegramRetryAfter(method=GetMe(), message="Too Many Requests", retry_after=5)
            return SimpleNamespace(username="ok_bot")

    ok = await pipeline.check_telegram_connection(ServerAndRateLimitBot())
    assert ok is True
    assert calls == 3
    assert sleeps == [2.0, 5.0]


async def test_check_telegram_connection_401_and_broken_json_no_retry(monkeypatch):
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    calls_401 = 0

    class AuthFailBot:
        async def get_me(self):
            nonlocal calls_401
            calls_401 += 1
            raise TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")

    assert await pipeline.check_telegram_connection(AuthFailBot()) is False
    assert calls_401 == 1
    assert sleeps == []

    calls_json = 0

    class BrokenJsonBot:
        async def get_me(self):
            nonlocal calls_json
            calls_json += 1
            raise ClientDecodeError("Failed to decode object", ValueError("bad json"), "{broken")

    assert await pipeline.check_telegram_connection(BrokenJsonBot()) is False
    assert calls_json == 1
    assert sleeps == []


async def test_send_post_client_connector_error_succeeds_second_attempt(db_file, monkeypatch, caplog):
    monkeypatch.setattr(config, "channel_id", "@test_channel")
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    cce = _connector_error()
    tne = TelegramNetworkError(
        method=SendMessage(chat_id="@test_channel", text="hi"),
        message=f"ClientConnectorError: {cce}",
    )
    tne.original = cce

    calls = 0

    class FlakySendBot:
        async def send_message(self, chat_id, text, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise tne
            return SimpleNamespace(message_id=777)

    posted = PostedManager(db_file)
    with caplog.at_level(logging.INFO):
        msg_id = await pipeline.send_post(_make_article(), "Текст поста", posted, FlakySendBot(), "vpn", "howto", 85)

    assert msg_id == 777
    assert calls == 2
    assert sleeps == [2.0]
    assert posted.get_stats()["total_posted"] == 1
    assert "❌ Telegram ошибка отправки (попытка 1):" in caplog.text
    assert "✅ ОПУБЛИКОВАНО [howto/vpn][Habr AI]:" in caplog.text


async def test_send_post_429_respects_retry_after_5(db_file, monkeypatch):
    monkeypatch.setattr(config, "channel_id", "@test_channel")
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    calls = 0

    class RateLimitedBot:
        async def send_message(self, chat_id, text, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TelegramRetryAfter(
                    method=SendMessage(chat_id=chat_id, text=text),
                    message="Too Many Requests",
                    retry_after=5,
                )
            return SimpleNamespace(message_id=778)

    posted = PostedManager(db_file)
    msg_id = await pipeline.send_post(
        _make_article(), "Текст поста", posted, RateLimitedBot(), "vpn", "howto", 85
    )
    assert msg_id == 778
    assert calls == 2
    assert sleeps == [5.0]
    assert posted.get_stats()["total_posted"] == 1


async def test_send_post_no_retry_and_no_db_write_on_ambiguous_server_auth_broken_json(db_file, monkeypatch):
    monkeypatch.setattr(config, "channel_id", "@test_channel")
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    method = SendMessage(chat_id="@test_channel", text="hi")
    cases = [
        ConnectionResetError(104, "Connection reset by peer"),
        aiohttp.ServerDisconnectedError("Server disconnected"),
        TelegramServerError(method=method, message="Internal Server Error"),
        TelegramUnauthorizedError(method=method, message="Unauthorized"),
        ClientDecodeError("Failed to decode object", ValueError("bad json"), "{broken"),
        asyncio.TimeoutError(),
    ]

    for idx, exc in enumerate(cases):
        calls = 0

        class FailingBot:
            def __init__(self, error):
                self._error = error

            async def send_message(self, chat_id, text, **kwargs):
                nonlocal calls
                calls += 1
                raise self._error

        posted = PostedManager(db_file)
        msg_id = await pipeline.send_post(
            _make_article(), "Текст поста", posted, FailingBot(exc), "vpn", "howto", 85
        )
        assert msg_id is None, f"case {idx} ({type(exc).__name__}) must return None"
        assert calls == 1, f"case {idx} ({type(exc).__name__}) must not retry"
        assert sleeps == [], f"case {idx} ({type(exc).__name__}) must not sleep"
        assert posted.get_stats()["total_posted"] == 0


def test_classify_connect_timeout_is_separate_from_read_timeout():
    cto = aiohttp.ServerTimeoutError("Connection timeout to host")
    assert classify(cto) == ErrorInfo(kind="connect_timeout")

    wrapped = TelegramNetworkError(method=GetMe(), message="ServerTimeoutError: Connection timeout")
    wrapped.original = cto
    assert classify(wrapped) == ErrorInfo(kind="connect_timeout")

    read_timeout = TelegramNetworkError(
        method=SendMessage(chat_id=1, text="x"), message="Request timeout error"
    )
    read_timeout.original = asyncio.TimeoutError()
    assert classify(read_timeout) == ErrorInfo(kind="timeout")
    assert classify(asyncio.TimeoutError()) == ErrorInfo(kind="timeout")


async def test_send_post_connect_timeout_is_retried(db_file, monkeypatch):
    monkeypatch.setattr(config, "channel_id", "@test_channel")
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    calls = 0

    class ConnectTimeoutBot:
        async def send_message(self, chat_id, text, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise aiohttp.ServerTimeoutError("Connection timeout to host")
            return SimpleNamespace(message_id=801)

    posted = PostedManager(db_file)
    msg_id = await pipeline.send_post(
        _make_article(), "Текст поста", posted, ConnectTimeoutBot(), "vpn", "howto", 85
    )
    assert msg_id == 801
    assert calls == 2
    assert sleeps == [2.0]
    assert posted.get_stats()["total_posted"] == 1


async def test_send_post_request_timeout_is_not_retried(db_file, monkeypatch):
    monkeypatch.setattr(config, "channel_id", "@test_channel")
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(pipeline.asyncio, "sleep", fake_sleep)

    calls = 0

    class SlowAnswerBot:
        async def send_message(self, chat_id, text, **kwargs):
            nonlocal calls
            calls += 1
            err = TelegramNetworkError(
                method=SendMessage(chat_id=chat_id, text=text), message="Request timeout error"
            )
            err.original = asyncio.TimeoutError()
            raise err

    posted = PostedManager(db_file)
    msg_id = await pipeline.send_post(
        _make_article(), "Текст поста", posted, SlowAnswerBot(), "vpn", "howto", 85
    )
    assert msg_id is None
    assert calls == 1
    assert sleeps == []
    assert posted.get_stats()["total_posted"] == 0

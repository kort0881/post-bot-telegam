"""Адаптер классификации: единственное место, знающее aiogram/aiohttp.

Наружу отдаёт чистый ErrorInfo (bot/retry_policy.py), политика повторов сама ничего не импортирует.
"""
import asyncio
import json
import socket
from collections import deque

from .retry_policy import ErrorInfo

_CONNECT_MARKERS = (
    "clientconnector",
    "clientconnectordns",
    "connectionrefused",
    "connection refused",
    "name or service not known",
    "nodename nor servname",
)
_TIMEOUT_MARKERS = ("timeout", "timed out")
_AMBIGUOUS_MARKERS = (
    "serverdisconnected",
    "readerror",
    "reset by peer",
    "connection reset",
    "remote end closed",
)


def _iter_chain(exc: BaseException) -> list[BaseException]:
    """Собрать цепочку исключений (original, __cause__, __context__) в порядке BFS."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    queue: deque[BaseException] = deque([exc])
    while queue:
        cur = queue.popleft()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        chain.append(cur)
        for attr in ("original", "__cause__", "__context__"):
            nxt = getattr(cur, attr, None)
            if isinstance(nxt, BaseException) and id(nxt) not in seen:
                queue.append(nxt)
    return chain


def _classify_aiogram(exc: BaseException) -> ErrorInfo | None:
    try:
        from aiogram import exceptions as ae
    except ImportError:
        return None

    if isinstance(exc, ae.TelegramRetryAfter):
        ra = getattr(exc, "retry_after", None)
        return ErrorInfo(
            kind="retry_after",
            retry_after=float(ra) if ra is not None else None,
            status=429,
        )
    if isinstance(exc, ae.TelegramUnauthorizedError):
        return ErrorInfo(kind="auth", status=401)
    if isinstance(exc, ae.TelegramForbiddenError):
        return ErrorInfo(kind="auth", status=403)
    if isinstance(exc, ae.TelegramBadRequest):
        return ErrorInfo(kind="bad_request", status=400)
    if isinstance(exc, ae.TelegramNotFound):
        return ErrorInfo(kind="bad_request", status=404)
    if isinstance(exc, ae.TelegramConflictError):
        return ErrorInfo(kind="bad_request", status=409)
    if isinstance(exc, ae.TelegramEntityTooLarge):
        return ErrorInfo(kind="bad_request", status=413)
    if isinstance(exc, ae.TelegramMigrateToChat):
        return ErrorInfo(kind="bad_request", status=400)
    if isinstance(exc, ae.TelegramServerError):
        status = getattr(exc, "status", None)
        return ErrorInfo(
            kind="server",
            status=status if isinstance(status, int) and not isinstance(status, bool) else 500,
        )
    if isinstance(exc, (ae.ClientDecodeError, ae.DataNotDictLikeError)):
        return ErrorInfo(kind="unknown")
    return None


def _classify_aiohttp(exc: BaseException) -> ErrorInfo | None:
    try:
        from aiohttp import client_exceptions as ace
    except ImportError:
        return None

    if isinstance(exc, ace.ClientConnectorError):
        return ErrorInfo(kind="network_connect")
    if isinstance(
        exc,
        (
            ace.ServerDisconnectedError,
            ace.ClientConnectionResetError,
            ace.ClientPayloadError,
        ),
    ):
        return ErrorInfo(kind="network_ambiguous")
    return None


def _classify_status(exc: BaseException) -> ErrorInfo | None:
    status = getattr(exc, "status", None)
    if not isinstance(status, int) or isinstance(status, bool):
        return None
    if status == 429:
        ra = getattr(exc, "retry_after", None)
        if ra is None:
            headers = getattr(exc, "headers", None)
            if headers and hasattr(headers, "get"):
                try:
                    raw_ra = headers.get("Retry-After")
                    if raw_ra is not None:
                        ra = float(raw_ra)
                except (TypeError, ValueError):
                    ra = None
        return ErrorInfo(
            kind="retry_after",
            retry_after=float(ra) if ra is not None else None,
            status=429,
        )
    if status in (401, 403):
        return ErrorInfo(kind="auth", status=status)
    if 400 <= status < 500:
        return ErrorInfo(kind="bad_request", status=status)
    if 500 <= status < 600:
        return ErrorInfo(kind="server", status=status)
    return None


def _classify_node(exc: BaseException) -> ErrorInfo | None:
    info = _classify_aiogram(exc)
    if info is not None:
        return info

    try:
        from aiohttp import client_exceptions as ace
    except ImportError:
        ace = None

    # Таймаут установки соединения: запрос до Telegram не дошёл, повтор безопасен.
    if ace is not None and isinstance(exc, ace.ServerTimeoutError):
        return ErrorInfo(kind="connect_timeout")

    # Общий таймаут запроса (в том числе ожидание ответа): доставка неоднозначна.
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return ErrorInfo(kind="timeout")

    info = _classify_aiohttp(exc)
    if info is not None:
        return info

    if isinstance(exc, (ConnectionRefusedError, socket.gaierror)):
        return ErrorInfo(kind="network_connect")
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, EOFError)):
        return ErrorInfo(kind="network_ambiguous")
    if type(exc).__name__ in ("ReadError", "ServerDisconnectedError", "RemoteDisconnected"):
        return ErrorInfo(kind="network_ambiguous")
    if isinstance(exc, json.JSONDecodeError):
        return ErrorInfo(kind="unknown")

    return _classify_status(exc)


def _classify_by_message(exc: BaseException) -> ErrorInfo | None:
    msg = str(exc).lower()
    if any(m in msg for m in _CONNECT_MARKERS):
        return ErrorInfo(kind="network_connect")
    if "servertimeouterror" in msg or "connection timeout" in msg or "connect timeout" in msg:
        return ErrorInfo(kind="connect_timeout")
    if any(m in msg for m in _TIMEOUT_MARKERS):
        return ErrorInfo(kind="timeout")
    if any(m in msg for m in _AMBIGUOUS_MARKERS):
        return ErrorInfo(kind="network_ambiguous")
    return None


def classify(exc: BaseException) -> ErrorInfo:
    """Классифицировать исключение Telegram/сети без побочных эффектов."""
    chain = _iter_chain(exc)
    for node in chain:
        info = _classify_node(node)
        if info is not None:
            return info

    for node in chain:
        info = _classify_by_message(node)
        if info is not None:
            return info

    try:
        from aiogram.exceptions import TelegramNetworkError
    except ImportError:
        TelegramNetworkError = None

    if TelegramNetworkError is not None and any(isinstance(n, TelegramNetworkError) for n in chain):
        return ErrorInfo(kind="network_ambiguous")

    return ErrorInfo(kind="unknown")

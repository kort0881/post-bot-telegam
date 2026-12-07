"""Чистая политика повторов: только stdlib, без I/O и без импортов aiogram/aiohttp.

Классификация исключений живёт в bot/telegram_errors.py — сюда приходит готовый ErrorInfo.
"""
import random
from dataclasses import dataclass

_RETRYABLE_KINDS = frozenset({"network_connect", "connect_timeout", "timeout", "retry_after", "server"})


@dataclass(frozen=True)
class ErrorInfo:
    """Метаданные ошибки, добытые адаптером. Больше политике ничего не нужно."""

    kind: str  # network_connect | connect_timeout | network_ambiguous | timeout | retry_after | server | bad_request | auth | unknown
    retry_after: float | None = None
    status: int | None = None


@dataclass(frozen=True)
class Decision:
    retry: bool
    delay: float = 0.0


def plan(
    info: ErrorInfo,
    attempt: int,
    *,
    max_attempts: int,
    base: float = 2.0,
    cap: float = 30.0,
    jitter: float = 0.0,
) -> Decision:
    """Решить, повторять ли запрос после ошибки info на 0-based попытке attempt."""
    if info.kind not in _RETRYABLE_KINDS:
        return Decision(retry=False, delay=0.0)
    if max_attempts <= 1 or attempt < 0 or attempt + 1 >= max_attempts:
        return Decision(retry=False, delay=0.0)

    if info.kind == "retry_after" and info.retry_after is not None:
        requested = float(info.retry_after)
        if requested > cap:
            # Спать меньше, чем просит Telegram, бессмысленно: повтор снова упрётся в 429.
            return Decision(retry=False, delay=0.0)
        return Decision(retry=True, delay=max(0.0, requested))

    exp_delay = base * (2 ** min(attempt, 60))
    delay = min(cap, max(0.0, float(exp_delay)))
    if jitter > 0.0 and delay > 0.0:
        delay = min(cap, max(0.0, delay + random.uniform(0.0, delay * jitter)))
    return Decision(retry=True, delay=delay)

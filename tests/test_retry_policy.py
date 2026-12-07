"""Тесты чистой политики повторов: только stdlib, без сети и без aiogram/aiohttp."""
import ast
from pathlib import Path

from bot.retry_policy import Decision, ErrorInfo, plan


def test_retry_policy_imports_only_stdlib_anywhere_in_file():
    source = Path("bot/retry_policy.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module.split(".")[0])
    third_party = modules - {"random", "dataclasses"}
    assert not third_party, f"retry_policy.py обязан быть на stdlib, найдено: {sorted(third_party)}"


def test_plan_exponential_backoff_cap_and_non_retryable():
    conn = ErrorInfo(kind="network_connect")
    assert plan(conn, 0, max_attempts=5) == Decision(retry=True, delay=2.0)
    assert plan(conn, 1, max_attempts=5) == Decision(retry=True, delay=4.0)
    assert plan(conn, 2, max_attempts=5) == Decision(retry=True, delay=8.0)
    assert plan(conn, 3, max_attempts=5) == Decision(retry=True, delay=16.0)
    assert plan(conn, 4, max_attempts=5) == Decision(retry=False, delay=0.0)
    assert plan(conn, 4, max_attempts=10, cap=30.0) == Decision(retry=True, delay=30.0)

    assert plan(ErrorInfo(kind="connect_timeout"), 0, max_attempts=5) == Decision(retry=True, delay=2.0)
    assert plan(ErrorInfo(kind="timeout"), 0, max_attempts=5) == Decision(retry=True, delay=2.0)
    assert plan(ErrorInfo(kind="server", status=500), 0, max_attempts=5) == Decision(retry=True, delay=2.0)

    assert plan(ErrorInfo(kind="retry_after", retry_after=5.0, status=429), 0, max_attempts=3) == Decision(
        retry=True, delay=5.0
    )
    # retry_after больше потолка — сразу отказ: спать 30 с ради гарантированного повторного 429 смысла нет
    assert plan(
        ErrorInfo(kind="retry_after", retry_after=120.0, status=429), 0, max_attempts=3, cap=30.0
    ) == Decision(retry=False, delay=0.0)
    assert plan(
        ErrorInfo(kind="retry_after", retry_after=30.0, status=429), 0, max_attempts=3
    ) == Decision(retry=True, delay=30.0)

    for kind in ("network_ambiguous", "bad_request", "auth", "unknown"):
        assert plan(ErrorInfo(kind=kind), 0, max_attempts=5) == Decision(retry=False, delay=0.0)

    with_jitter = plan(conn, 0, max_attempts=5, base=2.0, cap=3.0, jitter=0.5)
    assert with_jitter.retry is True
    assert 2.0 <= with_jitter.delay <= 3.0

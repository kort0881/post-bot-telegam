# -*- coding: utf-8 -*-
"""Тесты синхронизации базы: сервер — единственный писатель, git — только бэкап.

Проверяем ровно тот сценарий, из-за которого 08.11.2026 пост ушёл в канал
дважды: запись об опубликованном материале должна доезжать до сервера при
любом раскладе, а слияние не должно плодить дубли по norm_url.
"""

import os
import sqlite3
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools"))

from db_sync import DB_NAME, LocalTransport, backup, pull, push  # noqa: E402

SCHEMA = """
CREATE TABLE posted_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT,
    norm_url TEXT UNIQUE,
    title TEXT,
    posted_date TEXT
);
CREATE TABLE post_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER UNIQUE,
    views_1h INTEGER,
    views_24h INTEGER
);
"""


def _make_db(path, articles=(), stats=()):
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT INTO posted_articles (url, norm_url, title, posted_date) VALUES (?, ?, ?, ?)",
            list(articles),
        )
        conn.executemany(
            "INSERT INTO post_stats (message_id, views_1h) VALUES (?, ?)",
            list(stats),
        )
        conn.commit()
    finally:
        conn.close()


def _add_post(path, norm_url, title, message_id):
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO posted_articles (url, norm_url, title, posted_date) VALUES (?, ?, ?, ?)",
            (norm_url, norm_url, title, "2026-11-08 17:09:32"),
        )
        conn.execute("INSERT INTO post_stats (message_id, views_1h) VALUES (?, 0)", (message_id,))
        conn.commit()
    finally:
        conn.close()


def _urls(path):
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute("SELECT norm_url FROM posted_articles ORDER BY norm_url")]
    finally:
        conn.close()


def _views(path):
    conn = sqlite3.connect(path)
    try:
        return dict(conn.execute("SELECT message_id, views_1h FROM post_stats"))
    finally:
        conn.close()


def test_pull_merges_server_state_into_local(tmp_path):
    """pull не теряет ни локальные, ни серверные записи."""
    server = tmp_path / "server"
    server.mkdir()
    _make_db(server / DB_NAME,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")],
             stats=[(6870, 15)])
    local = tmp_path / DB_NAME
    _make_db(local, articles=[("u2", "https://e.com/2", "статья 2", "2026-11-08 12:00:00")])

    report = pull(str(local), LocalTransport(str(server)), log=lambda *_: None)

    assert report["counts"].startswith("posted_articles=2")
    assert _urls(local) == ["https://e.com/1", "https://e.com/2"]
    assert _views(local) == {6870: 15}


def test_pull_creates_local_db_when_missing(tmp_path):
    """На чистом раннере локальной базы может не быть — берём снапшот целиком."""
    server = tmp_path / "server"
    server.mkdir()
    _make_db(server / DB_NAME,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")])
    local = tmp_path / "nested" / DB_NAME

    report = pull(str(local), LocalTransport(str(server)), log=lambda *_: None)

    assert report["mode"] == "created"
    assert _urls(local) == ["https://e.com/1"]


def test_push_delivers_published_post_to_server(tmp_path):
    """Запись об опубликованном посте уезжает на сервер — иначе будет дубль."""
    server = tmp_path / "server"
    server.mkdir()
    _make_db(server / DB_NAME,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")],
             stats=[(6870, 15)])
    local = tmp_path / DB_NAME
    _make_db(local,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")],
             stats=[(6870, 15)])
    _add_post(local, "https://e.com/chatgpt-pro", "ChatGPT Pro", 6887)

    report = push(str(local), LocalTransport(str(server)), attempts=2, delay=0.0, log=lambda *_: None)

    assert report["integrity"] == "ok"
    assert "https://e.com/chatgpt-pro" in _urls(server / DB_NAME)
    assert _views(server / DB_NAME) == {6870: 15, 6887: 0}


def test_push_keeps_server_metrics_and_does_not_duplicate(tmp_path):
    """Метрики, собранные на сервере, не затираются; norm_url уникален."""
    server = tmp_path / "server"
    server.mkdir()
    _make_db(server / DB_NAME,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")],
             stats=[(6870, 120)])
    local = tmp_path / DB_NAME
    _make_db(local,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")],
             stats=[(6870, 40)])

    push(str(local), LocalTransport(str(server)), attempts=1, delay=0.0, log=lambda *_: None)

    assert _views(server / DB_NAME) == {6870: 120}
    assert _urls(server / DB_NAME) == ["https://e.com/1"]


def test_push_retries_before_giving_up(tmp_path):
    """Первый обрыв транспорта не должен стоить потерянной записи."""
    server = tmp_path / "server"
    server.mkdir()
    _make_db(server / DB_NAME,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")])
    local = tmp_path / DB_NAME
    _make_db(local,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")])
    _add_post(local, "https://e.com/chatgpt-pro", "ChatGPT Pro", 6887)

    transport = LocalTransport(str(server))
    calls = {"n": 0}
    original = transport.upload

    def flaky_upload(src):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("ssh оборвался")
        return original(src)

    transport.upload = flaky_upload
    report = push(str(local), transport, attempts=3, delay=0.0, log=lambda *_: None)

    assert calls["n"] == 2
    assert report["attempts"] == 2
    assert "https://e.com/chatgpt-pro" in _urls(server / DB_NAME)


def test_backup_is_read_only_for_server(tmp_path):
    """backup забирает снапшот в файл репозитория и ничего не пишет на сервер."""
    server = tmp_path / "server"
    server.mkdir()
    _make_db(server / DB_NAME,
             articles=[("u1", "https://e.com/1", "статья 1", "2026-11-08 10:00:00")])
    local = tmp_path / DB_NAME
    _make_db(local, articles=[("u2", "https://e.com/2", "статья 2", "2026-11-08 12:00:00")])

    backup(str(local), LocalTransport(str(server)), log=lambda *_: None)

    assert _urls(local) == ["https://e.com/1", "https://e.com/2"]
    assert _urls(server / DB_NAME) == ["https://e.com/1"]


def test_prune_keeps_latest_72_and_old_wal(tmp_path):
    """Обрезка бэкапов: 72 основных файла, -wal/-shm не сбивают счётчик."""
    import subprocess

    from db_sync import prune_command

    backups = tmp_path / "backups"
    backups.mkdir()
    base = 1_700_000_000
    # 80 основных снапшотов: имени «старше» соответствует меньший mtime
    for i in range(80):
        p = backups / f"{DB_NAME}.2026120{1 + i // 24}-{i % 24:02d}00"
        p.write_text("x")
        os.utime(p, (base + i * 3600, base + i * 3600))
    # старые и свежие -wal/-shm
    old_wal = backups / f"{DB_NAME}.20260101-0000-wal"
    old_shm = backups / f"{DB_NAME}.20260101-0000-shm"
    new_wal = backups / f"{DB_NAME}.20261208-1500-wal"
    for p in (old_wal, old_shm):
        p.write_text("x")
        os.utime(p, (base, base))          # 2023 год — старше суток
    new_wal.write_text("x")               # mtime = сейчас

    subprocess.run(prune_command(str(tmp_path)), shell=True, check=True, executable="/bin/bash")

    left = sorted(p.name for p in backups.iterdir())
    main = [n for n in left if not n.endswith(("-wal", "-shm"))]
    assert len(main) == 72
    # остались именно последние 72 (с mtime base+8h .. base+79h)
    assert f"{DB_NAME}.2026120{1 + 79 // 24}-{79 % 24:02d}00" in main
    assert f"{DB_NAME}.2026120{1 + 7 // 24}-{7 % 24:02d}00" not in main
    assert not old_wal.exists() and not old_shm.exists()
    assert new_wal.exists()


SETTINGS_SCHEMA = "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);"


def _make_db_with_settings(path, settings: dict):
    _make_db(path)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SETTINGS_SCHEMA)
        conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", list(settings.items()))
        conn.commit()
    finally:
        conn.close()


def _settings(path) -> dict:
    conn = sqlite3.connect(path)
    try:
        return dict(conn.execute("SELECT key, value FROM settings").fetchall())
    finally:
        conn.close()


def test_push_keeps_state_written_by_this_run(tmp_path):
    """poll_last_at, записанный прогоном, обязан доехать до сервера.

    19.11.2026 из-за обратного слияния сервер затирал свежее значение, бот не видел
    прошлый опрос и выпустил тот же вопрос второй раз за 15 часов.
    """
    server = tmp_path / "server"
    server.mkdir()
    local = tmp_path / DB_NAME

    _make_db_with_settings(server / DB_NAME, {
        "poll_last_at": "2026-11-07 11:23:24",
        "poll_recent_keys": '{"svc_usage": "2026-11-12 06:13:21"}',
    })
    _make_db_with_settings(local, {
        "poll_last_at": "2026-11-19 09:12:31",
        "poll_recent_keys": '{"svc_usage": "2026-11-19 09:12:31"}',
    })

    push(str(local), LocalTransport(str(server)), log=lambda *_: None)

    server_settings = _settings(server / DB_NAME)
    assert server_settings["poll_last_at"] == "2026-11-19 09:12:31"
    assert "2026-11-19" in server_settings["poll_recent_keys"]


def test_push_keeps_admin_setting_from_server(tmp_path):
    """Правки админки (posting_mode) по-прежнему главнее локальной копии."""
    server = tmp_path / "server"
    server.mkdir()
    local = tmp_path / DB_NAME

    _make_db_with_settings(server / DB_NAME, {"posting_mode": "approval"})
    _make_db_with_settings(local, {"posting_mode": "auto"})

    push(str(local), LocalTransport(str(server)), log=lambda *_: None)

    assert _settings(server / DB_NAME)["posting_mode"] == "approval"

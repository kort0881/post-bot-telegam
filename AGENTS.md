# AGENTS.md — песочница post-bot-telegam

Это снимок боевого кода канала «Доступ к интернету» (@vlessprotokol_bot), снятый для отработки
исправлений. Работать здесь; прод-каталог и серверы не трогать.

## Что это за проект
Постер Telegram-канала: сбор новостей из RSS → фильтры/дедуп → LLM-оценка (Groq, откат на Gemini,
потом эвристика) → генерация поста → самопроверка → публикация ботом в канал.
В бою запускается GitHub Actions (`.github/workflows/post_bot.yml`) каждый час в :07, гейт расписания
решает, публиковать ли слот. Живая база — SQLite на сервере; в git попадает только суточный бэкап.

## Запреты (жёстко)
- Никакой сети из тестов и скриптов: ни Telegram, ни Groq/Gemini, ни RSS. Только моки.
- Нет секретов: .env, база (`*.db`), логи, токены бота и API-ключи из снимка вырезаны. Не просить их.
- Не менять формат строк лога и коды возврата процесса: по ним разбирают прогоны и cron на сервере.
- Не менять расписание, гейт (`tools/gate.py`), пороги профиля/субъектов и тексты промптов —
  это влияет на то, что реально выходит в канал, и требует отдельного решения владельца.
- Никаких публикаций: отправка постов только через моки.

## Структура
- `telegrambot.py` — точка входа, зовёт `bot/pipeline.py:main()`.
- `bot/pipeline.py` — сбор → `filter_and_dedupe` → `select_candidates` → цикл `_evaluate_candidate`
  → `generate_post` → `validate_post` → `send_post`; здесь же стартовая проверка `bot.get_me()`.
- `bot/retry_policy.py` — чистая политика повторов на stdlib: `ErrorInfo`, `Decision`, `plan()`.
  Ни I/O, ни импортов aiogram/aiohttp, ни импортов пакета bot — только `random` и `dataclasses`.
- `bot/telegram_errors.py` — адаптер классификации ошибок: единственное место в проекте, где
  разрешены aiogram и aiohttp. I/O не делает, наружу отдаёт `ErrorInfo` для политики.
- `bot/assessment.py` — LLM-оценка материала (веса: тематика 25, польза 25, актуальность 20,
  новизна 15, обсуждение 10, надёжность 5).
- `bot/editorial.py` — генерация/самопроверка текста, `STYLE_RULES`, форматы howto/experiment/
  consequence/analysis/tool.
- `bot/llm.py` — клиенты Groq/Gemini, ротация ключей на 429 (`RATE_LIMIT_MARKERS`).
- `bot/db.py` — SQLite-слой: посты, лимиты субъектов, настройки прогона.
- `bot/entities.py`, `bot/stories.py`, `bot/filters.py`, `bot/rating.py` — дедуп и отбор.
- `bot/engagement.py` — опросы (выключены) и викторины.
- `tools/` — гейт расписания, синк БД, служебные скрипты.
- `tests/` — pytest, моки Telegram/LLM/фидов.

## Инварианты
- `bot/llm.py` и `bot/pipeline.py` — единственные места, где вообще бывает I/O; новая логика
  ретраев/классификации ошибок должна быть чистой функцией без сети и без БД.
- Пост считается опубликованным только после успешного `send_post`; сетевой сбой не должен
  писать запись в БД и не должен закрывать слот дня.
- Функции, подменяющие анализатор в тестах, обязаны принимать `recent_titles`
  (`async def fake_assess(article, llm=None, recent_titles=None)`).

## Как проверять
```
uv venv --python 3.12 .venv
uv pip install -e ".[dev]"      # если падает на SQLAlchemy — sqlalchemy[asyncio]
.venv/bin/python -m pytest -q
.venv/bin/ruff check bot tests
```
Правка принимается, только если pytest и ruff зелёные и `git diff` от baseline читается.

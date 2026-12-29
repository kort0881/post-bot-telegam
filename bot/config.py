"""Конфигурация бота: окружение, фиды, ключевые слова, лимиты.

Значения читаются из переменных окружения там, где это имеет смысл (см. .env.example).
Константы ключевых слов и источников — часть редакционной стратегии, а не окружения.
"""
import os
from typing import Optional, Set


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _parse_ids(raw: Optional[str]) -> Set[int]:
    """«123, 456» → {123, 456}. Мусор игнорируется, пустое — пустой набор."""
    ids: Set[int] = set()
    for chunk in (raw or "").replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            ids.add(int(chunk))
        except ValueError:
            continue
    return ids


# ===== МОДЕЛИ GROQ =====
# 01-11-26: сверено с /openai/v1/models живого аккаунта Groq.
# groq/compound, qwen3.6-27b и llama-3.3-70b-versatile из аккаунта убраны — не тратим попытки.
GROQ_MODELS = [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
]

GROQ_FALLBACK_MODELS = []

# ===== RSS =====
# PRIMARY_SOURCES больше не даёт абсолютного приоритета: используется только
# как небольшая надбавка за надёжность источника в едином рейтинге.
PRIMARY_SOURCES = {
    "3DNews Hardware",
    "3DNews Software",
}

RSS_FEEDS = [
    ("https://3dnews.ru/hardware-news/rss", "3DNews Hardware"),
    ("https://3dnews.ru/software-news/rss", "3DNews Software"),
    ("https://roskomsvoboda.org/feed/", "Роскомсвобода"),
    ("https://rkn.gov.ru/rss/news.xml", "РКН"),
    ("https://www.comnews.ru/rss/news", "ComNews"),
    ("https://news.google.com/rss/search?q=блокировка+РКН+VPN+россия&hl=ru&gl=RU&ceid=RU:ru", "Google News (Блокировки)"),
    ("https://news.google.com/rss/search?q=обход+блокировок+VPN&hl=ru&gl=RU&ceid=RU:ru", "Google News (Обход блокировок)"),
    ("https://news.google.com/rss/search?q=ТСПУ+DPI+замедление+трафика&hl=ru&gl=RU&ceid=RU:ru", "Google News (ТСПУ/DPI)"),
    ("https://techcrunch.com/category/artificial-intelligence/feed/", "TechCrunch AI"),
    ("https://venturebeat.com/category/ai/feed/", "VentureBeat AI"),
    ("https://arstechnica.com/tag/artificial-intelligence/feed/", "Ars Technica AI"),
    ("https://www.wired.com/feed/tag/ai/latest/rss", "WIRED AI"),
    ("https://the-decoder.com/feed/", "The Decoder"),
    ("https://9to5google.com/guides/google-ai/feed/", "9to5Google AI"),
    ("https://9to5mac.com/guides/apple-intelligence/feed/", "9to5Mac AI"),
    ("https://www.zdnet.com/topic/artificial-intelligence/rss.xml", "ZDNet AI"),
    ("https://www.technologyreview.com/topic/artificial-intelligence/feed", "MIT Tech Review AI"),
    ("https://blog.google/technology/ai/rss/", "Google AI Blog"),
    ("https://engineering.fb.com/category/ml-applications/feed/", "Meta AI Blog"),
    ("https://kod.ru/rss", "Kod.ru"),
    ("https://xakep.ru/feed/", "Xakep"),
    ("https://te-st.ru/feed/", "Теплица"),
    ("https://techora.ru/rss.xml", "Techora"),
    ("https://news.ycombinator.com/rss", "Hacker News"),
    ("https://habr.com/ru/rss/feed/1cf1798b4d67ac63d1869bba8f26920f"
     "?fl=ru&complexity=high&rating=10&types%5B%5D=article"
     "&types%5B%5D=post&types%5B%5D=news", "Habr AI"),
]

# ===== КЛЮЧЕВЫЕ СЛОВА =====
AI_KEYWORDS_STRONG = [
    "artificial intelligence", "machine learning", "deep learning",
    "neural network", "llm", "large language model",
    "chatgpt", "openai", "anthropic", "deepmind",
    "gpt-4", "gpt-5", "gpt-4o", "claude", "gemini",
    "midjourney", "dall-e", "stable diffusion", "sora",
    "deepseek", "mistral", "llama", "grok",
    "transformer", "diffusion model", "foundation model",
    "generative ai", "gen ai",
    "computer vision", "natural language processing",
    "reinforcement learning", "ai safety", "agi",
    "нейросеть", "нейросети", "искусственный интеллект",
    "машинное обучение", "генеративный ии",
]

AI_KEYWORDS_WEAK = [
    "ai", "nvidia", "copilot", "generative",
    "multimodal", "reasoning", "inference", "embedding",
    "robotics", "humanoid", "automation",
    "nlp", "ai model", "ai training",
    "бот", "боты", "автоматизация",
    "нейро", "ии",
]

BLOCK_KEYWORDS = [
    "блокировка", "заблокирован", "реестр ркн", "roskomnadzor", "rkn",
    "обход блокировок", "dpi", "замедление трафика", "sniffing",
    "vless", "v2ray", "xray", "wireguard", "openvpn", "amnezia",
    "белый список", "whitelist", "прокси", "туннелирование",
    "utls", "fragment", "антизапрет", "antizapret",
    "замедление youtube", "замедление ютуб",
]

# Профильные темы канала: блокировки, VPN, прокси, сети, безопасность, протоколы.
# Материал с такими словами проходит профильную проверку даже при наличии
# «обзор», «тест», «review» и т.п.
PROFILE_KEYWORDS = BLOCK_KEYWORDS + [
    "блокиру", "блокиров", "впн", "vpn-", "ограничен доступ",
    "нейросет", "ии-", "ai-", "искусственный интеллект", "claude",
    "chatgpt", "gpt-", "openai", "llm", "дата-центр", "grok", "neuralink", "нейроинтерфейс",
    "vpn", "прокси-сервер", "proxy", "shadowsocks", "trojan", "reality",
    "xhttp", "hysteria", "sing-box", "clash", "karing", "v2rayn", "happ",
    "протокол", "шифрование", "tls", "sni", "dns", "doh", "dot",
    "маршрутизац", "файрвол", "firewall", "nftables", "iptables",
    "утечка ip", "утечка данных", "цензура", "роскомсвобода", "ркн",
    "blocking", "censorship", "circumvent", "deep packet inspection",
    "интернет-доступ", "доступ к интернету", "обход",
    # Telegram — профильная тема канала: блокировки мессенджера, платные функции,
    # клиенты, ограничения. Без этих слов новости про Telegram отсекались как
    # «вне профиля» (случай 21.11.2026: «Скрытые функции Telegram 13.3»).
    "телеграм", "telegram",
    # Gemini: модель Google в ленте идёт пачками (Gemini 4 Carbon/Hydrogen и т.п.),
    # без слова она считалась вне профиля, хотя остальные AI-модели (gpt-, claude) в списке.
    "gemini",
    # 23.11.2026, слово владельца: ИИ и Telegram — тоже профиль канала, VPN лишь
    # приоритетнее. Без этих слов материалы про Nvidia/Anthropic («Китайские
    # спецслужбы охотятся за ИИ-чипами», оценка модели 65/100) умирали на
    # профильной проверке как «вне профиля», и слот оставался пустым.
    "nvidia", "anthropic", "artificial intelligence", "машинное обучение",
    "нейро", "искусственн",
]

GAMES_EXCLUDE = [
    "ps5", "xbox", "nintendo", "game review", "baldur's gate", "roblox", "esports",
    "twitch streamer", "fortnite", "игра", "игровая", "гейминг", "киберспорт",
]

# 23.11.2026, слово владельца: политика вне канала. «Трамп и Nvidia» ушла в канал
# и вызвала справедливую ругань — читателю нужны ИИ/технологии, особенно
# российские разработки, а не американская политическая хроника.
# Российское регулирование (Минцифры, Госдума, РКН) здесь НЕ исключается: это
# ядро темы канала — блокировки и доступ.
POLITICS_EXCLUDE = [
    "trump", "трамп", "biden", "байден", "harris", "харрис", "obama", "обама",
    "vance", "вэнс", "maga", "gop", "republican", "республикан", "democrat",
    "демократ", "congress", "конгресс", "senate", "сенат", "white house",
    "белый дом", "election", "выборы", "инаугурац", "праймериз",
    "госдеп", "state department", "пентагон", "pentagon", "nato", "нато",
    # Русские формулировки американской политики: «показания Палате
    # представителей» прошли мимо фильтра 23.11.2026 и ушли в канал (msg 7081).
    "палат", "представител", "конгрессмен", "слушан", "законодател",
    "сенатор", "импичмент", "президент сша",
]

# 29.12.2026, слово владельца: темы войны и Украины в канале запрещены полностью,
# даже упоминание. Пост 7496 «Депутат Рады призвал запретить Telegram на Украине»
# прошёл фильтр (в POLITICS_EXCLUDE не было ни Украины, ни войны) и был удалён
# владельцем вручную. Эти же слова проверяются в готовом тексте поста
# (bot/editorial.py, check_style → BANNED_TOPIC).
UKRAINE_WAR_EXCLUDE = [
    "украин", "україн", "ukrain", "киев", "київ", "зеленск",
    "верховная рада", "верховной рады", "верховную раду", "депутат рады", "депутаты рады",
    "войн", "военн", "боев", "war", "warfare", "всу", "бпла", "fpv",
    "обстрел", "минобороны", "мобилиз", "спецоперац", "фронтов", "беженц",
]
POLITICS_EXCLUDE = POLITICS_EXCLUDE + UKRAINE_WAR_EXCLUDE

BUSINESS_EXCLUDE = [
    "steps down", "resigns", "fired", "laid off", "layoffs", "new ceo", "new cto",
    "promoted to", "departing", "leaves company", "board meeting", "shareholder",
    "quarterly earnings", "earnings call", "revenue report", "stock price", "ipo",
    "merger", "acquisition", "lawsuit filed", "sued by", "legal battle",
    "уходит", "уволен", "увольнение", "сокращение", "назначен", "покидает",
    "совет директоров", "акционеры", "квартальный отчёт", "выручка", "капитализация",
    "слияние", "поглощение", "судебный иск",
]

PROMO_PATTERNS = [
    "newsletter", "рассылка", "подпишитесь", "subscribe", "sign up",
    "free trial", "скидка на подписку", "вебинар", "webinar", "buy now", "special offer",
    "купить vpn", "vpn сервис", "тариф", "промокод",
]

# Признаки коммерческого материала: именно они вместе с review-словами
# отсекают рекламные подборки, а не сами «обзор»/«тест».
# Основы слов: «скидк» ловит «скидка», «скидки», «скидкой» — но не «скидка» в
# составе другого слова. Регистр не важен.
COMMERCIAL_MARKERS = [
    "скидк", "промокод", "купон", "распродаж", "дисконт", "coupon",
    "deal", "sale", "buy now", "купить", "заказать", "ценник", "цена", "цены",
    "цену", "тариф", "подписка за", "best vpn", "top vpn", "рейтинг vpn", "выгодн",
]

REVIEW_KEYWORDS = ["review", "tested", "hands-on", "обзор", "тест", "скидка", "discount", "deal", "best", "top 10"]

# Вакансии описываются точными фразами, а не словом «работа»: из-за подстрочного
# поиска отбрасывались «работает», «заработал», «работоспособность».
JUNK_PATTERNS = [
    "ваканси", "открыта вакансия", "открыта позиция",
    "ищем сотрудника", "ищем менеджера", "ищем разработчика", "ищем специалиста",
    "ищет менеджера", "ищет сотрудника", "ищет разработчика",
    "требуется менеджер", "требуется специалист", "требуется разработчик",
    "резюме отправлять", "присылайте резюме", "резюме на почту",
    "набирает сотрудников", "нанимает сотрудник", "рекрутинг", "hh.ru",
    "we are hiring", "hiring now", "job opening", "job vacancy",
]

RUSSIA_KEYWORDS = [
    "россия", "российск", "рф", "отечествен", "минц", "госдума", "путин",
    "москва", "санкт-петербург", "совет федерации", "кремль", "правительство рф",
    "роскомнадзор", "ркн", "минпромторг", "минэкономразвит", "рунет",
]

# ===== ЛИМИТЫ ДЛИНЫ ПО ФОРМАТАМ (символы) =====
# Единый источник правды: раньше промпт требовал 700–1000, а валидатор — минимум 700,
# из-за чего короткие новости (350–600) физически не могли выйти.
POST_LENGTH_LIMITS = {
    "news": (350, 600),
    "howto": (700, 1500),
    "experiment": (350, 2500),
    "analysis": (1200, 2500),
    "consequence": (500, 1500),
    "tool": (400, 1200),
}


class Config:
    """Настройки запуска. Ничего не падает на импорте: проверка — в validate()."""

    def __init__(self):
        self.groq_api_key = os.getenv("GROQ_API_KEY")
        self.telegram_token = os.getenv("TELEGRAM_BOT_TOKEN")
        self.channel_id = os.getenv("CHANNEL_ID")
        self.retention_days = _int_env("RETENTION_DAYS", 90)
        self.db_file = os.getenv("DB_FILE") or "posted_articles.db"

        self.title_similarity_threshold = _float_env("TITLE_SIMILARITY", 0.60)
        self.ngram_similarity_threshold = _float_env("NGRAM_SIMILARITY", 0.55)
        self.jaccard_threshold = _float_env("JACCARD_SIMILARITY", 0.55)
        self.same_domain_similarity = _float_env("SAME_DOMAIN_SIMILARITY", 0.65)

        self.subject_window_hours = _int_env("SUBJECT_WINDOW_HOURS", 48)
        self.max_posts_per_subject = _int_env("MAX_POSTS_PER_SUBJECT", 10)
        self.subject_min_interval_hours = _int_env("SUBJECT_MIN_INTERVAL_HOURS", 1)
        self.same_subject_similarity_threshold = _float_env("SAME_SUBJECT_SIMILARITY", 0.70)

        # Длина поста: минимум общий, но не выше нижней границы самого короткого
        # формата — иначе короткие новости не публикуются (см. POST_LENGTH_LIMITS).
        self.min_post_length = _int_env("MIN_POST_LENGTH", POST_LENGTH_LIMITS["news"][0])
        self.max_article_age_hours = _int_env("MAX_ARTICLE_AGE_HOURS", 720)
        self.min_ai_score = _int_env("MIN_AI_SCORE", 1)
        self.max_repeat_sentences = _int_env("MAX_REPEAT_SENTENCES", 2)

        self.diversity_window = _int_env("DIVERSITY_WINDOW", 8)
        self.same_topic_limit = _int_env("SAME_TOPIC_LIMIT", 4)

        self.rotation_history_size = _int_env("ROTATION_HISTORY_SIZE", 10)
        self.rotation_max_per_source = _int_env("ROTATION_MAX_PER_SOURCE", 6)

        self.source_min_posts_between = _int_env("SOURCE_MIN_POSTS_BETWEEN", 1)
        self.source_max_in_window = _int_env("SOURCE_MAX_IN_WINDOW", 6)

        self.batch_subject_limit = _int_env("BATCH_SUBJECT_LIMIT", 10)

        # Кулдаун на субъекта: компания/человек не чаще N раз за окно.
        # Тематические лимиты этого не ловят — Nvidia (hardware) и Claude (llm)
        # считаются разными темами, хотя для читателя это один и тот же сюжет.
        self.entity_cooldown_hours = _int_env("ENTITY_COOLDOWN_HOURS", 48)
        self.entity_max_posts = _int_env("ENTITY_MAX_POSTS", 2)
        # Профильные субъекты (РКН, Telegram) — тема канала, лимит мягче
        self.core_entities = tuple(
            e.strip().lower()
            for e in (os.getenv("CORE_ENTITIES") or "rkn,telegram").split(",")
            if e.strip()
        )
        self.core_entity_cooldown_hours = _int_env("CORE_ENTITY_COOLDOWN_HOURS", 48)
        self.core_entity_max_posts = _int_env("CORE_ENTITY_MAX_POSTS", 2)
        # Сколько последних заголовков показывать анализатору, чтобы он видел повторы
        self.recent_prompt_size = _int_env("RECENT_PROMPT_SIZE", 8)

        # Сюжетный слой: один сюжет в разных изданиях (РКН+ИИ семь раз за неделю).
        # Порог 0.25 и редкость 3 замерены на 200 последних постах 19.11.2026:
        # «свой сюжет» даёт 0.22…0.48, чужие пары — до 0.05 (исключение 0.43
        # отсекает требование общего редкого слова).
        self.story_dedupe = _int_env("STORY_DEDUPE", 1)
        self.story_window_hours = _int_env("STORY_WINDOW_HOURS", 168)
        self.story_similarity = _float_env("STORY_SIMILARITY", 0.25)
        self.story_rare_df = _int_env("STORY_RARE_DF", 3)
        self.story_sample = _int_env("STORY_SAMPLE", 400)
        # Правило темы (цензура и блокировки в РФ): серия материалов не чаще
        # `STORY_RULE_LIMIT` за `STORY_RULE_HOURS`. Лексика такую серию не ловит.
        self.story_rule_hours = _int_env("STORY_RULE_HOURS", 48)
        self.story_rule_limit = _int_env("STORY_RULE_LIMIT", 1)

        # Рейтинг: минимальный балл для публикации (ТЗ §3)
        self.publish_min_score = _int_env("PUBLISH_MIN_SCORE", 55)
        self.queue_min_score = _int_env("QUEUE_MIN_SCORE", 50)

        # Сколько кандидатов максимум проверять генерацией за прогон
        self.max_generation_attempts = _int_env("MAX_GENERATION_ATTEMPTS", 25)
        # Сколько статей за прогон скачивать целиком (полный текст, этап 2)
        self.max_extractions = _int_env("MAX_EXTRACTIONS", 6)

        self.groq_retries_per_model = _int_env("GROQ_RETRIES_PER_MODEL", 2)
        self.groq_base_delay = _float_env("GROQ_BASE_DELAY", 2.0)
        self.telegram_timeout = _int_env("TELEGRAM_TIMEOUT", 30)
        self.http_timeout = _int_env("HTTP_TIMEOUT", 60)

        # Режим работы: auto | approval | collect (ТЗ §11)
        self.posting_mode = os.getenv("POSTING_MODE") or "auto"

        # ===== Этап 2: полный текст, LLM-оценка, форматы =====
        # Сколько символов статьи отдавать модели (полный текст обрезается)
        self.max_fulltext_chars = _int_env("MAX_FULLTEXT_CHARS", 6000)
        # Минимальная длина извлечённого текста: короче — считаем, что не достали
        self.min_fulltext_chars = _int_env("MIN_FULLTEXT_CHARS", 400)
        self.extract_timeout = _int_env("EXTRACT_TIMEOUT", 25)
        # Порог оценки материала моделью (0–10 по каждому критерию)
        self.llm_min_worth = _float_env("LLM_MIN_WORTH", 6.0)
        # Порог самопроверки текста: первая строка и интрига (ТЗ §5.1)
        self.quality_hook_min = _float_env("QUALITY_HOOK_MIN", 7.0)
        self.quality_attempts = _int_env("QUALITY_ATTEMPTS", 2)
        # сколько замечаний самопроверки допустимо: больше — текст уходит на переписывание
        self.quality_max_problems = _int_env("QUALITY_MAX_PROBLEMS", 1)
        # насколько разобран механизм, а не пересказан обзор (0–10); ниже порога — на переписывание
        self.quality_specificity_min = _float_env("QUALITY_SPECIFICITY_MIN", 5.0)
        # Не более N публикаций подряд одного формата (ТЗ §12)
        self.max_same_format_in_row = _int_env("MAX_SAME_FORMAT_IN_ROW", 2)
        self.max_same_topic_in_row = _int_env("MAX_SAME_TOPIC_IN_ROW", 3)

        # ===== Этап 3: рубрики, вовлечение, опросы (ТЗ §6) =====
        # Серийная рубрика не выходит чаще, чем раз в N дней
        self.rubric_cooldown_days = _int_env("RUBRIC_COOLDOWN_DAYS", 3)
        self.polls_enabled = os.getenv("POLLS_ENABLED", "1").strip().lower() not in ("0", "false", "no")
        # Каденция по времени, а не по числу постов: опрос не чаще раза в N дней
        # (владелец, 18.11.2026: опрос — раз в 3 дня)
        self.poll_every_days = _int_env("POLL_EVERY_DAYS", 3)
        # Устаревший предохранитель «не чаще, чем раз в N постов»: оставлен только
        # для совместимости конфигов, в выборе опроса больше не участвует
        self.poll_min_posts_between = _int_env("POLL_MIN_POSTS_BETWEEN", 1)
        self.poll_daily_limit = _int_env("POLL_DAILY_LIMIT", 1)
        # Один и тот же вопрос не повторяется чаще, чем раз в N дней
        self.poll_reuse_days = _int_env("POLL_REUSE_DAYS", 14)
        # 19.11.2026 слово владельца: вопрос задаётся один раз за всю жизнь бота.
        # Банк конечный: когда вопросы кончатся, вовлечение просто молчит —
        # новые добавляются в POLL_TEMPLATES / QUIZ_BANK, а не переиспользуются.
        self.question_never_repeat = _int_env("QUESTION_NEVER_REPEAT", 1)
        # Опросы про наш платный бот — главная задача; повтор реже, чем вопросы по теме
        self.poll_usage_days = _int_env("POLL_USAGE_DAYS", 30)
        # Опросы про настроения на канале
        self.poll_mood_days = _int_env("POLL_MOOD_DAYS", 21)
        # Викторины (Telegram type=quiz): реже опросов, каждый вопрос — со своим кулдауном
        self.quizzes_enabled = os.getenv("QUIZZES_ENABLED", "1").strip().lower() not in ("0", "false", "no")
        self.quiz_every_days = _int_env("QUIZ_EVERY_DAYS", 5)
        self.quiz_reuse_days = _int_env("QUIZ_REUSE_DAYS", 30)

        # ===== Этап 4: аналитика (ТЗ §10) =====
        # Публичный адрес канала для сбора просмотров (t.me/<username>). Пусто → из CHANNEL_ID.
        self.channel_username = (os.getenv("CHANNEL_USERNAME") or "").lstrip("@").strip()
        self.stats_timeout = _int_env("STATS_TIMEOUT", 20)
        # Часовой пояс для отчёта по часам активности (МСК = +3)
        self.report_tz_offset = _int_env("REPORT_TZ_OFFSET", 3)
        self.report_days = _int_env("REPORT_DAYS", 7)
        # Минимум публикаций, чтобы делать вывод о формате/теме (ТЗ §10: не по одной)
        self.report_min_posts = _int_env("REPORT_MIN_POSTS", 3)

        # ===== Этап 5: очередь, админ-команды (ТЗ §11) =====
        # Telegram user_id админов через запятую: кому доступны команды управления
        self.admin_ids = _parse_ids(os.getenv("ADMIN_IDS"))
        # Чат для уведомлений о материалах, ждущих подтверждения
        self.admin_chat_id = os.getenv("ADMIN_CHAT_ID") or ""
        self.queue_max_items = _int_env("QUEUE_MAX_ITEMS", 60)
        self.queue_ttl_days = _int_env("QUEUE_TTL_DAYS", 14)

    @property
    def mode(self) -> str:
        """Режим публикации из окружения; переопределяется настройкой в БД (/mode)."""
        return self.posting_mode

    def missing_env(self):
        missing = []
        for value, name in [(self.groq_api_key, "GROQ_API_KEY"),
                            (self.telegram_token, "TELEGRAM_BOT_TOKEN"),
                            (self.channel_id, "CHANNEL_ID")]:
            if not value:
                missing.append(name)
        return missing

    def validate(self):
        missing = self.missing_env()
        if missing:
            raise SystemExit(f"❌ Отсутствуют: {', '.join(missing)}")


config = Config()

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

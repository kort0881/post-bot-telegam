from datetime import datetime, timedelta, timezone

import pytest

from bot.filters import evaluate_relevance, is_junk_content, is_relevant
from bot.models import Article


def make(title, summary="", source="3DNews Software", age_hours=2, link=None):
    return Article(
        title=title,
        summary=summary,
        link=link or f"https://example.com/{abs(hash(title))}",
        source=source,
        published=datetime.now(timezone.utc) - timedelta(hours=age_hours),
    )


# --- §2.1 слово «работа» больше не отсеивает полезное ---
@pytest.mark.parametrize("title", [
    "Новый VPN работает даже при блокировках",
    "Сервис заработал после обновления",
    "Как работает новый протокол обхода DPI",
    "Работоспособность обхода блокировок проверили эксперты",
])
def test_rabota_ne_junk(title):
    # слово «работа» больше не считается признаком вакансии
    assert is_junk_content(title.lower()) is False


@pytest.mark.parametrize("title", [
    "Новый VPN работает даже при блокировках",
    "Как работает новый протокол обхода DPI",
    "Работоспособность обхода блокировок проверили эксперты",
])
def test_profile_news_about_rabota_pass_relevance(title):
    ok, reason = evaluate_relevance(make(title))
    assert ok, reason


def test_formy_vakansii_ostayutsya_musorom():
    for title in [
        "Открыта вакансия менеджера по продажам",
        "Ищем сотрудника в отдел разработки",
        "Требуется специалист по информационной безопасности",
        "Присылайте резюме на почту",
    ]:
        assert is_junk_content(title.lower()) is True, title


# --- §2.2 обзоры и тесты профильных тем проходят ---
@pytest.mark.parametrize("title", [
    "Протестировали новый способ обхода блокировок DPI",
    "Тестируем новый VPN-протокол VLESS",
    "Обзор инструментов для обхода DPI",
])
def test_profile_reviews_pass(title):
    ok, reason = evaluate_relevance(make(title))
    assert ok, reason


@pytest.mark.parametrize("title", [
    "Топ-10 лучших VPN 2026 со скидкой",
    "Обзор: лучшие наушники года",
    "Скидка 50% на коммерческий VPN",
    "Промокод: подписка на VPN за 99 рублей",
])
def test_commercial_roundups_rejected(title):
    ok, reason = evaluate_relevance(make(title))
    assert not ok, f"должно отбрасываться: {title} ({reason})"


# --- тематические проверки сохраняются ---
def test_ai_news_passes():
    ok, reason = evaluate_relevance(make("OpenAI выпустила новую модель GPT-5"))
    assert ok, reason


def test_games_and_business_still_out():
    assert not evaluate_relevance(make("Обзор Baldur's Gate 3 на PS5"))[0]
    assert not evaluate_relevance(make("Новый CEO Anthropic уходит с поста"))[0]


def test_unrelated_news_rejected():
    ok, reason = evaluate_relevance(make("В Москве открыли новую станцию метро"))
    assert not ok
    assert reason == "NOT_AI_NOT_PROFILE"


def test_old_article_rejected():
    ok, reason = evaluate_relevance(make("Блокировка VPN в России", age_hours=1000))
    assert not ok
    assert reason.startswith("TOO_OLD")


def test_is_relevant_compat_api():
    assert is_relevant(make("РКН заблокировал новый протокол VLESS")) is True


# ===== 23.11.2026: политика вне канала =====

def _art(title, summary="", source="3DNews Software"):
    from bot.models import Article
    return Article(title=title, summary=summary, link="https://ex.com/x", source=source)


def test_trump_nvidia_story_is_rejected_as_politics():
    # именно этот пост ушёл в канал 23.11.2026 (msg 7079) и вызвал ругань владельца
    ok, reason = evaluate_relevance(_art(
        "Trump endorses Jensen Huang’s return to Nvidia, says US has no evidence of wrongdoing"))
    assert ok is False
    assert reason.startswith("POLITICS")


def test_russian_govt_tech_news_is_not_politics():
    # Минцифры/Госдума/РКН — ядро темы канала, их исключать нельзя
    ok, reason = evaluate_relevance(_art(
        "Минцифры предложило новый порядок блокировки VPN-протоколов"))
    assert ok is True, reason


def test_russian_ai_news_outranks_foreign_ai():
    from bot.rating import score_article
    ru = score_article(_art("Российские разработчики выпустили ИИ-модель для госсектора"))
    en = score_article(_art("OpenAI показала новую версию модели ИИ"))
    assert ru.topic >= 25
    assert ru.total > en.total


def test_us_congress_hearing_in_russian_is_politics():
    # msg 7081 ушёл в канал 23.11.2026: «показания Палате представителей США»
    ok, reason = evaluate_relevance(_art(
        "Новоиспечённый глава Nvidia даст в начале декабря показания Палате представителей США"))
    assert ok is False
    assert reason.startswith("POLITICS")


# ===== 29.12.2026: война и Украина — запрещённая тема =====

def test_ukraine_telegram_ban_post_is_rejected():
    # именно этот пост ушёл в канал 29.12.2026 (msg 7496) и был удалён владельцем
    ok, reason = evaluate_relevance(_art(
        "Депутат Рады призвал запретить Telegram на Украине и ввести санкции Дуровым"))
    assert ok is False
    assert reason.startswith("POLITICS")


def test_war_news_is_rejected():
    ok, reason = evaluate_relevance(_art(
        "ВСУ атаковали БПЛА нефтебазу: обстрел продолжается, мобилизация усилена"))
    assert ok is False
    assert reason.startswith("POLITICS")


def test_ukraine_english_news_is_rejected():
    ok, reason = evaluate_relevance(_art(
        "Ukraine blocks Telegram: Kyiv says the ban protects national security"))
    assert ok is False
    assert reason.startswith("POLITICS")


def test_russian_tech_news_still_passes_after_ban():
    for title in (
        "Роскомнадзор получит 60 млрд рублей на блокировку VPN в 2027 году",
        "Минцифры предложило новый порядок блокировки VPN-протоколов",
        "ИИ-агент для фронтенда ускорил вёрстку в три раза",
    ):
        ok, reason = evaluate_relevance(_art(title))
        assert ok is True, f"{title}: {reason}"

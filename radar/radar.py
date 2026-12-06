#!/usr/bin/env python3
"""RADAR MONITOR — мониторинг профильных источников по сетевым блокировкам.

Собирает свежее из NTC.party, OpenWRT, GitHub issues (zapret/ByeDPI/GoodbyeDPI/
AmneziaWG/Xray/sing-box), OONI, IODA и Habr. Источник GITHUB RADAR (подборка
репозиториев) отключён — для постов не используется: collect_radar_repo остаётся
в файле, но не зарегистрирован в COLLECTORS.
отсеивает шум и дубли (seen_topics.json), пишет пост-сводку от третьего лица
и (по флагу --post) публикует в канал.

Запуск:  python3 radar.py --dry-run     показать пост в консоль, ничего не отправлять
         python3 radar.py --post        отправить в канал (учитывает лимиты)
         python3 radar.py --source ntc  только один источник (для отладки)
Без LLM: только stdlib, детерминированные правила. Логи — radar.log рядом.
"""
from __future__ import annotations

import argparse
import html as htmlmod
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
CFG_PATH = BASE / "config.json"
STATE_PATH = Path(os.getenv("RADAR_STATE") or (BASE / "seen_topics.json"))
LOG_PATH = BASE / "radar.log"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
NOW = datetime.now(timezone.utc)

log = logging.getLogger("radar")


# ─────────────────────────── конфиг и состояние ───────────────────────────

def load_cfg() -> dict:
    with open(CFG_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            st = {}
    else:
        st = {}
    st.setdefault("version", 1)
    st.setdefault("items", {})
    st.setdefault("tg_offset", 0)
    st.setdefault("radar_chat_id", None)
    st.setdefault("last_post_at", None)
    st.setdefault("daily", {})
    return st


def save_state(st: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


# ─────────────────────────────── сеть ─────────────────────────────────────

def http_text(url: str, timeout: int = 30, headers: dict | None = None) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_json(url: str, timeout: int = 30, proxy: str | None = None,
               headers: dict | None = None) -> dict:
    """JSON напрямую; при ошибке — через прокси-читалку (ntc.party живёт только в IPv6,
    а у нас и в Actions его нет)."""
    try:
        return json.loads(http_text(url, timeout=timeout, headers=headers))
    except Exception as e:
        if proxy is None:
            raise
        log.info("прямой запрос не удался (%s), иду через %s", e, urllib.parse.urlsplit(proxy).netloc)
    txt = http_text(proxy + url, timeout=timeout + 25)
    cut = txt.find("{")
    if cut < 0:
        raise ValueError("прокси вернул не JSON")
    return json.loads(txt[cut:])


def fetch_text(url: str, timeout: int = 30, headers: dict | None = None,
               proxy: str | None = None) -> str:
    try:
        return http_text(url, timeout=timeout, headers=headers)
    except Exception as e:
        if proxy is None:
            raise
        log.info("прямой запрос не удался (%s), иду через прокси", e)
        return http_text(proxy + url, timeout=timeout + 25)


def tg_api(method: str, params: dict, token: str, timeout: int = 30) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(params).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ─────────────────────────────── текст ────────────────────────────────────

TAG_RE = re.compile(r"<[^>]+>")


def _body(text: str, limit: int = 700) -> str:
    """Тело поста целиком, а не обрубок: несколько законченных предложений.
    Если источник короче бюджета — отдаём как есть, без многоточия."""
    t = clean(text)
    if len(t) <= limit:
        return t
    cut = _cut_clean(t, limit)
    return cut


def _no_first_person(t: str) -> str:
    """Выкинуть предложения от первого лица: канал говорит о чужом материале,
    а не «я проверил»."""
    FP = re.compile(r"\b(я|мы|мой|моя|моё|мои|наш|наша|наше|меня|мне|нас|нам|"
                    r"стараюсь|проверил|проверила|проверяю|нашёл|нашла|делаю|сделал|сделала|"
                    r"пишу|расскажу|подумал|думаю|знаю|вижу|считаю|тестировал)\b", re.I)
    parts = re.split(r"(?<=[.!?])\s+", t)
    kept, dropped_prev = [], False
    for p in parts:
        bad = bool(FP.search(p))
        # «Обе вещи закрыты…» без предыдущего предложения повисает — тоже выкидываем
        if not bad and dropped_prev and re.match(r"\s*(обе|оба|это|эти|такие|он|она|они|"
                                                 r"тогда|поэтому|при этом)\b", p.lower()):
            bad = True
        if bad:
            dropped_prev = True
            continue
        kept.append(p)
        dropped_prev = False
    return " ".join(kept).strip()


def _dangling(s: str) -> bool:
    """Хвост, после которого фраза обрывается на полуслове смысла."""
    tail = s.rstrip().lower()
    return bool(re.search(r"(\bт\.\s?[еёдпк]|\bт\.к|\bи|\bа|\bно|\bили|\bчто|\bкак|"
                          r"\bэто|\bпри|\bдля|\bиз|\bна|\bпо|\bсо|\bв|\bс|[,:;\-—(])$", tail))


def _balanced(s: str) -> bool:
    return s.count("(") == s.count(")") and s.count("[") == s.count("]")


def _cut_clean(t: str, limit: int) -> str:
    """Обрезать так, чтобы фраза осталась читаемой: конец предложения с заглавной
    следующего слова, закрытые скобки, без висящих «т.е.», «и», «(»."""
    cut = t[:limit]
    cands = [m.start() for m in re.finditer(r"[.!?](?=\s+[А-ЯЁA-Z«\"(0-9])", cut)]
    for pos in reversed(cands):
        piece = cut[:pos + 1].strip()
        if len(piece) < limit * 0.45:
            break
        if _balanced(piece) and not _dangling(piece):
            return piece
    # нет годного предложения — режем по слову, но не оставляем открытую скобку
    sp = cut.rfind(" ")
    piece = cut[:sp if sp > limit * 0.6 else limit].rstrip(" ,;:—-")
    if not _balanced(piece):
        opened = piece.rfind("(")
        if opened > 0:
            piece = piece[:opened].rstrip(" ,;:—-")
    while piece and _dangling(piece):
        piece = piece.rsplit(" ", 1)[0].rstrip(" ,;:—-")
    return piece + "…"


def clean(text: str | None, limit: int | None = None) -> str:
    if not text:
        return ""
    t = htmlmod.unescape(TAG_RE.sub(" ", text))
    t = re.sub(r"\s+", " ", t).strip()
    if limit and len(t) > limit:
        t = _cut_clean(t, limit)
    return t


def has_any(text: str, words: list[str]) -> list[str]:
    low = text.lower()
    return [w for w in words if w in low]


def is_noise(text: str, cfg: dict) -> bool:
    low = text.lower()
    return any(p in low for p in cfg["noise_patterns"])


def keyword_hits(text: str, cfg: dict) -> int:
    base = has_any(text, cfg["keywords"])
    tools = has_any(text, cfg["tools"])
    return len(set(base) | set(tools))


def first_person(text: str) -> bool:
    return bool(re.search(r"(^|[.!?]\s)(я|мы)\s", text.lower()))


def epoch(iso: str | None) -> float:
    if not iso:
        return 0.0
    s = iso.replace("Z", "+00:00")
    s = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6], s)
    try:
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return 0.0


def ago_hours(ts: float) -> float:
    return round((NOW.timestamp() - ts) / 3600, 1)


def domain(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).netloc.replace("www.", "")
    except Exception:
        return ""


# ───────────────────────────── источники ──────────────────────────────────

def item(key: str, kind: str, title: str, url: str, text: str = "",
         metrics: dict | None = None, label: str = "") -> dict:
    return {"key": key, "kind": kind, "title": clean(title, 160), "url": url,
            "text": clean(text, 900), "metrics": metrics or {}, "label": label}


def collect_ntc(cfg: dict) -> list[dict]:
    proxy = cfg["proxy"]
    out, seen = [], set()
    for feed in cfg["ntc_feeds"]:
        try:
            d = fetch_json(feed, proxy=proxy)
        except Exception as e:
            log.warning("ntc %s: %s", feed, e)
            continue
        for t in d.get("topic_list", {}).get("topics", []):
            tid = t.get("id")
            title = t.get("title") or ""
            if not tid or tid in seen:
                continue
            if t.get("pinned") and (t.get("posts_count") or 0) < 50:
                continue
            if (t.get("posts_count") or 0) > cfg["ntc_posts_cap"]:
                continue   # вечные мега-ветки поддержки: не новость
            blob = title + " " + (t.get("excerpt") or "")
            if is_noise(blob, cfg) or keyword_hits(blob, cfg) < cfg["ntc_min_hits"]:
                continue
            lbp = epoch(t.get("last_posted_at"))
            if lbp and ago_hours(lbp) > cfg["ntc_max_age_hours"]:
                continue
            seen.add(tid)
            created = epoch(t.get("created_at"))
            evergreen = created and ago_hours(created) > cfg["ntc_evergreen_days"] * 24
            out.append(item(
                f"ntc:{tid}", "ntc", title,
                f"https://ntc.party/t/{tid}",
                t.get("excerpt") or "",
                {"posts": t.get("posts_count") or 0, "views": t.get("views") or 0,
                 "last_posted": t.get("last_posted_at") or "",
                 "created": t.get("created_at") or "",
                 "evergreen": evergreen},
                label="NTC.party"))
    return out


def collect_openwrt(cfg: dict) -> list[dict]:
    out = []
    try:
        d = fetch_json(cfg["openwrt_feed"])
    except Exception as e:
        log.warning("openwrt: %s", e)
        return out
    for t in d.get("topic_list", {}).get("topics", []):
        title = t.get("title") or ""
        blob = title + " " + (t.get("excerpt") or "")
        if keyword_hits(blob, cfg) < cfg["openwrt_min_hits"]:
            continue
        if (t.get("posts_count") or 0) < cfg["openwrt_min_posts"]:
            continue
        lbp = epoch(t.get("last_posted_at"))
        if lbp and ago_hours(lbp) > 48:
            continue
        out.append(item(f"owrt:{t.get('id')}", "openwrt", title,
                        f"https://forum.openwrt.org/t/{t.get('slug')}/{t.get('id')}",
                        t.get("excerpt") or "",
                        {"posts": t.get("posts_count") or 0, "views": t.get("views") or 0},
                        label="форум OpenWRT"))
    return out


def collect_github(cfg: dict) -> list[dict]:
    out, agg = [], {}
    for repo in cfg["github_repos"]:
        url = (f"https://api.github.com/repos/{repo}/issues"
               f"?state=open&sort=updated&per_page=15")
        try:
            issues = fetch_json(url, headers={"Accept": "application/vnd.github+json"})
        except Exception as e:
            log.warning("github %s: %s", repo, e)
            continue
        if isinstance(issues, dict):
            log.warning("github %s: API %s", repo, issues.get("message"))
            continue
        for it in issues:
            if "pull_request" in it:
                continue
            title = it.get("title") or ""
            body = it.get("body") or ""
            blob = title + " " + body[:600]
            upd = epoch(it.get("updated_at"))
            if ago_hours(upd) > cfg["github_max_age_hours"]:
                continue
            hits = keyword_hits(blob, cfg)
            if hits < cfg["github_min_hits"] or is_noise(blob, cfg):
                continue
            num = it.get("number")
            key = f"gh:{repo}#{num}"
            labels = {l.get("name", "") for l in it.get("labels") or []}
            support = "проблем" in " ".join(labels).lower() or title.strip().startswith("[Проблема]")
            if support:
                # поток жалоб одного типа — считаем массовость, а не каждый тикет
                theme = _complaint_theme(title)
                if theme == "прочее":
                    continue
                a = agg.setdefault((repo, theme), {"n": 0, "recent": []})
                a["n"] += 1
                a["recent"].append(it)
                continue
            if (it.get("comments") or 0) < cfg["github_min_comments"]:
                continue
            out.append(item(key, "github", title,
                            it.get("html_url") or "", body,
                            {"comments": it.get("comments") or 0, "repo": repo,
                             "reactions": (it.get("reactions") or {}).get("total_count") or 0},
                            label=f"GitHub · {repo}"))
    for (repo, theme), a in agg.items():
        if a["n"] < cfg["github_complaint_burst"]:
            continue
        first = a["recent"][0]
        out.append(item(f"ghburst:{repo}:{theme}:{NOW:%Y-%m-%d}", "github",
                        f"{a['n']} новых жалоб за сутки: {theme}",
                        first.get("html_url") or "",
                        f"За сутки в трекере {repo} {a['n']} новых обращений по теме «{theme}».",
                        {"comments": sum(i.get("comments") or 0 for i in a["recent"]),
                         "repo": repo, "burst": a["n"]},
                        label=f"GitHub · {repo}"))
    return out


def _complaint_theme(title: str) -> str:
    low = title.lower()
    for w in ("youtube", "ютуб", "discord", "warp", "telegram", "телеграм",
              "whatsapp", "instagram", "google", "twitch", "openai"):
        if w in low:
            return w
    return "прочее"


def collect_habr(cfg: dict) -> list[dict]:
    out = []
    try:
        raw = fetch_text(cfg["habr_feed"], proxy=cfg.get("proxy"))
    except Exception as e:
        log.warning("habr: %s", e)
        return out
    cut = raw.find("<?xml")
    if cut < 0:
        cut = raw.find("<rss")
    if cut > 0:
        raw = raw[cut:]
    raw = re.sub(r"<\?xml[^>]*\?>", "", raw, count=1)
    try:
        root = ET.fromstring(raw)
    except Exception as e:
        log.warning("habr parse: %s", e)
        return out
    for it in root.iter("item"):
        title = it.findtext("title") or ""
        link = (it.findtext("link") or "").split("?")[0]
        desc = it.findtext("description") or ""
        guid = it.findtext("guid") or link
        blob = title + " " + clean(desc)
        if keyword_hits(blob, cfg) < cfg["habr_min_hits"] or is_noise(blob, cfg):
            continue
        out.append(item(f"habr:{abs(hash(guid)) % 10**12}", "habr", title, link, desc,
                        {"date": it.findtext("pubDate") or ""}, label="Хабр"))
    return out


def collect_ooni(cfg: dict) -> list[dict]:
    out = []
    try:
        d = fetch_json(cfg["ooni_url"])
    except Exception as e:
        log.warning("ooni: %s", e)
        return out
    for inc in d.get("incidents", []):
        if "RU" not in (inc.get("CCs") or []):
            continue
        st = epoch(inc.get("start_time"))
        if ago_hours(st) > cfg["ooni_max_age_hours"]:
            continue
        out.append(item(f"ooni:{inc.get('id')}", "ooni", inc.get("title") or "",
                        f"https://explorer.ooni.org/incidents/{inc.get('id')}",
                        inc.get("short_description") or "",
                        {"asns": len(inc.get("ASNs") or [])}, label="OONI"))
    return out


def collect_ioda(cfg: dict) -> list[dict]:
    out = []
    now = int(time.time())
    url = (f"{cfg['ioda_base']}/v2/outages/events?entityType=country&entityCode=RU"
           f"&from={now - 86400}&until={now}")
    try:
        d = fetch_json(url)
    except Exception as e:
        log.warning("ioda: %s", e)
        return out
    for ev in d.get("data", []):
        score = ev.get("score") or 0
        if score < cfg["ioda_min_score"]:
            continue
        start = ev.get("start") or ev.get("time") or 0
        out.append(item(f"ioda:{ev.get('id') or start}", "ioda",
                        f"Аномалия связности в РФ (score {int(score)})",
                        "https://ioda.inetintel.cc.gatech.edu/country/RU",
                        f"Детектор IODA зафиксировал событие: {ev.get('datasource', '')} "
                        f"{ev.get('location', '')}".strip(),
                        {"score": score}, label="IODA"))
    return out


def collect_radar_repo(cfg: dict, st: dict) -> list[dict]:
    """GITHUB RADAR ведёт публичный репозиторий kort0881/GITHUBRADAR: скрипт scout.py
    складывает туда scout_history.json. Новый инструмент = новый ключ в posted_repos
    (значение — время публикации или статус skipped_*), новый релиз = смена версии
    в posted_releases. Читаем дельту, историю канала не трогаем."""
    try:
        d = fetch_json(cfg["radar_history_url"])
    except Exception as e:
        log.warning("radar repo: %s", e)
        return []
    repos = d.get("posted_repos") or {}
    rels = d.get("posted_releases") or {}
    snap = st.get("radar_snapshot")
    st["radar_snapshot"] = {"repos": repos, "releases": rels,
                            "saved": NOW.isoformat(timespec="minutes")}
    out: list[dict] = []

    def is_posted(v) -> bool:
        return isinstance(v, str) and v[:2] == "20" and "-" in v and ":" in v

    if not snap:                      # первый прогон: берём только свежее за 7 дней
        fresh = {k: v for k, v in repos.items() if is_posted(v)
                 and ago_hours(epoch(v)) < 168}
        fresh = dict(sorted(fresh.items(), key=lambda kv: kv[1], reverse=True)[:3])
        for k, v in fresh.items():
            f = _repo_facts(f"https://github.com/{k}")
            out.append(item(f"radar:{k}", "radar", k, f"https://github.com/{k}",
                            f.get("desc", ""), {"added": v, "facts": f}, label="GITHUB RADAR"))
        log.info("radar repo: базовая линия, свежих за неделю %d из %d", len(fresh), len(repos))
        return out

    new_repos = [k for k in repos if k not in snap.get("repos", {}) and is_posted(repos[k])]
    for k in new_repos[:6]:
        f = _repo_facts(f"https://github.com/{k}")
        out.append(item(f"radar:{k}", "radar", k, f"https://github.com/{k}",
                        f.get("desc", ""), {"added": repos[k], "facts": f}, label="GITHUB RADAR"))
    for k, ver in rels.items():
        old = (snap.get("releases") or {}).get(k)
        if old and old != ver:
            out.append(item(f"radarrel:{k}:{ver}", "radar_rel", f"{k} {ver}",
                            f"https://github.com/{k}/releases",
                            f"На GitHub отмечен новый релиз {k}: {ver}, "
                            f"предыдущий — {old}.",
                            {"old": old, "ver": ver}, label="GITHUB RADAR"))
    return out


def _radar_title(text: str) -> str:
    for line in text.splitlines():
        s = line.strip()
        if len(s) > 12 and not s.startswith(("http", "@", "#")):
            return s[:120]
    return clean(text, 100)


def _first_link(text: str) -> str:
    m = re.search(r"https://github\.com/[\w.\-]+/[\w.\-]+", text)
    return m.group(0).rstrip(".,)") if m else ""


# ─────────────────────────── оценка значимости ────────────────────────────

def score(it: dict, st: dict, cfg: dict) -> float:
    m = it["metrics"]
    s = 0.0
    hits = keyword_hits(it["title"] + " " + it["text"], cfg)
    s += 3 * hits
    if it["kind"] == "ntc":
        s += min(m.get("posts", 0) / 40, 10)
        s += min(m.get("views", 0) / 40000, 3)
        prev = st["items"].get(it["key"], {})
        growth = (m.get("posts", 0) or 0) - (prev.get("posts") or 0)
        if m.get("evergreen"):
            # вечные ветки («Сообщения о блокировках») не новость: нужен реальный прирост
            s -= 10
            s += min(growth / 20, 5)
        elif prev and growth > 0:
            s += min(growth / 15, 6)
        if not it["text"]:
            s -= 3
        created = epoch(m.get("created"))
        if created and ago_hours(created) < 96:
            s += 4   # свежая ветка важнее старой
        if ago_hours(epoch(m.get("last_posted"))) < 3:
            s += 2
    elif it["kind"] == "github":
        s += min(m.get("comments", 0) / 4, 6) + min(m.get("reactions", 0) / 4, 3)
        if m.get("burst"):
            s += 4 + min(m["burst"], 6)
    elif it["kind"] == "openwrt":
        s += min(m.get("posts", 0) / 8, 4) - 2   # форум широкий: штраф
    elif it["kind"] == "habr":
        s += 2
    elif it["kind"] == "ooni":
        s += 5
    elif it["kind"] == "ioda":
        s += 3
    elif it["kind"] == "radar_rel":
        s += 4
    elif it["kind"] == "radar":
        s += 6   # подборка владельца: свежий репозиторий — приоритет
        if "github.com" in it["text"]:
            s += 2
    return round(s, 1)


def is_repost(it: dict, prev: dict, cfg: dict) -> bool:
    if not prev:
        return False
    if prev.get("posted_at"):
        days = (NOW.timestamp() - epoch(prev["posted_at"])) / 86400
        if days < cfg["repost_min_days"]:
            return True
        growth = (it["metrics"].get("posts") or 0) - (prev.get("posts") or 0)
        return growth < cfg["repost_min_growth"]
    return False


# ────────────────────────────── сборка поста ──────────────────────────────

SOLUTION_RE = re.compile(
    r"(помог\w*|помогает|решение|вариант|совет\w*|работает с|достаточно|"
    r"нужно указать|попробуй\w*|--[a-z0-9][a-z0-9\-]{1,20}|\b[sS]plit\b|\bfake\b|"
    r"\bdisorder\b|\boob\b|\bmss\b|\bttl\b|\bautottl\b)", re.I)


def solutions(text: str, limit: int = 320) -> str:
    if not text:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", text)
    picked = [p.strip() for p in parts if SOLUTION_RE.search(p) and 30 < len(p) < 300]
    if not picked:
        return ""
    out = " ".join(picked[:3])
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0] + "…"
    return out


def _clean_title(t: str) -> str:
    """Убрать markdown-мусор и ведущие эмодзи из заголовка источника."""
    t = re.sub(r"[*_`#]{1,3}", "", t)
    t = re.sub(r"^[^\w(\[]+", "", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


CYR_RE = re.compile(r"[а-яё]", re.I)


def has_cyrillic(t: str) -> bool:
    """Заголовок на русском? Англоязычные тайтлы источников в канал не идут."""
    return bool(CYR_RE.search(t or ""))


def _strip_md(t: str) -> str:
    """Убрать markdown-разметку источника: заголовки, жирный, код, зачёркивание."""
    t = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", t)
    t = t.replace("`", "")
    t = re.sub(r"\*\*|__|~~", "", t)
    return t


def esc(t: str) -> str:
    return htmlmod.escape(t, quote=False)


def _facts_line(facts: dict, cfg: dict, with_desc: bool = True) -> str:
    if not facts:
        return ""
    bits = []
    if with_desc and facts.get("desc"):
        bits.append(esc(facts["desc"]))
    meta = []
    if facts.get("lang"):
        meta.append(esc(facts["lang"]))
    if facts.get("stars") is not None:
        meta.append(f"⭐ {facts['stars']}")
    if facts.get("pushed"):
        meta.append("обновлён " + _ago(epoch(facts["pushed"])))
    if facts.get("archived"):
        meta.append("архив")
    if facts.get("fork") and facts.get("parent"):
        meta.append("форк")
    if meta:
        bits.append("(" + ", ".join(meta) + ")")
    activity = []
    if facts.get("forks") is not None:
        activity.append(f"{facts['forks']} форков")
    if facts.get("issues") is not None:
        activity.append(f"{facts['issues']} открытых issues")
    if facts.get("license"):
        activity.append(esc(facts["license"]))
    if activity:
        bits.append("Активность: " + ", ".join(activity) + ".")
    return " ".join(bits)


def _readme_excerpt(full: str, limit: int = 420) -> str:
    """Первый осмысленный абзац README: без бейджей, заголовков и картинок."""
    try:
        d = fetch_json(f"https://api.github.com/repos/{full}/readme")
        url = d.get("download_url")
        if not url:
            return ""
        txt = http_text(url, timeout=20)
    except Exception:
        return ""
    lines = []
    for line in txt.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "!", "[!", "<", "|", "```")):
            continue
        low = s.lower()
        if re.match(r"^[\[\]()*_\-\s]+$", s):
            continue
        if any(x in low for x in ("buymeacoffee", "shields.io", "show your support",
                                  "give a star", "star if", "<img", "</a>", "badge",
                                  "таблица", "оглавление", "tested on", "tested devices")):
            continue
        s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
        s = re.sub(r"[*_`>]+", "", s).strip()
        if len(s) < 40:
            continue
        lines.append(s)
        if sum(len(x) for x in lines) > limit:
            break
    out = clean(" ".join(lines), limit)
    return "" if first_person(out) else out


def _radar_note(text: str) -> str:
    """Комментарий канала к ссылке: строки без ссылок, хештегов и заголовка."""
    lines = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith(("http", "#", "@")) or "github.com" in s:
            continue
        lines.append(s)
    note = clean(" ".join(lines), 220)
    return "" if first_person(note) else note


def compose(it: dict, cfg: dict) -> str:
    kind, m = it["kind"], it["metrics"]
    title = esc(_clean_title(it["title"]))
    text = _strip_md(it["text"] or "")
    sol = solutions((text + " " + (m.get("tail") or "")).strip(), 360)
    link = it["url"]
    host = domain(link)

    if kind == "ntc":
        head = f"<b>{title}</b>"
        body_n = _no_first_person(_body(text, 620))
        what = (f"На форуме NTC.party обсуждают: {esc(body_n)}" if body_n
                else "На форуме NTC.party идёт обсуждение — подробности в ветке.")
        src = (f"Ветка набрала {m.get('posts', 0)} сообщений и {m.get('views', 0)} просмотров, "
               f"последняя активность — {_ago(epoch(m.get('last_posted')))}.")
    elif kind == "openwrt":
        head = f"<b>{title}</b>"
        what = f"На форуме OpenWRT разбирают: {esc(_no_first_person(_body(text, 620)))}"
        src = f"В ветке {m.get('posts', 0)} сообщений."
    elif kind == "github":
        repo = m.get("repo", "")
        head = f"<b>{esc(_clean_title(_strip_problem_prefix(it['title'])))}</b>"
        if m.get("burst"):
            what = esc(text)
            src = (f"Трекер {repo}: за сутки {m['burst']} обращений по одной теме, "
                   f"{m.get('comments', 0)} комментариев суммарно.")
        else:
            body = re.sub(r"^\s*(всем\s+)?привет[!,.]?\s*|^\s*добрый\s+(день|вечер)[!,.]?\s*", "",
                          _no_first_person(_body(text, 620)), flags=re.I)
            what = f"В трекере {repo} обсуждают: {esc(body)}"
            src = (f"Issue набрал {m.get('comments', 0)} комментариев и "
                   f"{m.get('reactions', 0)} реакций.")
    elif kind == "habr":
        head = f"<b>{title}</b>"
        body = _no_first_person(_body(text, 620)) or "Автор разбирает, что видно в метаданных."
        what = esc(body)
        src = "Разбор на Хабре."
    elif kind == "ooni":
        head = f"<b>{title}</b>"
        what = esc(clean(text, 320))
        src = f"Измерения OONI по РФ, {m.get('asns', 0)} сетей."
    elif kind == "ioda":
        head = f"<b>{title}</b>"
        what = "Детектор аномалий фиксирует нарушение связности в российской сети."
        src = "Событие IODA."
    elif kind == "radar_rel":
        facts = _repo_facts(f"https://github.com/{m.get('ver') and it['title'].rsplit(' ', 1)[0]}")
        head = f"<b>{esc(it['title'])}</b>"
        what = (f"На GitHub вышел новый релиз: "
                f"<code>{esc(m.get('old') or '—')}</code> → <code>{esc(m.get('ver') or '')}</code>. "
                f"{_facts_line(facts, cfg)}")
        src = "Релиз на GitHub."
    else:  # radar — свежие репозитории
        repo = _first_link(text) or it["url"]
        facts = _repo_facts(repo) if repo else {}
        name = esc(facts.get("full") or repo.split("github.com/")[-1])
        facts_line = _facts_line(facts, cfg)
        head = f"<b>{esc(facts.get('full') or title)}</b>"
        note = _radar_note(text)
        if facts.get("fork"):
            parent = facts.get("parent") or "неизвестный репозиторий"
            if any(parent.lower() == r.lower() for r in cfg["owner_repos"]):
                what = (f"На GitHub обнаружился форк репозитория, который ведёт "
                        f"канал: <code>{esc(parent)}</code> → <code>{name}</code>. "
                        f"{facts_line}{(' ' + esc(note)) if note else ''}")
            else:
                what = (f"На GitHub появился форк <code>{esc(parent)}</code> — "
                        f"<code>{name}</code>. {facts_line}{(' ' + esc(note)) if note else ''}")
        else:
            readme = _readme_excerpt(facts.get("full", "")) if facts.get("full") else ""
            desc = esc(re.sub(r"^[^\w(]+", "", facts.get("desc") or "", flags=re.UNICODE))
            meta = _facts_line(facts, cfg, with_desc=False)
            what = (f"На GitHub появился новый инструмент: <code>{name}</code>"
                    f"{(' — ' + desc) if desc else ''}. "
                    f"{(' ' + esc(readme)) if readme else ((' ' + esc(note)) if note else '')}"
                    f"{(' ' + meta) if meta else ''}")
        src = "Свежий репозиторий на GitHub."

    parts = [head, "", what, "", f"<i>{src}</i>"]
    if sol:
        parts += ["", f"Что предлагают в обсуждениях: {esc(sol)}"]
    parts += ["", f'🔗 <a href="{esc(link)}">{esc(host or "источник")}</a>']
    post = "\n".join(parts)
    if len(post) > cfg["max_chars"]:
        post = _shrink(post, cfg["max_chars"])
    return post


def _strip_problem_prefix(t: str) -> str:
    return re.sub(r"^\s*\[(Проблема|Feature request|Bug|Question)\]\s*", "", t, flags=re.I)


def _ago(ts: float) -> str:
    if not ts:
        return "неизвестно"
    h = ago_hours(ts)
    if h < 1:
        return f"{int(h * 60)} мин назад"
    if h < 24:
        return f"{int(h)} ч назад"
    return f"{int(h / 24)} дн назад"


def _shrink(post: str, limit: int) -> str:
    lines = post.split("\n")
    while len("\n".join(lines)) > limit and len(lines) > 4:
        # режем самую длинную содержательную строку
        idx = max(range(len(lines)), key=lambda i: len(lines[i]) if 2 < i < len(lines) - 2 else 0)
        s = lines[idx]
        lines[idx] = _cut_clean(s, max(80, len(s) - 120)).rstrip("…") + "…"
    return "\n".join(lines)


_REPO_CACHE: dict[str, dict] = {}


def _repo_facts(repo_url: str) -> dict:
    """Данные о репозитории из GitHub API: описание, звёзды, язык, форк."""
    m = re.match(r"https://github\.com/([^/]+)/([^/#?]+)", repo_url)
    if not m:
        return {}
    full = f"{m.group(1)}/{m.group(2)}"
    if full in _REPO_CACHE:
        return _REPO_CACHE[full]
    facts: dict = {}
    try:
        d = fetch_json(f"https://api.github.com/repos/{full}")
        parent = d.get("parent") or {}
        facts = {
            "full": full,
            "desc": clean(d.get("description") or "", 180),
            "stars": d.get("stargazers_count"),
            "lang": d.get("language") or "",
            "pushed": d.get("pushed_at") or "",
            "fork": bool(d.get("fork")),
            "parent": parent.get("full_name") or "",
            "archived": bool(d.get("archived")),
            "topics": d.get("topics") or [],
            "forks": d.get("forks_count"),
            "issues": d.get("open_issues_count"),
            "license": ((d.get("license") or {}).get("spdx_id") or ""),
        }
    except Exception as e:
        log.debug("repo facts %s: %s", full, e)
    _REPO_CACHE[full] = facts
    return facts


# ─────────────────────────────── проверка поста ───────────────────────────

BAD_END = re.compile(r"(т\.\s?[еёкдп]|\b(и|а|но|или|что|как|при|для|к|о|об|от|до|за|на|"
                     r"по|со|в|с|у|из|без|над|под|через|между|это|также|только)|"
                     r"[,:;\-—(])$", re.I)


def validate_post(post: str, cfg: dict) -> list[str]:
    """Страж перед отправкой: лучше не опубликовать, чем выпустить обрубок
    с markdown-мусором. Возвращает список претензий (пусто = можно постить)."""
    errs: list[str] = []
    plain = htmlmod.unescape(TAG_RE.sub("", post))
    if "**" in post or "##" in post or "__" in plain:
        errs.append("markdown-мусор в тексте")
    for tag in ("b", "i", "code", "a"):
        if len(re.findall(rf"<{tag}\b", post)) != post.count(f"</{tag}>"):
            errs.append(f"незакрытый тег <{tag}>")
    if plain.count("(") != plain.count(")"):
        errs.append("не сходятся скобки")
    body_lines = [ln.strip() for ln in plain.splitlines()
                  if ln.strip() and not ln.strip().startswith("🔗")]
    for ln in body_lines:
        if BAD_END.search(ln):
            errs.append(f"обрыв на союзе/аббревиатуре: «…{ln[-40:]}»")
            break
    if any(ln.endswith("…") for ln in body_lines):
        errs.append("тело оборвано многоточием")
    if len(plain) < 220:
        errs.append(f"слишком короткий пост ({len(plain)} символов)")
    if "🔗 <a href=" not in post:
        errs.append("нет ссылки на источник")
    if "<b></b>" in post or "<code></code>" in post:
        errs.append("пустой заголовок/имя")
    if re.search(r"\b(я|мы)\b", plain):
        errs.append("первое лицо в тексте")
    return errs


# ─────────────────────────────── публикация ───────────────────────────────

def pick(cands: list[dict], st: dict, cfg: dict) -> dict | None:
    fresh = [c for c in cands if not is_repost(c, st["items"].get(c["key"], {}), cfg)]
    if not fresh:
        return None
    fresh.sort(key=lambda c: c["_score"], reverse=True)
    return fresh[0]


def daily_count(st: dict) -> int:
    day = NOW.strftime("%Y-%m-%d")
    d = st.get("daily") or {}
    return d.get("count", 0) if d.get("date") == day else 0


def bump_daily(st: dict) -> None:
    day = NOW.strftime("%Y-%m-%d")
    d = st.get("daily") or {}
    st["daily"] = {"date": day, "count": (d.get("count", 0) + 1) if d.get("date") == day else 1}


def can_post(st: dict, cfg: dict) -> tuple[bool, str]:
    if daily_count(st) >= cfg["max_per_day"]:
        return False, f"дневной лимит {cfg['max_per_day']} постов"
    last = st.get("last_post_at")
    if last:
        hours = (NOW.timestamp() - epoch(last)) / 3600
        if hours < cfg["min_gap_hours"]:
            return False, f"прошло {hours:.1f} ч из {cfg['min_gap_hours']}"
    return True, ""


def send(post: str, cfg: dict, token: str, channel: str) -> dict:
    return tg_api("sendMessage", {
        "chat_id": channel, "text": post, "parse_mode": "HTML",
        "disable_notification": False,
        "link_preview_options": {"is_disabled": False},
    }, token, timeout=30)


# ───────────────────────────────── main ───────────────────────────────────

def enrich(it: dict, cfg: dict) -> None:
    """Дотянуть содержание выбранного кандидата: первый пост темы и последние ответы,
    либо комментарии к issue. Только для одного кандидата за прогон."""
    try:
        if it["kind"] == "ntc":
            tid = it["key"].split(":")[1]
            posts_n = it["metrics"].get("posts") or 0
            path = f"https://ntc.party/t/{tid}/last.json" if posts_n > 30 else f"https://ntc.party/t/{tid}.json"
            d = fetch_json(path, proxy=cfg["proxy"], timeout=40)
            posts = (d.get("post_stream") or {}).get("posts") or []
            cooked = [clean(p.get("cooked")) for p in posts if p.get("cooked")]
            if cooked:
                it["metrics"]["first_post"] = cooked[0][:900]
                it["metrics"]["tail"] = " ".join(cooked[-6:])[:2000]
                if not it["text"] or posts_n > 30:
                    it["text"] = it["metrics"]["tail"][:900]
        elif it["kind"] == "github" and not it["metrics"].get("burst"):
            repo = it["metrics"]["repo"]
            num = it["key"].split("#")[-1]
            cs = fetch_json(f"https://api.github.com/repos/{repo}/issues/{num}/comments?per_page=10")
            if isinstance(cs, list):
                it["metrics"]["tail"] = " ".join(
                    clean(c.get("body")) for c in cs[-5:] if c.get("body"))[:2000]
    except Exception as e:
        log.info("enrich %s: %s", it["key"], e)


COLLECTORS = {
    "ntc": lambda c, s: collect_ntc(c),
    "openwrt": lambda c, s: collect_openwrt(c),
    "github": lambda c, s: collect_github(c),
    "habr": lambda c, s: collect_habr(c),
    "ooni": lambda c, s: collect_ooni(c),
    "ioda": lambda c, s: collect_ioda(c),
}


def run(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="только показать пост")
    ap.add_argument("--post", action="store_true", help="опубликовать в канал")
    ap.add_argument("--source", default=None, help="только один источник")
    ap.add_argument("--all", action="store_true", help="показать все кандидаты с баллами")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()])

    cfg = load_cfg()
    st = load_state()
    names = [a.source] if a.source else list(COLLECTORS)

    cands: list[dict] = []
    for name in names:
        try:
            got = COLLECTORS[name](cfg, st)
        except Exception as e:
            log.warning("источник %s упал: %s", name, e)
            continue
        log.info("%s: %d кандидатов", name, len(got))
        cands += got

    # отсев уже виденного и мусора; англоязычные заголовки не публикуем вовсе
    # (07.12.2026: тайтлы GitHub-issues уходили в канал как есть — «Deadlock between…»)
    cands = [c for c in cands if keyword_hits(c["title"] + " " + c["text"], cfg) >= 1
             and not is_noise(c["title"], cfg) and has_cyrillic(c["title"])]

    def usable(c: dict) -> bool:
        m = c["metrics"]
        if c["kind"] == "ntc" and m.get("evergreen"):
            prev = st["items"].get(c["key"], {})
            growth = (m.get("posts") or 0) - (prev.get("posts") or 0)
            return growth >= cfg["evergreen_min_growth"]
        return True
    cands = [c for c in cands if usable(c)]
    for c in cands:
        c["_score"] = score(c, st, cfg)
    cands.sort(key=lambda c: c["_score"], reverse=True)

    # отметка «видели» — чтобы не приходил второй раз даже если не опубликован
    for c in cands:
        e = st["items"].setdefault(c["key"], {"first_seen": NOW.isoformat(timespec="minutes")})
        e["last_seen"] = NOW.isoformat(timespec="minutes")
        e["posts"] = c["metrics"].get("posts") or e.get("posts") or 0
        e["score"] = c["_score"]

    if a.all:
        print("\n=== кандидаты ===")
        for c in cands[:25]:
            print(f"{c['_score']:5}  {c['kind']:8} {c['title'][:70]} | {c['url']}")
        print()

    chosen = pick(cands, st, cfg)
    if not chosen or chosen["_score"] < cfg["min_score"]:
        log.info("публиковать нечего (лучший score %s < %s)", chosen and chosen["_score"], cfg["min_score"])
        save_state(st)
        return 0

    enrich(chosen, cfg)
    post = compose(chosen, cfg)
    problems = validate_post(post, cfg)
    print("\n--- пост ---")
    print(post)
    for pr in problems:
        print(f"  ✗ {pr}")
    print(f"--- {len(post)} символов, кандидат {chosen['key']} (score {chosen['_score']}) ---\n")
    if problems:
        log.error("пост НЕ отправлен, претензии: %s", "; ".join(problems))
        if a.post:
            save_state(st)
            return 3

    if not a.post:
        log.info("dry-run: не отправлено")
        save_state(st)
        return 0

    ok, why = can_post(st, cfg)
    if not ok:
        log.info("пауза: %s", why)
        save_state(st)
        return 0

    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    channel = os.getenv("CHANNEL_ID") or cfg["channel"]
    if not token:
        log.error("нет TELEGRAM_BOT_TOKEN")
        save_state(st)
        return 2
    try:
        res = send(post, cfg, token, channel)
    except Exception as e:
        log.error("отправка не удалась: %s", e)
        save_state(st)
        return 2
    if not res.get("ok"):
        log.error("telegram: %s", res.get("description"))
        save_state(st)
        return 2
    msg_id = (res.get("result") or {}).get("message_id")
    log.info("опубликовано, message_id=%s", msg_id)
    st["items"][chosen["key"]]["posted_at"] = NOW.isoformat(timespec="minutes")
    st["items"][chosen["key"]]["posted_msg_id"] = msg_id
    st["last_post_at"] = NOW.isoformat(timespec="minutes")
    bump_daily(st)
    prune(st, cfg)
    save_state(st)
    return 0


def prune(st: dict, cfg: dict) -> None:
    cut = NOW.timestamp() - cfg["state_keep_days"] * 86400
    for k in [k for k, v in st["items"].items()
              if epoch(v.get("last_seen")) and epoch(v["last_seen"]) < cut]:
        del st["items"][k]


if __name__ == "__main__":
    sys.exit(run())

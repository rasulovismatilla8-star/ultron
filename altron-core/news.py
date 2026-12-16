"""Лента новостей для главной панели: футбол, Узбекистан, программирование.

Только бесплатные RSS-ленты, без ключей. Кеш на 10 минут — панель сама обновляется, новые новости подсвечиваются.
Ссылки открываются только из этой ленты (страницы новостей не могут ничего «приказать» Ультрону).
"""
from __future__ import annotations

import asyncio
import email.utils
import html
import logging
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET

import httpx

log = logging.getLogger("altron.news")

CATS = {
    "football": {"name": "Футбол", "color": "#38f0b0"},
    "uz": {"name": "Узбекистан", "color": "#1eb5ea"},
    "code": {"name": "Программирование", "color": "#ffc24a"},
}


def _gnews(q: str) -> str:
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q, "hl": "ru", "gl": "RU", "ceid": "RU:ru"})


FEEDS = [
    ("football", "Чемпионат", "https://www.championat.com/rss/news/football/"),
    ("uz", "Kun.uz", "https://kun.uz/ru/news/rss"),
    ("uz", "Газета.uz", "https://www.gazeta.uz/ru/rss/"),
    ("code", "Хабр", "https://habr.com/ru/rss/hubs/programming/articles/?fl=ru"),
]
SPAM_RE = re.compile(r"прогноз|ставк|коэффициент|букмекер|бонус за|промокод|казино", re.I)

_cache = {"ts": 0.0, "items": [], "seen": set()}
_lock = asyncio.Lock()
TTL = 600


def _text(el, tag: str) -> str:
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


def _parse(cat: str, source: str, xml: str) -> list[dict]:
    out = []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return out
    for it in root.iter("item"):
        title = html.unescape(re.sub(r"<[^>]+>", "", _text(it, "title"))).replace("\xa0", " ").strip()
        link = _text(it, "link")
        if not title or not link.startswith("http"):
            continue
        src = source
        s = it.find("source")
        if s is not None and s.text:                       # у Google Новостей настоящий источник — в <source>
            src = s.text.strip()
            title = re.sub(r"\s+-\s+" + re.escape(src) + r"$", "", title)
        try:
            ts = email.utils.parsedate_to_datetime(_text(it, "pubDate")).timestamp()
        except Exception:
            ts = time.time()
        if SPAM_RE.search(title):
            continue
        c = cat
        out.append({"title": title, "url": link, "source": src, "ts": ts, "cat": c})
    return out


async def _fetch(c: httpx.AsyncClient, cat: str, source: str, url: str) -> list[dict]:
    try:
        r = await c.get(url)
        if r.status_code != 200:
            log.info("news %s: %s", source, r.status_code)
            return []
        return _parse(cat, source, r.text)
    except Exception as e:
        log.info("news %s failed: %s", source, e)
        return []


def _norm(t: str) -> str:
    return re.sub(r"[^\w]+", " ", t.lower()).strip()[:70]


async def refresh(force: bool = False) -> list[dict]:
    async with _lock:
        if not force and _cache["items"] and time.time() - _cache["ts"] < TTL:
            return _cache["items"]
        async with httpx.AsyncClient(timeout=15, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ULTRON"}) as c:
            parts = await asyncio.gather(*[_fetch(c, *f) for f in FEEDS])
        items, seen = [], set()
        for it in sorted((x for p in parts for x in p), key=lambda x: -x["ts"]):
            k = _norm(it["title"])
            if k in seen:
                continue
            seen.add(k)
            it["new"] = bool(_cache["seen"]) and it["url"] not in _cache["seen"]
            items.append(it)
        if items:                                           # сеть пропала — оставляем прошлую ленту
            _cache["seen"] = {x["url"] for x in items}
            _cache.update(ts=time.time(), items=items)
        return _cache["items"]


async def feed(cat: str = "all", limit: int = 60) -> dict:
    items = await refresh()
    week = time.time() - 7 * 86400
    items = [x for x in items if x["ts"] > week] or items
    if cat in CATS:
        sel = [x for x in items if x["cat"] == cat][:limit]
    else:
        # «Все»: понемногу из каждой ленты, вперемешку по времени
        rest = items
        quota = {"football": 18, "uz": 16, "code": 10}
        picked = []
        for x in rest:
            if quota.get(x["cat"], 0) > 0:
                quota[x["cat"]] -= 1
                picked.append(x)
        sel = sorted(picked, key=lambda x: -x["ts"])
        sel = sel[:limit]
    return {"items": sel, "cats": CATS, "updated": _cache["ts"],
            "counts": {k: sum(1 for x in items if x["cat"] == k) for k in CATS}}


def known_url(url: str) -> bool:
    return any(x["url"] == url for x in _cache["items"])


# ---------------------------------------------------------------- голосом: «какие новости в футболе»

ASK_RE = re.compile(r"(новост\w*|что нового|что слышно)\b.{0,40}?(футбол\w*|узбекистан\w*|"
                    r"ташкент\w*|программирован\w*|айти|it\b|разработ\w*)|"
                    r"(футбол\w*)\W+(новост\w*|что нового)", re.I)


def wants(text: str) -> str | None:
    m = ASK_RE.search(text or "")
    if not m:
        return None
    t = m.group(0).lower()
    if "футбол" in t:
        return "football"
    if re.search(r"узбекистан|ташкент", t):
        return "uz"
    return "code"


async def say(cat: str, n: int = 4) -> str:
    d = await feed(cat, n)
    if not d["items"]:
        return "[concern] Ленту новостей сейчас загрузить не получилось — нет связи с источниками."
    intro = {"football": "[calm] Что в футболе.",
             "uz": "[calm] Новости Узбекистана.", "code": "[curious] Что нового в программировании."}[cat]
    heads = " ".join(f"{x['title'].rstrip('.')}." for x in d["items"][:n])
    return f"{intro} {heads} Остальное — в ленте на главной панели."


async def headlines(cat: str, n: int = 2) -> list[str]:
    try:
        return [x["title"] for x in (await feed(cat, n))["items"][:n]]
    except Exception:
        return []

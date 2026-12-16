"""Поиск в интернете силами самого ALTRON (без открытия твоего браузера).

1. Ищет запрос в DuckDuckGo (запасной вариант — Bing).
2. Сам скачивает 3 лучших страницы в фоне и вытаскивает из них текст.
3. Отдаёт текст нейросети — она отвечает коротко и называет источники.
"""
import asyncio
import html
import logging
import re
import urllib.parse

import httpx

log = logging.getLogger("altron.web")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/130.0 Safari/537.36", "Accept-Language": "ru,en;q=0.8"}

# ---------------------------------------------------------------- когда искать

_SEARCH_VERB = re.compile(
    r"^(?:а\s+)?(?:найди|поищи|погугли|загугли|узнай|посмотри|проверь|разузнай)(?:\s+мне)?"
    r"(?:\s+(?:в интернете|в сети|в гугле|онлайн))?\s+(?:информацию\s+)?(?:о|об|про)?\s*(.+)", re.I)
_EN_VERB = re.compile(r"^(?:please\s+)?(?:search(?: the web| online)?(?: for)?|google|look up|find(?: online)?)\s+(.+)", re.I)
_ONLINE = re.compile(r"\b(в интернете|в сети|онлайн|online|on the internet)\b", re.I)
_FRESH = re.compile(
    r"(новост|последн\w* событ|что нового в|что случилось|погод|курс\s+(доллар|евро|юан|рубл|биткоин|валют)|"
    r"сколько стоит|цена на|цены на|кто выиграл|счёт матча|счет матча|результат\w* матча|расписание|"
    r"сегодня\s+(в мире|в новостях)|когда выйдет|вышел ли|\b202[4-9]\b|"
    r"матч|сч[её]т\b|турнир|чемпионат|\bлиг[аеиу]\b|кто играет|кто победил|кто выиграл|"
    r"\b(сейчас|сегодня|вчера|завтра|недавно|на днях|в этом году|актуальн\w*)\b|"
    r"\b(курс|котировк\w*|акци[ия]|биткоин\w*|bitcoin|крипт\w*)\b|сколько градусов|прогноз|"
    r"\bnews\b|weather|exchange rate|price of|who won|latest|score|today|tonight|yesterday)", re.I)
# «сейчас/сегодня» без вопроса о мире не требуют поиска: «сколько сейчас времени», «какой сегодня день»
_LOCAL = re.compile(r"(который час|сколько (сейчас )?времени|какое (сегодня )?число|какой (сегодня )?день|"
                    r"какая (сегодня )?дата|what time|what day|today's date|напомни|таймер)", re.I)


def query_from(text: str):
    """Возвращает поисковый запрос, если фраза требует интернета, иначе None."""
    t = text.strip().rstrip("?.!")
    if re.search(r"(на|в)\s+ютубе|youtube|в браузере|in (the )?browser", t, re.I):
        return None
    m = _SEARCH_VERB.match(t) or _EN_VERB.match(t)
    if m:
        return _ONLINE.sub("", m.group(1)).strip(" ,.")
    if _LOCAL.search(t):
        return None
    if _ONLINE.search(t) or _FRESH.search(t):
        return _ONLINE.sub("", t).strip(" ,.")
    return None


# ---------------------------------------------------------------- поиск

def _clean(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(re.sub(r"\s+", " ", s)).strip()


async def _ddg(c: httpx.AsyncClient, q: str) -> list:
    r = await c.post("https://html.duckduckgo.com/html/", data={"q": q, "kl": "ru-ru"})
    out = []
    for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=class="result__a"|$)',
                         r.text, re.S):
        href, title, rest = m.group(1), _clean(m.group(2)), m.group(3)
        if "uddg=" in href:
            href = urllib.parse.unquote(re.search(r"uddg=([^&]+)", href).group(1))
        if href.startswith("//"):
            href = "https:" + href
        if "duckduckgo.com/y.js" in href or not href.startswith("http"):
            continue  # реклама
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', rest, re.S)
        out.append({"title": title, "url": href, "snippet": _clean(sn.group(1)) if sn else ""})
    return [x for x in out if relevant(q, x)]


def _bing_real_url(href: str) -> str:
    """Bing отдаёт ссылки через переадресацию …/ck/a?…&u=a1<base64>; достаём настоящий адрес."""
    import base64
    href = html.unescape(href)
    m = re.search(r"[?&]u=a1([^&]+)", href)
    if m:
        code = m.group(1)
        try:
            return base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)).decode("utf-8", "ignore")
        except Exception:
            pass
    return href


async def _bing(c: httpx.AsyncClient, q: str) -> list:
    # Bing иногда отдаёт пустую страницу на один вариант параметров — пробуем несколько
    best = []
    for params in ({"setlang": "ru", "mkt": "ru-RU"}, {"mkt": "ru-RU"}, {"setlang": "ru"}, {"form": "QBLH"}):
        try:
            res = await _bing_once(c, q, params)
        except Exception as e:
            log.info("bing %s failed: %s", params, e)
            res = []
        good = [x for x in res if relevant(q, x)]
        if len(good) >= 2:
            return good
        best = best or good
    return best


# сайты, которые Bing подсовывает «заглушкой», когда считает запрос роботом
JUNK = ("chatgpt.com", "zhihu.com", "support.google.com", "support.microsoft.com", "play.google.com",
        "telegram.org", "instagram.com", "web.telegram.org", "apps.apple.com")


def relevant(q: str, item: dict) -> bool:
    """Есть ли в заголовке/описании хоть одно значимое слово запроса (сравниваем по началу слова)."""
    if any(j in item.get("url", "") for j in JUNK):
        return False
    words = [w[:5] for w in re.findall(r"[а-яёa-z0-9]{4,}", q.lower())
             if w not in ("какой", "какая", "какие", "последние", "сегодня", "сейчас", "новости", "about", "what")]
    if not words:
        return True
    hay = (item.get("title", "") + " " + item.get("snippet", "") + " " + item.get("url", "")).lower()
    return any(w in hay for w in words)


async def _bing_once(c: httpx.AsyncClient, q: str, params: dict) -> list:
    r = await c.get("https://www.bing.com/search", params={"q": q, **params})
    out = []
    # класс бывает «b_algo» или «b_algo b_vtl…» — узнаём оба варианта
    for block in re.split(r'<li class="b_algo[^"]*"', r.text)[1:]:
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not m:
            continue
        url = _bing_real_url(m.group(1))
        if not url.startswith("http"):
            continue
        sn = re.search(r'class="b_caption"[^>]*>.*?<p[^>]*>(.*?)</p>', block, re.S) or \
            re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        out.append({"title": _clean(m.group(2)), "url": url, "snippet": _clean(sn.group(1)) if sn else ""})
    return out


WMO = {0: "ясно", 1: "в основном ясно", 2: "переменная облачность", 3: "пасмурно", 45: "туман", 48: "туман с изморозью",
       51: "слабая морось", 53: "морось", 55: "сильная морось", 61: "небольшой дождь", 63: "дождь", 65: "сильный дождь",
       66: "ледяной дождь", 67: "сильный ледяной дождь", 71: "небольшой снег", 73: "снег", 75: "сильный снег",
       77: "снежная крупа", 80: "ливень", 81: "сильный ливень", 82: "очень сильный ливень", 85: "снегопад",
       86: "сильный снегопад", 95: "гроза", 96: "гроза с градом", 99: "сильная гроза с градом"}
_WEATHER_STOP = set("погода погоду погоды погодой какая какой какую скажи подскажи расскажи узнай найди покажи сейчас "
                    "сегодня завтра послезавтра там будет прямо через интернет на в во по мне пожалуйста а и ну the "
                    "weather what is in for today tomorrow".split())
_geo_cache: dict = {}


def _city_variants(word: str) -> list:
    """«наташкент» → «ташкент»; «ташкенте» → «ташкент»; «москве» → «москва»."""
    w = word.lower().strip(" ,.!?-")
    out = [w]
    for pre in ("на", "во", "в"):
        if w.startswith(pre) and len(w) > len(pre) + 3:
            out.append(w[len(pre):])
    more = []
    for v in out:
        for end, rep in (("е", ""), ("е", "а"), ("у", ""), ("у", "а"), ("и", "ь"), ("и", "а"), ("ом", ""), ("ой", "а"),
                         ("ске", "ск"), ("ие", "ия"), ("ии", "ия"), ("ах", "ы")):
            if v.endswith(end) and len(v) > len(end) + 2:
                more.append(v[: -len(end)] + rep)
    return list(dict.fromkeys(out + more))


async def _geocode(c: httpx.AsyncClient, name: str):
    if name in _geo_cache:
        return _geo_cache[name]
    try:
        r = await c.get("https://geocoding-api.open-meteo.com/v1/search",
                        params={"name": name, "count": 1, "language": "ru"}, timeout=8)
        res = (r.json().get("results") or [None])[0]
    except Exception as e:
        log.info("geocode failed: %s", e)
        return None
    _geo_cache[name] = res
    return res


async def weather(c: httpx.AsyncClient, q: str):
    """Погода из Open-Meteo (без ключей). Понимает «погода в Ташкенте», «погоду наташкент», «скажи погоду»
    (без города — HOME_CITY из настроек, по умолчанию Ташкент). Запасной источник — wttr.in."""
    if not re.search(r"погод|weather|температур|градус", q, re.I):
        return None
    import config
    words = [w for w in re.findall(r"[\w-]+", q.lower()) if w not in _WEATHER_STOP and not w.isdigit()]
    place, fuzzy = None, None
    for w in words:
        for v in _city_variants(w):
            g = await _geocode(c, v)
            if not g:
                continue
            if g.get("name", "").lower().replace("ё", "е") == v.replace("ё", "е"):
                place = g          # точное совпадение названия — берём сразу
                break
            fuzzy = fuzzy or g     # похожее («Москверо» вместо «Москва») — только если точного нет
        if place:
            break
    place = place or fuzzy
    if not place:
        home = config.get("HOME_CITY") or "Ташкент"
        place = await _geocode(c, home)
    if not place:
        return None
    name = place.get("name", "")
    try:
        r = await c.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto", "forecast_days": 3,
            "wind_speed_unit": "ms",
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max"}, timeout=8)
        d = r.json()
        cur, day = d["current"], d["daily"]
    except Exception as e:
        log.info("open-meteo failed: %s", e)
        return None
    days = []
    for i, label in enumerate(("сегодня", "завтра", "послезавтра")):
        try:
            days.append(f"{label}: от {round(day['temperature_2m_min'][i])} до {round(day['temperature_2m_max'][i])} °C, "
                        f"{WMO.get(day['weather_code'][i], '')}, вероятность осадков {day['precipitation_probability_max'][i]}%")
        except Exception:
            pass
    text = (f"Погода в городе {name} ({place.get('country', '')}) сейчас: {WMO.get(cur['weather_code'], '')}, "
            f"{round(cur['temperature_2m'])} °C, ощущается как {round(cur['apparent_temperature'])} °C, "
            f"влажность {cur['relative_humidity_2m']}%, ветер {cur['wind_speed_10m']} м/с. Прогноз: " + "; ".join(days))
    return {"title": f"Погода: {name}", "url": "https://open-meteo.com", "snippet": text, "text": text}


CURRENCIES = {
    "доллар": "USD", "бакс": "USD", "usd": "USD", "евро": "EUR", "eur": "EUR", "рубл": "RUB", "rub": "RUB",
    "сум": "UZS", "сом": "KGS", "тенге": "KZT", "юан": "CNY", "фунт": "GBP", "лир": "TRY", "иен": "JPY",
    "гривн": "UAH", "дирхам": "AED", "биткоин": "BTC", "bitcoin": "BTC", "вон": "KRW", "франк": "CHF",
}


def _cur_codes(q: str) -> list:
    found = []
    for m in re.finditer(r"[а-яёa-z]+", q.lower()):
        w = m.group(0)
        for k, code in CURRENCIES.items():
            if w.startswith(k) and code not in found:
                found.append(code)
    return found


async def currency(c: httpx.AsyncClient, q: str):
    """Курс валют из открытого сервиса exchangerate-api (без ключа, обновляется раз в сутки)."""
    if not re.search(r"(курс|сколько стоит|почём|почем|в рубл|в сум|exchange rate|convert)", q, re.I):
        return None
    codes = _cur_codes(q)
    if not codes:
        return None
    base = codes[0]
    target = codes[1] if len(codes) > 1 else ("UZS" if base != "UZS" else "USD")
    if base == "BTC":
        return None  # криптовалюты — через обычный поиск
    try:
        d = (await c.get(f"https://open.er-api.com/v6/latest/{base}", timeout=8)).json()
        rate = d["rates"][target]
    except Exception as e:
        log.info("currency api failed: %s", e)
        return None
    upd = d.get("time_last_update_utc", "")[:16]
    text = f"Курс: 1 {base} = {rate:,.2f} {target} (данные ExchangeRate-API, обновлено {upd} UTC)".replace(",", " ")
    return {"title": f"Курс {base}/{target}", "url": "https://www.exchangerate-api.com", "snippet": text, "text": text}


async def _wiki_api(c: httpx.AsyncClient, q: str) -> list:
    """Онлайн-поиск по Википедии через её открытое API (не блокирует программы, всегда свежая)."""
    lang = "en" if re.search(r"[a-z]", q) and not re.search(r"[а-яё]", q, re.I) else "ru"
    r = await c.get(f"https://{lang}.wikipedia.org/w/api.php",
                    params={"action": "query", "list": "search", "srsearch": q, "format": "json", "srlimit": 4})
    out = []
    for it in r.json().get("query", {}).get("search", []):
        title = it["title"]
        out.append({"title": title, "url": f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_")),
                    "snippet": _clean(it.get("snippet", ""))})
    return out


NEWSY = re.compile(r"(новост|матч|сч[её]т|кто (выиграл|победил)|победил|турнир|чемпионат|лиг[аеиу]\b|событи|"
                   r"сегодня|вчера|на днях|последн|произош|случил|заявил|выбор|news|score|match|won|today|yesterday)", re.I)


async def _news_rss(c: httpx.AsyncClient, q: str) -> list:
    """Свежие новости: Bing News RSS (с настоящими ссылками) + Google News RSS. Не блокируют программы."""
    out = []
    try:
        r = await c.get("https://www.bing.com/news/search", params={"q": q, "format": "rss", "setlang": "ru"})
        for it in re.findall(r"<item>(.*?)</item>", r.text, re.S)[:6]:
            title = _clean(re.search(r"<title>(.*?)</title>", it, re.S).group(1))
            link = html.unescape(re.search(r"<link>(.*?)</link>", it, re.S).group(1))
            m = re.search(r"[?&]url=([^&]+)", link)
            link = urllib.parse.unquote(m.group(1)) if m else link
            desc = re.search(r"<description>(.*?)</description>", it, re.S)
            date = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
            out.append({"title": title, "url": link, "snippet": (date.group(1) + ". " if date else "") +
                        _clean(html.unescape(desc.group(1))) if desc else ""})
    except Exception as e:
        log.info("bing news failed: %s", e)
    try:
        r = await c.get("https://news.google.com/rss/search", params={"q": q, "hl": "ru", "gl": "RU", "ceid": "RU:ru"})
        for title, date in re.findall(r"<item>.*?<title>(.*?)</title>.*?<pubDate>(.*?)</pubDate>", r.text, re.S)[:6]:
            t = _clean(html.unescape(title))
            src = t.rsplit(" - ", 1)[-1] if " - " in t else "Google News"
            # у ссылок Google News нет текста статьи (нужен JS) — даём заголовок и дату как готовый текст
            out.append({"title": t, "url": "https://news.google.com/" + urllib.parse.quote(src),
                        "snippet": f"{date}. {t}", "text": f"{date}. {t}"})
    except Exception as e:
        log.info("google news failed: %s", e)
    return out


_DROP_RE = re.compile(r"<(script|style|noscript|svg|nav|footer|header|form|iframe)\b.*?</\1>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


async def _fetch(c: httpx.AsyncClient, url: str, limit: int = 2500) -> str:
    """Скачивает страницу и вытаскивает из неё основной текст. При любой ошибке — пустая строка."""
    try:
        r = await c.get(url, timeout=6)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
            return ""
        page = r.text[:600_000]
        m = re.search(r"<(article|main)\b.*?</\1>", page, re.S | re.I)   # статья — если размечена
        page = m.group(0) if m and len(m.group(0)) > 1500 else page
        text = html.unescape(_TAG_RE.sub(" ", _DROP_RE.sub(" ", page)))
        lines = [ln.strip() for ln in re.split(r"\s*\n\s*", text) if len(ln.strip()) > 40]
        return re.sub(r"\s+", " ", " ".join(lines))[:limit]
    except Exception as e:
        log.info("fetch %s failed: %s", url, e)
        return ""


async def search(q: str, pages=3) -> list:
    """Список результатов [{title, url, snippet, text}] — text заполнен у первых страниц.
    Порядок: погода (wttr.in) → новости (RSS) для свежих событий → Bing (с повтором) → DuckDuckGo → новости RSS."""
    async with httpx.AsyncClient(headers=UA, timeout=10, follow_redirects=True, cookies=_COOKIES) as c:
        results = []
        w = await weather(c, q) or await currency(c, q)
        if w:
            log.info("web search %r: точный источник %s", q, w["title"])
            return [w]   # погода/курс из точного источника — дальше искать не нужно
        engines = [_bing, _bing, _ddg, _news_rss]
        if NEWSY.search(q) and not w:
            engines = [_news_rss, _bing, _ddg]
        found = []
        for engine in engines:  # Bing дважды: «пустая» страница у него бывает временно
            try:
                found = await engine(c, q)
            except Exception as e:
                log.warning("%s failed: %s", engine.__name__, e)
                found = []
            if found:
                log.info("results from %s", engine.__name__)
                break
            await asyncio.sleep(0.6)
        results += [r for r in found if r["url"] not in {x["url"] for x in results}]
        results = results[:8]
        need = [r for r in results[:pages] if not r.get("text")]
        texts = await asyncio.gather(*[_fetch(c, r["url"]) for r in need])
        for r, t in zip(need, texts):
            r["text"] = t or r.get("snippet", "")
        log.info("web search %r: %d results", q, len(results))
        return results


async def internet_ok() -> bool:
    """Есть ли вообще связь с интернетом (для честного сообщения об ошибке)."""
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            await c.get("https://www.msftconnecttest.com/connecttest.txt")
        return True
    except Exception:
        return False


_COOKIES = httpx.Cookies()   # общие куки — поисковики реже считают ALTRON роботом


def site_name(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def build_context(results: list) -> str:
    parts = []
    for i, r in enumerate(results, 1):
        body = r.get("text") or r.get("snippet", "")
        parts.append(f"[{i}] {r['title']} ({site_name(r['url'])})\n{r.get('snippet', '')}\n{body}")
    return "\n\n".join(parts)

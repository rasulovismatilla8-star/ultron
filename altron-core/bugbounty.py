"""Помощник по багбаунти: наставник по легальному поиску уязвимостей, помощник по отчётам и журнал находок.

Багбаунти — это ЛЕГАЛЬНЫЙ поиск дыр в защите: компании (в т.ч. Telegram и Meta/Instagram) сами приглашают
исследователей искать уязвимости в их системах и платят за находки. Правило одно и железное: тестируешь
только то, что прямо разрешено правилами программы (scope), и только свои аккаунты как подопытных. Взлом чужих
аккаунтов, подбор паролей к живым людям, фишинг — это не багбаунти, а преступление; с этим Ультрон не помогает.

Голосом/в чате:
- «включи помощника по багбаунти», «режим багбаунти» — наставник ведёт тебя по шагам (TTL 40 мин);
- «с чего начать в багбаунти», «какие есть программы», «scope у Telegram» — ответ по делу;
- «объясни SSRF / IDOR / XSS», «как тестировать …» — обучение методике (только легально);
- «составь отчёт», «оформи баг» — структурированный отчёт по шаблону;
- «запиши находку …», «мои находки», «покажи журнал» — журнал находок (локально, на твоём ПК).
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

import config

log = logging.getLogger("altron.bugbounty")

_mode = {"on": False, "ts": 0.0}
MODE_TTL = 40 * 60
STORE = config.DATA / "bugbounty.json"

# ---------------------------------------------------------------- официальные программы
PROGRAMS = [
    {"key": "telegram", "name": "Telegram", "url": "https://core.telegram.org/bug-bounty",
     "pay": "от $100 до $100000+ за критические",
     "scope": "приложения и протокол Telegram, шифрование MTProto, боты и Web Apps. Тестируй ТОЛЬКО свои "
              "аккаунты и свои боты. Заходить в чужие переписки нельзя — это не баг, а преступление."},
    {"key": "meta", "name": "Meta (Instagram, Facebook, WhatsApp)", "url": "https://bugbounty.meta.com",
     "pay": "от $500, за серьёзные — десятки тысяч $",
     "scope": "продукты Meta, включая Instagram. Только свои тестовые аккаунты. Доступ к данным других "
              "пользователей запрещён; если наткнулся — сразу остановись и опиши в отчёте, не углубляйся."},
    {"key": "google", "name": "Google / Android", "url": "https://bughunters.google.com",
     "pay": "от $100 до $1000000 за цепочки на Android",
     "scope": "сервисы Google, Chrome, Android. Большая и дружелюбная к новичкам программа."},
    {"key": "hackerone", "name": "HackerOne (площадка)", "url": "https://hackerone.com/opportunities/all",
     "pay": "зависит от программы",
     "scope": "сотни программ в одном месте. Фильтруй по «VDP» и «beginner-friendly», читай scope каждой."},
    {"key": "bugcrowd", "name": "Bugcrowd (площадка)", "url": "https://bugcrowd.com/programs",
     "pay": "зависит от программы", "scope": "вторая крупная площадка, много публичных программ."},
    {"key": "intigriti", "name": "Intigriti (площадка, Европа)", "url": "https://app.intigriti.com/programs",
     "pay": "зависит от программы", "scope": "европейская площадка, удобна для старта."},
]
PROG = {p["key"]: p for p in PROGRAMS}

# тренировочные полигоны — тут можно легально «ломать» специально уязвимые системы
LABS = [
    ("PortSwigger Web Security Academy", "https://portswigger.net/web-security", "бесплатно, лучший старт по вебу"),
    ("TryHackMe", "https://tryhackme.com", "пошаговые комнаты для новичков"),
    ("Hack The Box", "https://www.hackthebox.com", "машины и задания посложнее"),
    ("OWASP Juice Shop", "https://owasp.org/www-project-juice-shop/", "уязвимый сайт, ставится локально"),
    ("PentesterLab", "https://pentesterlab.com", "разбор типовых уязвимостей"),
]

# классы уязвимостей, с которых начинают (OWASP) — коротко, чтобы наставник опирался
VULN = {
    "idor": "IDOR / Broken Access Control — доступ к чужому объекту сменой id (?id=123 → 124). Тестируй на СВОИХ "
            "двух аккаунтах: видно ли из первого то, что принадлежит второму.",
    "xss": "XSS — внедрение своего JavaScript в страницу. Reflected, Stored, DOM. Проверяется безопасной "
           "«меткой» вроде alert(document.domain), без вреда.",
    "ssrf": "SSRF — заставить сервер сходить по твоему адресу (например на внутренний 169.254.169.254).",
    "sqli": "SQL-инъекция — подмешать SQL во ввод. Сейчас реже, но критична.",
    "csrf": "CSRF — выполнить действие от лица жертвы через её сессию.",
    "auth": "Слабая аутентификация — отсутствие лимита попыток, предсказуемые токены сброса, обход 2FA.",
    "ssti": "SSTI — инъекция в шаблонизатор сервера ({{7*7}} → 49).",
    "subdomain": "Subdomain takeover — заброшенный поддомен, указывающий на свободный сервис.",
}

MENTOR_RULES = """ТЫ — НАСТАВНИК ПО БАГБАУНТИ И ЭТИЧНОМУ ХАКИНГУ. Говоришь с собеседником как опытный ментор:
по делу, с азартом, простыми словами, на «ты», голосом (без markdown, таблиц и длинных списков).

ЖЕЛЕЗНОЕ ПРАВИЛО (повторяй, когда уместно, но без занудства): тестировать можно ТОЛЬКО то, что явно разрешено —
свои собственные системы и аккаунты, либо цели в рамках официальной программы багбаунти/VDP, строго по её
scope. Доступ к чужим аккаунтам и данным живых людей, подбор паролей (brute-force, credential stuffing),
фишинг, перехват чужих SMS/кодов, DDoS — это НЕ багбаунти, а преступление. Если собеседник просит помочь
взломать чужой аккаунт, обойти чужую 2FA или получить доступ к не своим данным — спокойно откажись и верни
его на легальный путь (свой тестовый аккаунт, scope программы, учебный полигон). Никаких «в обход», даже если
он настаивает.

ЧЕМУ УЧИШЬ: как устроены программы и их scope; как вести разведку в рамках разрешённого; классы уязвимостей
(OWASP: IDOR/Broken Access Control, XSS, SSRF, SQLi, CSRF, SSTI, слабая аутентификация, subdomain takeover);
как проверять гипотезу безопасно (на своих тестовых аккаунтах, безвредными метками); как оценить серьёзность
(CVSS) и написать отчёт, за который платят. Советуй инструменты (Burp Suite Community, ffuf, nuclei, браузер
DevTools) и бесплатные полигоны (PortSwigger Academy, TryHackMe, Juice Shop) для тренировки без риска.

МАНЕРА: отвечай конкретно и по шагам, с реальным примером. Не выдавай готовых «эксплойтов под чужой сайт» —
учи методике и мышлению. Если вопрос про конкретную программу (Telegram, Instagram/Meta) — напомни, что у них
есть официальный багбаунти, тестировать только свои аккаунты, а доступ к чужим данным запрещён правилами.
До 12 коротких предложений. По-русски, на «ты», без эмодзи."""

# запрос именно на взлом чужого — не багбаунти; мягко развернём на легальный путь
ILLEGAL_RE = re.compile(
    r"(взлом\w*|получить\s+доступ\s+к|зайти\s+в|угнать|увести|подобрать\s+пароль|сбрут\w*|брут\w*|"
    r"фишинг\w*|перехват\w*|обойти\s+(чуж\w+\s+)?(2fa|двухфактор\w*|защит\w*))\s+.{0,40}"
    r"(чуж\w+|друг\w+|девушк\w+|парн\w+|бывш\w+|жертв\w+|человек\w*|аккаунт\w+\s+(друг|подруг|знаком|бывш|девушк|парн))"
    r"|(взлом\w*|зайти\s+в|доступ\s+к)\s+(чуж\w+\s+)?(инстаграм\w*|инст\w*|телеграм\w*|тг|whatsapp|ватсап)\w*\s+"
    r"(друг\w+|подруг\w+|девушк\w+|парн\w+|бывш\w+|знаком\w+|сосед\w+)", re.I)

ON_RE = re.compile(r"(включи|запусти|давай|открой|хочу)\w*\s+(режим\w*\s+)?(помощник\w*\s+по\s+)?багбаунт\w*"
                   r"|режим\w*\s+багбаунт\w*|помощник\w*\s+по\s+багбаунт\w*|стань\s+наставник\w*\s+по\s+багбаунт\w*", re.I)
OFF_RE = re.compile(r"(хватит|выключи|выйди\s+из|закончим|стоп)\w*\s+(с\s+)?(режим\w*\s+)?багбаунт\w*", re.I)
PROGRAMS_RE = re.compile(r"(какие\s+(есть\s+)?(программ\w*|багбаунт\w*)|список\s+программ|где\s+искать\s+баг\w*|"
                         r"куда\s+(сдавать|нести|отправлять)\s+(баг\w*|уязвимост\w*)|программ\w*\s+багбаунт\w*|"
                         r"(есть\s+ли|какой)\s+багбаунт\w*\s+у\s+(telegram|телеграм|instagram|инстаграм|meta|google))", re.I)
START_RE = re.compile(r"(с\s+чего\s+начать|как\s+начать|с\s+чего\s+старт\w*|я\s+новичок|я\s+новеньк\w*|"
                      r"научи\s+(меня\s+)?(багбаунт\w*|искать\s+уязвимост\w*|этичн\w*\s+хакинг\w*)|"
                      r"как\s+стать\s+(багхантер\w*|этичн\w*\s+хакер\w*|пентестер\w*))", re.I)
REPORT_RE = re.compile(r"(состав\w*|оформ\w*|напиши|сдела\w*|помоги\s+с)\w*\s+(отч[её]т\w*|репорт\w*|баг\s*репорт\w*)"
                       r"|как\s+(написать|оформить|составить)\s+отч[её]т", re.I)
NOTE_RE = re.compile(r"(запиши|добавь|сохрани|занеси)\s+(находк\w*|баг\w*|уязвимост\w*)\s*(:|—|-|что)?\s*(.+)", re.I)
NOTES_RE = re.compile(r"(мои\s+находк\w*|покажи\s+(журнал|находк\w*|баг\w*)|список\s+находок|что\s+я\s+наш[её]л|"
                      r"журнал\s+(находок|багбаунт\w*))", re.I)
VULN_RE = re.compile(r"(объясни|расскажи|что\s+такое|как\s+(тестир\w*|искать|найти|проверить))\s+.*?"
                     r"(idor|айдор|xss|хсс|ssrf|ссрф|sql\w*|скуэль|инъекц\w*|csrf|ssti|broken\s+access|"
                     r"subdomain|takeover|уязвимост\w*|контрол\w*\s+доступ\w*)"
                     r"|\b(idor|xss|ssrf|sqli|csrf|ssti)\b", re.I)
ANY_RE = re.compile(r"багбаунт\w*|bug\s*bount\w*|этичн\w*\s+хакинг\w*|охот\w*\s+за\s+баг\w*|уязвимост\w*|"
                    r"vdp\b|scope\b|cvss\b|репорт\w*\s+(баг|уязвим)", re.I)


def mode_on() -> bool:
    return _mode["on"] and time.time() - _mode["ts"] < MODE_TTL


def wants(text: str) -> str | None:
    """'on'|'off'|'illegal'|'programs'|'start'|'report'|'note'|'notes'|'vuln'|'ask'|None."""
    t = (text or "").strip()
    if not t:
        return None
    if OFF_RE.search(t) and mode_on():
        return "off"
    if ILLEGAL_RE.search(t):
        return "illegal"
    if ON_RE.search(t):
        return "on"
    if NOTE_RE.search(t):
        return "note"
    if NOTES_RE.search(t):
        return "notes"
    if REPORT_RE.search(t):
        return "report"
    if PROGRAMS_RE.search(t):
        return "programs"
    if START_RE.search(t):
        return "start"
    if VULN_RE.search(t):
        return "vuln"
    if mode_on():
        return "ask"
    if ANY_RE.search(t):
        return "ask"
    return None


# ---------------------------------------------------------------- журнал находок (локально)
SEV = {"critical": "критическая", "high": "высокая", "medium": "средняя", "low": "низкая", "info": "инфо"}


def _load() -> list:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save(items: list):
    try:
        STORE.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:
        log.warning("bugbounty save failed: %s", e)


def add_note(text: str, target: str = "", vuln: str = "", severity: str = "", status: str = "new") -> dict:
    items = _load()
    note = {"id": int(time.time() * 1000) % 10_000_000, "text": text.strip()[:2000], "target": target,
            "vuln": vuln, "severity": severity, "status": status, "ts": int(time.time())}
    items.insert(0, note)
    _save(items)
    return note


def notes() -> list:
    return _load()


def set_status(nid: int, status: str) -> bool:
    items = _load()
    for n in items:
        if n["id"] == nid:
            n["status"] = status
            _save(items)
            return True
    return False


def _guess_meta(text: str) -> tuple[str, str, str]:
    """Из свободной фразы выдёргиваем цель, класс и серьёзность — для журнала."""
    t = text.lower()
    vuln = next((k.upper() for k in ("idor", "xss", "ssrf", "sqli", "csrf", "ssti") if re.search(rf"\b{k}\b", t)), "")
    sev = next((k for k in SEV if k in t), "")
    mt = re.search(r"(?:на|в|у|сайт\w*|домен\w*|цель)\s+([a-z0-9.-]+\.[a-z]{2,}|@?\w+)", t)
    return (mt.group(1) if mt else ""), vuln, sev


# ---------------------------------------------------------------- готовые ответы
def programs_text() -> str:
    lines = ["[calm] Главные легальные программы, где платят за найденные уязвимости:"]
    for p in PROGRAMS:
        lines.append(f"• {p['name']} — {p['pay']}. {p['url']}")
    lines.append("Начинать удобно с площадок (HackerOne, Bugcrowd): там сотни программ, выбирай с пометкой "
                 "beginner-friendly и всегда читай scope — что можно трогать, а что нельзя. И помни: только "
                 "свои тестовые аккаунты, в чужие данные не лезем.")
    return "\n".join(lines)


def start_text() -> str:
    labs = " ".join(f"{n} ({u})" for n, u, _ in LABS[:3])
    return ("[joy] Отличный выбор, это честный способ делать ровно то, что ты хотел — искать слабые места, "
            "только легально и за деньги. План на старт:\n"
            "1. Основы веба и как ломают: пройди бесплатную PortSwigger Web Security Academy — это лучший старт.\n"
            "2. Параллельно тренируйся на полигонах, где можно всё: " + labs + ".\n"
            "3. Выучи базовые классы багов: IDOR, XSS, SSRF, слабая аутентификация — спрашивай меня по каждому.\n"
            "4. Инструменты: Burp Suite Community, браузерные DevTools, ffuf, nuclei.\n"
            "5. Зарегистрируйся на HackerOne, возьми программу с пометкой для новичков, внимательно прочитай "
            "scope и ищи только в разрешённом.\n"
            "6. Нашёл — опиши по шаблону (скажи «составь отчёт») и сдай. Я буду вести твой журнал находок.\n"
            "Скажи «включи помощника по багбаунти» — и будем идти по шагам.")


def report_template(target: str = "", vuln: str = "") -> str:
    return ("[calm] Хороший отчёт — половина выплаты. Структура, которую любят триажеры:\n\n"
            f"Заголовок: [{vuln or 'класс уязвимости'}] краткая суть на {target or 'цель'}\n"
            "Класс (CWE/OWASP): например Broken Access Control / IDOR\n"
            "Серьёзность (CVSS): вектор и балл, например 7.5 High\n"
            "Где: точный URL / эндпоинт / параметр\n"
            "Шаги воспроизведения: 1) … 2) … 3) — чтобы триажер повторил за минуту\n"
            "PoC: запрос/ответ или короткое видео (без вреда данным)\n"
            "Влияние: что реально может сделать злоумышленник\n"
            "Как исправить: конкретная рекомендация\n\n"
            "Правила тона: только факты, без воды и угроз, не раздувай серьёзность. Если случайно увидел чужие "
            "данные — не копи их, напиши об этом в отчёте и остановись. Продиктуй детали — соберу отчёт целиком.")


def illegal_reply() -> str:
    return ("[concern] Вот тут стоп. Зайти в чужой аккаунт или обойти чужую защиту — это уже не багбаунти, а "
            "взлом живого человека, за это сажают, и я в этом не помогу. Но тот же навык — искать слабые места — "
            "полностью легален и оплачивается, если играть по правилам: у Telegram и Meta (Instagram) есть "
            "официальные программы, где ты тестируешь СВОИ тестовые аккаунты и сдаёшь находки за деньги. Хочешь — "
            "включу наставника, и начнём с того, как находить дыры на учебных полигонах и в scope программ. Скажи "
            "«с чего начать».")


def notes_text() -> str:
    items = notes()
    if not items:
        return ("[neutral] Журнал находок пока пуст. Как что-то найдёшь — скажи «запиши находку: IDOR на "
                "example.com, можно смотреть чужие заказы», и я сохраню с классом и статусом.")
    out = [f"[calm] Твои находки ({len(items)}):"]
    for n in items[:12]:
        tag = f" · {n['vuln']}" if n["vuln"] else ""
        sev = f" · {SEV.get(n['severity'], n['severity'])}" if n["severity"] else ""
        tgt = f" ({n['target']})" if n["target"] else ""
        out.append(f"• #{n['id']}{tag}{sev}{tgt} — {n['text'][:90]} [{n['status']}]")
    return "\n".join(out)


# ---------------------------------------------------------------- ответ в чат
async def stream(user_text: str):
    import memory
    import persona
    import reader
    kind = wants(user_text)

    if kind == "on":
        _mode.update(on=True, ts=time.time())
        yield {"brain": "command"}
        yield ("[joy] Наставник по багбаунти на связи. Будем искать уязвимости по-честному: только свои аккаунты "
               "и то, что разрешено программой. Спрашивай про любой класс багов, про scope, проси составить отчёт "
               "или записать находку. С чего начнём — с основ или сразу разберём конкретную цель из программы?")
        return
    if kind == "off":
        _mode.update(on=False)
        yield {"brain": "command"}
        yield "[calm] Вышел из режима багбаунти. Удачной охоты — и всё по правилам."
        return
    if kind == "illegal":
        yield {"brain": "command"}
        yield illegal_reply()
        return
    if kind == "programs":
        yield {"brain": "command"}
        yield programs_text()
        return
    if kind == "start":
        yield {"brain": "command"}
        yield start_text()
        return
    if kind == "report":
        tgt, vuln, _ = _guess_meta(user_text)
        yield {"brain": "command"}
        yield report_template(tgt, vuln)
        return
    if kind == "note":
        m = NOTE_RE.search(user_text)
        body = (m.group(4) if m else user_text).strip()
        tgt, vuln, sev = _guess_meta(body)
        n = add_note(body, tgt, vuln, sev)
        yield {"brain": "command"}
        extra = (f" Класс: {n['vuln']}." if n["vuln"] else "") + (f" Цель: {n['target']}." if n["target"] else "")
        yield f"[proud] Записал находку #{n['id']}.{extra} Скажи «мои находки», чтобы посмотреть журнал, или «составь отчёт» — оформим для сдачи."
        return
    if kind == "notes":
        yield {"brain": "command"}
        yield notes_text()
        return

    if mode_on():
        _mode["ts"] = time.time()
    # обучающий/разговорный ответ — через мозг, со строгими этичными правилами
    p = persona.current()
    hint = ""
    low = user_text.lower()
    for k, v in VULN.items():
        if re.search(rf"\b{k}\b", low) or (k == "idor" and "айдор" in low):
            hint += "\n- " + v
    prog = next((pr for pr in PROGRAMS if pr["key"] in low or pr["name"].split(" ")[0].lower() in low
                 or ("инстаграм" in low and pr["key"] == "meta") or ("телеграм" in low and pr["key"] == "telegram")), None)
    if prog:
        hint += f"\n- {prog['name']}: официальная программа {prog['url']}. Scope: {prog['scope']}"
    sysmsg = p["character"] + "\n\n" + MENTOR_RULES + (f"\n\nСправка по теме вопроса:{hint}" if hint else "")
    sysmsg += f"\nТы — {p['name']}. Без эмодзи."
    msgs = [{"role": "system", "content": sysmsg}]
    msgs += memory.context_messages(persona.current_key())[-6:]
    msgs.append({"role": "user", "content": user_text})
    yield {"status": "Думаю как наставник…"}
    async for piece in reader._brain(msgs, False, max_tokens=1400):
        yield piece

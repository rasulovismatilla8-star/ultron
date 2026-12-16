"""Проверка безопасности СВОИХ аккаунтов (легальный «сам находит дыры»).

Это оборонительная сторона того же навыка: Ультрон находит слабые места в защите твоих собственных
аккаунтов и говорит, что починить. Ничего чужого не трогает и никуда не ломится.
- email в известных утечках — через HaveIBeenPwned (диапазонный поиск Pwned Passwords — приватно, пароль не
  уходит целиком; проверка email — по публичному API breachdirectory-подобному не делаем без ключа, поэтому
  спрашиваем сам пароль только локально);
- слабость/повтор паролей — считаем локально, сам пароль наружу не отправляем (k-анонимность: шлём 5 символов
  SHA-1);
- чек-лист защиты Telegram/Instagram: 2FA/облачный пароль, активные сессии, привязки.

Голосом: «проверь мои аккаунты», «проверь пароль», «насколько защищён мой телеграм/инстаграм».
"""
from __future__ import annotations

import hashlib
import logging
import re

log = logging.getLogger("altron.accsec")

WANT_RE = re.compile(
    r"(проверь|провер\w*|насколько)\b.{0,30}(безопасн\w*|защищ\w*|защит\w*|надёжн\w*|утечк\w*|взлом\w*|"
    r"парол\w*|пароль|2fa|двухфактор\w*)"
    r"|(проверь|провер\w*)\b.{0,20}(мои?\s+)?(аккаунт\w*|учётк\w*)"
    r"|(мой|моя|мои)\s+(пароль|парол\w*|аккаунт\w*|телеграм\w*|инстаграм\w*)\s+\w*\s*(надёжн\w*|безопасн\w*|защищ\w*|норм\w*)"
    r"|утёк\s+ли\s+(мой\s+)?(пароль|email|почт\w*|аккаунт\w*)", re.I)
PASS_RE = re.compile(r"пароль|парол", re.I)
TG_RE = re.compile(r"телеграм|telegram|\bтг\b", re.I)
IG_RE = re.compile(r"инстаграм|instagram|\bинст\b", re.I)


def wants(text: str) -> bool:
    return bool(WANT_RE.search(text or ""))


async def pwned_count(password: str) -> int:
    """Сколько раз пароль встречался в утечках (HaveIBeenPwned, k-анонимность: наружу уходят только первые
    5 символов SHA-1, сам пароль — никогда). -1 если сервис недоступен."""
    import httpx
    sha = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()
    head, tail = sha[:5], sha[5:]
    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": "ULTRON-AccountCheck"}) as c:
            r = await c.get(f"https://api.pwnedpasswords.com/range/{head}")
        if r.status_code != 200:
            return -1
        for line in r.text.splitlines():
            h, _, cnt = line.partition(":")
            if h.strip() == tail:
                return int(cnt.strip() or 0)
        return 0
    except Exception as e:
        log.warning("hibp failed: %s", e)
        return -1


def strength(password: str) -> tuple[str, list]:
    """Грубая оценка пароля локально. (вердикт, советы)."""
    tips = []
    if len(password) < 12:
        tips.append("сделай длиннее 12 символов")
    if not re.search(r"[A-ZА-Я]", password) or not re.search(r"[a-zа-я]", password):
        tips.append("смешай большие и маленькие буквы")
    if not re.search(r"\d", password):
        tips.append("добавь цифры")
    if not re.search(r"[^\w]", password):
        tips.append("добавь спецсимвол")
    if re.search(r"(.)\1\1", password) or re.search(r"(123|qwe|abc|пароль|password|admin)", password, re.I):
        tips.append("убери простые шаблоны вроде 123/qwerty/password")
    verdict = "надёжный" if not tips else "слабоватый" if len(tips) <= 2 else "слабый"
    return verdict, tips


def checklist(text: str) -> str:
    tg, ig = TG_RE.search(text), IG_RE.search(text)
    out = ["[calm] Проверим защиту твоих аккаунтов — вот что закрыть руками (это и есть «дыры», которые чаще всего находят):"]
    if tg or not ig:
        out.append("Telegram: Настройки → Конфиденциальность → Облачный пароль (двухэтапная проверка) — включи. "
                    "Там же «Активные сеансы»: закрой все лишние устройства. Проверь, кто видит номер телефона.")
    if ig or not tg:
        out.append("Instagram: Настройки → Аккаунт и безопасность → Двухфакторная аутентификация (лучше через "
                    "приложение-аутентификатор, не SMS). Проверь «Входы в аккаунт» и отвяжи чужие сессии и сторонние приложения.")
    out.append("Общее: разные пароли на каждый сервис, менеджер паролей, и скажи «проверь пароль», чтобы я "
               "проверил конкретный по базе утечек — приватно, сам пароль никуда не уйдёт.")
    return "\n".join(out)


async def stream(user_text: str):
    """Ответ в чат. Если просят проверить пароль — просим продиктовать его отдельным безопасным способом."""
    yield {"brain": "command"}
    if PASS_RE.search(user_text) and not TG_RE.search(user_text) and not IG_RE.search(user_text):
        # пароль в самой фразе не берём из истории — просим ввести в поле (на ПК), чтобы не светить в логах
        m = re.search(r"пароль[\s:—-]+(\S.{2,})$", user_text)
        if m:
            pw = m.group(1).strip()
            cnt = await pwned_count(pw)
            verdict, tips = strength(pw)
            parts = [f"[{'concern' if cnt > 0 or verdict != 'надёжный' else 'calm'}] Пароль {verdict}."]
            if cnt > 0:
                parts.append(f"И это плохо: он уже засветился в утечках примерно {cnt:,} раз — такой подбирают "
                             "первым делом. Смени его везде, где он стоял.".replace(",", " "))
            elif cnt == 0:
                parts.append("В известных утечках его нет — уже хорошо.")
            if tips:
                parts.append("Что улучшить: " + ", ".join(tips) + ".")
            parts.append("Проверял приватно: наружу уходили только 5 символов хеша, сам пароль — нет.")
            yield " ".join(parts)
            return
        yield ("[calm] Давай проверю твой пароль по базе утечек — приватно, сам пароль никуда не уходит (наружу "
               "идут только 5 символов его хеша). Продиктуй или впиши его так: «проверь пароль: твой_пароль». "
               "Лучше впиши текстом в поле, а не голосом, чтобы он не остался в истории.")
        return
    yield checklist(user_text)

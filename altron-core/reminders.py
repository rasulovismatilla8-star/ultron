"""Напоминания и таймеры.

Понимает фразы вроде:
  «напомни через 10 минут проверить почту»
  «напомни через полчаса позвонить маме»
  «напомни в 18:30 выйти из дома» / «напомни завтра в 9 утра про встречу»
  «поставь таймер на 5 минут» / «засеки 3 минуты»
Хранятся в %APPDATA%\\ALTRON\\reminders.json — переживают перезапуск.
"""
import datetime as dt
import json
import re
import secrets
import threading
import time

import config

FILE = config.DATA / "reminders.json"
_lock = threading.Lock()

UNITS = {
    "сек": 1, "секунд": 1, "секунду": 1, "секунды": 1,
    "мин": 60, "минут": 60, "минуту": 60, "минуты": 60,
    "час": 3600, "часа": 3600, "часов": 3600,
    "день": 86400, "дня": 86400, "дней": 86400,
}
UNIT_RE = r"(сек\w*|мин\w*|час\w*|дн\w*|день)"


def _load() -> list:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save(items: list):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def _unit_seconds(word: str) -> int:
    w = word.lower()
    for k in sorted(UNITS, key=len, reverse=True):
        if w.startswith(k):
            return UNITS[k]
    if w.startswith("дн") or w.startswith("ден"):
        return 86400
    return 60


def _clean_text(t: str) -> str:
    t = re.sub(r"^(мне\s+)?(о том,? что|о том|что|про|о|об|чтобы|что бы)\s+", "", t.strip(" ,.-"))
    return t.strip(" ,.-")


def parse_when(phrase: str, now: dt.datetime | None = None):
    """Возвращает (время datetime, текст напоминания) или None."""
    now = now or dt.datetime.now()
    t = phrase.lower().strip()
    is_timer = bool(re.match(r"^(поставь таймер|таймер|засеки)", t))
    t = re.sub(r"^(поставь напоминание|напоминание|напомни( мне)?|поставь таймер|таймер|засеки|разбуди( меня)?)\s*", "", t)
    t = re.sub(r"^на\s+", "", t) if is_timer else t

    # «через полчаса», «через час», «через 10 минут», «через 1 час 20 минут»
    m = re.match(r"^(?:через\s+)?(полчаса|полторы минуты|полтора часа)\b\s*(.*)", t)
    if m and (is_timer or t.startswith("через") or m.group(1)):
        sec = {"полчаса": 1800, "полторы минуты": 90, "полтора часа": 5400}[m.group(1)]
        return now + dt.timedelta(seconds=sec), _clean_text(m.group(2))
    m = re.match(rf"^(?:через\s+)?((?:\d+\s*{UNIT_RE}\s*(?:и\s+)?)+)\s*(.*)", t)
    if m and (is_timer or t.startswith("через")):
        total = sum(int(n) * _unit_seconds(u) for n, u in re.findall(rf"(\d+)\s*{UNIT_RE}", m.group(1)))
        return now + dt.timedelta(seconds=total), _clean_text(m.group(3))
    m = re.match(rf"^(?:через\s+)?(минуту|час|секунду|день)\b\s*(.*)", t)
    if m and (is_timer or t.startswith("через")):
        return now + dt.timedelta(seconds=_unit_seconds(m.group(1))), _clean_text(m.group(2))

    # «завтра в 9 утра ...», «в 18:30 ...», «в 7 вечера ...»
    day = 0
    if re.match(r"^послезавтра\b", t):
        day, t = 2, re.sub(r"^послезавтра\s*", "", t)
    elif re.match(r"^завтра\b", t):
        day, t = 1, re.sub(r"^завтра\s*", "", t)
    elif re.match(r"^сегодня\b", t):
        t = re.sub(r"^сегодня\s*", "", t)
    m = re.match(r"^(?:в|во|к)\s+(\d{1,2})(?:[:. ](\d{2}))?(?:\s*(?:час\w*))?(?:\s+(утра|дня|вечера|ночи))?\b\s*(.*)", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        part = m.group(3)
        if part in ("дня", "вечера") and h < 12:
            h += 12
        if part == "ночи" and h == 12:
            h = 0
        if h > 23 or mi > 59:
            return None
        at = now.replace(hour=h, minute=mi, second=0, microsecond=0) + dt.timedelta(days=day)
        if at <= now and day == 0:
            # «в 7» когда уже 8 утра → вечером, иначе — завтра
            if part is None and h < 12 and now.replace(hour=h + 12, minute=mi) > now:
                at = at + dt.timedelta(hours=12)
            else:
                at = at + dt.timedelta(days=1)
        return at, _clean_text(m.group(4))
    return None


def add(phrase: str, alarm: bool = False):
    """Создаёт напоминание из фразы. Возвращает dict или None, если не понял время.
    alarm=True — будильник: звучит громко и несколько раз."""
    got = parse_when(phrase)
    if not got:
        return None
    at, text = got
    timer = bool(re.match(r"^(поставь таймер|таймер|засеки)", phrase.lower()))
    item = {
        "id": secrets.token_hex(4),
        "at": at.timestamp(),
        "text": text or ("Подъём! Пора вставать." if alarm else "Время вышло" if timer else "Ты просил напомнить"),
        "timer": timer,
        "alarm": bool(alarm),
        "created": time.time(),
    }
    with _lock:
        items = _load()
        items.append(item)
        _save(items)
    return item


def add_at(ts: float, text: str):
    item = {"id": secrets.token_hex(4), "at": float(ts), "text": text or "Напоминание", "timer": False,
            "created": time.time()}
    with _lock:
        items = _load()
        items.append(item)
        _save(items)
    return item


def alarms() -> list:
    return [i for i in list_all() if i.get("alarm")]


def cancel_alarms() -> int:
    with _lock:
        items = _load()
        keep = [i for i in items if not i.get("alarm")]
        _save(keep)
        return len(items) - len(keep)


def list_all() -> list:
    with _lock:
        return sorted(_load(), key=lambda x: x["at"])


def delete(rid: str) -> bool:
    with _lock:
        items = _load()
        new = [i for i in items if i["id"] != rid]
        _save(new)
        return len(new) != len(items)


def pop_due() -> list:
    now = time.time()
    with _lock:
        items = _load()
        due = [i for i in items if i["at"] <= now]
        if due:
            _save([i for i in items if i["at"] > now])
        return due


def when_text(item: dict) -> str:
    at = dt.datetime.fromtimestamp(item["at"])
    if at.date() == dt.date.today():
        return f"сегодня в {at:%H:%M}"
    if at.date() == dt.date.today() + dt.timedelta(days=1):
        return f"завтра в {at:%H:%M}"
    return f"{at:%d.%m} в {at:%H:%M}"


def describe(item: dict) -> str:
    at = dt.datetime.fromtimestamp(item["at"])
    delta = item["at"] - time.time()
    if delta < 3600:
        mins = max(1, round(delta / 60))
        when = f"через {mins} мин" if delta >= 60 else f"через {max(1, int(delta))} сек"
    elif at.date() == dt.date.today():
        when = f"в {at:%H:%M}"
    elif at.date() == dt.date.today() + dt.timedelta(days=1):
        when = f"завтра в {at:%H:%M}"
    else:
        when = f"{at:%d.%m} в {at:%H:%M}"
    if item.get("timer"):
        return f"Таймер поставлен, сработает {when}."
    if item.get("alarm"):
        return f"Будильник поставлен {when}. Компьютер должен быть включён и не спать."
    return f"Напомню {when}: {item['text']}."

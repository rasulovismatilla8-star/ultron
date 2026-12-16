"""Команды для ПК: распознавание фраз на русском и выполнение действий.

Как добавить свою команду — см. раздел 10 в ALTRON_ОБЪЯСНЕНИЕ.md.
Коротко: добавь программу в APPS, сайт в SITES, или новое правило в parse().
"""
import ctypes
import os
import re
import secrets
import subprocess
import time
import urllib.parse
import webbrowser
from pathlib import Path

import config

CREATE_NO_WINDOW = 0x08000000

# ---------- словари (сюда легко добавлять своё) ----------

# Голосовое название → что запустить (exe, команда или путь)
APPS = {
    "браузер": "@browser",
    "блокнот": "notepad.exe",
    "калькулятор": "calc.exe",
    "проводник": "explorer.exe",
    "диспетчер задач": "taskmgr.exe",
    "параметры": "ms-settings:",
    "настройки windows": "ms-settings:",
    "панель управления": "control.exe",
    "пейнт": "mspaint.exe",
    "paint": "mspaint.exe",
    "командную строку": "cmd.exe",
    "командная строка": "cmd.exe",
    "терминал": "wt.exe",
    "загрузки": "@folder:Downloads",
    "документы": "@folder:Documents",
    "рабочий стол": "@folder:Desktop",
    "музыку": "@folder:Music",
    "картинки": "@folder:Pictures",
    "корзину": "shell:RecycleBinFolder",
}

# Русские названия программ → как они называются в меню «Пуск»
APP_NAMES = {
    "хром": "chrome", "гугл хром": "chrome", "google chrome": "chrome",
    "эдж": "edge", "edge": "edge", "фаерфокс": "firefox", "файрфокс": "firefox",
    "опера": "opera", "яндекс браузер": "yandex",
    "телеграм": "telegram", "телеграмм": "telegram", "телега": "telegram", "телегу": "telegram", "тг": "telegram", "дискорд": "discord",
    "стим": "steam", "спотифай": "spotify", "ватсап": "whatsapp", "вотсап": "whatsapp",
    "зум": "zoom", "скайп": "skype", "обс": "obs", "вскод": "visual studio code",
    "vs code": "visual studio code", "вс код": "visual studio code", "визуал студио код": "visual studio code",
    "vscode": "visual studio code", "вс-код": "visual studio code", "ws код": "visual studio code",
    "ws-код": "visual studio code", "в с код": "visual studio code", "ви эс код": "visual studio code",
    "визуал студио": "visual studio code", "visual studio code": "visual studio code",
    "курсор": "cursor", "ворд": "word", "эксель": "excel", "пауэрпоинт": "powerpoint",
    "блюстакс": "bluestacks", "гитхаб десктоп": "github desktop", "вэлорант": "valorant",
    "майнкрафт": "minecraft", "эпик геймс": "epic games", "нвидиа": "nvidia",
}

SITES = {
    "ютуб": "https://www.youtube.com", "youtube": "https://www.youtube.com",
    "гугл": "https://www.google.com", "google": "https://www.google.com",
    "яндекс": "https://ya.ru", "вк": "https://vk.com", "вконтакте": "https://vk.com",
    "почту": "https://mail.google.com", "почта": "https://mail.google.com", "gmail": "https://mail.google.com",
    "гитхаб": "https://github.com", "github": "https://github.com",
    "википедию": "https://ru.wikipedia.org", "википедия": "https://ru.wikipedia.org",
    "карты": "https://yandex.ru/maps", "переводчик": "https://translate.google.com",
    "твич": "https://www.twitch.tv", "кинопоиск": "https://www.kinopoisk.ru",
    "чат gpt": "https://chatgpt.com", "клод": "https://claude.ai", "claude": "https://claude.ai",
    "реддит": "https://www.reddit.com", "инстаграм": "https://www.instagram.com",
    "погоду": "https://yandex.ru/pogoda", "погода": "https://yandex.ru/pogoda",
}

# Опасные действия — только после голосового подтверждения
DANGEROUS = {"shutdown", "restart", "sleep", "logoff", "close_app", "send_message", "close_window"}

NUM_WORDS = {
    "ноль": 0, "один": 1, "одну": 1, "одна": 1, "два": 2, "две": 2, "пару": 2, "три": 3, "четыре": 4,
    "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11,
    "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16,
    "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19, "двадцать": 20, "тридцать": 30,
    "сорок": 40, "пятьдесят": 50, "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80,
    "девяносто": 90, "сто": 100,
}

WAKE_RE = re.compile(r"^\W*(?:альтрон|алтрон|ультрон|альтрона|эльтрон|альтро|altron|ultron|алистрон)\b[\s,.!?:;-]*", re.I)
POLITE_RE = re.compile(r"\b(пожалуйста|плиз|будь добр|будь другом|а ну-ка|ну-ка|давай|"
                       r"можешь ли ты|ты можешь|можешь|не мог бы ты|мог бы ты|сможешь|"
                       r"я хочу,? чтобы ты|хочу,? чтобы ты|мне нужно|нужно|надо)\b[,]?", re.I)


def words_to_numbers(text: str) -> str:
    """'двадцать пять минут' → '25 минут'."""
    tokens = text.split()
    out, acc = [], None
    for t in tokens:
        w = t.lower().strip(",.!?")
        if w in NUM_WORDS:
            v = NUM_WORDS[w]
            if acc is not None and acc >= 20 and acc % 10 == 0 and v < 10:
                acc += v
            elif acc is None:
                acc = v
            else:
                out.append(str(acc))
                acc = v
        else:
            if acc is not None:
                out.append(str(acc))
                acc = None
            out.append(t)
    if acc is not None:
        out.append(str(acc))
    return " ".join(out)


def normalize(text: str) -> str:
    t = WAKE_RE.sub("", text.strip())
    t = POLITE_RE.sub("", t)
    t = t.replace("ё", "е").replace("Ё", "Е")
    t = re.sub(r"\s+", " ", t).strip(" ,.!?").lower()
    return words_to_numbers(t)


# ---------- распознавание ----------

def parse(text: str):
    """Возвращает dict команды или None, если это обычный вопрос."""
    t = normalize(text)
    if not t:
        return None

    # будильник (это напоминание особого вида: громко будит)
    if re.search(r"будильник", t):
        if re.search(r"(отключи|выключи|убери|удали|отмени|сними|не надо|не нужен)\w*", t):
            return {"action": "alarm_cancel", "args": {}}
        if re.search(r"(какие|какой|есть ли|покажи|на сколько|на какое время)", t):
            return {"action": "alarm_list", "args": {}}
        m = re.search(r"будильник\w*\s*(?:на|в|к)?\s*(.*)$", t)
        rest = (m.group(1) if m else "").strip()
        rest = re.sub(r"^(?:на|в|к)\s+", "", rest)
        if rest and re.search(r"\d|через|завтра|полчаса|час", rest):
            when = rest if re.match(r"^(через|завтра|послезавтра|сегодня)", rest) else "в " + rest
            return {"action": "remind", "args": {"phrase": "разбуди " + when, "alarm": True}}
        return {"action": "alarm_ask", "args": {}}
    if re.match(r"^разбуди", t):
        return {"action": "remind", "args": {"phrase": t, "alarm": True}}

    # напоминания и таймеры
    if re.match(r"^(напомни|напоминание|поставь напоминание|поставь таймер|таймер|засеки|разбуди)", t):
        return {"action": "remind", "args": {"phrase": t}}

    # ---------- новые действия: сообщения, Zoom, диктовка, окна, скриншоты, музыка
    # сообщение человеку: назван мессенджер («…в телеграм») или «напиши Диме, что …»;
    # «напиши функцию / код / скрипт» — это просьба о коде, а не сообщение
    if re.match(r"^(напиши|отправь|скинь|перешли|сообщи|передай|черкни)\b", t) and \
            not re.search(r"заметк|в блокнот|компьютер|комп\b|\bпк\b|в сон|спать|спящ", t) and \
            not re.search(r"функци|\bкод|скрипт|программ|класс|\bбот|сайт|парсер|алгоритм|запрос|регуляр|"
                          r"на (питоне|python|js|javascript|c\+\+|java|го|rust|php)|сочинени|стих|рассказ|эссе|текст для", t) and \
            (re.search(r"телеграм|телегу|\bтг\b|ватсап|вотсап|whatsapp|telegram|смс|сообщени", t) or
             re.match(r"^\w+\s+(?:\w+\s+){0,2}\w+[,]?\s+что\b", t)):
        return {"action": "message_raw", "args": {"phrase": t}}
    m = re.match(r"^(?:напечатай|набери|введи|впиши|печатай)(?: текст)?[\s:,]+(.+)", t)
    if m:
        return {"action": "type_text", "args": {"text": m.group(1).strip()}}
    m = re.match(r"^(?:запиши|сделай|добавь|создай)\s+(?:в\s+)?заметк\w*[\s:,]*(.+)", t)
    if m:
        return {"action": "note", "args": {"text": m.group(1).strip()}}
    if re.search(r"(выдели|выбери) область|вырежи (кусок|часть) экрана", t):
        return {"action": "hotkey", "args": {"name": "snip"}}
    if re.search(r"(скриншот|скрин\b|снимок экрана|сфотографируй экран)", t):
        return {"action": "screenshot", "args": {}}
    if re.search(r"(сверни (все )?окна|покажи рабочий стол|свернуть все)", t):
        return {"action": "hotkey", "args": {"name": "minimize_all"}}
    if re.search(r"(переключи|смени) окно", t):
        return {"action": "hotkey", "args": {"name": "switch_window"}}
    if re.fullmatch(r"(скопируй|копируй)( это| текст)?", t):
        return {"action": "hotkey", "args": {"name": "copy"}}
    if re.fullmatch(r"(вставь|вставить)( это| текст)?", t):
        return {"action": "hotkey", "args": {"name": "paste"}}
    if re.fullmatch(r"(выдели|выделить) вс[её]", t):
        return {"action": "hotkey", "args": {"name": "select_all"}}
    if re.fullmatch(r"(закрой|закрыть) (это |текущее |активное )?окно", t):
        return {"action": "close_window", "args": {}}
    m = re.search(r"(?:подключи\w*|присоедини\w*|зайди|войди)\s+(?:к|в|на)\s+(?:конференци\w*|встреч\w*|зум\w*|zoom)\D*([\d ]{9,})"
                  r"(?:.*?пароль\s+(\S+))?", t)
    if m:
        return {"action": "zoom_join", "args": {"conf": m.group(1), "pwd": m.group(2) or ""}}
    if re.search(r"(созда\w*|начн\w*|запусти|организуй|сделай)\s+(новую\s+)?(конференци\w*|встреч\w*|созвон)", t) or \
            re.search(r"(позвони|созвон\w*).*(зум|zoom)", t):
        return {"action": "zoom_start", "args": {}}
    m = re.match(r"^(?:включи|поставь|запусти|найди и включи)\s+(?:мне\s+)?(?:песню|музыку|трек|видео|клип|видос)\s+(.+)", t) or \
        re.match(r"^(?:включи|поставь)\s+(.+?)\s+на ютубе$", t)
    if m:
        return {"action": "youtube_play", "args": {"query": m.group(1).strip()}}
    m = re.match(r"^запомни\s+(?:номер|телефон)\s+(\w+)\s+(.+)", t)
    if m:
        return {"action": "save_contact", "args": {"name": m.group(1), "field": "phone", "value": m.group(2)}}
    m = re.match(r"^запомни\s+(?:телеграм|ник|юзернейм)\s+(\w+)\s+(.+)", t)
    if m:
        return {"action": "save_contact", "args": {"name": m.group(1), "field": "telegram",
                                                    "value": m.group(2).replace(" ", "").replace("собака", "")}}

    # громкость
    m = re.search(r"громкость (?:на |в )?(\d{1,3})", t)
    if m:
        return {"action": "volume", "args": {"set": min(100, int(m.group(1)))}}
    if re.search(r"\b(громче|погромче|прибавь( звук| громкость)?|увеличь (звук|громкость))\b", t):
        return {"action": "volume", "args": {"delta": +10}}
    if re.search(r"\b(тише|потише|убавь( звук| громкость)?|уменьши (звук|громкость))\b", t):
        return {"action": "volume", "args": {"delta": -10}}
    if re.search(r"(выключи звук|без звука|отключи звук|включи звук|верни звук|mute)", t):
        return {"action": "volume", "args": {"mute": True}}

    # музыка / медиа
    if re.fullmatch(r"(пауза|поставь на паузу|стоп музыка|останови музыку|продолжи( музыку)?|играй|плей)", t):
        return {"action": "media", "args": {"key": "play"}}
    if re.search(r"(следующ\w+ (трек|песн\w*)|переключи (трек|песню)|дальше)$", t):
        return {"action": "media", "args": {"key": "next"}}
    if re.search(r"(предыдущ\w+ (трек|песн\w*)|верни (трек|песню)|назад)$", t):
        return {"action": "media", "args": {"key": "prev"}}

    # питание
    if re.search(r"(выключи|выруби|отключи|заверши работу)\s*(компьютер|комп|пк|систему)?$", t) and \
            re.search(r"(компьютер|комп|пк|систему|заверши работу)", t):
        return {"action": "shutdown", "args": {}}
    if re.search(r"(перезагрузи|перезапусти|ребутни)\s*(компьютер|комп|пк|систему)", t):
        return {"action": "restart", "args": {}}
    if re.search(r"(спящий режим|режим сна|усыпи|в сон|спать (компьютер|пк)|отправь (компьютер |пк )?в сон)", t):
        return {"action": "sleep", "args": {}}
    if re.search(r"(заблокируй|блокировка)\s*(компьютер|комп|пк|экран)?", t):
        return {"action": "lock", "args": {}}
    if re.search(r"(выйди из (системы|учетной записи))", t):
        return {"action": "logoff", "args": {}}

    # поиск в браузере — только если явно сказали «на ютубе» / «в браузере»
    # (обычное «найди …» ALTRON ищет сам, без браузера — см. websearch.py)
    m = re.match(r"^(?:найди|загугли|поищи|погугли|ищи|открой|покажи)(?: мне)?(?: в браузере| на ютубе| в ютубе)\s+(.+)", t) or         re.match(r"^(?:найди|загугли|поищи|погугли|ищи)\s+(.+?)\s+(?:в браузере|на ютубе|в ютубе)$", t)
    if m:
        q = m.group(1)
        if re.search(r"(на|в) ютубе", t):
            return {"action": "open_site", "args": {"url": "https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)}}
        return {"action": "open_site", "args": {"url": "https://www.google.com/search?q=" + urllib.parse.quote(q)}}

    # английские команды
    en = parse_english(t)
    if en:
        return en

    # закрыть программу
    m = re.match(r"^(?:закрой|заверши|убей процесс)\s+(.+)", t)
    if m:
        name = re.split(r"[.,!?;]", m.group(1))[0].strip()
        name = " ".join(name.split()[:3])
        return {"action": "close_app", "args": {"name": name}}

    # открыть программу / сайт
    m = re.match(r"^(?:открой|откройте|запусти|запустите|включи|включите|открыть|запустить|включить|покажи|показать|зайди на|перейди на|зайти на|перейти на)\s+(?:мне\s+)?(?:сайт\s+|программу\s+|приложение\s+|папку\s+)?(.+)", t)
    if m:
        target = m.group(1).strip()
        r = resolve_target(target)
        if r:
            return r
    return None


EN_ALIASES = {
    "browser": "браузер", "the browser": "браузер", "notepad": "блокнот", "calculator": "калькулятор",
    "explorer": "проводник", "file explorer": "проводник", "downloads": "загрузки", "documents": "документы",
    "settings": "параметры", "task manager": "диспетчер задач", "terminal": "терминал", "paint": "paint",
}


def parse_english(t: str):
    t = t.strip(" .!?")
    m = re.match(r"^(?:please\s+)?(?:open|launch|start|run)\s+(?:the\s+)?(.+)", t)
    if m:
        target = m.group(1).strip()
        return resolve_target(EN_ALIASES.get(target, target))
    if re.search(r"(volume up|louder|turn it up)", t):
        return {"action": "volume", "args": {"delta": +10}}
    if re.search(r"(volume down|quieter|turn it down)", t):
        return {"action": "volume", "args": {"delta": -10}}
    if re.search(r"(mute|unmute)", t):
        return {"action": "volume", "args": {"mute": True}}
    if re.fullmatch(r"(pause|play|resume|stop the music)( music)?", t):
        return {"action": "media", "args": {"key": "play"}}
    if re.search(r"next (track|song)", t):
        return {"action": "media", "args": {"key": "next"}}
    if re.search(r"(previous|last) (track|song)", t):
        return {"action": "media", "args": {"key": "prev"}}
    if re.search(r"lock (the )?(computer|pc|screen)", t):
        return {"action": "lock", "args": {}}
    if re.search(r"(shut ?down|turn off) (the )?(computer|pc)", t):
        return {"action": "shutdown", "args": {}}
    if re.search(r"(restart|reboot) (the )?(computer|pc)", t):
        return {"action": "restart", "args": {}}
    if re.search(r"(sleep mode|put (the )?(computer|pc) to sleep)", t):
        return {"action": "sleep", "args": {}}
    m = re.match(r"^(?:remind me|set a timer)", t)
    if m:
        return None
    return None


def resolve_target(target: str):
    t = target.lower().strip()
    if t in APPS:
        return {"action": "open_app", "args": {"name": t, "cmd": APPS[t]}}
    if t in SITES:
        return {"action": "open_site", "args": {"url": SITES[t], "name": t}}
    if re.fullmatch(r"[\w.-]+\.(ru|com|org|net|io|рф|me|tv|app|dev|su|by|kz|ua)", t):
        return {"action": "open_site", "args": {"url": "https://" + t, "name": t}}
    # частичные совпадения («открой мне браузер, пожалуйста»)
    for k, v in APPS.items():
        if re.search(rf"\b{re.escape(k)}\b", t):
            return {"action": "open_app", "args": {"name": k, "cmd": v}}
    for k, v in SITES.items():
        if re.search(rf"\b{re.escape(k)}\b", t):
            return {"action": "open_site", "args": {"url": v, "name": k}}
    # программа названа по-русски («вс код», «телега») — ищем её в меню «Пуск» РАНЬШЕ нечёткого сравнения
    for ru in sorted(APP_NAMES, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(ru)}", t):
            lnk = find_start_menu(ru)
            if lnk:
                return {"action": "open_app", "args": {"name": ru, "cmd": str(lnk)}}
    # нечёткое совпадение: «ютубчик», «калькуль» → ютуб, калькулятор.
    # Короткие слова не сравниваем и первая буква должна совпасть: иначе «код» ≈ «клод», «индекс» ≈ «яндекс».
    import difflib
    keys = list(SITES) + list(APPS)
    for w in [t] + [x for x in t.split() if len(x) >= 5]:
        hit = difflib.get_close_matches(w, keys, n=1, cutoff=0.72 if w == t else 0.8)
        if hit and hit[0][0] == w[0]:
            k = hit[0]
            if k in APPS:
                return {"action": "open_app", "args": {"name": k, "cmd": APPS[k]}}
            return {"action": "open_site", "args": {"url": SITES[k], "name": k}}
    lnk = find_start_menu(t)
    if lnk:
        return {"action": "open_app", "args": {"name": t, "cmd": str(lnk)}}
    return None


TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ы": "y", "э": "e", "ю": "yu", "я": "ya",
    "ь": "", "ъ": "",
})


def _start_menu_dirs():
    return [
        Path(os.getenv("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.getenv("ProgramData", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.getenv("USERPROFILE", "")) / "Desktop",
        Path(os.getenv("PUBLIC", "C:/Users/Public")) / "Desktop",
    ]


def find_start_menu(name: str):
    name = name.lower().strip()
    queries = {name, name.translate(TRANSLIT)}
    for ru, en in APP_NAMES.items():
        if ru == name or ru in name:
            queries.add(en)
    best, best_score = None, 0
    for d in _start_menu_dirs():
        if not d.exists():
            continue
        for p in d.rglob("*.lnk"):
            stem = p.stem.lower()
            if "uninstall" in stem or "удал" in stem:
                continue
            for q in queries:
                if not q or len(q) < 3:
                    continue
                score = 0
                if stem == q:
                    score = 100
                elif stem.startswith(q):
                    score = 80
                elif q in stem:
                    score = 60
                if score > best_score:
                    best, best_score = p, score - len(stem) * 0.1
    return best if best_score > 0 else None


# ---------- выполнение ----------

VK = {"vol_up": 0xAF, "vol_down": 0xAE, "mute": 0xAD, "play": 0xB3, "next": 0xB0, "prev": 0xB1}


def _press(vk, times=1):
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.01)


def _start(cmd: str):
    if cmd == "@browser":
        webbrowser.open("https://www.google.com")
        return
    if cmd.startswith("@folder:"):
        folder = Path(os.getenv("USERPROFILE", "")) / cmd.split(":", 1)[1]
        os.startfile(str(folder))
        return
    try:
        os.startfile(cmd)
    except OSError:
        subprocess.Popen(cmd, shell=True, creationflags=CREATE_NO_WINDOW)


def default_browser_exe() -> str:
    """Какой браузер открывает ссылки (читаем настройку Windows, ничего не меняем)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as k:
            prog = winreg.QueryValueEx(k, "ProgId")[0].lower()
    except Exception:
        prog = ""
    for key, exe in (("chrome", "chrome.exe"), ("msedge", "msedge.exe"), ("firefox", "firefox.exe"),
                     ("yandex", "browser.exe"), ("opera", "opera.exe"), ("brave", "brave.exe")):
        if key in prog:
            return exe
    return "msedge.exe"


def _close(name: str) -> bool:
    n = name.lower().strip()
    exe = None
    for ru, en in APP_NAMES.items():
        if ru == n:
            n = en
    known = {"chrome": "chrome.exe", "edge": "msedge.exe", "firefox": "firefox.exe", "telegram": "Telegram.exe",
             "discord": "Discord.exe", "steam": "steam.exe", "spotify": "Spotify.exe", "блокнот": "notepad.exe",
             "калькулятор": "CalculatorApp.exe", "браузер": None, "word": "WINWORD.EXE", "excel": "EXCEL.EXE",
             "visual studio code": "Code.exe", "cursor": "Cursor.exe", "obs": "obs64.exe", "zoom": "Zoom.exe"}
    if n in ("браузер", "browser"):
        known["браузер"] = default_browser_exe()
    exe = known.get(n) or (n if n.endswith(".exe") else n.translate(TRANSLIT) + ".exe")
    if not exe:
        return False
    r = subprocess.run(["taskkill", "/IM", exe], capture_output=True, creationflags=CREATE_NO_WINDOW)
    return r.returncode == 0


def execute(cmd: dict) -> str:
    """Выполняет команду и возвращает короткий текст ответа."""
    a, args = cmd["action"], cmd.get("args", {})
    if a == "open_app":
        _start(args["cmd"])
        return f"Открываю {args.get('name', '')}.".replace(" .", ".")
    if a == "open_site":
        webbrowser.open(args["url"])
        if "search" in args["url"] or "results" in args["url"]:
            return "Ищу."
        return f"Открываю {args.get('name', 'сайт')}."
    if a == "volume":
        if "set" in args:
            _press(VK["vol_down"], 50)
            _press(VK["vol_up"], round(args["set"] / 2))
            return f"Громкость {args['set']}."
        if args.get("mute"):
            _press(VK["mute"])
            return "Звук переключён."
        d = args.get("delta", 10)
        _press(VK["vol_up"] if d > 0 else VK["vol_down"], abs(d) // 2)
        return "Громче." if d > 0 else "Тише."
    if a == "media":
        _press(VK[args["key"]])
        return {"play": "Готово.", "next": "Следующий.", "prev": "Предыдущий."}[args["key"]]
    if a == "lock":
        ctypes.windll.user32.LockWorkStation()
        return "Блокирую."
    if a == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "10"], creationflags=CREATE_NO_WINDOW)
        return "Выключаю компьютер через 10 секунд."
    if a == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", "10"], creationflags=CREATE_NO_WINDOW)
        return "Перезагрузка через 10 секунд."
    if a == "sleep":
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=CREATE_NO_WINDOW)
        return "Ухожу в сон."
    if a == "logoff":
        subprocess.Popen(["shutdown", "/l"], creationflags=CREATE_NO_WINDOW)
        return "Выхожу из системы."
    if a == "close_app":
        return "Закрыл." if _close(args["name"]) else f"Не нашёл запущенную программу «{args['name']}»."
    if a in ("send_message", "type_text", "note", "screenshot", "hotkey", "close_window", "zoom_join",
             "zoom_start", "youtube_play", "save_contact"):
        import actions
        if a == "send_message":
            if args.get("app") == "whatsapp":
                return actions.send_whatsapp(args["to"], args["text"])
            return actions.send_telegram(args["to"], args["text"])
        if a == "type_text":
            return actions.type_text(args["text"])
        if a == "note":
            return actions.note(args["text"])
        if a == "screenshot":
            return actions.screenshot()
        if a == "hotkey":
            return actions.hotkey(args["name"])
        if a == "close_window":
            return actions.hotkey("close_window")
        if a == "zoom_join":
            return actions.zoom_join(args["conf"], args.get("pwd", ""))
        if a == "zoom_start":
            return actions.zoom_start()
        if a == "youtube_play":
            return actions.youtube_play(args["query"])
        if a == "save_contact":
            actions.save_contact(args["name"], args["field"], args["value"])
            return f"Запомнил: {args['name']}."
    if a == "cancel_shutdown":
        subprocess.Popen(["shutdown", "/a"], creationflags=CREATE_NO_WINDOW)
        return "Отменил."
    return "Не знаю такой команды."


QUESTIONS = {
    "send_message": "Отправить в {app_name} для «{to}»: «{text}»? Скажи «да» или «нет».",
    "close_window": "Закрыть текущее окно? Несохранённое пропадёт. Скажи «да» или «нет».",
    "shutdown": "Выключить компьютер? Скажи «да» или «нет».",
    "restart": "Перезагрузить компьютер? Скажи «да» или «нет».",
    "sleep": "Отправить компьютер в сон? Скажи «да» или «нет».",
    "logoff": "Выйти из системы? Скажи «да» или «нет».",
    "close_app": "Закрыть {name}? Несохранённое пропадёт. Скажи «да» или «нет».",
}

YES_RE = re.compile(r"\b(да|подтверждаю|конечно|давай|выполняй|ага|угу|так точно|верно|делай|yes)\b", re.I)
NO_RE = re.compile(r"\b(нет|не надо|отмена|отмени|стоп|не нужно|no)\b", re.I)

_pending: dict = {}


def request_confirm(cmd: dict) -> dict:
    cid = secrets.token_hex(6)
    _pending[cid] = {"cmd": cmd, "expires": time.time() + 90}
    q = QUESTIONS.get(cmd["action"], "Подтверди: да или нет?").format(**cmd.get("args", {}))
    return {"id": cid, "question": q}


def latest_pending() -> str | None:
    """Самое свежее неистёкшее подтверждение (если «да» написали текстом, а не кнопкой)."""
    live = [(v["expires"], k) for k, v in _pending.items() if v["expires"] > time.time()]
    return max(live)[1] if live else None


def confirm(cid: str, spoken: str):
    """Возвращает (выполнено?, текст ответа)."""
    p = _pending.get(cid)
    if not p or p["expires"] < time.time():
        _pending.pop(cid, None)
        return False, "Время на подтверждение вышло. Повтори команду."
    text = normalize(spoken)
    if NO_RE.search(text):
        _pending.pop(cid, None)
        return False, "Отменено."
    if YES_RE.search(text):
        _pending.pop(cid, None)
        return True, execute(p["cmd"])
    return False, "Не расслышал «да». Команда отменена."


def pending_count() -> int:
    now = time.time()
    for k in [k for k, v in _pending.items() if v["expires"] < now]:
        _pending.pop(k, None)
    return len(_pending)

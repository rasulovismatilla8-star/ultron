"""Самопроверка ULTRON: запускает ядро на отдельном порту и проверяет все эндпоинты.

Запуск:  venv\\Scripts\\python.exe tests\\smoke_test.py
Ничего не выполняет на ПК по-настоящему (опасные команды только запрашивают подтверждение).
"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("ALTRON_DATA", tempfile.mkdtemp(prefix="altron-test-"))
os.environ["ALTRON_PORT"] = "8799"
os.environ["ALTRON_HOST"] = "127.0.0.1"
sys.path.insert(0, str(ROOT / "altron-core"))

import httpx  # noqa: E402

import commands  # noqa: E402
import config  # noqa: E402
import reminders  # noqa: E402
import server  # noqa: E402

os.environ["ALTRON_PORT"] = "8799"   # .env мог переопределить порт — ставим тестовый

# Мозг теперь в облаке (Claude): берём зашифрованный ключ из настоящих данных Ультрона (тестовая папка его не содержит).
# Каждый прогон теста стоит несколько центов.
_real_env = Path(os.getenv("APPDATA", "")) / "ALTRON" / ".env"
_key_line = next((ln for ln in (_real_env.read_text(encoding="utf-8").splitlines() if _real_env.exists() else [])
                  if ln.startswith("ANTHROPIC_API_KEY=dpapi:")), "")
if _key_line:
    os.environ["ANTHROPIC_API_KEY"] = _key_line.split("=", 1)[1]
    config.update({"CLAUDE_MODE": "always", "CLAUDE_MODEL": "claude-sonnet-5-5"})

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK]   {name}")
    else:
        fail += 1
        print(f"  [FAIL] {name} {extra}")


print("1. Разбор команд")
cases = {
    "Альтрон, открой браузер": "open_app",
    "открой ютуб": "open_site",
    "сделай громче": "volume",
    "громкость на 30": "volume",
    "выключи компьютер": "shutdown",
    "отправь компьютер в сон": "sleep",
    "напомни через 10 минут проверить почту": "remind",
    "поставь таймер на пять минут": "remind",
    "найди рецепт борща": None,              # ищет сам ALTRON, без браузера
    "найди на ютубе лофи": "open_site",
    "open the browser": "open_app",
    "volume up": "volume",
    "следующий трек": "media",
    "заблокируй компьютер": "lock",
    "как дела": None,
    "сделай скриншот": "screenshot",
    "сверни все окна": "hotkey",
    "напечатай привет": "type_text",
    "запиши в заметки купить хлеб": "note",
    "создай конференцию в зуме": "zoom_start",
    "подключись к конференции 123 456 7890": "zoom_join",
    "включи песню Numb": "youtube_play",
    "напиши диме что я опаздываю": "message_raw",
    "расскажи анекдот": None,
}
for phrase, want in cases.items():
    got = commands.parse(phrase)
    check(f"{phrase!r} → {want}", (got or {}).get("action") == want, f"(получили {got})")

print("2. Напоминания")
for ph, secs in [("через 10 минут проверить почту", 600), ("через полчаса позвонить", 1800),
                 ("через 1 час 20 минут выйти", 4800)]:
    w = reminders.parse_when("напомни " + ph)
    check(f"{ph!r}", w and abs((w[0].timestamp() - time.time()) - secs) < 5, str(w))
w = reminders.parse_when("напомни завтра в 9 утра про встречу")
check("завтра в 9 утра", w and w[0].hour == 9 and w[1] == "встречу", str(w))
w = reminders.parse_when("таймер 5 минут")
check("таймер 5 минут", w is not None, str(w))

print("3. Сервер")
srv = server.make_server()
threading.Thread(target=srv.run, daemon=True).start()
base = "http://127.0.0.1:8799"
for _ in range(50):
    try:
        httpx.get(base + "/app/", timeout=1)
        break
    except Exception:
        time.sleep(0.2)
H = {"Authorization": "Bearer " + config.token()}
c = httpx.Client(timeout=60)

r = c.get(base + "/status")
check("без токена → 401", r.status_code == 401)
r = c.get(base + "/status", headers={"Authorization": "Bearer wrong"})
check("неверный токен → 401", r.status_code == 401)
r = c.get(base + "/status", headers=H)
check("/status с токеном", r.status_code == 200 and r.json()["ok"], r.text[:200])
st = r.json()
print("     мозг:", st["brain"])
r = c.get(base + "/app/")
check("/app/ (интерфейс) открыт без токена", r.status_code == 200 and "ULTRON" in r.text)

r = c.post(base + "/remind", headers=H, json={"text": "через 5 минут выпить воды"})
check("/remind создать", r.status_code == 200 and r.json()["ok"], r.text[:200])
rid = r.json()["item"]["id"]
r = c.get(base + "/remind", headers=H)
check("/remind список", any(i["id"] == rid for i in r.json()["items"]))
r = c.delete(base + f"/remind/{rid}", headers=H)
check("/remind удалить", r.json()["ok"])
r = c.post(base + "/remind", headers=H, json={"in_seconds": 1, "text": "тест события"})
time.sleep(2.5)
check("напоминание сработало", not any(i["text"] == "тест события" for i in reminders.list_all()))

r = c.post(base + "/command", headers=H, json={"quick": "shutdown"})
j = r.json()
check("/command shutdown требует подтверждения", "confirm" in j, str(j))
r = c.post(base + "/confirm", headers=H, json={"id": j["confirm"]["id"], "text": "нет"})
check("/confirm «нет» отменяет", r.json()["ok"] is False and "Отмен" in r.json()["reply"], r.text)

def chat(text, cid=None):
    out = []
    with c.stream("POST", base + "/chat", headers=H, json={"text": text, "confirm_id": cid}) as r:
        for line in r.iter_lines():
            if line.strip():
                out.append(json.loads(line))
    return out

ev = chat("выключи компьютер")
check("/chat опасная команда → confirm", any(e["type"] == "confirm" for e in ev), str(ev))
cid = next(e for e in ev if e["type"] == "confirm")["id"]
ev = chat("нет", cid)
check("/chat подтверждение «нет»", any("Отмен" in e.get("text", "") for e in ev), str(ev))
ev = chat("напомни через 2 минуты встать")
check("/chat напоминание", any("Напомню" in e.get("text", "") for e in ev), str(ev))

t0 = time.time()
ev = chat("Привет! Ответь одним коротким предложением: кто ты?")
reply = "".join(e.get("text", "") for e in ev if e["type"] == "delta")
# ответ идёт потоком по целым предложениям (фильтр повторов) — у короткого ответа может быть один кусок
check("/chat ответ модели (стрим)", len(reply) > 3 and sum(e["type"] == "delta" for e in ev) >= 1, reply)
print(f"     ответ за {time.time() - t0:.1f} с: {reply[:200]}")

ev = chat("Альтрон")
check("приветствие персонажа без «хозяина»", any(e["type"] == "delta" and e["text"] and "хозяин" not in e["text"] for e in ev)
      and any(e["type"] == "persona" for e in ev), str(ev))
ev = chat("Альтрон, привет")
check("отвечает Альтрон (единственный персонаж)", any(e["type"] == "persona" and e.get("key") == "ultron" for e in ev)
      and any(e["type"] == "delta" and e["text"].strip() for e in ev), str(ev))
ev = chat("поставь будильник на 7 утра")
check("будильник ставится", any("Будильник поставлен" in e.get("text", "") for e in ev), str(ev))
chat("отключи будильник")

t0 = time.time()
ev = chat("Найди в интернете, какая столица Австралии")
reply = "".join(e.get("text", "") for e in ev if e["type"] == "delta")
web = [e for e in ev if e["type"] == "meta" and e.get("brain") == "web"]
# с Claude поиск идёт молча внутри ответа (без списка источников); без Claude — через websearch с источниками
check("поиск в интернете без браузера", "анбер" in reply and (bool(web and web[0].get("sources")) or not web), reply)
print(f"     ответ за {time.time() - t0:.1f} с: {reply[:200]}  | источники: {[x['site'] for x in (web[0]['sources'] if web else [])]}")

ev = chat("Hi! Who are you? Answer in one short sentence.")
reply = "".join(e.get("text", "") for e in ev if e["type"] == "delta")
check("ответ по-английски", len(reply) > 3 and sum(ch.isascii() and ch.isalpha() for ch in reply) > len(reply) * 0.5, reply)
print("     EN:", reply[:150])

r = c.get(base + "/tts", headers=H, params={"text": "Проверка голоса."})
check("/tts возвращает звук", r.status_code == 200 and len(r.content) > 2000, f"{r.status_code} {len(r.content)}")
if r.status_code == 200:
    r2 = c.post(base + "/stt", headers=H, files={"file": ("a.mp3", r.content, "audio/mpeg")})
    check("/stt распознаёт свой же голос", r2.status_code == 200 and "провер" in r2.json().get("text", "").lower(), r2.text)

# поиск файлов
import filesearch  # noqa: E402
fr = filesearch.parse_request("найди документ где написано про кокосовое масло")
check("файлы: «где написано» → поиск по тексту", fr and fr["content"] == "кокосовое масло" and fr["kind"] == "doc", str(fr))
check("файлы: «найди в интернете» — не файл", filesearch.parse_request("найди в интернете погоду") is None)
check("файлы: «найди рецепт борща» — не файл", filesearch.parse_request("найди рецепт борща") is None)
check("файлы: опечатка/транслит", "homework" in " ".join(filesearch.variants("хомворк")) or
      any(filesearch.name_score([filesearch.variants("хомворк")], "homework") > 0.6 for _ in [0]))
check("файлы: неправильная раскладка", "отчет" in filesearch.variants("jnxtn"))
tmpdir = Path(tempfile.mkdtemp(prefix="altron-files-"))
(tmpdir / "Kursovaya_rabota_final.docx").write_bytes(b"x")
check("файлы: нечёткое имя", filesearch.name_score([filesearch.variants(w) for w in ["курсовая", "работа"]],
                                                    filesearch.norm("Kursovaya_rabota_final")) > 0.6)
r = c.post(base + "/files/open", headers=H, json={"path": str(tmpdir / "Kursovaya_rabota_final.docx")})
check("файлы: /files/open не открывает то, что не показано", r.status_code == 200 and r.json()["ok"] is False, r.text)
ev = chat("найди файл абракадабра qqxyzzy")
check("файлы: честно говорит «не нашёл»", any("Не нашёл" in e.get("text", "") for e in ev), str(ev)[:300])

# задачи, инструменты, рабочее пространство
import agent  # noqa: E402
import context  # noqa: E402
import tasks  # noqa: E402
import tools  # noqa: E402
check("задача: «открой браузер и найди рецепт»", tasks.wants_task("открой браузер и найди рецепт борща"))
check("задача: цель «подготовь всё для работы»", tasks.wants_task("подготовь всё для работы над пиццерией"))
check("задача: «закрой хром и телеграм»", tasks.wants_task("закрой хром и телеграм"))
check("не задача: «открой браузер»", not tasks.wants_task("открой браузер"))
check("не задача: «найди и включи песню»", not tasks.wants_task("найди и включи песню believer"))
check("не задача: вопрос «что лучше…»", not tasks.wants_task("что лучше: python или javascript?"))
check("«открой проект в vs code» — не работа с кодом",
      not agent.wants_code_work("подготовь всё для работы над пиццерией: открой проект в vs code"))
check("«создай сайт» — работа с кодом", agent.wants_code_work("создай сайт пиццерии"))
check("опасные инструменты всегда спрашивают", tools.TOOLS["close_app"].needs_confirm() and
      tools.TOOLS["power"].needs_confirm() and tools.TOOLS["delete_file"].needs_confirm() and
      tools.TOOLS["run_command"].needs_confirm({"command": "Remove-Item C:\\x -Recurse"}) and
      tools.TOOLS["run_command"].needs_confirm({"command": "git push --force"}))
check("сообщения и обычные команды — без вопроса (так решил владелец)",
      not tools.TOOLS["send_message"].needs_confirm({}) and not tools.TOOLS["run_command"].needs_confirm({"command": "npm install"}))
config.update({"PERM_MEDIA": "deny"})
check("разрешение «запрещено» прячет инструменты", "set_volume" not in [t.name for t in tools.available()] and
      tools.run("set_volume", {"level": 10}).ok is False)
config.update({"PERM_MEDIA": "ask"})
check("разрешение «спрашивать» требует подтверждения", tools.TOOLS["set_volume"].needs_confirm())
config.update({"PERM_MEDIA": "allow"})
check("контекст: «что у меня открыто» без нейросети", (context.answer("что у меня открыто") or "").startswith(("Открыто", "Открытых")))
check("контекст: обычная фраза — не вопрос о ПК", context.answer("расскажи анекдот") is None)
# дословные фразы из журнала 19.11, которые раньше уходили мимо
check("контекст: «посмотри на оперативную память… чем заполнена»", (context.answer(
    "Посмотри на оперативную память в моём компьютере, насколько она заполнена и чем.") or "").startswith("Оперативная"))
check("файлы: «Можна найти меня файл» → поиск файла", filesearch.parse_request("Можна найти меня файл.") is not None)
check("файлы: «Буду найти файл» без названия → пустой запрос (переспросит)",
      (filesearch.parse_request("Буду найти файл.") or {}).get("query") == "")
ev = chat("Можна найти меня файл.")
check("файлы: переспрашивает «Какой файл ищем?»", any("Какой файл" in e.get("text", "") for e in ev), str(ev)[:200])
ev = chat("нет, не надо")
check("файлы: «не надо» отменяет поиск", any("не ищу" in e.get("text", "") for e in ev), str(ev)[:200])
sys.path.insert(0, str(ROOT / "altron-desktop"))
import voice  # noqa: E402
fake = type("F", (), {"BARGE_STOP": voice.VoiceEngine.BARGE_STOP, "now_saying": ""})()


def bc(words, saying=""):
    fake.now_saying = saying
    return voice.VoiceEngine._barge_check(fake, words)


check("перебивание: «Альтрон» → слушать", bc([("альт", 1.0), ("трон", 1.0)]) == "listen")
check("перебивание: «Альтрон, стоп» → замолчать", bc([("альт", 1.0), ("трон", 1.0), ("стоп", 1.0)]) == "stop")
check("перебивание: своё «хватит» в фразе не считается",
      bc([("хватит", 1.0)], "шестнадцати гигабайт хватит с запасом") is None)
check("перебивание: «трон, а стул» не считается", bc([("трон", 1.0), ("стоп", 1.0)]) is None)

# панель U.L.T.R.O.N.: режимы, план, система, жесты, хлопки, секреты
import modes  # noqa: E402
import planner  # noqa: E402
check("режим: «Ультрон, я пришёл» → дом", modes.detect("Ультрон, я пришёл") == ("builtin", "home"))
check("режим: «давай начнём работу» → работа", modes.detect("Ультрон, давай начнём работу") == ("builtin", "work"))
check("режим: «включи режим кино»", modes.detect("включи режим кино") == ("builtin", "movie"))
check("режим: «продолжим вчерашний проект»", modes.detect("продолжим вчерашний проект") == ("continue", None))
check("не режим: «я пришёл к выводу…»", modes.detect("я пришёл к выводу что это плохо") is None)
check("не режим: «что такое английский»", modes.detect("что такое английский язык") is None)
check("план: добавить по голосу", "Добавил" in (planner.command("добавь в план выучить 20 слов") or ""))
check("план: отметить выполненным", "Отметил" in (planner.command("отметь выучить слова выполненным") or ""))
check("«открой панель управления» — не моя панель", server.HUD_RE.search("открой панель управления") is None)
r = c.get(base + "/dashboard", headers=H)
d = r.json() if r.status_code == 200 else {}
check("/dashboard: система и план", r.status_code == 200 and "cpu" in d.get("system", {}) and isinstance(d.get("plan"), list), r.text[:200])
r = c.get(base + "/perf", headers=H)
check("/perf: процесс Ультрона", r.status_code == 200 and r.json()["self"]["ram_mb"] > 0, r.text[:200])
r = c.post(base + "/plan", headers=H, json={"text": "проверка панели"})
pid = next((i["id"] for i in r.json().get("plan", []) if i["text"] == "проверка панели"), None)
check("/plan: добавить, отметить, удалить", pid and c.patch(base + f"/plan/{pid}", headers=H, json={"done": True}).status_code == 200
      and c.delete(base + f"/plan/{pid}", headers=H).status_code == 200)
r = c.put(base + "/memory", headers=H, json={"add": "Любит зелёный чай"})
ok1 = any(f["text"] == "Любит зелёный чай" for f in r.json().get("facts", []))
r = c.put(base + "/memory", headers=H, json={"old": "Любит зелёный чай", "new": ""})
check("/memory: добавить и удалить факт", ok1 and not any(f["text"] == "Любит зелёный чай" for f in r.json().get("facts", [])))
r = c.get(base + "/app/hud.html")
check("/app/hud.html открывается", r.status_code == 200 and "U.L.T.R.O.N." in r.text)
enc = config.protect("sk-test-123")
check("ключ API шифруется DPAPI", enc.startswith("dpapi:") and config.unprotect(enc) == "sk-test-123" and "sk-test" not in enc)
import numpy as np  # noqa: E402
from clap import ClapDetector  # noqa: E402
_rng = np.random.default_rng(3)


def _clap(n=960):
    t = np.arange(n) / 16000
    return np.convolve(_rng.normal(0, 1, n), [1, -0.9], "same") * np.exp(-t / 0.012) * 9000


def _clap_run(times, sec=3.0):
    s = _rng.normal(0, 60, int(16000 * sec))
    for at in times:
        i = int(at * 16000)
        s[i:i + 960] += _clap()
    x = np.clip(s, -32768, 32767).astype(np.int16)
    det = ClapDetector(0.5)
    return sum(det.feed(x[i:i + 1600]) for i in range(0, len(x), 1600))


check("хлопки: два → активация", _clap_run([1.0, 1.4]) == 1)
check("хлопки: один → ничего", _clap_run([1.0]) == 0)
check("хлопки: три подряд → ничего", _clap_run([0.8, 1.15, 1.5]) == 0)


def _clap_room(gap=0.4, rt60=0.3, amp=8000):
    """Хлопки с эхом комнаты и в случайном месте кадра — как в жизни (19.11 детектор их не слышал)."""
    s = _rng.normal(0, 60, int(16000 * 3.5))
    for at in (1.0 + _rng.uniform(0, 0.01), 1.0 + gap):
        n = 8000
        t = np.arange(n) / 16000
        dry = np.convolve(_rng.normal(0, 1, n), [1, -0.9], "same") * np.minimum(1, t / 0.001) * np.exp(-t / 0.01)
        ir = _rng.normal(0, 1, int(16000 * rt60)) * np.exp(-6.9 * np.arange(int(16000 * rt60)) / (16000 * rt60))
        ir[0] = 8
        wet = np.convolve(dry, ir)[:n]
        i = int(at * 16000)
        s[i:i + n] += (wet / np.abs(wet).max() * amp)[:len(s) - i]
    x = np.clip(s, -32768, 32767).astype(np.int16)
    det = ClapDetector(0.5)
    return sum(det.feed(x[i:i + 1600]) for i in range(0, len(x), 1600))


check("хлопки: с эхом комнаты срабатывают (≥8 из 10)", sum(_clap_room() > 0 for _ in range(10)) >= 8)
r = c.get(base + "/app/mini.html")
check("/app/mini.html — новое окошко в углу", r.status_code == 200 and "U.L.T.R.O.N." in r.text and "btnFull" in r.text)
check("режим окна по умолчанию — во весь экран", config.DEFAULTS.get("UI_MODE") == "full")
from gestures import GestureTracker, classify  # noqa: E402


def _hand(ext=(1, 1, 1, 1), push=0.0, flick=0.0, dx=0.0):
    """Синтетическая рука: push — кончик указательного подался к камере, flick — «клюнул» вниз."""
    lm = [(0.0, 0.0, 0.0)] * 21
    lm[0] = (0.5 + dx, 0.9, 0.0)
    for k, (tip, pip, mcp) in enumerate([(8, 6, 5), (12, 10, 9), (16, 14, 13), (20, 18, 17)]):
        x = 0.44 + 0.06 * k + dx
        lm[mcp], lm[pip], lm[pip + 1] = (x, 0.7, 0.0), (x, 0.6, 0.0), (x, 0.55 if ext[k] else 0.68, 0.0)
        lm[tip] = (x, 0.45 if ext[k] else 0.72, 0.0)
    lm[8] = (lm[8][0], lm[8][1] + flick, -push)
    lm[1], lm[2], lm[3], lm[4] = (0.42 + dx, 0.82, 0), (0.38 + dx, 0.75, 0), (0.36 + dx, 0.7, 0), (0.3 + dx, 0.66, 0)
    return lm


def _events(frames, step=0.066):
    tr = GestureTracker()
    return [e for e in (tr.update(lm, t=50 + i * step)["event"] for i, lm in enumerate(frames)) if e]


_P = (1, 0, 0, 0)
check("жесты: ладонь / указательный / кулак", [classify(_hand()), classify(_hand(_P)), classify(_hand((0, 0, 0, 0)))]
      == ["palm", "point", "fist"])
check("жесты: тычок вперёд → нажатие", _events([_hand(_P)] * 12 + [_hand(_P, push=0.08)] * 2 + [_hand(_P)] * 6) == ["tap"])
check("жесты: палец «клюнул» вниз → нажатие", _events([_hand(_P)] * 12 + [_hand(_P, flick=0.08)] * 2 + [_hand(_P)] * 6) == ["tap"])
check("жесты: два тычка → двойное", _events([_hand(_P)] * 12 + [_hand(_P, push=0.08)] * 2 + [_hand(_P)] * 4
                                           + [_hand(_P, push=0.08)] * 2 + [_hand(_P)] * 4) == ["tap", "double_tap"])
check("жесты: тычок и задержать → правая кнопка", _events([_hand(_P)] * 12 + [_hand(_P, push=0.08)] * 20) == ["tap", "tap_hold"])
check("жесты: просто водить пальцем — не нажатие", _events([_hand(_P, dx=0.01 * i) for i in range(30)]) == [])
check("жесты: ладонь 1 с → назад", _events([_hand()] * 20) == ["back"])
check("жесты: кулак 1 с → выход", _events([_hand((0, 0, 0, 0))] * 20) == ["exit"])
# управление Windows рукой (без настоящей мыши — подменный «бэкенд»)
from handmouse import HandMouse  # noqa: E402


class _FakeWin:
    def __init__(self):
        self.log = []

    def screen(self):
        return (1920, 1080)

    def move(self, x, y):
        self.log.append("move")

    def click(self, right=False, double=False):
        self.log.append("right" if right else "click")

    def keys(self, *k):
        self.log.append("+".join(k))


def _hm(frames, hold=1.0):
    tr, fw = GestureTracker(hold_sec=hold), _FakeWin()
    hm = HandMouse(fw)
    hm.start()
    for i, lm in enumerate(frames):
        hm.feed(tr.update(lm, t=200 + i * 0.066), t=200 + i * 0.066)
    return [x for x in fw.log if x != "move"], fw.log.count("move"), hm.active


check("рука-мышь: палец двигает курсор", _hm([_hand(_P)] * 6)[1] == 6)
check("рука-мышь: тычок → клик", _hm([_hand(_P)] * 12 + [_hand(_P, push=0.08)] * 2 + [_hand(_P)] * 4)[0] == ["click"])
check("рука-мышь: два тычка → двойной клик", _hm([_hand(_P)] * 12 + [_hand(_P, push=0.08)] * 2 + [_hand(_P)] * 4
                                                  + [_hand(_P, push=0.08)] * 2 + [_hand(_P)] * 3)[0] == ["click", "click"])
check("рука-мышь: тычок и держать → правая кнопка", "right" in _hm([_hand(_P)] * 12 + [_hand(_P, push=0.08)] * 20)[0])
check("рука-мышь: ладонь 1 с → назад к голограммам", _hm([_hand()] * 20)[2] is False)
check("жесты: два пальца распознаются (прокрутка)", classify(_hand((1, 1, 0, 0))) == "two")
check("жесты: взмах, даже если рука пропала на 2 кадра", _events([_hand(dx=-0.06 * i) for i in range(4)] + [None, None]) == ["swipe_right"])
check("жесты: медленно наклонил палец — не нажатие",
      _events([_hand(_P)] * 12 + [_hand(_P, flick=0.004 * i) for i in range(20)]) == [])
_fw = _FakeWin()
_fw.wheel = lambda d: _fw.log.append(f"wheel{d}")
_hmr = HandMouse(_fw)
_hmr.start(region=(100, 100, 800, 600))
_x, _y = _hmr.to_screen(0.5, 0.45)
check("голограмма: курсор ходит только по окну", 100 <= _x <= 900 and 100 <= _y <= 700)
_trr = GestureTracker()
for _i in range(8):
    _hmr.feed(_trr.update(_hand((1, 1, 0, 0), dx=0.0) if _i < 2 else [(x, y - 0.03 * _i, z) for x, y, z in _hand((1, 1, 0, 0))],
                          t=400 + _i * 0.066), t=400 + _i * 0.066)
check("голограмма: два пальца вверх → прокрутка колёсиком", any(str(e).startswith("wheel") for e in _fw.log), str(_fw.log))

# облачный мозг: перевод сообщений формата Ollama в формат Claude (без настоящих запросов)
import claude  # noqa: E402
_sys, _out = claude.convert([
    {"role": "system", "content": "Ты Ультрон."},
    {"role": "user", "content": "открой блокнот"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "toolu_A", "function": {"name": "open_app", "arguments": {"name": "блокнот"}}}]},
    {"role": "tool", "content": "открыт", "tool_name": "open_app"},
    {"role": "assistant", "content": "", "_claude": [{"type": "thinking", "thinking": "", "signature": "S"},
                                                    {"type": "tool_use", "id": "toolu_B", "name": "observe", "input": {}}]},
    {"role": "system", "content": "проверь"}])
check("Claude: system отдельно, роли чередуются", _sys == "Ты Ультрон." and [m["role"] for m in _out] == ["user", "assistant", "user", "assistant", "user"])
check("Claude: результат инструмента привязан к вызову", _out[2]["content"][0].get("tool_use_id") == "toolu_A")
check("Claude: блоки размышлений возвращаются как есть", _out[3]["content"][0].get("signature") == "S")
check("Claude: незакрытый вызов получает заглушку", _out[4]["content"][0].get("tool_use_id") == "toolu_B")
check("Claude: облачный мозг включён (ключ есть, режим «всегда»)", claude.active() == bool(_key_line))

# конец разговора
check("конец: «всё, спасибо» → короткий ответ", server.end_reply("Всё, спасибо") not in (None, ""))
check("конец: «хватит» → молча", server.end_reply("хватит") == "")
check("не конец: «спасибо, а теперь открой браузер»", server.end_reply("спасибо, а теперь открой браузер") is None)
check("не конец: «стоп, а как это работает?»", server.end_reply("стоп, а как это работает?") is None)
check("не конец: просто «окей»", server.end_reply("окей") is None)
ev = chat("Всё, спасибо")
check("конец: /chat помечает разговор законченным", any(e["type"] == "done" and e.get("end") for e in ev), str(ev)[:200])
_f = type("F", (), {"BARGE_STOP": voice.VoiceEngine.BARGE_STOP, "now_saying": ""})()
check("перебивание: «спасибо» во время речи → замолчать", voice.VoiceEngine._barge_check(_f, [("спасибо", 1.0)]) == "stop")

r = c.get(base + "/settings", headers=H)
check("/settings", r.status_code == 200 and "WAKE_SENSITIVITY" in r.json()["settings"])
r = c.get(base + "/history", headers=H)
check("/history память", len(r.json()["messages"]) >= 2)

print(f"\nИтог: {ok} OK, {fail} ошибок")
srv.should_exit = True
sys.exit(1 if fail else 0)

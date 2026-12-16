"""Настройки ULTRON.

Порядок приоритета: data/settings.json (меняется из окна «Настройки»)
→ файл .env в корне проекта → значения по умолчанию ниже.
"""
import json
import os
import secrets
import threading
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
# Личные данные (токен, история, настройки) живут отдельно от программы,
# чтобы переустановка или обновление их не стирали: %APPDATA%\ALTRON
DATA = Path(os.getenv("ALTRON_DATA") or (Path(os.getenv("APPDATA", str(ROOT))) / "ALTRON"))
DATA.mkdir(parents=True, exist_ok=True)
LOGS = DATA / "logs"
LOGS.mkdir(exist_ok=True)
ENV_FILE = DATA / ".env"
SETTINGS_FILE = DATA / "settings.json"

DEFAULTS = {
    "ALTRON_HOST": "0.0.0.0",      # 0.0.0.0 — доступен с телефона в домашней Wi-Fi
    "ALTRON_PORT": "8765",
    "OLLAMA_URL": "http://127.0.0.1:11434",
    "OLLAMA_MODEL": "qwen3:8b",
    "ANTHROPIC_API_KEY": "",
    "CLAUDE_MODEL": "claude-haiku-5-5",  # облачный мозг: claude-opus-5-5 | claude-sonnet-5-5 | claude-haiku-5-5
    "CLAUDE_MODE": "always",        # always — облачный мозг (Claude / Groq / OpenRouter / Gemini) | auto | off — локальная Ollama
    "WHISPER_MODEL": "models/whisper-turbo",  # точная модель (на видеокарте); без GPU — small
    "WHISPER_DEVICE": "auto",       # cpu | cuda | auto
    "STT_ENGINE": "auto",           # auto — Groq-облако, если есть ключ (точнее и быстрее), иначе локальный Whisper | local — только локально
    "GROQ_STT_MODEL": "whisper-large-v3-turbo",  # облачное распознавание речи Groq (бесплатный лимит, тот же ключ GROQ_API_KEY)
    "TTS_ENGINE": "silero",         # silero — живые офлайн-голоса | piper — проще | edge — онлайн-голос | elevenlabs — облачный живой голос (нужен ключ)
    "PIPER_VOICE": "ru_RU-denis-medium",  # голос ALTRON (denis / ruslan / dmitri)
    "TTS_VOICE": "ru-RU-DmitryNeural",
    "TTS_VOICE_EN": "en-GB-RyanNeural",  # голос для ответов по-английски
    "HOME_CITY": "Москва",         # город для «скажи погоду» без названия города
    "LANGUAGES": "ru,en",           # языки распознавания речи: "ru,en" или только "ru"
    "CLAP_ENABLED": "1",            # активация двумя хлопками
    "CLAP_SENSITIVITY": "0.5",      # 0.2 — только громкие чёткие хлопки, 0.9 — ловит и тихие
    "BRAIN_PROVIDER": "anthropic",  # мозг: anthropic (ключ Claude) | openrouter | groq | gemini (все модели в облаке)
    "OPENROUTER_BRAIN_MODEL": "anthropic/claude-sonnet-5.5",   # модель мозга через OpenRouter
    "GROQ_BRAIN_MODEL": "",         # модель мозга через Groq (бесплатный лимит, ключ console.groq.com)
    "GEMINI_BRAIN_MODEL": "",       # модель мозга через Google AI Studio (бесплатный лимит, ключ aistudio.google.com)
    "ROOM_ASK": "1",                # Agent Room: перед работой креатор задаёт 2-4 уточняющих вопроса
    "ROOM_OPEN_RESULT": "1",        # готовый сайт/игру сразу открыть в браузере
    "ROOM_CODER": "nvidia/nemotron-3-ultra-550b-a55b:free",                 # Agent Room: кодер
    "ROOM_RESEARCHER": "google/gemma-4-31b-it:free",               # ресерчер (ищет в интернете)
    "ROOM_ANALYST": "google/gemma-4-26b-a4b-it:free",           # аналитик
    "ROOM_TESTER": "nvidia/nemotron-3.5-super-vl:free",   # тестер
    "ROOM_CREATOR": "meta/muse-ember-1.1:free",                        # креатор: идеи, подзадачи, концепции
    "PROJECTS_DIR": "",             # куда класть созданные проекты (пусто — папка пользователя, его портфолио)
    "ROOM_WEB": "free",            # интернет ресерчера: free (свой поиск Ультрона) | openrouter (платный) | off
    "ROOM_AUTO": "1",               # тяжёлые задачи («напиши и проверь») Ультрон сам отдаёт команде агентов
    "STARTUP_GREETING": "1",        # при запуске сказать «Босс, я на связи…» и выслушать задачу
    "VSCODE_EXTENSIONS": "anthropic.claude-code, ms-python.python, esbenp.prettier-vscode, dbaeumer.vscode-eslint, ritwickdey.liveserver",
    "CLAUDE_DESKTOP_APP": "",       # ID приложения Claude Desktop (пусто — стандартный из Microsoft Store)
    "CAMERA_INDEX": "0",            # какая камера: 0 — встроенная, 1/2 — USB-камера или телефон (DroidCam, Camo, Связь с телефоном)
    "CAMERA_NIGHT": "0",            # ночной режим камеры: светлее в темноте, но ≤16 кадров/с
    "CAMERA_ALLOWED": "0",          # камера: 0 — запрещена, 1 — только по просьбе / в режиме жестов
    "GESTURES_SHOW_PREVIEW": "1",   # показывать картинку с камеры в панели, пока включён режим жестов
    "GESTURE_RIGHT_CLICK_SEC": "1", # тычок и задержать столько секунд — правая кнопка мыши
    "GESTURE_TAP_SENSITIVITY": "0.5",  # чувствительность тычка: 0,2 — только чёткий, 0,9 — лёгкий
    "HOLO_ALPHA": "215",            # прозрачность окна-голограммы: 255 — непрозрачное, 150 — очень прозрачное
    "HUD_ON_START": "0",            # открывать большую панель при запуске
    "UI_MODE": "full",              # где разговор: full — панель во весь экран, corner — окошко в углу
    "VOICE_RATE": "medium",         # темп голоса: slow | medium | fast
    "OLLAMA_KEEP_ALIVE": "30m",     # сколько держать модель в памяти после последнего вопроса
    "ENGLISH_URL": "",              # платформа для режима английского (например duolingo.com)
    "ENGLISH_BRIGHTNESS": "",       # яркость экрана в режиме английского (пусто — не трогать)
    "MOVIE_APP": "",                # плеер для режима кино (пусто — VLC или YouTube)
    "BARGE_IN": "1",                # перебить голосом: «Альтрон» / «стоп» во время его речи
    "SPEAK_MAX_SENTENCES": "6",     # сколько предложений длинного ответа читать вслух (0 — всё)
    "PROACTIVE": "1",               # сам предупреждать: батарея, место на диске, нехватка памяти
    "THINK_ANALYSIS": "1",          # сложные вопросы («что лучше», «почему») — сначала обдумать (~20 с)
    "ELEVEN_VOICE_ID": "JBFqnCBsd6RMkjVDRZzb",  # голос ElevenLabs (George — спокойный рассказчик)
    "ELEVEN_MODEL": "eleven_flash_v2_5",       # flash — самый быстрый; eleven_multilingual_v2 — чуть живее, медленнее
    "ELEVEN_SPEED": "1.0",          # скорость речи ElevenLabs 0,7…1,2
    "VOICE_STYLE": "ai",            # ai — голос ИИ из кино (студия + лёгкое пространство) | studio — чистый студийный | soft — прежний мягкий | classic — металлический
    "SILERO_SPEAKER": "",           # диктор Silero: aidar (по умолчанию) | eugene
    "TTS_RATE": "-4%",
    "TTS_PITCH": "-6Hz",
    "MIC_DEVICE": "auto",           # auto или часть названия микрофона
    "WAKE_ENABLED": "1",
    "WAKE_SENSITIVITY": "0.55",     # 0.3 — ловит всё, 0.9 — только чёткое «Альтрон»
    "HIDE_AFTER_SECONDS": "6",
    "SILENCE_SECONDS": "0.7",       # пауза после речи до обрезки фразы: меньше = быстрее реакция
    "SPEAK_REPLIES": "1",
    "REMOTE_TUNNEL": "off",         # off | cloudflare
    "HISTORY_KEEP": "40",           # сколько последних реплик помнить дословно (старое сжимается)
    "PERSONA": "ultron",
    "VISION_MODEL": "qwen3-vl:4b-instruct",  # «глаза»: модель для снимков экрана
    "VISION_ENABLED": "0",          # всегда-включённое зрение: ALTRON фоном понимает, что на экране (по умолчанию выкл)
    "VISION_MODE": "balanced",      # eco | balanced | performance — как часто смотреть на активное окно
    "VISION_EXCLUDE": "",           # приложения, которые Vision не отслеживает (через запятую, помимо встроенного списка)
    "VISION_OCR": "0",              # распознавать текст на экране локально (если установлен движок) — выкл по умолчанию
}

# Ключи, которые можно менять из окна настроек (без перезапуска)
EDITABLE = {
    "OLLAMA_MODEL", "CLAUDE_MODE", "CLAUDE_MODEL", "TTS_ENGINE", "VOICE_STYLE", "SILERO_SPEAKER", "PIPER_VOICE", "TTS_VOICE", "TTS_VOICE_EN", "LANGUAGES", "HOME_CITY", "TTS_RATE", "TTS_PITCH",
    "MIC_DEVICE", "WAKE_ENABLED", "WAKE_SENSITIVITY", "HIDE_AFTER_SECONDS", "SILENCE_SECONDS", "STT_ENGINE", "GROQ_STT_MODEL",
    "SPEAK_REPLIES", "REMOTE_TUNNEL", "PERSONA", "VISION_MODEL", "THINK_ANALYSIS",
    "BARGE_IN", "SPEAK_MAX_SENTENCES", "PROACTIVE",
    "CLAP_ENABLED", "CLAP_SENSITIVITY", "CAMERA_ALLOWED", "GESTURES_SHOW_PREVIEW", "GESTURE_RIGHT_CLICK_SEC", "GESTURE_TAP_SENSITIVITY", "HOLO_ALPHA", "HUD_ON_START", "VOICE_RATE", "UI_MODE",
    "OLLAMA_KEEP_ALIVE", "ELEVEN_VOICE_ID", "ELEVEN_MODEL", "ELEVEN_SPEED", "ENGLISH_URL", "ENGLISH_BRIGHTNESS", "MOVIE_APP",
    "BRAIN_PROVIDER", "OPENROUTER_BRAIN_MODEL", "GROQ_BRAIN_MODEL", "GEMINI_BRAIN_MODEL", "ROOM_ASK", "ROOM_OPEN_RESULT", "ROOM_CODER", "ROOM_RESEARCHER", "ROOM_ANALYST", "ROOM_TESTER",
    "ROOM_CREATOR", "ROOM_AUTO", "ROOM_WEB", "PROJECTS_DIR",
    "STARTUP_GREETING", "VSCODE_EXTENSIONS", "CLAUDE_DESKTOP_APP",
    "VISION_ENABLED", "VISION_MODE", "VISION_EXCLUDE", "VISION_OCR",
    "CAMERA_INDEX", "CAMERA_NIGHT", "PERM_SYSTEM", "PERM_APPS", "PERM_FILES", "PERM_WEB", "PERM_MEDIA", "PERM_VSCODE", "PERM_REMINDERS",
    "PERM_MESSAGES", "PERM_TERMINAL", "PERM_COMPUTER", "PERM_POWER",
}

_lock = threading.Lock()


def _ensure_env():
    """Создаёт .env с новым токеном при первом запуске."""
    if not ENV_FILE.exists():
        token = secrets.token_urlsafe(24)
        lines = [
            "# Личные настройки ULTRON. Не показывай этот файл никому.",
            "# Ключи можно вписать сюда открытым текстом — при запуске они сами зашифруются (Windows DPAPI).",
            "# Удобнее — в окне: Настройки → «Модель ИИ» и «OpenRouter и Agent Room».",
            f"ALTRON_TOKEN={token}",
            "ALTRON_PORT=8765",
            "# Мозг: ключ Claude (console.anthropic.com) ИЛИ бесплатный Groq (console.groq.com/keys)",
            "ANTHROPIC_API_KEY=",
            "GROQ_API_KEY=",
            "# Agent Room — бесплатный ключ OpenRouter (openrouter.ai/keys)",
            "OPENROUTER_API_KEY=",
            "# Распознавание речи на своём ПК (запасное, если нет Groq): cpu | cuda | auto",
            "WHISPER_DEVICE=auto",
        ]
        ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    load_dotenv(ENV_FILE, override=True)
    if not os.getenv("ALTRON_TOKEN"):
        token = secrets.token_urlsafe(24)
        with open(ENV_FILE, "a", encoding="utf-8") as f:
            f.write(f"\nALTRON_TOKEN={token}\n")
        os.environ["ALTRON_TOKEN"] = token


_ensure_env()


def _load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def get(key: str) -> str:
    s = _load_settings()
    if key in s and key in EDITABLE:
        return str(s[key])
    v = os.getenv(key, DEFAULTS.get(key, ""))
    return unprotect(v) if v.startswith("dpapi:") else v


# ---------------------------------------------------------------- секреты (ключи API) — шифрование Windows DPAPI
# Значение в .env хранится как «dpapi:<base64>»: расшифровать его может только эта учётная запись Windows
# на этом компьютере. Скопированный куда-то .env ключ не выдаст.
SECRET_KEYS = ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY")


def _blob(data: bytes):
    import ctypes
    import ctypes.wintypes as wt

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    return BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf, BLOB


def protect(text: str) -> str:
    import base64
    import ctypes
    if not text:
        return ""
    src, _keep, BLOB = _blob(text.encode("utf-8"))
    out = BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), "ULTRON", None, None, None, 0x1, ctypes.byref(out)):
        raise OSError("CryptProtectData failed")
    try:
        return "dpapi:" + base64.b64encode(ctypes.string_at(out.pbData, out.cbData)).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def unprotect(value: str) -> str:
    import base64
    import ctypes
    try:
        src, _keep, BLOB = _blob(base64.b64decode(value[len("dpapi:"):]))
        out = BLOB()
        if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):
            return ""
        try:
            return ctypes.string_at(out.pbData, out.cbData).decode("utf-8")
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)
    except Exception:
        return ""


def set_secret(key: str, value: str):
    set_env(key, protect(value.strip()) if value.strip() else "")


def protect_env_secrets() -> int:
    """Ключи, записанные в .env открытым текстом, переписываем зашифрованными (один раз, при запуске)."""
    n = 0
    for k in SECRET_KEYS:
        v = os.getenv(k, "")
        if v and not v.startswith("dpapi:"):
            try:
                set_secret(k, v)
                n += 1
            except Exception:
                pass
    return n


def secret_status(key: str) -> str:
    v = os.getenv(key, "")
    return "encrypted" if v.startswith("dpapi:") else ("plain" if v else "empty")


def get_float(key: str) -> float:
    try:
        return float(get(key))
    except ValueError:
        return float(DEFAULTS.get(key, "0"))


def get_bool(key: str) -> bool:
    return get(key).strip().lower() in ("1", "true", "yes", "on", "да")


def all_editable() -> dict:
    return {k: get(k) for k in sorted(EDITABLE)}


def update(values: dict) -> dict:
    with _lock:
        s = _load_settings()
        for k, v in values.items():
            if k in EDITABLE:
                s[k] = str(v)
        SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    return all_editable()


def set_env(key: str, value: str):
    """Меняет (или добавляет) строку KEY=value в .env."""
    with _lock:
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
        for i, ln in enumerate(lines):
            if ln.split("=", 1)[0].strip() == key:
                lines[i] = f"{key}={value}"
                break
        else:
            lines.append(f"{key}={value}")
        ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.environ[key] = value


def token() -> str:
    return os.getenv("ALTRON_TOKEN", "")


def path(rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p

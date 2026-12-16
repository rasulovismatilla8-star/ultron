"""Зрение: снимок экрана для нейросети со «глазами» (qwen3-vl).

Экран снимается ТОЛЬКО по просьбе: горячая клавиша (Ctrl+Alt+E) или фраза «что у меня на экране?».
Снимки не сохраняются на диск — последний живёт в памяти 15 секунд, чтобы ответить на этот же вопрос.
"""
import base64
import io
import logging
import re
import threading
import time

log = logging.getLogger("altron.screen")

_last = {"ts": 0.0, "b64": None}
_lock = threading.Lock()

# Перед снимком окно ассистента прячется (его задаёт приложение для ПК): fn(grab) -> результат grab()
hide_window_for = None

SCREEN_RE = re.compile(
    r"(что (у меня )?(сейчас )?на экране|(посмотри|глянь|взгляни)\w*\s+(на\s+)?(экран|сюда|что (тут|здесь|у меня))|"
    r"на (моём|моем|этом) экране|с экрана|что (тут|здесь) (написано|происходит|за ошибка|не так)|"
    r"(прочитай|переведи|объясни)\w* (что )?(тут|здесь|на экране|с экрана)|что (это|за) (ошибка|окно)\b.*экран|"
    r"видишь (ли )?(мой )?экран|what'?s on (my )?screen|look at (my )?screen)", re.I)


def wants_screen(text: str) -> bool:
    return bool(SCREEN_RE.search(text or ""))


def _grab(max_w: int = 1600) -> str:
    from PIL import ImageGrab
    img = ImageGrab.grab(all_screens=False)          # основной монитор
    if img.width > max_w:
        img = img.resize((max_w, round(img.height * max_w / img.width)))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def capture() -> str:
    """Снимок основного экрана (JPEG, base64). Окно ассистента на время снимка прячется."""
    with _lock:
        b64 = hide_window_for(_grab) if hide_window_for else _grab()
        _last.update(ts=time.time(), b64=b64)
        log.info("screen captured (%d KB)", len(b64) * 3 // 4 // 1024)
        return b64


def recent(max_age: float = 15) -> str | None:
    """Снимок, сделанный только что (горячей клавишей), — чтобы не снимать второй раз."""
    if _last["b64"] and time.time() - _last["ts"] < max_age:
        return _last["b64"]
    return None


def forget():
    _last.update(ts=0.0, b64=None)

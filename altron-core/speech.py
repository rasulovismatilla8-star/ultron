"""Речь ULTRON: распознавание (faster-whisper, локально) и синтез голоса (Piper / edge-tts).

- STT работает полностью на ПК: модель лежит в папке models/whisper-small.
- TTS: edge-tts (голос ru-RU-DmitryNeural) — нужен интернет. Если интернета нет,
  используется встроенный голос Windows (SAPI), чтобы ассистент не онемел.
- Голос Альтрона: живой Silero с металлическим тембром, эмоция меняет темп и высоту.
"""
import asyncio
import glob
import hashlib
import io
import json
import logging
import os
import re
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np

import config

log = logging.getLogger("altron.speech")

# ---------------------------------------------------------------- STT

_whisper = None
_whisper_lock = threading.Lock()
_whisper_device = "cpu"


def _add_cuda_dlls():
    """Библиотеки CUDA для распознавания на видеокарте: берём их из Ollama (она уже установлена)
    или из пакетов nvidia-* в Python, если они есть."""
    # своя копия библиотек CUDA (перенесена из Ollama, когда её удалили), затем — Ollama, если стоит
    dirs = [str(config.ROOT / "cuda"),
            os.path.join(os.getenv("LOCALAPPDATA", ""), "Programs", "Ollama", "lib", "ollama", "cuda_v12")]
    for sp in sys.path:
        dirs += glob.glob(os.path.join(sp, "nvidia", "*", "bin"))
    for d in dirs:
        if os.path.isdir(d):
            try:
                os.add_dll_directory(d)
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            except Exception:
                pass


def _model_path() -> str:
    want = config.path(config.get("WHISPER_MODEL"))
    if (want / "model.bin").exists():
        return str(want)
    return str(config.ROOT / "models" / "whisper-small")


def whisper_model():
    global _whisper, _whisper_device
    with _whisper_lock:
        if _whisper is not None:
            return _whisper
        from faster_whisper import WhisperModel
        want = config.get("WHISPER_DEVICE").lower()
        tries = []
        if want in ("auto", "cuda", "gpu"):
            _add_cuda_dlls()
            tries.append((_model_path(), "cuda", "int8_float16"))
        # без видеокарты большая модель слишком медленная — берём small на процессоре
        tries.append((str(config.ROOT / "models" / "whisper-small"), "cpu", "int8"))
        last = None
        for path, dev, ct in tries:
            try:
                m = WhisperModel(path, device=dev, compute_type=ct, cpu_threads=4)
                list(m.transcribe(np.zeros(16000, dtype=np.float32), language="ru")[0])  # пробный прогон
                _whisper, _whisper_device = m, f"{dev} ({os.path.basename(path)})"
                log.info("whisper loaded: %s", _whisper_device)
                return m
            except Exception as e:
                last = e
                log.warning("whisper %s on %s failed: %s", os.path.basename(path), dev, e)
        raise RuntimeError(f"Не удалось загрузить Whisper: {last}")


def whisper_device() -> str:
    return _whisper_device if _whisper is not None else "не загружен"


PROMPT = "Альтрон, открой браузер. Альтрон, какая погода? Напомни через 10 минут."
PROMPT_EN = "Ultron, open the browser. Ultron, what's the weather?"


def decode_any(data: bytes) -> np.ndarray:
    """Байты любого аудио (webm/opus с телефона, m4a, ogg, mp3, wav) → float32 моно 16 кГц."""
    try:
        import miniaudio
        d = miniaudio.decode(data, output_format=miniaudio.SampleFormat.FLOAT32, nchannels=1, sample_rate=16000)
        return np.frombuffer(d.samples, dtype=np.float32).copy()
    except Exception:
        pass
    import av
    out = []
    with av.open(io.BytesIO(data)) as box:
        stream = next(s for s in box.streams if s.type == "audio")
        res = av.AudioResampler(format="flt", layout="mono", rate=16000)
        for frame in box.decode(stream):
            for f in res.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
        for f in res.resample(None):
            out.append(f.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.float32) if out else np.zeros(0, np.float32)


def pick_language(m, audio) -> str:
    langs = [x.strip() for x in (config.get("LANGUAGES") or "ru,en").split(",") if x.strip()]
    if len(langs) == 1:
        return langs[0]
    try:
        _lang, _p, probs = m.detect_language(audio)
        probs = dict(probs)
    except Exception:
        return "ru"
    # английский — только если Whisper в нём уверен, иначе русский (короткие фразы часто «путаются»)
    if "en" in langs and probs.get("en", 0) > 0.5 and probs.get("en", 0) > probs.get("ru", 0):
        return "en"
    return "ru" if "ru" in langs else langs[0]


# Типичные «галлюцинации» Whisper на тишине и шуме (фразы из субтитров видео)
HALLUCINATION_RE = re.compile(
    r"(?i)(субтитр\w*|продолжение следует|до встречи|спасибо за (просмотр|внимание)|подписывайтесь|"
    r"ставьте лайк|dimatorzok|amara\.org|thanks for watching|subtitles by)")
NAMES_HINT = "Альтрон."


def _dedupe(text: str) -> str:
    """«Поставь песню Джонни. Поставь песню Джонни.» → одна фраза (Whisper иногда повторяет кусок)."""
    parts = re.split(r"(?<=[.!?…])\s+", text.strip())
    out = []
    for p in parts:
        cur = p.strip(" .!?…").lower()
        if out and len(cur) > 3 and out[-1].strip(" .!?…").lower().endswith(cur):
            continue
        out.append(p)
    return " ".join(out)


# ---------------------------------------------------------------- Groq: облачное распознавание речи
# Whisper large-v3-turbo в облаке Groq: точнее локальной small-модели и отвечает за доли секунды.
# Тот же ключ GROQ_API_KEY, что и для мозга. Нет ключа / нет сети → тихо падаем на локальный Whisper.
_groq_stt = {"bad_until": 0.0}


def groq_key() -> str:
    return (config.get("GROQ_API_KEY") or "").strip()


def groq_stt_ready() -> bool:
    if (config.get("STT_ENGINE") or "auto").lower() == "local":
        return False
    k = groq_key()
    if not k or len(k) < 20:
        return False
    return time.time() > _groq_stt["bad_until"]


def _f32_to_wav(audio: np.ndarray, sr: int = 16000) -> bytes:
    pcm = np.clip(audio, -1.0, 1.0)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((pcm * 32767).astype(np.int16).tobytes())
    return out.getvalue()


def _groq_transcribe(audio: np.ndarray, lang: str) -> str:
    """Распознаёт фразу в облаке Groq. Бросает исключение при сбое — вызывающий падает на локальный Whisper."""
    import httpx
    model = (config.get("GROQ_STT_MODEL") or "whisper-large-v3-turbo").strip()
    wav = _f32_to_wav(audio)
    data = {"model": model, "response_format": "text", "temperature": "0"}
    if lang in ("ru", "en"):
        data["language"] = lang
        data["prompt"] = PROMPT if lang == "ru" else PROMPT_EN
    r = httpx.post("https://api.groq.com/openai/v1/audio/transcriptions",
                   headers={"Authorization": f"Bearer {groq_key()}"},
                   data=data, files={"file": ("speech.wav", wav, "audio/wav")},
                   timeout=httpx.Timeout(15, connect=5))
    if r.status_code == 401:
        _groq_stt["bad_until"] = time.time() + 3600      # ключ не принят — час не дёргаем
        raise RuntimeError("Groq STT: ключ не принят (401)")
    if r.status_code in (429, 413) or r.status_code >= 500:
        _groq_stt["bad_until"] = time.time() + 120        # лимит/перегрузка — 2 минуты локально
        raise RuntimeError(f"Groq STT: {r.status_code}")
    r.raise_for_status()
    return r.text.strip()


def _clean_stt(text: str, names_only: bool = False) -> str:
    text = _dedupe(text.strip())
    if HALLUCINATION_RE.search(text):
        return ""
    if re.fullmatch(r"[\s.,!?…-]*", text) or text.strip(" .,!?") == NAMES_HINT.strip(" .,!?"):
        return ""
    return text


def transcribe(audio, context: str = "") -> str:
    """audio: numpy float32 16 кГц или байты (webm/ogg/wav/mp3).
    Сначала облако Groq (точнее и быстрее), при сбое — локальный Whisper.
    Записывает слова КАК ЕСТЬ: без подсказок из прошлого разговора (они подмешивали чужие слова)
    и без «творческого» перебора вариантов. context оставлен для совместимости и не используется."""
    if isinstance(audio, (bytes, bytearray)):
        audio = decode_any(bytes(audio))
        if audio.size < 1600:
            return ""
    # 1) облако Groq — если есть ключ и сеть
    if groq_stt_ready():
        try:
            langs = [x.strip() for x in (config.get("LANGUAGES") or "ru,en").split(",") if x.strip()]
            glang = langs[0] if len(langs) == 1 else ""      # несколько языков — пусть Groq определит сам
            t0 = time.time()
            raw = _groq_transcribe(audio, glang)
            text = _clean_stt(raw)
            log.info("heard groq (%.1fs audio, %.2fs net): %r", len(audio) / 16000, time.time() - t0, text)
            return text
        except Exception as e:
            log.info("groq stt failed, local whisper instead: %s", e)
    # 2) локальный Whisper
    m = whisper_model()
    lang = pick_language(m, audio)
    segs, info = m.transcribe(
        audio, language=lang, beam_size=5, best_of=1, temperature=[0.0, 0.2],
        initial_prompt=NAMES_HINT if lang == "ru" else "Ultron.",
        hotwords="Альтрон" if lang == "ru" else None,
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 700, "speech_pad_ms": 300},
        condition_on_previous_text=False, no_speech_threshold=0.6, log_prob_threshold=-1.0,
        compression_ratio_threshold=2.2, without_timestamps=True)
    # отбрасываем то, что Whisper расслышал неуверенно (шум комнаты, телевизор),
    # но не режем слишком жёстко — тихие настоящие слова должны оставаться
    kept = [s.text.strip() for s in segs if s.no_speech_prob < 0.75 and s.avg_logprob > -1.15]
    kept = [k for k in kept if not HALLUCINATION_RE.search(k)]
    text = _dedupe(" ".join(kept))
    if re.fullmatch(r"[\s.,!?…-]*", text) or text.strip(" .,!?") == NAMES_HINT.strip(" .,!?"):
        text = ""
    log.info("heard (%s, %.1fs): %r", lang, len(audio) / 16000, text)
    return text


# ---------------------------------------------------------------- TTS

TTS_CACHE = config.DATA / "tts_cache"
TTS_CACHE.mkdir(exist_ok=True)


def clean_for_speech(text: str) -> str:
    import emotion
    t, _ = emotion.clean(text)   # теги эмоций, эмодзи и ремарки «*улыбается*» не читаем вслух
    t = re.sub(r"```.*?(```|$)", " ", t, flags=re.S)   # блоки кода не зачитываем (они видны в чате)
    t = re.sub(r"`([^`\n]+)`", r"\1", t)               # `list.remove` → просто слова
    t = re.sub(r"[*_#`>|]+", " ", t)
    t = re.sub(r"https?://\S+", "ссылка", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def is_english(text: str) -> bool:
    return len(re.findall(r"[A-Za-z]", text)) > len(re.findall(r"[А-Яа-яЁё]", text))


def voice_for(text: str) -> str:
    return config.get("TTS_VOICE_EN") if is_english(text) else config.get("TTS_VOICE")


async def _edge(text: str) -> bytes:
    import edge_tts
    com = edge_tts.Communicate(text, voice_for(text), rate=config.get("TTS_RATE"),
                               pitch=config.get("TTS_PITCH"))
    buf = bytearray()
    async for chunk in com.stream():
        if chunk["type"] == "audio":
            buf += chunk["data"]
    if not buf:
        raise RuntimeError("edge-tts вернул пустой звук")
    return bytes(buf)


def _sapi_wav(text: str) -> bytes:
    """Офлайн-голос Windows. Возвращает WAV."""
    import tempfile

    import comtypes.client
    try:
        import pythoncom  # noqa
        pythoncom.CoInitialize()
    except Exception:
        import comtypes
        comtypes.CoInitialize()
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    for v in voice.GetVoices():
        if "ru" in v.GetAttribute("Language").lower() or v.GetAttribute("Language") in ("419",):
            voice.Voice = v
            break
    stream = comtypes.client.CreateObject("SAPI.SpFileStream")
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    stream.Open(path, 3)
    voice.AudioOutputStream = stream
    voice.Speak(text)
    stream.Close()
    data = Path(path).read_bytes()
    os.remove(path)
    return data


_voices: dict = {}
_phonemizer = None
_piper_lock = threading.Lock()

# Как правильно произносить имена (подобрано на слух через проверку Whisper)
NAME_RE = re.compile(r"(?i)\b(ультрон\w*|альтрон\w*|ultron|altron)\b")


def _name_phonemes(m) -> str:
    return "[[alʲˈtron]]"   # произносится «Альтрон», пишется ULTRON


LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9'’\-]*(?:[ ,.]+[A-Za-z][A-Za-z0-9'’\-]*)*")

# Эмоция → (высота, темп, «живость» интонации)
MOOD_VOICE = {
    None: (1.0, 1.0, 0.0), "neutral": (1.0, 1.0, 0.0),
    "joy": (1.05, 1.06, 0.12), "amused": (1.04, 1.05, 0.12), "surprised": (1.08, 1.03, 0.15),
    "curious": (1.02, 1.0, 0.06), "proud": (0.98, 0.97, 0.05), "calm": (0.98, 0.94, -0.03),
    "sad": (0.95, 0.90, -0.05), "concern": (0.97, 0.94, 0.0), "angry": (0.97, 1.07, 0.18),
    "cold": (0.95, 0.98, -0.06),
}


def _espeak_dir():
    from piper.phonemize_espeak import ESPEAK_DATA_DIR
    data_dir = Path(ESPEAK_DATA_DIR)
    if not str(data_dir).isascii():
        # espeak (C) не открывает пути с русскими буквами — кладём копию в латинский путь
        import shutil
        alt = Path(os.getenv("LOCALAPPDATA", "C:/")) / "ALTRON" / "espeak-ng-data"
        if not (alt / "phontab").exists():
            shutil.copytree(data_dir, alt, dirs_exist_ok=True)
        data_dir = alt
    return data_dir


def _persona(who=None) -> dict:
    import persona
    return persona.get(who)


def piper_model_path(who=None) -> Path:
    name = _persona(who).get("voice") or config.get("PIPER_VOICE") or "ru_RU-denis-medium"
    p = config.ROOT / "models" / "piper" / f"{name}.onnx"
    return p if p.exists() else config.ROOT / "models" / "piper" / "ru_RU-denis-medium.onnx"


def _en_phonemes(text: str) -> str:
    """Английские слова читаем тем же голосом, но по английской фонетике."""
    sents = _phonemizer.phonemize("en-us", text)
    ipa = " ".join("".join(x) for x in sents).strip()
    return f"[[{ipa}]]" if ipa else ""


def prepare_for_voice(text: str) -> str:
    t = NAME_RE.sub(_name_phonemes, text)
    out = []
    for chunk in re.split(r"(\[\[.*?\]\])", t):
        if chunk.startswith("[["):
            out.append(chunk)  # уже фонемы — не трогаем
            continue
        pos = 0
        for m in LATIN_RE.finditer(chunk):
            out.append(chunk[pos:m.start()])
            out.append(_en_phonemes(m.group(0)))
            pos = m.end()
        out.append(chunk[pos:])
    return "".join(out)


def _voice(model: Path):
    global _phonemizer
    v = _voices.get(model.name)
    if v is None:
        from piper import PiperVoice
        from piper.phonemize_espeak import EspeakPhonemizer
        data_dir = _espeak_dir()
        v = _voices[model.name] = PiperVoice.load(str(model), espeak_data_dir=data_dir)
        if _phonemizer is None:
            _phonemizer = EspeakPhonemizer(data_dir)
    return v


# ---------------------------------------------------------------- звуковой «характер» голосов
# Свой звуковой дизайн под характер каждого персонажа (не копия чьего-то реального голоса).

def _shift(a: np.ndarray, d: int) -> np.ndarray:
    out = np.zeros_like(a)
    if 0 < d < len(a):
        out[d:] = a[:-d]
    return out


def _eq(a: np.ndarray, sr: int, bands) -> np.ndarray:
    """Простой эквалайзер через FFT: bands — [(от_Гц, до_Гц, усиление)]."""
    if not a.size:
        return a
    n = 1 << int(np.ceil(np.log2(len(a) + 1)))
    spec = np.fft.rfft(a, n)
    f = np.fft.rfftfreq(n, 1 / sr)
    gain = np.ones_like(f)
    for lo, hi, g in bands:
        gain[(f >= lo) & (f < hi)] *= g
    return np.fft.irfft(spec * gain, n)[:len(a)].astype(np.float32)


def _room(a: np.ndarray, sr: int, delays_ms, decay: float, wet: float) -> np.ndarray:
    """Короткое «пространство»: несколько затухающих отражений, приглушённых по верхам."""
    tail = len(a) + int(sr * 0.35)
    x = np.concatenate([a, np.zeros(tail - len(a), np.float32)])
    rev = np.zeros_like(x)
    for i, ms in enumerate(delays_ms):
        rev += (decay ** (i + 1)) * _shift(x, int(sr * ms / 1000))
    rev = _eq(rev, sr, [(0, 180, 0.3), (4500, sr, 0.35)])
    return x + wet * rev


def _chorus(a: np.ndarray, sr: int, ms: float, depth_ms: float, rate_hz: float, mix: float) -> np.ndarray:
    """Копия голоса с «плавающей» задержкой — синтетическое мерцание."""
    t = np.arange(len(a)) / sr
    d = (ms + depth_ms * np.sin(2 * np.pi * rate_hz * t)) * sr / 1000
    idx = np.clip(np.arange(len(a)) - d, 0, len(a) - 1)
    return a + mix * np.interp(idx, np.arange(len(a)), a).astype(np.float32)


_boards: dict = {}


def _board(kind: str):
    """Студийная обработка голоса (pedalboard от Spotify): эквалайзер, компрессор, лёгкое пространство."""
    if kind in _boards:
        return _boards[kind]
    try:
        from pedalboard import (Chorus, Compressor, Delay, HighpassFilter, HighShelfFilter, Limiter,
                                LowShelfFilter, Pedalboard, PeakFilter, Reverb)
    except Exception as e:
        log.info("pedalboard unavailable (%s) — простая обработка", e)
        _boards[kind] = None
        return None
    base = [HighpassFilter(75), LowShelfFilter(170, 2.5, 0.7), PeakFilter(380, -2.0, 1.0),
            PeakFilter(3200, 2.0, 0.8), HighShelfFilter(8000, -2.0, 0.7)]
    if kind == "studio":
        # как в хорошем микрофоне: тепло, разборчиво, ровно по громкости, чуть-чуть комнаты
        b = Pedalboard(base + [Compressor(-20, 3.0, 5, 120),
                               Reverb(room_size=0.12, damping=0.6, wet_level=0.05, dry_level=1.0, width=0.6),
                               Limiter(-1.0)])
    else:
        # «ИИ»: то же + едва заметное удвоение и мерцание, просторнее — голос искусственного интеллекта из кино
        b = Pedalboard([HighpassFilter(80), LowShelfFilter(160, 3.0, 0.7), PeakFilter(400, -2.5, 1.0),
                        PeakFilter(2800, 2.5, 0.9), HighShelfFilter(9000, -3.0, 0.7),
                        Chorus(rate_hz=0.25, depth=0.06, centre_delay_ms=9, feedback=0.0, mix=0.14),
                        Delay(delay_seconds=0.016, feedback=0.0, mix=0.08), Compressor(-22, 3.5, 4, 120),
                        Reverb(room_size=0.3, damping=0.7, wet_level=0.09, dry_level=1.0, width=0.8),
                        Limiter(-1.0)])
    _boards[kind] = b
    return b


def _fx(a: np.ndarray, sr: int, kind) -> np.ndarray:
    if not kind or not a.size:
        return a
    if kind in ("studio", "ai"):
        b = _board(kind)
        if b is not None:
            peak = float(np.abs(a).max()) or 1.0
            return b(a.astype(np.float32) * (0.7 / peak), sr).reshape(-1).astype(np.float32)
        kind = "soft"
    if kind == "soft":
        # мягкий «цифровой» голос: без металла и хрипа. Убираем гул низов, чуть тепла в 120–300 Гц,
        # немного разборчивости в 1.5–3 кГц, приглушаем резкие 5–8 кГц и шипение сверху,
        # едва заметное мерцание и короткое светлое пространство — современно, но не по-роботски.
        out = _eq(a, sr, [(0, 75, 0.45), (120, 300, 1.12), (1500, 3000, 1.06), (5000, 8000, 0.78), (8000, sr, 0.55)])
        out = _chorus(out, sr, 9.0, 0.35, 0.18, 0.07)
        return _room(out, sr, (11, 17, 29), 0.45, 0.06)
    if kind == "ultron":
        # металлический резонатор + лёгкий механический «хрип» + низы и эхо большого зала
        out = a + 0.24 * _shift(a, int(sr * 0.0032)) + 0.12 * _shift(a, int(sr * 0.0075))
        t = np.arange(len(a)) / sr
        out = out + 0.06 * out * np.sin(2 * np.pi * 47 * t)            # кольцевая модуляция — «машинность»
        out = _eq(out, sr, [(0, 70, 0.5), (90, 260, 1.35), (2500, 5000, 1.15), (7000, sr, 0.6)])
        return _room(out, sr, (23, 37, 53, 79, 113), 0.6, 0.15)
    return a


def _piper_wav(text: str, mood=None, who=None) -> bytes:
    """Голос персонажа (Piper, офлайн, мгновенно) с тембром и эмоцией. Возвращает WAV."""
    p = _persona(who)
    st = voice_style()
    classic = st.get("fx") == "ultron"
    pitch_m, tempo_m, live = MOOD_VOICE.get(mood, MOOD_VOICE[None])
    k = st.get("mood_scale", 1.0)
    pitch_m, tempo_m, live = 1 + (pitch_m - 1) * k, 1 + (tempo_m - 1) * k, live * k
    pitch = (p.get("pitch", 1.0) if classic else st.get("pitch", 1.0)) * pitch_m
    tempo = (p.get("tempo", 1.0) if classic else 1.0) * tempo_m
    with _piper_lock:
        voice = _voice(piper_model_path(who))
        try:
            prepared = prepare_for_voice(text)
        except Exception as e:
            log.warning("prepare_for_voice failed: %s", e)
            prepared = text
        buf = io.BytesIO()
        from piper.config import SynthesisConfig
        rate = config.get("TTS_RATE") or "+0%"
        try:
            speed = 1.0 + int(rate.strip("%+")) / 100 * (1 if not rate.startswith("-") else -1)
        except ValueError:
            speed = 1.0
        # высоту меняем передискретизацией, а темп компенсируем длиной синтеза
        length = 1.07 / max(0.5, speed) / tempo * pitch
        syn = SynthesisConfig(noise_scale=max(0.2, min(0.75, 0.33 + live)), noise_w_scale=0.45 + live / 2,
                              length_scale=max(0.6, min(1.8, length)))
        with wave.open(buf, "wb") as w:
            voice.synthesize_wav(prepared, w, syn_config=syn)
    with wave.open(io.BytesIO(buf.getvalue())) as w:
        sr = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    if abs(pitch - 1.0) > 0.005 and a.size:
        n = int(len(a) / pitch)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
    a = _fx(a, sr, st.get("fx"))
    peak = float(np.abs(a).max()) if a.size else 0
    if peak > 0.97:
        a *= 0.97 / peak
    if not classic:
        a = _finish(a, sr, st)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((a * 32767).astype(np.int16).tobytes())
    return out.getvalue()


def piper_available() -> bool:
    return piper_model_path().exists()


# ---------------------------------------------------------------- Silero — живые голоса (офлайн, на процессоре)
# Модель models/silero/v4_ru.pt. Голос Альтрона — aidar (ниже тоном + металлический тембр).
# Silero не читает цифры и латиницу — превращаем их в русские слова.

_silero = None
_silero_lock = threading.Lock()
_silero_failed = False

EN_WORDS = {
    "youtube": "ютуб", "telegram": "телеграм", "google": "гугл", "windows": "виндоус", "python": "пайтон",
    "javascript": "джаваскрипт", "java": "джава", "json": "джейсон", "git": "гит", "github": "гитхаб",
    "api": "эй пи ай", "html": "эйч ти эм эл", "css": "си эс эс", "sql": "эс кью эль", "ai": "эй ай",
    "pc": "пи си", "usb": "ю эс би", "wifi": "вай фай", "wi-fi": "вай фай", "ok": "окей", "okay": "окей",
    "zoom": "зум", "whatsapp": "ватсап", "discord": "дискорд", "steam": "стим", "chrome": "хром",
    "edge": "эдж", "word": "ворд", "excel": "эксель", "ultron": "альтрон",
    "claude": "клод", "chatgpt": "чат джи пи ти", "gpt": "джи пи ти", "nvidia": "энвидиа",
    "rtx": "эр ти икс", "react": "реакт", "node": "нод", "docker": "докер", "linux": "линукс",
    "error": "эррор", "print": "принт", "def": "деф", "list": "лист", "return": "ретёрн", "import": "импорт",
    "file": "файл", "data": "дата", "load": "лоуд", "true": "тру", "false": "фолс", "none": "нан",
    "the": "зе", "and": "энд", "hello": "хэллоу", "master": "мастер", "reset": "ресет", "head": "хэд",
    "commit": "коммит", "push": "пуш", "pull": "пул", "soft": "софт", "hard": "хард",
}
_TRANSLIT = [("sh", "ш"), ("ch", "ч"), ("th", "з"), ("ph", "ф"), ("ck", "к"), ("oo", "у"), ("ee", "и"),
             ("ea", "и"), ("ou", "ау"), ("ow", "оу"), ("qu", "кв"), ("x", "кс"), ("j", "дж"), ("w", "в"),
             ("y", "й"), ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"),
             ("h", "х"), ("i", "и"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"),
             ("q", "к"), ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("z", "з")]


def _latin_word(w: str) -> str:
    lw = w.lower()
    if lw in EN_WORDS:
        return EN_WORDS[lw]
    if len(lw) <= 3 and lw.isalpha() and w.isupper():      # аббревиатуры: «AMD» → «а эм дэ»
        letters = {"a": "а", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф", "g": "джи", "h": "эйч",
                   "i": "ай", "j": "джей", "k": "кей", "l": "эл", "m": "эм", "n": "эн", "o": "о", "p": "пи",
                   "q": "кью", "r": "ар", "s": "эс", "t": "ти", "u": "ю", "v": "ви", "w": "дабл ю", "x": "икс",
                   "y": "уай", "z": "зед"}
        return " ".join(letters.get(c, c) for c in lw)
    out = lw
    for a, b in _TRANSLIT:
        out = out.replace(a, b)
    return out


def _ru_numbers(text: str) -> str:
    """Цифры → слова: «08:30» → «восемь тридцать», «20 °C» → «двадцать градусов», «0.45» → «ноль целых …»."""
    from num2words import num2words

    def n2w(x):
        try:
            return num2words(x, lang="ru")
        except Exception:
            return str(x)

    t = re.sub(r"\b(\d{1,2}):(\d{2})\b",
               lambda m: n2w(int(m.group(1))) + " " + ("ноль ноль" if m.group(2) == "00" else n2w(int(m.group(2)))), text)
    t = re.sub(r"(\d+)\s*°\s*[CС]", lambda m: n2w(int(m.group(1))) + " градусов", t)
    t = re.sub(r"(\d+)\s*%", lambda m: n2w(int(m.group(1))) + " процентов", t)
    t = re.sub(r"(\d+)[.,](\d+)", lambda m: n2w(float(m.group(1) + "." + m.group(2))), t)
    t = re.sub(r"\d+", lambda m: n2w(int(m.group(0))) if len(m.group(0)) <= 12 else " ".join(n2w(int(c)) for c in m.group(0)), t)
    return t


def silero_text(text: str) -> str:
    try:
        import pronounce
        return pronounce.normalize(text)
    except Exception as e:                    # запасной старый путь, чтобы голос не пропал из-за ошибки разбора
        log.warning("pronounce failed: %s", e)
    t = _ru_numbers(text)
    t = re.sub(r"[A-Za-z][A-Za-z\-]*", lambda m: _latin_word(m.group(0)), t)
    t = t.replace("°", " градусов").replace("&", " и ").replace("№", "номер ")
    t = re.sub(r"[^\w\s.,!?…:;\-—()«»\"'+]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _silero_model():
    global _silero, _silero_failed
    if _silero is not None or _silero_failed:
        return _silero
    path = silero_path()
    if not path:
        _silero_failed = True
        return None
    try:
        import torch
        torch.set_num_threads(4)
        m = torch.package.PackageImporter(str(path)).load_pickle("tts_models", "model")
        m.to(torch.device("cpu"))
        _silero = m
        log.info("silero loaded: %s", path.name)
    except Exception as e:
        _silero_failed = True
        log.warning("silero failed, using piper: %s", e)
    return _silero


def silero_path():
    """Самая новая модель Silero из models/silero: v5 (живее, сама ставит ударения в омографах), иначе v4."""
    d = config.ROOT / "models" / "silero"
    found = sorted(d.glob("v5*_ru.pt"), key=lambda p: [int(x) for x in re.findall(r"\d+", p.stem)])
    if found:
        return found[-1]
    p = d / "v4_ru.pt"
    return p if p.exists() else None


def silero_sr() -> int:
    p = silero_path()
    return 48000 if p and p.name.startswith("v5") else 24000


def silero_available() -> bool:
    return silero_path() is not None and not _silero_failed


# Стили голоса Альтрона (настройка VOICE_STYLE):
#   soft    — спокойный, мягкий, естественный (по умолчанию);
#   classic — прежний: заниженный, металлический, с хрипом и эхом зала.
# speaker — голос Silero; ssml_pitch — родная высота Silero (без искажения тембра);
# pitch — дополнительный сдвиг передискретизацией (1.0 = нет); rate — темп; fx — обработка.
VOICE_STYLES = {
    "studio": {"speaker": "aidar", "ssml_pitch": "medium", "pitch": 1.0, "rate": "medium", "fx": "studio",
               "mood_scale": 0.5, "pause": 0.25, "level_db": -18.0},
    "ai": {"speaker": "aidar", "ssml_pitch": "medium", "pitch": 0.97, "rate": "medium", "fx": "ai",
           "mood_scale": 0.5, "pause": 0.25, "level_db": -18.0},
    "soft": {"speaker": "aidar", "ssml_pitch": "medium", "pitch": 1.0, "rate": "medium", "fx": "soft",
             "mood_scale": 0.5, "pause": 0.28, "level_db": -19.0},
    "classic": {"speaker": "aidar", "ssml_pitch": "medium", "pitch": 0.86, "rate": None, "fx": "ultron",
                "mood_scale": 1.0, "pause": 0.12, "level_db": None},
}


def voice_style(name: str | None = None) -> dict:
    s = (name or config.get("VOICE_STYLE") or "soft").lower()
    st = dict(VOICE_STYLES.get(s, VOICE_STYLES["soft"]))
    rate = (config.get("VOICE_RATE") or "").lower()
    if st.get("rate") and rate in ("x-slow", "slow", "medium", "fast"):
        st["rate"] = rate                      # настройка «Скорость голоса»
    return st


def _finish(a: np.ndarray, sr: int, st: dict) -> np.ndarray:
    """Обрезаем тишину по краям, плавные края без щелчков, ровная громкость и естественная пауза после фразы."""
    if not a.size:
        return a
    thr = max(1e-4, float(np.abs(a).max()) * 0.02)
    idx = np.where(np.abs(a) > thr)[0]
    if idx.size:
        a = a[max(0, idx[0] - int(sr * 0.03)): idx[-1] + int(sr * 0.06)]
    f = min(len(a) // 4, int(sr * 0.012))
    if f > 0:
        ramp = np.linspace(0, 1, f, dtype=np.float32)
        a[:f] *= ramp
        a[-f:] *= ramp[::-1]
    if st.get("level_db") is not None:
        rms_now = float(np.sqrt(np.mean(a ** 2))) or 1e-6
        a = a * (10 ** (st["level_db"] / 20) / rms_now)
        a = np.tanh(a * 1.1) / np.tanh(1.1)               # мягкий ограничитель вместо резкой обрезки пиков
        peak = float(np.abs(a).max()) or 1.0
        if peak > 0.95:
            a = a * (0.95 / peak)                          # без перегруза даже на громких слогах
    pause = st.get("pause") or 0
    if pause:
        a = np.concatenate([a, np.zeros(int(sr * pause), np.float32)])
    return a.astype(np.float32)


def _silero_wav(text: str, mood=None, who=None, style: dict | None = None) -> bytes:
    """Голос Альтрона через Silero + выбранный стиль и эмоция. Возвращает WAV 24 кГц."""
    p = _persona(who)
    st = style or voice_style()
    classic = st.get("fx") == "ultron"
    pitch_m, tempo_m, _live = MOOD_VOICE.get(mood, MOOD_VOICE[None])
    k = st.get("mood_scale", 1.0)                      # в мягком стиле эмоции слышны, но сдержанно
    pitch_m, tempo_m = 1 + (pitch_m - 1) * k, 1 + (tempo_m - 1) * k
    pitch = (p.get("pitch", 1.0) if classic else st.get("pitch", 1.0)) * pitch_m
    tempo = (p.get("tempo", 1.0) if classic else 1.0) * tempo_m / pitch   # передискретизация замедлит речь — компенсируем
    rate = st.get("rate") or ("x-slow" if tempo < 0.86 else "slow" if tempo < 0.95 else "fast" if tempo > 1.06 else "medium")
    if st.get("rate") and tempo < 0.95:
        rate = "slow"
    elif st.get("rate") and tempo > 1.06:
        rate = "fast"
    spoken = silero_text(text)
    if not spoken.strip(" .,!?…"):
        return b""
    ssml = "<speak><prosody rate=\"%s\" pitch=\"%s\">%s</prosody></speak>" % (
        rate, st.get("ssml_pitch", "medium"), html_escape(spoken))
    with _silero_lock:
        m = _silero_model()
        if m is None:
            raise RuntimeError("silero unavailable")
        sr = silero_sr()
        speaker = (config.get("SILERO_SPEAKER") or "").strip() or st.get("speaker") or p.get("silero", "aidar")
        kw = {"ssml_text": ssml, "sample_rate": sr}
        if speaker.endswith(".pt"):
            kw.update(speaker="random", voice_path=str(config.ROOT / "models" / "silero" / speaker))
        else:
            kw["speaker"] = speaker
        a = m.apply_tts(**kw).numpy().astype(np.float32)
    if abs(pitch - 1.0) > 0.005 and a.size:
        n = int(len(a) / pitch)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
    a = _fx(a, sr, st.get("fx"))
    if classic:
        peak = float(np.abs(a).max()) if a.size else 0
        if peak > 0:
            a *= min(0.95 / peak, 3.0)
    a = _finish(a, sr, st)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((a * 32767).astype(np.int16).tobytes())
    return out.getvalue()


def html_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_edge_bad_until = 0.0
_edge_bad_until_en = [0.0]    # английский через edge-tts: когда снова пробовать после сбоя


async def _edge_hedged(text: str, rounds=1):
    """Сервер edge-tts иногда отвечает «нет звука» — шлём 2 запроса параллельно, берём первый удачный."""
    err = None
    for _ in range(rounds):
        tasks = [asyncio.create_task(_edge(text)) for _ in range(2)]
        try:
            for fut in asyncio.as_completed(tasks, timeout=8):
                try:
                    return await fut
                except Exception as e:
                    err = e
        except asyncio.TimeoutError as e:
            err = e
        finally:
            for t in tasks:
                t.cancel()
    raise RuntimeError(f"edge-tts: {err}")



# ---------------------------------------------------------------- ElevenLabs — живой голос из облака
# Модель Flash v2.5: самая быстрая у ElevenLabs (~0,1–0,3 с на фразу), понимает русский и английский.
# Звук сразу PCM 24 кГц (без декодирования mp3). Ключ — в настройках (хранится зашифрованным).
# Ключ неверный / закончились символы / нет сети → тихо говорим прежним голосом (Silero) и не дёргаем сервер.
ELEVEN_API = "https://api.elevenlabs.io/v1"
ELEVEN_DEFAULT_VOICE = "JBFqnCBsd6RMkjVDRZzb"      # George — спокойный тёплый мужской голос рассказчика
_eleven_state = {"bad_key": None, "bad_until": 0.0, "client": None, "pcm": True}


def eleven_key() -> str:
    return (config.get("ELEVENLABS_API_KEY") or "").strip()


def eleven_ready() -> bool:
    k = eleven_key()
    if not k or len(k) < 20 or not k.isascii():       # это точно не ключ ElevenLabs (они длинные, латиница)
        return False
    if _eleven_state["bad_key"] == hashlib.sha1(k.encode()).hexdigest():
        return False                                  # этот ключ сервер уже отверг
    return time.time() > _eleven_state["bad_until"]


def _eleven_client():
    import httpx
    loop = asyncio.get_running_loop()
    if _eleven_state["client"] is None or _eleven_state.get("loop") is not loop:
        _eleven_state["loop"] = loop
        _eleven_state["client"] = httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5),
                                                    limits=httpx.Limits(max_keepalive_connections=4))
    return _eleven_state["client"]


def _pcm_to_wav(pcm: bytes, sr: int = 24000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    return out.getvalue()


def _eleven_settings(mood) -> dict:
    try:
        speed = max(0.7, min(1.2, float(config.get("ELEVEN_SPEED") or 1.0)))
    except ValueError:
        speed = 1.0
    stability = {"joy": 0.38, "amused": 0.38, "surprised": 0.35, "proud": 0.45, "curious": 0.45,
                 "calm": 0.6, "sad": 0.6, "concern": 0.55, "cold": 0.7}.get(mood, 0.5)
    return {"stability": stability, "similarity_boost": 0.8, "use_speaker_boost": True, "speed": speed}


async def _eleven(text: str, mood=None) -> tuple[bytes, str]:
    voice = (config.get("ELEVEN_VOICE_ID") or ELEVEN_DEFAULT_VOICE).strip()
    model = (config.get("ELEVEN_MODEL") or "eleven_flash_v2_5").strip()
    body = {"text": text, "model_id": model, "voice_settings": _eleven_settings(mood)}
    if model.startswith(("eleven_flash", "eleven_turbo")):
        body["language_code"] = "en" if is_english(text) else "ru"
    key = hashlib.sha1(json.dumps([voice, model, body["voice_settings"], text], ensure_ascii=False).encode()).hexdigest()
    cached = TTS_CACHE / f"el-{key}.wav"
    if cached.exists():
        return cached.read_bytes(), "audio/wav"
    fmt = "pcm_24000" if _eleven_state["pcm"] else "mp3_44100_128"
    r = await _eleven_client().post(f"{ELEVEN_API}/text-to-speech/{voice}?output_format={fmt}",
                                    headers={"xi-api-key": eleven_key()}, json=body)
    if r.status_code in (401, 403) and b"output_format" in r.content and fmt.startswith("pcm"):
        _eleven_state["pcm"] = False                  # тариф без PCM — дальше просим mp3
        return await _eleven(text, mood)
    if r.status_code == 401 or (r.status_code in (400, 403) and b"api_key" in r.content):
        _eleven_state["bad_key"] = hashlib.sha1(eleven_key().encode()).hexdigest()
        raise RuntimeError("ElevenLabs: ключ не принят (401)")
    if r.status_code in (402, 429) or b"quota_exceeded" in r.content:
        _eleven_state["bad_until"] = time.time() + 600     # закончились символы / лимит — 10 минут не пробуем
        raise RuntimeError(f"ElevenLabs: {r.status_code} {r.text[:120]}")
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs: {r.status_code} {r.text[:160]}")
    r.raise_for_status()
    if fmt.startswith("pcm"):
        data, mime = _pcm_to_wav(r.content), "audio/wav"
    else:
        data, mime = r.content, "audio/mpeg"
    if len(text) <= 90 and mime == "audio/wav":
        try:
            cached.write_bytes(data)
        except Exception:
            pass
    return data, mime


async def eleven_check() -> dict:
    """Проверка ключа: тариф и остаток символов + список голосов."""
    if not eleven_key():
        return {"ok": False, "text": "ключ не задан"}
    if not eleven_key().isascii() or len(eleven_key()) < 20:
        return {"ok": False, "text": "это не ключ ElevenLabs: настоящий длинный и начинается с sk_"}
    h = {"xi-api-key": eleven_key()}
    try:
        r = await _eleven_client().get(f"{ELEVEN_API}/user/subscription", headers=h)
        if r.status_code == 401 or (r.status_code in (400, 403) and b"api_key" in r.content):
            return {"ok": False, "text": "ключ неверный (ElevenLabs не принял его)"}
        r.raise_for_status()
        sub = r.json()
        v = await _eleven_client().get(f"{ELEVEN_API}/voices", headers=h)
        voices = [{"id": x["voice_id"], "name": x["name"], "category": x.get("category", ""),
                   "labels": x.get("labels") or {}} for x in (v.json().get("voices", []) if v.status_code == 200 else [])]
        _eleven_state.update(bad_key=None, bad_until=0.0)
        left = sub.get("character_limit", 0) - sub.get("character_count", 0)
        return {"ok": True, "text": f"тариф {sub.get('tier', '?')}, осталось {left} символов", "voices": voices}
    except Exception as e:
        return {"ok": False, "text": f"нет связи с ElevenLabs: {str(e)[:100]}"}


async def synth(text: str, mood=None, who=None) -> tuple[bytes, str]:
    """Возвращает (байты, mime).
    TTS_ENGINE=silero (по умолчанию): живые офлайн-голоса персонажей; английские ответы и сбои — Piper.
    TTS_ENGINE=piper: прежние офлайн-голоса. TTS_ENGINE=edge: онлайн-голос Microsoft. TTS_ENGINE=elevenlabs: облачный ElevenLabs, запасной — Silero."""
    text = clean_for_speech(text)
    if not text:
        return b"", "audio/wav"
    if config.get("TTS_ENGINE").lower() == "elevenlabs" and eleven_ready():
        try:
            return await _eleven(text, mood)
        except Exception as e:
            log.warning("elevenlabs failed, local voice instead: %s", e)
    if config.get("TTS_ENGINE").lower() == "edge":
        key = hashlib.sha1(f"{voice_for(text)}|{config.get('TTS_RATE')}|{config.get('TTS_PITCH')}|{text}"
                           .encode("utf-8")).hexdigest()
        cached = TTS_CACHE / f"{key}.mp3"
        if cached.exists():
            return cached.read_bytes(), "audio/mpeg"
        data = await _edge_hedged(text, rounds=3)
        if len(text) <= 80:
            try:
                cached.write_bytes(data)
            except Exception:
                pass
        return data, "audio/mpeg"
    if is_english(text) and config.get("TTS_ENGINE").lower() != "piper" and time.time() > _edge_bad_until_en[0]:
        # английский — живым британским голосом (edge-tts, нужен интернет); без сети — Piper ниже
        try:
            key = hashlib.sha1(f"{config.get('TTS_VOICE_EN')}|{text}".encode("utf-8")).hexdigest()
            cached = TTS_CACHE / f"en-{key}.mp3"
            if cached.exists():
                return cached.read_bytes(), "audio/mpeg"
            data = await _edge_hedged(text)
            if len(text) <= 80:
                try:
                    cached.write_bytes(data)
                except Exception:
                    pass
            return data, "audio/mpeg"
        except Exception as e:
            _edge_bad_until_en[0] = time.time() + 300      # 5 минут не пробуем — сеть, видимо, недоступна
            log.info("edge-tts for English failed, piper instead: %s", e)
    if config.get("TTS_ENGINE").lower() in ("silero", "elevenlabs") and silero_available() and not is_english(text):
        try:
            data = await asyncio.to_thread(_silero_wav, text, mood, who)
            if data:
                return data, "audio/wav"
        except Exception as e:
            log.warning("silero synth failed, piper instead: %s", e)
    if piper_available():
        return await asyncio.to_thread(_piper_wav, text, mood, who), "audio/wav"
    return await asyncio.to_thread(_sapi_wav, text), "audio/wav"


def decode_to_pcm(data: bytes, mime: str, sr=None) -> tuple[np.ndarray, int]:
    """Декодирует mp3/wav в моно float32 для проигрывания."""
    if mime == "audio/wav" or data[:4] == b"RIFF":
        with wave.open(io.BytesIO(data)) as w:
            raw = w.readframes(w.getnframes())
            ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        a = np.frombuffer(raw, dtype=np.int16 if width == 2 else np.uint8).astype(np.float32)
        a = a / 32768.0 if width == 2 else (a - 128) / 128.0
        if ch > 1:
            a = a.reshape(-1, ch).mean(axis=1)
        if sr and rate != sr:
            n = int(len(a) * sr / rate)
            a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
            rate = sr
        return a, rate
    import miniaudio
    sr = sr or 24000
    d = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=sr)
    return np.frombuffer(d.samples, dtype=np.int16).astype(np.float32) / 32768.0, sr


SENT_RE = re.compile(r"(.+?[.!?…]+)(\s+|$)", re.S)


def split_sentences(buf: str):
    """Отрезает готовые предложения от начала буфера: (готовые, остаток)."""
    out, pos = [], 0
    for m in SENT_RE.finditer(buf):
        if len(m.group(1).strip()) < 2:
            continue
        out.append(m.group(1).strip())
        pos = m.end()
    return out, buf[pos:]
